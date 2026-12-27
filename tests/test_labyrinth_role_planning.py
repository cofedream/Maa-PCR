"""Pure role decisions. All predicted lineups are local, never sent to a controller."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import role_planning as planning
from pcr_maa.labyrinth.battle_runtime import _MARKS
from pcr_maa.labyrinth.battle_search import Unavailable
from pcr_maa.labyrinth.event_forecast import EventForecast
from pcr_maa.labyrinth.roles import Context, Optimizer, Profile, load_optimizer
from pcr_maa.labyrinth.route_planning import BOSS, EX, SHOP, START
from pcr_maa.labyrinth.routes import Node, Route


OWNED = ('1001', '1002', '1003', '1004', '1005')
OFFERS = ('1006', '1007', '1008')


class Pair:
    def __init__(self):
        self.problem = ''
        self.catalog = NS(version='cn', rows={
            'units': {i * 100 + 1: {} for i in range(1001, 1049)},
            'relics': {40005: {}},
            'quests': {88: dict(quest_id=88, area=3, quest_type=2, limit_time=90)},
        })
        self.calls = []
        self.deadlines = []
        self.win = {100601: .55, 100701: .85, 100801: .60}
        self.remaining = {100601: 45., 100701: 60., 100801: 50.}

    def mark_stacks_for_relics(self, ids):
        assert ids == [40005]
        return [0] * 5

    def run_bounded(self, fn, deadline):
        self.deadlines.append(deadline)
        return fn()

    def affinities(self, context, ids):
        return [dict.fromkeys(ids, (1., 1.))] * 2

    def predict(self, role, wallet):
        return self.win.get(role, .5), self.remaining.get(role, 45.)

    def evaluate_batch(self, context, teams):
        self.calls.append((tuple(context['owned_unit_ids']), tuple(teams), context['alpha_rupee']))
        predictions = []
        for team in teams:
            assert len(set(team)) == 5 and set(team) <= set(context['owned_unit_ids'])
            p, t = self.predict(max(team), context['alpha_rupee'])
            predictions.append(dict(p_win=p, win_remaining_seconds=t))
        return predictions, [dict(row) for row in predictions]


def scenario(pair=None, gold=400):
    nodes = (Node(30101, 3, 1, 1, START, (30201,)), Node(30201, 3, 2, 1, EX, (30301,), 88),
             Node(30301, 3, 3, 1, SHOP, (30401,)), Node(30401, 3, 4, 1, BOSS, ()))
    return EventForecast(
        difficulty=5, area=3, route=Route(9, nodes, nodes, 'protocol'), offset=1, target=50000,
        state=dict(units=len(OWNED), relics=1, inventory_verified=True, gold=gold, gold_verified=True,
                   guild_id=1, enhance_node_ids=[], refresh_shop=True, buy_relics=True),
        battle=dict(models=pair or Pair(), difficulty=5, owned=OWNED, relic_ids=(40005,),
                    stacks=dict.fromkeys(_MARKS, 0), gold=gold, revive_available=False))


@pytest.fixture
def optimizer():
    # The fallback deliberately prefers the first offer.
    ratings = {str(i): NS(rating=70.) for i in range(1001, 1049)}
    ratings['1006'].rating = 99.
    return NS(profiles=ratings, config=dict(playerWeight=0),
              choose_role=lambda offers, *a, **k: [dict(character_id=uid, score=ratings[uid].rating)
                                                  for uid in offers])


def ranked(optimizer, f, offers=OFFERS, owned=OWNED, **options):
    return planning.plan_roles(optimizer, offers, owned, Context(), forecast=f, **options)


def test_each_candidate_only_enlarges_its_own_party_and_is_tried_in_all_five_slots(optimizer):
    f = scenario()
    state = deepcopy(f.state)
    result = ranked(optimizer, f)
    winner = result[0]
    assert winner['source'] == 'role_nn' and winner['character_id'] == '1007'
    assert winner['pass_before'] == .5 and winner['pass_after'] == .85
    assert winner['seconds_before'] == 45 and winner['seconds_after'] == 30
    assert winner['collection_delta'] == 200 and winner['battle_delta'] == pytest.approx(700)
    assert not winner['target_reached'] and winner['projected_score'] < 50000
    assert f.state == state and f.battle['owned'] == OWNED
    pair = f.battle['models']
    assert len(pair.deadlines) == 1 and len(pair.calls) == 4
    baseline = set(pair.calls[0][0])
    for i, (units, teams, _) in enumerate(pair.calls[1:], 6):
        added = (1000 + i) * 100 + 1
        assert set(units) == baseline | {added}
        assert len(set(teams)) == 5 and all(added in t for t in teams)


def test_a_faster_win_only_earns_points_across_an_actual_price_threshold(optimizer):
    # 400+750 leaves the shop 50 short of the first random imprint.
    # 15 additional seconds bring 150 more coins and cover that imprint.
    f = scenario()
    winner = ranked(optimizer, f)[0]
    assert winner['shop_delta'] == 200
    assert winner['total_delta'] == pytest.approx(1100)
    assert ranked(optimizer, replace(f, target=winner['projected_score']))[0]['target_reached']
    assert not ranked(optimizer, replace(f, target=winner['projected_score'] + 1))[0]['target_reached']
    assert ranked(optimizer, scenario(gold=10))[0]['shop_delta'] == 0
    assert ranked(optimizer, replace(f, state=dict(f.state, buy_relics=False)))[0]['shop_delta'] == 0


def test_no_future_income_before_a_shop_that_precedes_the_exact_exam(optimizer):
    f = scenario()
    nodes = (f.route.nodes[0], f.route.nodes[2], f.route.nodes[1], f.route.nodes[3])
    row = ranked(optimizer, replace(f, route=replace(f.route, nodes=nodes)))[0]
    assert row['source'] == 'role_nn' and row['shop_delta'] == 0


def test_ties_on_probability_and_collection_compare_time_then_rule_order(optimizer):
    f = scenario(gold=0)
    pair = f.battle['models']
    pair.win = dict.fromkeys(pair.win, .8)
    winner = ranked(optimizer, f)[0]
    assert winner['character_id'] == '1007' and winner['source'] == 'role_nn'
    pair.remaining = dict.fromkeys(pair.remaining, 60.)
    winner = ranked(optimizer, f)[0]
    assert winner['character_id'] == '1006' and winner['source'] == 'rule'


@pytest.mark.parametrize('weight,expected', [(0, '1007'), (.95, '1006'), (1., '1006')])
def test_player_preference_changes_ranking_but_never_inflates_real_points(optimizer, weight, expected):
    f = scenario()
    optimizer.config['playerWeight'] = weight
    winner = ranked(optimizer, f)[0]
    assert winner['character_id'] == expected
    assert winner['collection_delta'] == 200
    if weight == 1:
        assert not f.battle['models'].calls
    elif weight:
        assert winner['battle_delta'] == pytest.approx(100)


@pytest.mark.parametrize('weight', [.7, 1.])
def test_missing_rating_cannot_clear_the_other_player_preferences(optimizer, weight):
    f = scenario()
    optimizer.config['playerWeight'] = weight
    optimizer.profiles['1008'].rating = None
    result = ranked(optimizer, f)
    assert result[0]['character_id'] == '1006'
    assert all(row['source'] == 'rule' for row in result)
    assert not f.battle['models'].calls


def test_weak_second_feature_view_cannot_be_hidden(optimizer):
    f = scenario()
    pair = f.battle['models']
    evaluate = pair.evaluate_batch

    def weak(context, teams):
        left, right = evaluate(context, teams)
        if 100701 in context['owned_unit_ids']:
            for row in right:
                row['p_win'] = .1
        return left, right

    pair.evaluate_batch = weak
    assert ranked(optimizer, f)[0]['character_id'] == '1008'


@pytest.mark.parametrize('wrong', ['empty', 'model_disabled', 'unknown_quest', 'stale_run', 'stale_roster',
                                    'mark_conflict', 'missing_gold', 'wrong_gold', 'wrong_currency',
                                    'wrong_difficulty', 'unbound_route', 'stale_area', 'no_enemies',
                                    'pending', 'changed_count', 'wrong_relics', 'stale_offset', 'count_change'])
def test_unconfirmed_model_evidence_cannot_replace_the_original_rules(optimizer, wrong):
    f = scenario()
    if wrong == 'empty':
        f = EventForecast()
    elif wrong == 'model_disabled':
        f.battle['models'] = None
    elif wrong == 'unknown_quest':
        f.battle['models'].catalog.rows['quests'].clear()
    elif wrong == 'stale_run':
        f.battle['enter_id'] = 44
    elif wrong == 'stale_roster':
        f.battle['owned'] = OWNED[1:]
    elif wrong == 'mark_conflict':
        f.battle['stacks'][_MARKS[0]] = 1
    elif wrong == 'missing_gold':
        f.battle.pop('gold')
    elif wrong == 'wrong_gold':
        f.state['gold_verified'] = False
    elif wrong == 'wrong_currency':
        f.battle['gold'] = False
    elif wrong == 'wrong_difficulty':
        f.battle['difficulty'] = 4
    elif wrong == 'unbound_route':
        f = replace(f, route=replace(f.route, source='screen'))
    elif wrong == 'stale_area':
        f.battle['models'].catalog.rows['quests'][88]['area'] = 2
    elif wrong == 'no_enemies':
        f = replace(f, offset=2)
    elif wrong == 'pending':
        f.state['pending_rewards'] = True
    elif wrong == 'changed_count':
        f.state['units'] += 1
    elif wrong == 'stale_offset':
        f = replace(f, area=4)
    elif wrong == 'wrong_relics':
        f.state['owned_relic_ids'] = [40009]
    elif wrong == 'count_change':
        f.state['relics'] = 2
    row = ranked(optimizer, f)[0]
    assert row['character_id'] == '1006' and row['source'] == 'rule'


@pytest.mark.parametrize('p,seconds,expected', [
    (.809, 47.9, '1006'), (.81, 45., '1007'), (.80, 48., '1007'),
    (.8001, 47., '1006'), (.80, 47.999, '1006'),
])
def test_small_changes_keep_the_original_pick_until_one_point_or_three_seconds(optimizer, p, seconds, expected):
    f = scenario(gold=0)
    pair = f.battle['models']
    pair.win = {100601: .8, 100701: p, 100801: .57}
    pair.remaining = {100601: 45., 100701: seconds, 100801: 50.}
    assert ranked(optimizer, f)[0]['character_id'] == expected


def test_saving_time_does_not_excuse_a_lower_win_probability(optimizer):
    f = scenario(gold=0)
    pair = f.battle['models']
    pair.win = {100601: .8, 100701: .7999, 100801: .7}
    pair.remaining = {100601: 45., 100701: 70., 100801: 55.}
    optimizer.config['playerWeight'] = .7
    optimizer.profiles['1007'].rating = 100.
    assert ranked(optimizer, f)[0]['character_id'] == '1006'


def test_threshold_compares_against_rule_not_input_order_and_counts_an_actual_purchase(optimizer):
    f = scenario(gold=400)
    pair = f.battle['models']
    pair.win = {100601: .8, 100701: .801, 100801: .7}
    pair.remaining = {100601: 49., 100701: 50., 100801: 55.}
    optimizer.choose_role = lambda *a, **k: [dict(character_id=uid) for uid in OFFERS]
    cards = tuple(reversed(OFFERS))
    winner = ranked(optimizer, f, offers=cards)[0]
    assert winner['character_id'] == '1007' and winner['shop_delta'] == 200
    assert ranked(optimizer, replace(f, state=dict(f.state, buy_relics=False)),
                  offers=cards)[0]['character_id'] == '1006'


def test_both_wallet_cases_need_material_evidence_for_a_changed_pick(optimizer):
    f = scenario()
    pair = f.battle['models']
    f.battle.pop('gold')
    f.battle['gold_bounds'] = (400, 10000)
    f.state['gold_verified'] = False
    pair.predict = lambda role, gold: {
        100601: (.8, 45), 100701: (.82 if gold == 400 else .801, 45), 100801: (.65, 45)
    }.get(role, (.5, 45))
    assert ranked(optimizer, f)[0]['character_id'] == '1006'


def test_two_wallet_bounds_must_agree_on_the_first_choice(optimizer):
    f = scenario()
    f.battle.pop('gold')
    f.battle['gold_bounds'] = (400, 10000)
    f.state['gold_verified'] = False
    winner = ranked(optimizer, f)[0]
    assert winner['source'] == 'role_nn' and winner['projected_score'] is None
    assert winner['shop_delta'] == 0 and not winner['target_reached']
    pair = f.battle['models']
    assert len(pair.deadlines) == 1
    assert {row[2] for row in pair.calls} == {400, 10000}
    predict = pair.predict
    pair.predict = lambda role, coins: ((.99, 90) if (coins == 10000 and role == 100801)
                                         else predict(role, coins))
    assert ranked(optimizer, f)[0]['source'] == 'rule'


@pytest.mark.parametrize('bounds', [(-1, 10000), (10000, 400), (400, False), (10000,), []])
def test_invalid_wallet_ranges_are_not_guessed(optimizer, bounds):
    f = scenario()
    f.battle.pop('gold')
    f.battle['gold_bounds'] = bounds
    f.state.pop('gold')
    assert ranked(optimizer, f)[0]['source'] == 'rule'
    assert not f.battle['models'].calls


@pytest.mark.parametrize('failure', ['timeout', 'nan', 'bad_time', 'unknown_candidate', 'busy'])
def test_no_partial_comparison_can_win_after_a_late_failure(optimizer, failure):
    f = scenario()
    pair = f.battle['models']
    predict = pair.predict

    def fail(role, gold):
        if role != 100801:
            return predict(role, gold)
        if failure == 'timeout':
            raise Unavailable('model_timeout')
        if failure == 'busy':
            raise Unavailable('model_busy')
        return (float('nan'), 15) if failure == 'nan' else (.99, 99)

    pair.predict = fail
    if failure == 'unknown_candidate':
        del pair.catalog.rows['units'][100801]
    result = ranked(optimizer, f)
    assert [r['character_id'] for r in result] == list(OFFERS)
    assert all(r['source'] == 'rule' for r in result)
    assert len(pair.calls) >= 3


def test_duplicate_artwork_and_owned_ids_cannot_manufacture_an_extra_role(optimizer):
    optimizer.profiles.update({key: NS(rating=99.) for key in ('1183', '1184', '1807')})
    row = ranked(optimizer, None, ('1183', '1008'), owned=('1807',), free=True)[0]
    assert row['character_id'] == '1008'
    assert ranked(optimizer, None, ('1183', '1184'), free=True) is None
    assert ranked(optimizer, None, ('1001', '1002')) is None
    assert ranked(optimizer, None, ('1006', 'unknown')) is None


def test_incomplete_roster_can_use_visible_ratings_but_cannot_create_a_party(optimizer):
    assert ranked(optimizer, scenario(), owned=None) is None
    winner = ranked(optimizer, scenario(), free=True, owned=None)[0]
    assert winner['source'] == 'rating' and winner['character_id'] == '1006'
    assert winner['collection_delta'] is None


def test_candidates_not_truncated_with_a_large_active_roster_or_a_timeout(monkeypatch):
    pool = tuple(str(i) for i in range(1001, 1034))
    cards = ('1034', '1035', '1036')
    people = {uid: Profile({'characterId': uid, 'userScore': i}) for i, uid in enumerate(pool + cards)}
    optimizer = Optimizer(people, load_optimizer().config)
    monkeypatch.setattr(optimizer, 'priority', lambda p, c: p.rating)
    calls = []
    clock = [1.]
    monkeypatch.setattr(planning, 'monotonic', lambda: clock[0])

    def late(candidates, owned, context, *, weights, deadline):
        calls.append((candidates, owned, deadline))
        clock[0] += 2
        return [dict(character_id=cards[0])]

    monkeypatch.setattr(optimizer, 'choose_role', late)
    result = ranked(optimizer, None, cards, pool)
    assert calls == [(cards, pool[-14:], 1. + planning._DECISION_SECONDS)]
    assert result[0]['character_id'] == cards[-1]
    assert {r['character_id'] for r in result} == set(cards)
    assert '超时' in result[0]['explanation']


def test_expired_legacy_team_search_discards_all_candidates():
    profiles = {uid: Profile({'characterId': uid}) for uid in OWNED + OFFERS}
    optimizer = Optimizer(profiles, load_optimizer().config)
    assert optimizer.choose_role(OFFERS, OWNED, Context(), deadline=-1) is None


@pytest.mark.parametrize('n,free,budget', [(3, False, .25), (3, True, .25), (24, True, .65)])
def test_model_time_limit_is_shared_by_all_cards_and_wallet_cases(optimizer, n, free, budget, monkeypatch):
    monkeypatch.setattr(planning, 'monotonic', lambda: 100.)
    f = scenario()
    f.battle.pop('gold')
    f.battle['gold_bounds'] = (0, 10000)
    f.state.pop('gold')
    offers = tuple(str(i) for i in range(1006, 1006 + n))
    rows = ranked(optimizer, f, offers, free=free)
    assert len(rows) == n
    pair = f.battle['models']
    assert pair.deadlines == [100 + budget]
    assert len(pair.calls) == 2 * (1 + n)
