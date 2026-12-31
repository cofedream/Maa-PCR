"""One policy, two independent limits. Synthetic observations only."""
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth.batch import BatchStopped, Binding
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.records import RunRecord
from pcr_maa.labyrinth.routes import Node, Route
from pcr_maa.labyrinth.score_budget import ScoreBudget
from pcr_maa.labyrinth.score_run import ScoreRun, clear_if_won, score_reason
from pcr_maa.labyrinth.score_screening import opening_reason


def settings(**override):
    route = dict(mode='smart_score', target_score=50000, score_max_rerolls=100,
                 opening_min_score=0, settlement_min_score=50000, score_max_restarts=2)
    route.update(override)
    return Settings.parse(dict(version=1, difficulty=5, route=route,
                               goals=[dict(guild_id=1, clears=1), dict(guild_id=2, clears=1)]))


def test_independent_settings_and_old_permissions():
    for profile in (settings(), settings(score_max_rerolls=0), settings(score_max_restarts=0),
                    settings(settlement_min_score=0), settings(opening_min_score=51234)):
        assert Settings.parse(profile.payload()) == profile
    assert not settings(score_max_rerolls=0).reroll
    assert settings(score_max_rerolls=0).policy.restart_limit == 2
    old = settings().payload()
    old['route'] = dict(mode='smart_score', target_score=50000, score_action='continuous')
    assert not Settings.parse(old).policy.split_budget
    assert Settings.parse(old).policy.settlement_min_score == 0
    for mode in ('stable', 'fast'):
        old['route'] = dict(mode=mode)
        assert not Settings.parse(old).policy.settlement_min_score


@pytest.mark.parametrize('key,bad', [
    ('settlement_min_score', True), ('opening_min_score', -1), ('score_max_restarts', None),
    ('score_max_rerolls', 10000), ('score_max_restarts', False), ('score_max_restarts', '2'),
])
def test_refuse_invalid_money_or_attempts(key, bad):
    with pytest.raises(ValueError):
        settings(**{key: bad})


def report(score, samples=6):
    return dict(offset=0, complete=True, target_score=50000, confirmed_score=0, expected_score=score,
                calibrated_score=50200, calibration_samples=samples, calibration_nearby=0, ex_battles=6, map_opening_margin=1000,
                map_expected_score=52000, upper_score=54000, map_upper_score=55000, enhancements_known=True)


def test_manual_floor_is_unadjusted_and_belongs_to_selected_route():
    assert score_reason(settings().policy, report(48900)) == 'history_support'
    assert score_reason(settings().policy, report(48900, 1)) == 'smart_low'
    assert score_reason(settings(opening_min_score=49000).policy, report(48900)) == 'smart_low'
    assert score_reason(settings(opening_min_score=49000).policy, report(49000)) == 'within_margin'
    assert score_reason(settings(opening_min_score=52000).policy, report(51999)) == 'smart_low'
    assert score_reason(settings(opening_min_score=48000).policy, report(48000)) == 'within_margin'
    assert opening_reason(report(48900), 50000) == 'smart_low'


def runner(cfg):
    return ScoreRun(NS(settings=cfg, clock=lambda: 1, port=NS(), emit_log=lambda _: None))


def test_zero_opening_budget_never_passes_bad_manual_map():
    score = runner(settings(score_max_rerolls=0, opening_min_score=49000))
    with pytest.raises(BatchStopped, match='score_opening_below_floor'):
        score._advice(report(48900), '开局', opening=True)
    assert runner(settings(score_max_rerolls=0))._advice(report(47000), '开局', opening=True) is None


def test_shared_limits_restart_followed_by_new_first_map_and_recovery(tmp_path):
    cfg = settings()
    binding = Binding(123, 'test')
    record = RunRecord(tmp_path, 'b' * 32, binding)
    record.append('started', settings=cfg.payload())
    value = ScoreBudget(cfg, lambda: 1)
    value.attach(record, None)
    value.reserve(1)
    for i in range(1, 103):
        reason = 'smart_low' if i <= 100 else 'settlement_low'
        guild = 1 if i <= 101 else 2
        key = value.reserve(guild, enter_id=i, reason=reason)
        with pytest.raises(BatchStopped, match='score_budget_unknown'):
            value.snapshot()
        value.retired(guild, i, key, reason)
        value.reserve(guild)
    assert (value.tickets, value.rerolls, value.restarts) == (103, 100, 2)
    snapshot = value.snapshot()
    restored = ScoreBudget(cfg, lambda: 1)
    restored.attach(record, dict(score_budget=snapshot))
    assert restored.restarts == 2
    with pytest.raises(BatchStopped, match='score_restart_limit'):
        restored.check_retry('defeated')
    with pytest.raises(BatchStopped, match='score_reroll_limit'):
        restored.check_retry()
    with pytest.raises(BatchStopped, match='score_budget_unknown'):
        ScoreBudget(cfg, lambda: 1).attach(record, dict(score_budget=dict(snapshot, restarts=0)))


def fixture(units=43, relics=27, expected=49800):
    types = ([1, 2, 3, 4, 4, 6], [1, 2, 3, 2, 3, 6, 4], [1, 2, 3, 4, 6, 7, 8],
             [1, 4, 3, 5, 3, 2, 4, 7], [1, 2, 6, 4, 6, 5, 7, 8])
    path = tuple(Node(100 * i + j, i, j, 1, k, ()) for i, area in enumerate(types, 1)
                 for j, k in enumerate(area, 1))
    wins = {n.block_id for n in path[:-1] if n.block_type in (2, 3, 8)}
    evidence = dict(offset=35, complete=True, inventory_verified=True, upper_certified=True,
                    map_upper_certified=True, units=units, relics=relics, expected_score=expected,
                    upper_score=expected, map_upper_score=expected)
    return Route(1, path, path, 'protocol'), evidence, wins


@pytest.mark.parametrize('units,relics,expected', [(43, 22, 47800), (43, 27, 49800), (44, 27, 50000)])
def test_clear_condition_and_final_gate(units, relics, expected):
    route, evidence, wins = fixture(units, relics, expected)
    value = clear_if_won(route, 5, evidence, wins)
    assert value == expected
    score = runner(settings())
    score.last_offset = 35
    score.final_score = value
    if expected < 50000:
        with pytest.raises(BatchStopped, match='below_minimum'):
            score.before_final_boss(route)
    else:
        score.before_final_boss(route)
    runner(settings(settlement_min_score=0)).before_final_boss(route)


def test_higher_target_does_not_raise_the_settlement_floor():
    cfg = settings(target_score=50000, settlement_min_score=49000)
    assert cfg.policy.target_score == 50000
    assert Settings.parse(cfg.payload()) == cfg
    assert settings(target_score=48000, settlement_min_score=49000).policy.target_score == 49000
    route, _, _ = fixture()
    score = runner(cfg)
    score.last_offset = len(route.nodes) - 1
    score.final_score = 48999
    with pytest.raises(BatchStopped, match='below_minimum'):
        score.before_final_boss(route)
    score.final_score = 49000
    score.before_final_boss(route)


def test_uncertain_wins_rewards_or_inventory_cannot_release_the_last_boss():
    route, evidence, wins = fixture()
    for override in [dict(revived_battles=1), dict(offset=34), dict(inventory_verified=False),
                     dict(remaining_shops=1), dict(map_upper_score=50000), dict(remaining_events=1)]:
        assert clear_if_won(route, 5, dict(evidence, **override), wins) is None
    assert clear_if_won(route, 5, evidence, set()) is None
    with pytest.raises(BatchStopped, match='score_final_unverified'):
        runner(settings()).before_final_boss(route)


def test_relative_screening_is_local_and_cannot_stack_optimistic_cases():
    from pcr_maa.labyrinth.score_screening import competitive_floor, route_floor

    assert competitive_floor(50000, None) == 49000
    assert competitive_floor(50000, []) == 49600
    assert competitive_floor(50000, [49400, 50000, 49640, 48900]) == 49600
    peers = [46900, 47700, 48400, 48300]
    threshold = competitive_floor(50000, peers)
    assert threshold == 48300
    row = dict(report(48300, 0), combat_score=49800, event_score=49900, upper_score=54000)
    row['opening_threshold'] = route_floor(row, 50000, threshold)
    assert score_reason(settings().policy, row) == 'smart_low'
    row['event_score'] = 50000
    row['opening_threshold'] = route_floor(row, 50000, threshold)
    assert score_reason(settings().policy, row) == 'within_margin'
    assert score_reason(settings(opening_min_score=49000).policy, row) == 'smart_low'


def test_high_floor_compares_more_openings_only_with_room_to_reroll():
    from pcr_maa.labyrinth.score_screening import competitive_floor
    peers = [47_400, 48_400, 47_800, 48_300]
    assert competitive_floor(50_000, peers, selective=True) == 49_800
    assert competitive_floor(50_000, peers) == 48_300
    peers.extend([48_685, 48_709, 47_800, 48_400])
    assert competitive_floor(50_000, peers, selective=True) == 48_685
    assert competitive_floor(50_000, peers + [50_200, 50_800], selective=True) == 49_800


def test_only_known_d5_economy_with_spare_draws_uses_a_local_comparison():
    score = runner(settings())
    assert 'opening_peers' not in score.opening_economy(5)
    score.enhancements = (11, 21, 31, 41)
    store = score.opening_economy(5)
    assert store['opening_peers'] == []
    store['opening_peers'].append(49500)
    assert not score.opening_economy(9)['opening_peers']
    score.budget.rerolls = 93
    assert 'opening_peers' not in score.opening_economy(5)
    manual = runner(settings(opening_min_score=48800))
    manual.enhancements = ()
    assert 'opening_peers' not in manual.opening_economy(5)
