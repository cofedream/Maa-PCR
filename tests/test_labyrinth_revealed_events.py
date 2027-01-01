"""Cross-check observed decisions, same-wallet projections and event settings."""
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import event_planning as engine
from pcr_maa.labyrinth.config import Strategy
from pcr_maa.labyrinth.event_battle import BattleRisk
from pcr_maa.labyrinth.event_forecast import EventForecast, Continuation
from pcr_maa.labyrinth.event_outcomes import (BATTLES, OPTIONS, PRINCIPAL, ROLE_CLASSES, ROOTS,
                                              outcomes, preferred, prize)
from pcr_maa.labyrinth.events import Choice, Planner
from pcr_maa.labyrinth.roles import DATA
from pcr_maa.labyrinth.route_planning import EVENT
from pcr_maa.labyrinth.routes import Node, Route
from pcr_maa.labyrinth.score_economy import project_score
from pcr_maa.labyrinth.event_pool import EventPool


CATALOG = json.loads((DATA/'event-recognition.json').read_text(encoding='utf-8'))['events']


def context(gold=None, shops=(), **changes):
    state = dict(guild_id=3, units=16, relics=10, gold=gold, gold_verified=gold is not None,
                 enhance_node_ids=(11, 21, 31, 41), buy_relics=True, refresh_shop=True,
                 shop_strategy=Strategy(), inventory_verified=True)
    return EventForecast(state=dict(state, **changes), area=4, target=50_000, future_shop_areas=shops)


def button(uid, enabled=True):
    return Choice(uid, OPTIONS[uid // 10].index(uid), (12, 30, 54, 20), .9 if enabled else .2)


def select(event, forecast, *, planner=None, owned=(), rejected=(), disabled=()):
    choices = [button(i, i not in disabled) for i in OPTIONS[event]]
    result = (planner or Planner(NS(profiles={}))).decide(
        event, choices, owned, None, {}, trusted=True, forecast=forecast, rejected=set(rejected))
    assert result and result.action_safe
    return result


def test_event_directory_all_ids_probabilities_stakes_and_chains():
    assert len(CATALOG) == len(OPTIONS) == 22
    assert sum(len(opts) for opts in OPTIONS.values()) == 41
    for event in CATALOG:
        assert OPTIONS[int(event['id'])] == tuple(int(c['id']) for c in event['choices'])
        for c in event['choices']:
            uid = int(c['id'])
            assert PRINCIPAL.get(uid, 0) == c.get('conditionValue', 0)
            assert sum(x.probability for x in outcomes(uid)) == pytest.approx(1.)
            assert all(0 < x.probability <= 1 and (not x.next_event or x.next_event in OPTIONS)
                       for x in outcomes(uid))
    assert all(all(event < 2000 for event in roots) for roots in ROOTS.values())
    assert set().union(*ROOTS.values()) == {e for e in OPTIONS if e < 2000}
    assert 1105 in ROOTS[2] and 1109 in ROOTS[3] and 1113 in ROOTS[4]
    assert outcomes(99999) == ()


@pytest.mark.parametrize('event', list(OPTIONS))
def test_each_explicit_legal_preference_matches_projected_option_after_config_roundtrip(event):
    for uid in OPTIONS[event]:
        for chain in ('auto', 'continue', 'stop'):
            legacy = dict(event_choice_overrides={str(event): uid}, event_chain_policy=chain)
            settings = Strategy.parse(Strategy.parse(legacy).payload())
            selected = Planner(NS(profiles={}), chain_policy=settings.event_chain_policy,
                               event_choice_overrides=settings.event_choice_overrides)
            # Even the less lucrative choice wins when enabled.
            result = select(event, context(6800, (4, 5)), planner=selected)
            assert result.choice.choice_id == uid
            pool = EventPool(settings.payload().get, 3, 'smart_score')
            assert pool.choose(event, True, 6800) == uid
            assert preferred(event, OPTIONS[event], {event: uid}, chain) == uid


@pytest.mark.parametrize('uid,cost', PRINCIPAL.items())
def test_stake_requires_verified_funds_and_never_uses_optimistic_or_stale_gold(uid, cost):
    event = uid // 10
    planner = Planner(NS(profiles={}), event_choice_overrides={event: uid}, chain_policy='continue')
    for forecast in [context(), context(cost - 1), context(cost, gold_verified=False),
                     context(cost, conflict=True), context(cost, pending_rewards=True), context(True), context(None, event_gold_floor=cost - 1)]:
        assert select(event, forecast, planner=planner).choice.choice_id != uid
    enough = context(cost)
    assert select(event, enough, planner=planner).choice.choice_id == uid
    assert select(event, enough, planner=planner, disabled=(uid,)).choice.choice_id != uid
    assert select(event, enough, planner=planner, rejected=(uid,)).choice.choice_id != uid


@pytest.mark.parametrize('event', [2316, 3316])
def test_floor_only_proves_eligibility_not_a_projected_wallet(event):
    uid = event * 10 + 1
    source = context(None, (5,), event_gold_floor=PRINCIPAL[uid])
    assert source.wallet is None
    assert select(event, source, planner=Planner(NS(profiles={}), chain_policy='continue')).choice.choice_id == uid
    assert Continuation(source).baseline == 0


def test_same_wallet_changes_decision_with_remaining_shops_and_no_purchase_option():
    # 340 + 2,000 buys two 1,170 relics at 35% off. Without another shop
    # only the one free relic earns collection points.
    f = context(340, (5,))
    assert select(1111, f).choice.choice_id == 11111
    assert select(1111, replace(f, future_shop_areas=())).choice.choice_id == 11112
    assert select(1111, context(340, (5,), buy_relics=False)).choice.choice_id == 11112
    assert select(1111, context(340, (4,))).choice.choice_id == 11111  # equal points, ID tie
    assert select(1111, context(7820, (4,))).choice.choice_id == 11112
    assert select(1111, context(0, (5,), gold_verified=False)).choice.choice_id == 11112


def test_event_gold_competes_with_the_relic_at_the_same_imprint_value_as_the_shop():
    from test_labyrinth_score_economy import path

    # Beyond this card only the fourth-area imprint shop and final boss remain.
    route = path('12', '16', '18', '157', '18')
    f = replace(context(0, guild_id=5, units=4, route_mode='smart_score',
                        shop_strategy=Strategy(shop_planning='adaptive')),
                route=route, offset=len(route.nodes) - 3)
    profiles = {str(i): NS(data={'roleClass': '攻击者', 'attribute': 'FIRE'}) for i in range(1001, 1021)}
    owned = tuple(profiles)[:4]
    choices = engine.evaluate(OPTIONS[1111], f, profiles, frozenset(owned), {}, 'auto', 95, 70)
    # The 2,000 coins cover two random imprints. Four of twenty are already owned.
    assert choices[11111].score == 320
    assert choices[11112].score == 400
    assert select(1111, f, planner=Planner(NS(profiles=profiles)), owned=owned).choice.choice_id == 11112
    assert f.wallet == 0


def test_d5_replay_prefers_direct_relic_or_two_imprints_over_a_speculative_purchase():
    from test_labyrinth_score_economy import path
    route = path('124246', '1427346', '1255378', '14353247', '12536378')
    # After the stone tablet, before choosing a side in the maze.
    f = context(4890, guild_id=5, units=21, relics=8, enhance_node_ids=(11, 21, 31),
                route_mode='smart_score', shop_pace={2: 66},
                shop_strategy=Strategy(shop_planning='adaptive', boss_mode='single'))
    f = replace(f, route=route, offset=17, area=3)
    scores = engine.evaluate(OPTIONS[1108], f, {}, (), {}, 'auto', 95, 70)
    assert scores[11081].score == 400 and scores[11082].score < scores[11081].score
    assert select(1108, f).choice.choice_id == 11081


def test_principal_charged_once_and_only_once_against_actual_history():
    # Observed 8,820 -> 9,320 with 1st win and 2nd loss, no other purchases.
    first, lost = outcomes(13161)[0], outcomes(23161)[1]
    assert 8820 + first.gold - PRINCIPAL[23161] + lost.gold == 9320
    assert prize(first.gold, 9) == 1400 and prize(lost.gold, 9) == 350
    assert PRINCIPAL[33161] == 4000  # conditional model, no third-stage play claimed
    f = context(4000, (5,))
    before = dict(f.state, shop_strategy=f.state['shop_strategy'].payload())
    rows = Planner(NS(profiles={})).evaluations(OPTIONS[3316], (), forecast=f)
    plan = Continuation(f)
    assert rows[33161].score == pytest.approx((plan.score(8000, 0, 0, False)
        + plan.score(500, 0, 0, False)) / 2 - plan.baseline)
    assert rows[33162].score == 0
    assert dict(f.state, shop_strategy=f.state['shop_strategy'].payload()) == before


def test_chain_result_uses_players_next_choice_not_best_of_alternatives():
    f = context(0)
    def value(policy, overrides=None):
        p = Planner(NS(profiles={}), chain_policy=policy, event_choice_overrides=overrides)
        return p.evaluations([13151], (), forecast=f)[13151].score
    assert value('stop') == 200
    assert value('continue') == 50
    assert value('continue', {2315: 23152}) == value('stop')
    assert value('stop', {2315: 23151, 3315: 33151}) == 50
    assert value('auto') == value('stop')


def test_class_draws_include_owned_characters_and_do_not_replace_drawn_cards():
    profiles = {str(i): NS(data=dict(roleClass=ROLE_CLASSES[0 if i < 5 else 1])) for i in range(10)}
    pool = engine._Roster(profiles, {'0', '1'})
    assert pool.additions(outcomes(11011)[0]) == pytest.approx({0: .1, 1: .6, 2: .3})
    assert select(1101, context(), planner=Planner(NS(profiles=profiles)), owned=('0', '1')).choice.choice_id == 11012
    estimates = Planner(NS(profiles={})).evaluations
    new_jun = estimates([11122], (), forecast=context())[11122]
    duplicate = estimates([11122], ('1047',), forecast=context())[11122]
    assert new_jun.score - duplicate.score == pytest.approx(200)


@pytest.mark.parametrize('event', [1105, 1109, 1113, 1117])
def test_normal_when_ex_is_too_risky_and_override_stays_first(event):
    assert select(event, context(), planner=Planner(NS(profiles={}), extreme_win_rate=10)).choice.choice_id == event*10+1
    assert select(event, context(), planner=Planner(NS(profiles={}), extreme_win_rate=90)).choice.choice_id == event*10+2
    forced = Planner(NS(profiles={}), extreme_win_rate=10, event_choice_overrides={event:event*10+2})
    assert select(event, context(), planner=forced).choice.choice_id == event*10+2


@pytest.mark.parametrize('mode', ['smart_score', 'value'])
@pytest.mark.parametrize('roster', [('1075', '1119', '1351'), ('1075', '1119', '1351', '1211')])
def test_opening_arena_prefers_normal_with_short_roster(mode, roster):
    forecast = replace(context(units=len(roster)), area=1, battle={'revive_available': True})
    planner = Planner(NS(profiles={}), route_mode=mode)
    pick = select(1105, forecast, planner=planner, owned=roster)
    assert pick.choice.choice_id == 11051
    assert '不足 5 人' in pick.explanation and '70%' not in pick.explanation


def test_opening_arena_respects_manual_choice_and_controls():
    roster = ('1075', '1119', '1351', '1211')
    f = EventForecast(area=1)
    manual = Planner(NS(profiles={}), event_choice_overrides={1105: 11052})
    assert select(1105, f, planner=manual, owned=roster).choice.choice_id == 11052
    assert select(1105, f, owned=roster, disabled=[11051]).choice.choice_id == 11052
    assert select(1105, f, owned=roster, rejected=[11051]).choice.choice_id == 11052
    assert select(1105, f, owned=roster, disabled=[11052]).choice.choice_id == 11051
    assert select(1105, f, owned=roster + ('1211',)).choice.choice_id == 11051
    assert select(1105, f, owned=roster, planner=Planner(NS(profiles={}), normal_win_rate=0)).choice.choice_id == 11052


def test_opening_arena_uses_the_current_area_and_full_count_when_known():
    roster = ('1075', '1119', '1351', '1211')
    f = EventForecast(area=1)
    assert select(1105, f, owned=roster + ('1001',)).choice.choice_id == 11052
    assert select(1105, f, owned=()).choice.choice_id == 11052
    assert select(1105, replace(f, state={'units': 5}), owned=roster).choice.choice_id == 11052
    assert select(1105, replace(f, state={'units': 4})).choice.choice_id == 11051
    assert select(1105, replace(f, area=2), owned=roster).choice.choice_id == 11052


def test_event_fight_both_choices_use_same_nn_evidence_and_revival(monkeypatch):
    def risks(ids, **kw):
        return {uid: BattleRisk(.5 if BATTLES[uid][0] else .01, 'nn_candidate_pool', '', 12, 36.) for uid in ids}
    monkeypatch.setattr(engine, 'estimate_event_battles', risks)
    f = replace(context(), battle={'revive_available': True})
    result = select(1105, f)
    assert result.choice.choice_id == 11051 and '同区敌人样本' in result.explanation
    assert result.utility == pytest.approx(.75 * 200)
    assert result.seconds == pytest.approx((36+90)/2 * 1.5)


def test_completion_threshold_uses_suffix_once_and_revealed_reward_changes_hit_probability():
    nodes = (Node(50101, 5, 1, 1, 1, (50201,)), Node(50201, 5, 2, 1, EVENT, (50301,)),
             Node(50301, 5, 3, 1, 8, (), 770530100))
    route = Route(123, nodes, nodes, 'protocol')
    f = replace(context(700), route=route, offset=2)
    base = project_score(route, 5, 2, f.state)
    assert base['remaining_events'] == 0
    f = replace(f, target=base['expected_score'] + 400)
    result = Planner(NS(profiles={})).evaluations(OPTIONS[1111], (), forecast=f)
    assert result[11111].reaches == 0 and result[11112].reaches == 1
    assert result[11112].score == 400
    assert replace(f, target=f.target + 1).state == f.state


def test_event_budget_and_unknown_model_never_fabricate_predictions(monkeypatch):
    assert '按设置胜率' in select(1105, context()).explanation
    monkeypatch.setattr(engine, 'MAX_STATES', 1)
    result = select(1107, context(2100))
    assert '超时' in result.explanation and result.choice.choice_id == 11073
    paid = Planner(NS(profiles={}), event_choice_overrides={1107: 11071})
    assert select(1107, context(2100), planner=paid).choice.choice_id == 11071
    assert select(1112, context()).utility == pytest.approx(800)
    assert select(1112, context(), owned=('1047',)).utility == pytest.approx(600)
    monkeypatch.setattr(engine, 'BUDGET_SECONDS', 0)
    assert '超时' in select(2315, context()).explanation
    forced = Planner(NS(profiles={}), event_choice_overrides={2315: 23151})
    assert select(2315, context(), planner=forced).choice.choice_id == 23151
