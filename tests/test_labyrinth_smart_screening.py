"""Smart screening from the first run. No account, network or game inputs."""
from dataclasses import replace

import pytest

from pcr_maa.labyrinth import score_planning as planner
from pcr_maa.labyrinth.run_statistics import _forecast_fields
from pcr_maa.labyrinth.score_budget import OPENING_REJECTIONS, REJECTIONS
from pcr_maa.labyrinth.score_economy import project_score
from pcr_maa.labyrinth.score_history import ScoreHistory
from pcr_maa.labyrinth.score_run import describe, score_reason
from pcr_maa.labyrinth.score_screening import calibration
from test_labyrinth_protocol_planning import summaries
from test_labyrinth_score_economy import SCORE
from test_labyrinth_score_planning import _baseline, _History, _map, _model, _policy
from test_labyrinth_score_run import Maps, report, run, settings


def smart(**options):
    return _policy(score_screening='smart', **options)


def opening(**updates):
    return report(**dict(dict(enhancements_known=True, map_opening_margin=2000), **updates))


def test_chosen_route_needs_a_raw_estimate_within_two_thousand_points():
    policy = smart(target_score=41800)
    row = opening(target_score=41800)
    assert score_reason(policy, row) == 'within_margin'
    policy = replace(policy, target_score=41801)
    row = opening(target_score=41801)
    assert score_reason(policy, row) == 'smart_low'
    assert score_reason(policy, dict(row, map_expected_score=39801)) == 'smart_low'
    assert score_reason(policy, dict(row, expected_score=39801, map_expected_score=39801)) == 'within_margin'
    assert score_reason(policy, dict(row, map_upper_score=70000)) == 'smart_low'
    assert score_reason(policy, dict(row, map_opening_margin=6000)) == 'smart_low'
    assert score_reason(policy, dict(row, theoretical_score=999999)) == 'smart_low'
    assert 'smart_low' in OPENING_REJECTIONS and 'smart_low' not in REJECTIONS


@pytest.mark.parametrize('changes', [
    dict(complete=False), dict(expected_score=None), dict(upper_score=None), dict(confirmed_score=-1),
    dict(map_expected_score=38000), dict(map_expected_score=True), dict(map_upper_score=41799),
    dict(map_opening_margin=4199), dict(map_opening_margin=6001), dict(map_opening_margin=True),
    dict(enhancements_known=False), dict(enhancements_known=1), dict(offset=False), dict(offset=None),
    dict(offset=1), dict(revived_battles=1), dict(target_score=45000),
])
def test_incomplete_contradictory_or_in_play_estimates_do_not_trigger_rejection(changes):
    case = opening(**dict(dict(target_score=50000), **changes))
    assert score_reason(smart(target_score=50000), case) not in OPENING_REJECTIONS


def test_low_empirical_odds_do_not_authorize_early_exit_in_smart_screen():
    policy = smart(target_score=50000, score_action='continuous')
    row = opening(target_score=50000, samples=100, probability_percent=0,
                  probability_upper_percent=3.8, map_probability_upper_percent=3.8)
    assert score_reason(policy, dict(row, map_upper_score=51000)) == 'smart_low'
    assert score_reason(policy, dict(row, offset=2)) == 'upper_unknown'
    assert score_reason(policy, dict(row, offset=2, map_upper_certified=True)) == 'upper_below'
    assert score_reason(policy, dict(row, offset=2, map_upper_certified=True,
                                     revived_battles=1)) == 'probability_unknown'
    assert score_reason(policy, dict(row, confirmed_score=50000)) == 'target_met'
    assert score_reason(replace(policy, target_score=0), row) == 'maximize'
    assert score_reason(replace(policy, score_screening='strict'), row) == 'probability_low'
    assert score_reason(replace(policy, score_screening='normal'), row) == 'upper_unknown'


class Verified(Maps):
    def score_enhancements(self, enter_id):
        assert self.active and enter_id == self.enter_id
        return ()


@pytest.mark.parametrize('action,rerolls,tickets,retries', [
    ('hint', 2, 3, 0), ('opening', 0, 3, 0), ('continuous', 2, 1, 2),
    ('opening', 2, 2, 2), ('continuous', 2, 3, 2)])
def test_automatic_screen_preserves_the_last_low_map_without_playing(tmp_path, action, rerolls, tickets, retries):
    config = settings(score_screening='smart', target_score=50000, score_action=action,
                      score_max_rerolls=rerolls, score_ticket_limit=tickets)
    port = Verified()
    result, events, log = run(tmp_path, config, port)
    assert result['batch_complete'] is (not retries)
    assert port.enters == 1 + retries and port.retires == retries
    assert [e['reason'] for e in events if e['stage'] == 'score_retired'] == ['smart_low'] * retries
    assert any('开打门槛 48,000 分' in line for line in log)
    assert any('达标率未知' in line for line in log)
    records = list(summaries(tmp_path))
    assert len([s for s in records if s['outcome'] == 'score_retired']) == retries
    if retries:
        assert result['outcome'] == 'score_opening_below_floor' and port.active
        assert all(item['outcome'] != 'cleared' for item in records)
        return
    cleared, = [item for item in records if item['outcome'] == 'cleared']
    assert cleared['estimated_score'] == cleared['smart_score']['calibrated_score']
    assert cleared['smart_score']['probability_percent'] is None
    assert cleared['smart_score']['map_opening_margin'] == 2000


def test_unknown_enhancements_and_legacy_reroll_veto_keep_opening(tmp_path):
    config = settings(score_screening='smart', target_score=50000, score_action='continuous')
    for name, profile, port in [('unknown', config, Maps()), ('veto', replace(config, reroll=False), Verified())]:
        result, events, log = run(tmp_path / name, profile, port)
        assert result['batch_complete'] is (name == 'veto')
        if name == 'unknown':
            assert result['outcome'] == 'score_opening_unverified' and port.active
        assert port.enters == 1 and not port.retires
        assert not any(e['stage'] == 'score_retry' for e in events)


def test_each_scenario_keeps_its_own_wallet_and_raw_forecast():
    state = dict(guild_id=3, enhance_node_ids=(11, 21, 31, 41), shop_strategy=dict(shop_planning='adaptive'))
    old = project_score(SCORE, 5, 0, state)
    info = project_score(SCORE, 5, 0, dict(state, smart_scenarios=True))
    assert 'combat_score' not in old and 'event_score' not in old
    assert old['expected_score'] == info['expected_score'] and old['economy'] == info['economy']
    assert old['upper_score'] <= info['upper_score'] <= info['theoretical_score']
    assert info['expected_score'] <= max(info['combat_score'], info['event_score']) <= info['upper_score']
    wallet = info['upper_economy']
    assert info['upper_score'] == info['route_score'] + 200 * wallet['final_units'] + 400 * wallet['final_relics']
    assert 'probability_percent' not in info and not info['upper_certified']


def test_one_favorable_factor_is_preferred_over_many_when_neither_is_expected(monkeypatch):
    def project(route, difficulty, offset, state):
        assert state['smart_scenarios']
        ex = int(route.nodes[1].block_type == 3)
        return dict(confirmed_score=0, conservative_score=30000, expected_score=42800 + 200 * ex,
                    upper_score=48000, upper_certified=False, combat_score=45200 - 1000 * ex,
                    event_score=43000, ex_battles=ex, enhancements_known=True)
    monkeypatch.setattr(planner, 'project_score', project)
    route = _baseline()
    _, info = planner.plan_score(route, 1, smart(target_score=45000))
    assert info['ex_battles'] == 0 and info['combat_score'] == 45200
    assert info['map_expected_score'] == 43000 and info['probability_percent'] is None
    _, unlimited = planner.plan_score(route, 1, smart(target_score=0))
    assert unlimited['ex_battles'] == 1 and unlimited['expected_score'] == 43000


def test_small_personal_sample_keeps_original_error_base_and_no_probability(monkeypatch):
    _model(monkeypatch, {3: (20000, 43800, 47200, False), 2: (20000, 43600, 46400, False)})
    history = ScoreHistory()
    history._residuals[0, 1] = [1000]
    _, row = planner.plan_score(_baseline(), 1, smart(target_score=44000), history=history)
    assert row['calibration_samples'] == 1 and row['calibrated_score'] == 44000
    assert row['expected_score'] == row['map_expected_score'] == 43800
    row.update(reason='possible', rerolls=0, tickets=1)
    assert '个人参考 44,000' in describe(row, '开局')
    row['no_event_score'] = 41_000
    assert '不计后续事件时预计 41,000 分' in describe(row, '开局')
    assert _forecast_fields(row)['no_event_score'] == 41_000
    assert 'no_event_score' not in _forecast_fields(dict(row, no_event_score=99_999))
    assert '不计后续事件' not in describe(dict(row, offset=1), '行进中')
    record = _forecast_fields(row)
    assert record['calibrated_score'] == 44000 and record['expected_score'] == 43800
    assert record['samples'] == 1 and record['probability_percent'] is None


def test_repeated_underestimates_do_not_lower_the_gate(monkeypatch):
    _model(monkeypatch, {3: (20000, 44000, 48500, False), 2: (20000, 41400, 48900, False)})
    history = ScoreHistory()
    history._residuals[0, 0] = [6000] * 3
    history._residuals[0, 1] = [-5000] * 4
    policy = smart(target_score=50000)
    _, row = planner.plan_score(_baseline(), 1, policy, history=history)
    assert row['map_opening_margin'] == 2000 and row['map_expected_score'] == 44000
    assert score_reason(policy, dict(row, enhancements_known=True)) == 'smart_low'
    assert row['map_probability_upper_percent'] is None


@pytest.mark.parametrize('bad', [None, {}, dict(samples=1, nearby_samples=0, adjustment=0, upside=-1),
                                 dict(samples=513, nearby_samples=0, adjustment=0, upside=4200),
                                 dict(samples=1, nearby_samples=0, adjustment=3000, upside=6000),
                                 dict(samples=1, nearby_samples=0, adjustment=400, upside=True)])
def test_bad_calibration_is_not_used(bad):
    class Broken:
        def calibration(self, offset, ex):
            return bad
    assert calibration(Broken(), 0, 1) == (0, 0, 0, 0)


def test_sparse_ex_does_not_erase_observed_risk_or_invent_map_odds(monkeypatch):
    current = _baseline(_map(((3, 2), (3, 2))))
    _model(monkeypatch, {2: (1000, 6600, 6800, False), 1: (1000, 5800, 6300, False),
                         0: (1000, 4400, 4900, False)},
           selector=lambda r: sum(n.block_type == 3 for n in r.nodes))
    history = _History({2: (5, 10, 10, 80), 1: (65, 72, 92, 95), 0: (None, None, None, 22)})
    _, info = planner.plan_score(current, 1, smart(target_score=5500), history=history)
    assert info['ex_battles'] == 1 and info['probability_percent'] == 65
    assert info['map_probability_upper_percent'] is None


@pytest.mark.parametrize('gain,switch', [(200, False), (201, True)])
def test_midgame_replanning_uses_raw_gain_and_never_turns_back(monkeypatch, gain, switch):
    current = _baseline()
    old = current.nodes[1].block_type
    new = 2 if old == 3 else 3
    _model(monkeypatch, {old: (2000, 5000, 6000, False), new: (2000, 5000 + gain, 6500, False)})
    policy = smart(target_score=50000)
    selected, info = planner.plan_score(current, 1, policy, offset=1)
    assert info['changed'] is switch and (selected.nodes[1].block_type == new) is switch
    assert selected.nodes[0] == current.nodes[0] and score_reason(policy, info) == 'upper_unknown'


def test_verified_end_is_exact_despite_positive_history_and_revive_disables_it():
    current = _baseline(_map(((3,),)))
    offset = len(current.nodes) - 1
    history = ScoreHistory()
    history._residuals[offset, 1] = [4000] * 50
    policy = smart(target_score=50000, score_action='continuous')
    state = dict(units=8, relics=2, inventory_verified=True, gold=0)
    _, info = planner.plan_score(current, 1, policy, offset=offset, state=state, history=history)
    assert info['map_upper_certified'] and info['calibration_samples'] == 0
    assert info['calibrated_score'] == info['expected_score'] == info['upper_score']
    assert score_reason(policy, info) == 'upper_below'
    state['revived_blocks'] = [current.nodes[1].block_id]
    _, info = planner.plan_score(current, 1, policy, offset=offset, state=state, history=history)
    assert not info['map_upper_certified'] and info['probability_percent'] is None
    assert 'combat_score' not in info and score_reason(policy, info) not in REJECTIONS


def test_partial_search_does_not_discard_opening(monkeypatch):
    monkeypatch.setattr(planner, '_MAX_CELLS', 0)
    policy = smart(target_score=50000)
    current = _baseline()
    chosen, info = planner.plan_score(current, 1, policy, state=dict(enhance_node_ids=[]))
    assert chosen is current and not info['complete']
    assert score_reason(policy, info) == 'incomplete'


@pytest.mark.parametrize('count', [0, 6, 30])
def test_historical_upside_is_advisory_only(monkeypatch, count):
    _model(monkeypatch, {3: (20000, 43800, 47200, False), 2: (20000, 43000, 47000, False)})
    history = ScoreHistory()
    history._residuals[0, 1] = [0] * (30 - count) + [6200] * count
    policy = smart(target_score=50000)
    _, info = planner.plan_score(_baseline(), 1, policy, history=history)
    assert info['map_probability_upper_percent'] is None
    assert info['map_observed_hit'] is bool(count)
    assert info['map_expected_score'] + info['map_opening_margin'] < policy.target_score
    assert score_reason(policy, dict(info, enhancements_known=True)) == 'smart_low'


@pytest.mark.parametrize('goals', [
    [dict(guild_id=1, clears=1), dict(guild_id=2, clears=1)],
    [dict(guild_id=2, clears=2)], [dict(guild_id=2, clears=2, mode='attempts')]])
@pytest.mark.parametrize('spare', [0, 1])
def test_score_rerolls_ignore_legacy_entry_caps_across_goals(tmp_path, goals, spare):
    config = settings(goals=goals, score_screening='smart', target_score=8200,
                      score_action='continuous', score_max_rerolls=2, score_ticket_limit=2 + spare)
    from pcr_maa.labyrinth.snapshots import OpeningSnapshot
    from test_labyrinth import handoff_map_nodes

    class Improving(Verified):
        def read_opening(self, enter_id):
            if self.enters <= 2:
                return super().read_opening(enter_id)
            nodes = [replace(n, block_type=3) if n.block_id == 20201 else n for n in handoff_map_nodes()]
            snapshot = OpeningSnapshot.read(self.binding.account_id, enter_id,
                dict(enter_id=enter_id, guild_id=self.guild, difficulty=self.difficulty),
                dict(guild_id=self.guild, block_id=0, map_list=[n.payload() for n in nodes]))
            return self.observe(**snapshot.payload())

    port = Improving()
    result, events, log = run(tmp_path, config, port)
    assert result['batch_complete'] and sum(result['completed'].values()) == 2
    assert port.enters == 4 and port.retires == 2
    assert not any('保留开图额度' in line for line in log)
    assert len([e for e in events if e['stage'] == 'score_retired']) == 2
    assert sorted(s['estimated_score'] for s in summaries(tmp_path)) == [5100, 5100, 6200, 6200]
