"""Synthetic battle receipts, score projections and local history after a revival."""
from dataclasses import replace

import pytest

from pcr_maa.labyrinth.run_statistics import RunStatistics
from pcr_maa.labyrinth.score_economy import project_score
from pcr_maa.labyrinth.score_history import ScoreHistory
from pcr_maa.labyrinth.score_planning import plan_score
from pcr_maa.labyrinth.score_run import ScoreRun, score_reason
from test_labyrinth_autoplay import make, receipt, route_for
from test_labyrinth_score_history import ACCOUNT, load, report
from test_labyrinth_score_planning import _baseline, _map, _policy
from test_labyrinth_score_run import historical_settings


HUD = dict(units=44, relics=40, inventory_verified=True, gold=0, gold_verified=True)


@pytest.mark.parametrize('ids,missing', [([10201], 2000), ([20201], 200),
                                         ([10201, 20201, 10201], 2200)])
def test_revived_prefix_keeps_move_area_inventory_and_ex_encounters(ids, missing):
    route = _baseline(_map(difficulty=5), 5)
    offset = len(route.nodes) - 1
    policy = _policy(min_ex_battles=3, target_score=45000, score_screening='strict')
    history = ScoreHistory()
    history._residuals[offset, 3] = [-200] * 80
    _, original = plan_score(route, 5, policy, offset=offset, state=HUD, history=history)
    assert original['upper_certified'] and original['confirmed_score'] == 39800
    assert original['map_upper_score'] == 44000 and score_reason(policy, original) == 'upper_below'
    chosen, result = plan_score(route, 5, policy, offset=offset,
                                state=dict(HUD, revived_blocks=ids), history=history)
    assert result['confirmed_score'] == 39800 - missing
    assert result['conservative_score'] == result['expected_score'] == 44000 - missing
    assert result['upper_score'] == result['map_upper_score'] == 44000
    assert result['revived_battles'] == len(set(ids)) and result['unconfirmed_win_score'] == missing
    assert chosen is route and result['complete'] and result['max_ex_battles'] == result['ex_battles'] == 3
    assert not result['upper_certified'] and not result['map_upper_certified']
    assert result['probability_percent'] is result['map_probability_upper_percent'] is None
    assert score_reason(policy, result) not in ('upper_below', 'probability_low')
    assert score_reason(policy, dict(original, revived_battles=1)) == 'probability_unknown'


def test_unknown_inventory_does_not_invent_the_revived_ex_drop():
    route = _baseline()
    normal = project_score(route, 1, 2, None)
    revived = project_score(route, 1, 2, dict(revived_blocks=[10201]))
    assert normal['confirmed_score'] - revived['confirmed_score'] == 1000
    assert normal['economy']['units'] - revived['economy']['units'] == 1
    assert normal['economy']['relics'] - revived['economy']['relics'] == 1
    assert normal['upper_score'] == revived['upper_score']


@pytest.mark.parametrize('bad', [None, True, 10201, '10201', [True], [10201.0], [12345],
                                 [10101], [20201], [30201]])
def test_invalid_or_unvisited_revival_never_authorizes_a_score_retirement(bad):
    route = _baseline()
    state = dict(HUD, revived_blocks=bad)
    with pytest.raises(ValueError, match='invalid_score_revivals'):
        project_score(route, 1, 2, state)
    chosen, info = plan_score(route, 1, _policy(target_score=30000), offset=2, state=state)
    assert chosen is route and not info['complete'] and not info['map_upper_certified']
    assert info['map_probability_upper_percent'] is None


@pytest.mark.parametrize('kind,outcome', [(2, 'cleared'), (3, 'failed'), (5, 'cleared')])
def test_history_keeps_prior_forecasts_and_does_not_poison_unaffected_groups(tmp_path, kind, outcome):
    route = _baseline(_map(((kind,),)))
    ex = int(kind == 3)
    policy = _policy(target_score=11200)
    for i in range(31):
        current = replace(route, enter_id=100 + i)
        rec = RunStatistics()
        rec.begin(tmp_path, ACCOUNT, 1, 1, current, policy)
        rec.forecast(current, report(0, ex_battles=ex))
        rec.event('node', block_id=10101)
        rec.forecast(current, report(1, ex_battles=ex))
        rec.event('node', block_id=10201)
        battle = dict(verified=True, binding=dict(account_id=ACCOUNT), enter_id=current.enter_id,
                      battle_finished=True, frame=1, block_id=10201,
                      outcome='revived' if i == 30 else 'won')
        rec.observation(battle)
        rec.observation(battle)  # Duplicate readback of the same frame.
        rec.forecast(current, report(2, ex_battles=ex))
        for node in current.nodes[2:]:
            rec.event('node', block_id=node.block_id)
        result = outcome if i == 30 else 'cleared'
        rec.observation(dict(battle, frame=2, block_id=current.nodes[-1].block_id,
                             outcome='defeated' if result == 'failed' else 'won'))
        if result == 'cleared':
            rec.score(11300)
        assert rec.finish(result)
    history = load(tmp_path)
    for offset in (0, 1):
        earlier = history.assess(11000, ex, offset, 11200)
        assert earlier['samples'] == 31
        assert earlier['probability_percent'] == pytest.approx(3000 / 31 if outcome == 'failed' else 100)
    later = history.assess(11000, ex, 2, 11200)
    assert later['samples'] == (31 if kind == 5 else 30)
    assert later['probability_percent'] == 100


@pytest.mark.parametrize('event', [False, True])
def test_autoplay_revive_to_item_reward_and_next_map_never_retires_on_uncertain_points(tmp_path, event):
    types = [1, 5 if event else 3, 6, 1, 6, 1, 8]
    route = route_for(types, [1, 1, 1, 2, 2, 3, 3])
    path = (*route.nodes[:-1], replace(route.nodes[-1], quest_id=770300401))
    route = replace(route, nodes=path, full_map=path)
    pages = [('map', dict(area=1)), *([('event', {})] if event else []),
             ('ex_challenge', {}), ('team', {}), ('battle_defeat', dict(battle_failure_layout='two_button')),
             ('item_reward', dict(effect='revive')), ('map', dict(area=1)), ('relic_reward', {}),
             ('area_transition', {}), ('map', dict(area=2)), ('relic_reward', {}),
             ('area_transition', {}), ('map', dict(area=3)), ('boss_challenge', {}),
             ('team', {}), ('battle_victory', {}), ('final_clear', {}), ('home', {})]
    runner, batch, runtime, _, actions = make(tmp_path, route, pages)
    batch.settings = historical_settings(score_action='hint' if event else 'continuous', score_screening='strict',
                              target_score=50000)
    score = batch.score = ScoreRun(batch)
    score.opening = route
    score.history = ScoreHistory()
    score.history._residuals[2, int(not event)] = [-200] * 80
    start = actions.start_battle

    def revived(candidate, node):
        if node.block_type == 8:
            return start(candidate, node)
        runtime.perform(runtime.observe(), 'start_battle')
        actions.battle_result_scene = runtime.observe()
        return dict(outcome='revived', native=receipt())

    def calibrate(candidate, node, *, navigator=None):
        actions.score_observation = ((candidate.enter_id, node.block_id), HUD)
        return dict(status='target_observed'), receipt(73)

    actions.start_battle = revived
    actions.calibrate_map = calibrate
    result = runner.play(route, batch)
    assert result['outcome'] == 'cleared' and runtime.inputs.count('advance_revived_battle') == 1
    assert score.request is score.grant is None and score.budget.rerolls == 0
    assert score.report['upper_certified'] is event
    assert score.report.get('revived_battles', 0) == int(not event)
    assert score.report['ex_battles'] == int(not event)
    # Same map identifiers in the next game must not inherit this revival.
    fresh = replace(route, enter_id=route.enter_id + 1)
    _, opening = plan_score(fresh, 1, score.policy)
    score.select(fresh, dict(smart_score=opening), adopted=False)
    batch._game_session = replace(batch.game_session(route), route=fresh)
    actions.score_observation = ((fresh.enter_id, fresh.nodes[-2].block_id), HUD)
    _, reason = score.replan(batch.game_session(fresh), fresh, [n.block_id for n in fresh.nodes[:-1]], actions)
    assert score.report['map_upper_certified'] and score.report.get('revived_battles', 0) == 0
    assert reason == (None if event else 'upper_below')
