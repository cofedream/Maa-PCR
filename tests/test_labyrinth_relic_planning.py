"""Ties are resolved only inside the highest verified star tier."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import relic_planning, relics, route_battle
from pcr_maa.labyrinth.battle_runtime import _MARKS
from pcr_maa.labyrinth.battle_search import Unavailable
from pcr_maa.labyrinth.event_forecast import EventForecast
from pcr_maa.labyrinth.relic_recognition import load_catalog
from pcr_maa.labyrinth.route_planning import BOSS, EVENT, EX, RELIC, SHOP, START
from pcr_maa.labyrinth.routes import Node, Route
from pcr_maa.labyrinth.strategies import choose_relic


def offers(*ids, current=None):
    catalog = load_catalog()
    current = current or {}
    results = []
    for slot, uid in enumerate(ids):
        fact = catalog.by_id[uid]
        words = (relics.Word(fact.name, relics.NAME_ROIS[slot], .98),)
        text = f'【{fact.mark}+{fact.bonus}】（当前：{current.get(fact.mark, 0)}）'
        attrs = (relics.Word(text, relics.ATTRIBUTE_ROIS[slot], .97),)
        buttons = (relics.Word('选择', relics.BUTTON_ROIS[slot], .99),)
        identity = dict(id=uid, name=fact.name, mark=fact.mark, bonus=fact.bonus, rarity=fact.rarity)
        results.append(relics._offer(slot, words, attrs, buttons, identity=identity))
    return tuple(results)


def route(kind=RELIC, *, shop=True, quest_id=770531601):
    kinds = (START, kind, SHOP, BOSS) if shop else (START, kind, BOSS)
    nodes = tuple(Node(50001 + i, 5, i + 1, 1, k, (50002 + i,) if k != BOSS else (),
                       quest_id if k == BOSS else None) for i, k in enumerate(kinds))
    return Route(123, nodes, nodes, 'protocol')


def forecast(*, path=None, **overrides):
    state = dict(units=5, relics=1, gold=1620, gold_verified=True, inventory_verified=True,
                 owned_relic_ids=(11001,), enhance_node_ids=(), buy_relics=True,
                 refresh_shop=True, guild_id=1)
    state.update(overrides)
    return EventForecast(route=path or route(), offset=2, difficulty=5, area=5, state=state)


def test_unique_tier_ocr_only_and_unknown_tier_never_build_model_inputs():
    def forbid():
        pytest.fail('unexpected planning')
    cards = offers(11001, 21001, 31001, current={'加速': 15})
    assert relics.choose_offer(cards, planning=forbid) is cards[2]
    same = offers(21001, 21002, 11001)
    mixed = (replace(same[0], identity=None), *same[1:])
    assert relics.choose_offer(mixed, planning=forbid) is mixed[0]
    bad = NS(rarity=None)
    assert choose_relic([*same, bad], planning=forbid) is None


def test_priority_and_lower_tier_do_not_compete_with_an_eligible_higher_tier():
    cards = offers(15002, 25002, 34004, current={'强化': 15, '守备': 14})
    assert relics.choose_offer(cards, priority=['守备'], planning=forecast()) is cards[2]
    same = offers(31003, 34004, 12001)
    assert relics.choose_offer(same, priority=['强化'], planning=forecast()) is same[1]


def test_free_discount_relic_uses_actual_shelf_prices_without_changing_the_wallet():
    cards = offers(34004, 40003, 12001)
    f = forecast()
    before = deepcopy(f.state)
    # With 1,620 coins, buy a 1,200 random imprint or a discounted 1,620
    # one-star relic. The inventory gain differs by 100 base points.
    assert relic_planning._discount_points(f) == 200
    assert relics.choose_offer(cards) is cards[0]
    logs = []
    assert relics.choose_offer(cards, planning=f, explain=logs.append) is cards[1]
    assert '+200' in logs[0] and '预计' in logs[0]
    assert f.state == before


@pytest.mark.parametrize('updates', [
    {'gold': 0}, {'gold_verified': False}, {'conflict': True}, {'enhance_node_ids': None},
    {'buy_relics': False}, {'guild_id': 3}, {'guild_id': None}, {'owned_relic_ids': (40003,)},
])
def test_no_extra_credit_for_missing_or_already_applied_discount(updates):
    cards = offers(34004, 40003, 12001)
    f = forecast(**updates)
    assert relic_planning._discount_points(f) == 0
    assert relics.choose_offer(cards, planning=f) is cards[0]


def test_only_shops_after_the_offer_can_benefit_from_a_discount():
    assert relic_planning._discount_points(forecast(path=route(shop=False))) == 0
    assert relic_planning._discount_points(replace(forecast(), offset=3)) == 0
    # 25% enhancement plus 10% discount: the 1,800 relic now costs 1,170.
    assert relic_planning._discount_points(forecast(enhance_node_ids=(21,), gold=1170)) == 200
    assert relic_planning._discount_points(forecast(enhance_node_ids=(21,), gold=1169)) == 0


def test_protocol_avoids_a_known_duplicate():
    cards = offers(21005, 24004, 15002)
    assert relics.choose_offer(cards, planning=forecast(owned_relic_ids=(21005,))) is cards[1]


def test_party_tie_only_uses_recognized_roster_and_applicable_effects():
    cards = offers(21003, 25002, 15002)
    # Five actual party members and no tank. HP is a useful tiebreaker.
    ids = [100101, 100901, 101101, 101601, 101701]
    f = relic_planning.from_screen(dict(owned_unit_ids=ids))
    assert relics.choose_offer(cards, planning=f) is cards[1]
    # An identified tank, unknown role, or incomplete ID evidence removes that prior.
    for leader in (100701, 999901, None):
        f = relic_planning.from_screen(dict(owned_unit_ids=[leader, *ids[1:]]))
        assert relics.choose_offer(cards, planning=f) is cards[0]
    assert relics.choose_offer(cards, planning=f, priority=['守备']) is cards[1]


def test_missing_role_table_or_stale_roster_cannot_change_display_order(monkeypatch):
    from pcr_maa.labyrinth import roles

    cards = offers(21003, 25002, 15002)
    ids = [100101, 100901, 101101, 101601, 101701]
    f = relic_planning.from_screen(dict(owned_unit_ids=ids, unit_count=6))
    assert relics.choose_offer(cards, planning=f) is cards[0]

    def missing():
        raise FileNotFoundError

    monkeypatch.setattr(roles, 'load_optimizer', missing)
    f = relic_planning.from_screen(dict(owned_unit_ids=ids))
    assert relics.choose_offer(cards, planning=f) is cards[0]


class FakePair:
    def __init__(self):
        self.budgets = []

    def run_bounded(self, callback, deadline):
        self.budgets.append(deadline - relic_planning.monotonic())
        return callback()

    def mark_stacks_for_relics(self, ids):
        assert type(ids) is list and ids == sorted(ids)
        facts = load_catalog().by_id
        return [sum(facts[i].bonus for i in ids if facts[i].mark == m) for m in _MARKS]


def simulation():
    pair = FakePair()
    f = forecast()
    data = dict(models=pair, owned=('1001', '1009', '1011', '1016', '1017'), difficulty=5,
                stacks=dict(zip(_MARKS, pair.mark_stacks_for_relics([11001]))),
                gold=f.wallet, relic_ids=(11001,), revive_available=False)
    return replace(f, battle=data)


def test_best_conditional_win_delta_then_time_and_one_shared_model_budget(monkeypatch):
    f = simulation()
    cards = offers(31001, 33001, 34001, current={'加速': 1})
    seen = []

    def predict(models, node, **facts):
        assert node.quest_id == 770531601
        assert all(facts['stacks'][m] == n for m, n in zip(
            _MARKS, models.mark_stacks_for_relics(sorted(facts['relic_ids']))))
        seen.append(tuple(facts['relic_ids']))
        return [(0.5, 50.), (0.6, 30.), (0.8, 60.), (0.8, 45.)][len(seen) - 1]

    monkeypatch.setattr(route_battle, 'evaluate_encounter', predict)
    logs = []
    assert relics.choose_offer(cards, planning=f, explain=logs.append) is cards[2]
    assert seen == [(11001,), (11001, 31001), (11001, 33001), (11001, 34001)]
    assert len(f.battle['models'].budgets) == 1 and 0 < f.battle['models'].budgets[0] <= .25
    assert '单队' in logs[0]
    assert f.battle['relic_ids'] == (11001,) and f.battle['stacks']['会心'] == 0


@pytest.mark.parametrize('reason', ['timeout', 'missing', 'wallet', 'count', 'unknown_enemy',
                                     'conflict', 'changed_panel', 'overfull', 'corrupt', 'time', 'all_or_none'])
def test_no_partial_ranking_on_any_model_or_evidence_failure(monkeypatch, reason):
    f = simulation()
    cards = offers(31001, 33001, 34001, current={'加速': 1})
    calls = []

    def predict(*args, **facts):
        calls.append(facts)
        if reason == 'timeout' or (reason == 'all_or_none' and len(calls) == 4):
            raise Unavailable('model_timeout')
        if reason == 'corrupt':
            return float('nan'), 0
        if reason == 'time':
            return .5, 91
        return len(calls) / 5, 45

    monkeypatch.setattr(route_battle, 'evaluate_encounter', predict)
    if reason == 'missing':
        f = replace(f, battle={})
    elif reason == 'wallet':
        f.state['gold'] += 1
    elif reason == 'count':
        f.state['units'] += 1
    elif reason == 'unknown_enemy':
        f = replace(f, route=route(quest_id=None))
    elif reason == 'conflict':
        f.battle['stacks']['强化'] += 1
    elif reason == 'changed_panel':
        cards = offers(31001, 33001, 34001, current={'加速': 2})
    elif reason == 'overfull':
        f.battle['relic_ids'] = tuple(range(32))
        f.state['relics'] = 32
    assert relics.choose_offer(cards, planning=f) is cards[0]
    if reason not in ('timeout', 'corrupt', 'time', 'all_or_none'):
        assert not calls


@pytest.mark.parametrize('points, seconds, expected_slot', [
    (.999, 10, 0), (1., 0, 1), (0, .999, 0), (0, 1., 1),
])
def test_model_noise_does_not_override_a_useful_tie(points, seconds, expected_slot, monkeypatch):
    cards = offers(31001, 33001, 34001, current={'加速': 1})
    values = {31001: (0., 50.), 33001: (points, 50. - seconds), 34001: (-1., 15.)}
    monkeypatch.setattr(relic_planning, '_battle_values', lambda *_: values)
    assert relics.choose_offer(cards, planning=simulation()) is cards[expected_slot]


@pytest.mark.parametrize('kind', [EVENT, EX, BOSS, RELIC])
def test_only_a_standalone_relic_offer_can_reuse_the_immediately_prior_hud(monkeypatch, kind):
    from pcr_maa.labyrinth import event_battle

    path = route(kind)
    batch = NS(settings=NS(difficulty=5, strategy={}), game_session=lambda _: NS(guild_id=1))
    actions = NS(batch=batch, enter_id=123, owned=['1001'], owned_relic_ids={11001},
                 score_observation=((123, path.nodes[0].block_id), dict(
                     units=5, relics=1, gold=1500, inventory_verified=True, gold_verified=True)))
    seen = []

    def inventory(owner, route, previous):
        seen.append(previous)
        return dict(unavailable_reason='model_disabled')

    monkeypatch.setattr(event_battle, 'verified_inventory', inventory)
    f = relic_planning.from_actions(actions, path, path.nodes[1])
    assert f.shops == (5,) and f.route is path
    assert f.wallet == (1500 if kind == RELIC else None)
    assert seen == ([path.nodes[0]] if kind == RELIC else [])
    actions.score_observation = ((124, path.nodes[0].block_id), actions.score_observation[1])
    assert relic_planning.from_actions(actions, path, path.nodes[1]).wallet is None


def test_a_known_relic_survives_missing_hud_only_on_the_same_route():
    path = route()
    batch = NS(settings=NS(difficulty=5, strategy={}), game_session=lambda _: NS(guild_id=1))
    actions = NS(batch=batch, enter_id=123, owned=['1001'], role_pending=['1011'],
                 owned_relic_ids={11001}, battle_planner=NS(known_relics={21001}))
    cards = offers(21001, 22002, 12001)
    f = relic_planning.from_actions(actions, path, path.nodes[1])
    assert f.wallet is None and not f.state.get('owned')
    assert f.state['owned_relic_ids'] == (11001, 21001)
    assert relics.choose_offer(cards, planning=f) is cards[1]
    actions.enter_id = 124
    f = relic_planning.from_actions(actions, path, path.nodes[1])
    assert relics.choose_offer(cards, planning=f) is cards[0]
    f = relic_planning.from_screen(dict(owned_relic_ids=None, known_relic_ids=[21001]))
    assert relics.choose_offer(cards, planning=f) is cards[1]


@pytest.mark.parametrize('count', [4, 9, 15])
def test_lower_star_can_unlock_a_real_series_at_no_collection_penalty(count):
    cards = offers(11001, 22001, 33001, current={'加速': count - 1, '会心': 15, '弱体': 15})
    f = forecast(route_mode='smart_score', owned_relic_ids=())
    logs = []
    assert relics.choose_offer(cards, planning=f, explain=logs.append) is cards[0]
    assert f'达到 {count} 层' in logs[0]


def test_free_choice_skips_known_duplicate_even_when_it_has_the_highest_tier():
    cards = offers(11001, 22001, 33001)
    f = forecast(route_mode='smart_score', owned_relic_ids=(33001,))
    assert relics.choose_offer(cards, planning=f) is cards[1]


def test_free_choice_compares_discount_with_immediate_power_once(monkeypatch):
    cards = offers(40003, 22001, 33001)
    f = forecast(route_mode='smart_score', owned_relic_ids=())
    monkeypatch.setattr(relic_planning, '_battle_values',
                        lambda *_: {40003:(0, 42), 22001:(300, 30), 33001:(50, 20)})
    assert relics.choose_offer(cards, planning=f) is cards[1]
    assert relics.choose_offer(cards, planning=replace(f, state=dict(f.state, route_mode='fast'))) is cards[1]
