"""Equivalence of opening-only memoization and full single-route forecasts."""
from dataclasses import replace
from itertools import product

import pytest

from pcr_maa.labyrinth import score_economy as economy, score_planning as planner
from test_labyrinth_score_economy import path
from test_labyrinth_score_planning import _baseline, _History, _map, _model, _policy


def test_direct_fork_option_is_retained_after_its_other_parent_has_been_processed():
    nodes = _map(((2,), (3, 6)))
    # The start can go straight to EX or visit the normal fight first.
    # The EX suffix must remain available both as a child and as a root.
    first = replace(nodes[0], next_ids=nodes[0].next_ids + (10301,))
    current = _baseline((first, *nodes[1:]))
    _, details = planner.plan_score(current, 1, _policy(), offset=1)
    assert details['complete'] and details['evaluated'] == 3


@pytest.mark.parametrize('options', [
    {},
    dict(guild_id=3, enhance_node_ids=[11, 21, 31, 41], refresh_shop=True),
    dict(guild_id=5, enhance_node_ids=[31], refresh_shop=False, jun_owned=True),
    dict(guild_id=9, enhance_node_ids=[], shop_strategy=dict(
        boss_mode='single', shop_refresh_limit=1, refresh_min_balance=1550,
        event_choice_overrides={'1112': 11121, '1113': 11131, '1117': 11171})),
    dict(buy_relics=False, units=0, relics=2, gold=0, inventory_verified=True),
    dict(guild_id=9, units=90, relics=85, inventory_verified=True, gold_verified=False),
])
@pytest.mark.parametrize('difficulty', [1, 5])
def test_every_candidate_matches_uncached_ledger_including_events_and_shop_boundaries(options, difficulty):
    state = dict(options, smart_scenarios=True)
    opening = economy.OpeningProjections(state)
    for a, b, c in product(('1246', '1624', '12776'), ('135', '1527', '15257'), ('15778', '17258', '1638')):
        # Identical shops can be reached with different role/relic totals.
        # Include adjacent shops and a section spanning several areas.
        extra = ('1577', '1578') if difficulty == 5 else ()
        route = path(a, b, c, *extra)
        assert economy.project_score(route, difficulty, 0, opening) == economy.project_score(route, difficulty, 0, state)
        # A live offset must never reuse an opening assumption.
        assert economy.project_score(route, difficulty, 2, opening) == economy.project_score(route, difficulty, 2, state)


def test_bounded_cache_reuses_only_equivalent_wallets_and_does_not_escape_a_plan(monkeypatch):
    calls = []
    simulate = economy._scenario

    def counted(*args, **kwargs):
        calls.append(1)
        return simulate(*args, **kwargs)

    monkeypatch.setattr(economy, '_scenario', counted)
    # Every link/relic combination has a different score but exactly the
    # same combat income, events and shop visit.
    current = _baseline(_map(((4, 6),) * 8, ((2,),), ((7,),)))
    policy = _policy(target_score=50000, score_screening='smart')
    state = dict(guild_id=3, enhance_node_ids=[11, 21])
    _, first = planner.plan_score(current, 1, policy, state=state)
    assert first['evaluated'] == 9
    assert len(calls) == 3  # reference, optimistic and faster combat
    first['economy']['shops'][0]['prices'].clear()
    _, second = planner.plan_score(current, 1, policy, state=state)
    assert len(calls) == 6
    assert second['economy']['shops'][0]['prices']
    assert state == dict(guild_id=3, enhance_node_ids=[11, 21])


@pytest.mark.parametrize('target', [0, 12000, 50000])
def test_same_selection_diagnostics_odds_and_clear_bounds_with_or_without_reuse(monkeypatch, target):
    nodes = _map(((6, 4), (2, 3), (5, 7)), ((2, 5), (6, 7)), ((3, 5), (5, 6), (7, 2)))
    policy = _policy(target_score=target, third_choice='either', score_screening='smart')
    current = _baseline(nodes, third_choice='either')
    state = dict(guild_id=9, enhance_node_ids=[11, 41])
    history = _History({0: (12, 15, 96, 100), 1: (4, 5, 91, 100), 2: (1, 2, 80, 25)})
    selected, report = planner.plan_score(current, 1, policy, state=state, history=history)
    calls = list(history.calls)
    history.calls.clear()
    monkeypatch.setattr(planner, 'OpeningProjections', dict)
    reference, details = planner.plan_score(current, 1, policy, state=state, history=history)
    assert report['complete'] and report['evaluated'] > 100
    assert selected == reference and report == details
    assert history.calls == calls


def _floor_choice(monkeypatch, ex_score, normal_score, *, same_group=False, offset=0, allowed=True, **settings):
    policy = _policy(**dict(dict(score_screening='smart', target_score=50000, score_max_rerolls=2,
                                  score_action='opening'), **settings))
    # EX has the optimistic outcome, stronger past performance and an upward
    # correction. None may qualify its uncorrected estimate for a reroll.
    _model(monkeypatch, {3: (30000, ex_score, 56000, False),
                         2: (30000, normal_score, normal_score + 200, False)})
    history = _History({1: (90, 99, 95, 100), 0: (0, 4, 70, 100 if same_group else 10)})
    history.calibration = lambda stage, ex: dict(samples=30, nearby_samples=0,
                                                 adjustment=2000 if ex else -1500, upside=6000)
    state = {} if allowed else {'allow_opening_reroll': False}
    return planner.plan_score(_baseline(), 1, policy, offset=offset, state=state, history=history)


@pytest.mark.parametrize('same_group', [False, True])
@pytest.mark.parametrize('target', [50000, 47123])
@pytest.mark.parametrize('action', ['opening', 'continuous'])
def test_eligible_expected_score_wins_within_and_across_evidence_groups(monkeypatch, same_group, target, action):
    floor = target - 1000
    selected, report = _floor_choice(monkeypatch, floor - 1, floor, same_group=same_group,
                                      target_score=target, score_action=action)
    assert selected.nodes[1].block_type == 2
    assert report['complete'] and report['evaluated'] == 2
    assert report['expected_score'] == report['map_expected_score'] == floor
    assert report['calibrated_score'] < floor
    assert report['map_upper_score'] == 56000


@pytest.mark.parametrize('settings', [
    dict(score_action='hint'), dict(score_max_rerolls=0), dict(allowed=False), dict(offset=1),
    dict(score_screening='normal'), dict(score_screening='strict'), dict(target_score=2000),
])
def test_floor_ranking_does_not_apply_outside_automatic_smart_openings(monkeypatch, settings):
    selected, report = _floor_choice(monkeypatch, 47000, 49000, **settings)
    assert selected.nodes[1].block_type == 3 and report['expected_score'] == 47000


@pytest.mark.parametrize('first,second', [(48000, 48999), (49000, 49700)])
def test_floor_ranking_retains_original_leader_when_both_have_same_eligibility(monkeypatch, first, second):
    selected, report = _floor_choice(monkeypatch, first, second)
    assert selected.nodes[1].block_type == 3
    assert report['expected_score'] == first and report['map_expected_score'] == second
