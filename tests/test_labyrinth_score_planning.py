"""Independent, synthetic checks for conditional score planning. No game inputs."""
from collections import defaultdict
from dataclasses import replace
from itertools import product

import pytest

from pcr_maa.labyrinth import score_planning as planner
from pcr_maa.labyrinth.routes import Node, Policy, select_route
from pcr_maa.labyrinth.score_economy import project_score
from pcr_maa.labyrinth.score_history import ScoreHistory


def _floor(area, columns):
    terminal = (8,) if area in (3, 5) else (6,)
    columns = [(1,), *columns, terminal]
    for col, kinds in enumerate(columns, 1):
        base = area * 10000 + col * 100
        children = tuple(base + 101 + i for i in range(len(columns[col]))) if col < len(columns) else ()
        for row, kind in enumerate(kinds, 1):
            quest = {3: 770330401, 5: 770530301}.get(area) if kind == 8 else None
            yield Node(base + row, area, col, row, kind, children, quest)


def _map(first=((3, 2),), second=((2,),), third=((7,),), *, difficulty=1):
    floors = [first, second, third]
    if difficulty > 1:
        floors.extend([((3,),), ((3,),)])
    return tuple(n for area, columns in enumerate(floors, 1) for n in _floor(area, columns))


def _policy(**options):
    return Policy(mode='smart_score', **options)


def _baseline(nodes=None, difficulty=1, **options):
    return select_route(42, nodes or _map(), difficulty, Policy(mode='score', **options))


def _model(monkeypatch, cases, *, confirmed=0, selector=lambda route: route.nodes[1].block_type):
    def project(route, difficulty, offset, state):
        low, expected, upper, certified = cases[selector(route)]
        return dict(confirmed_score=confirmed, conservative_score=low, expected_score=expected,
                    upper_score=upper, upper_certified=certified, risk=0,
                    ex_battles=sum(n.block_type == 3 for n in route.nodes))
    monkeypatch.setattr(planner, 'project_score', project)


class _History:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def assess(self, expected_score, ex_battles, offset, target_score):
        self.calls.append((expected_score, ex_battles, offset, target_score))
        hits, bound, clears, samples = self.rows[ex_battles]
        return dict(probability_percent=hits, probability_upper_percent=bound,
                    clear_percent=clears, samples=samples)


def test_economy_compression_matches_exhaustive_paths_including_shop_boundaries():
    # All adjacent columns here are fully connected. Enumerating their product
    # is independent of the planner and includes commuting and noncommuting moves.
    nodes = _map(((2, 4), (2, 4), (7, 6), (2, 4), (3, 5)), ((2, 3),), ((2,), (5, 6), (3, 4)))
    policy = _policy(min_ex_battles=2, third_choice='either')
    current = _baseline(nodes, min_ex_battles=2, third_choice='either')
    state = dict(guild_id=3, enhance_node_ids=[11, 21, 31, 41], shop_strategy={'shop_planning': 'adaptive'})
    columns = defaultdict(list)
    for node in nodes:
        columns[node.area, node.column].append(node)
    all_rows = []
    groups = {}
    for path in product(*columns.values()):
        if sum(n.block_type == 3 for n in path) < 2:
            continue
        simulated = project_score(replace(current, nodes=path), 1, 0, state)
        all_rows.append(simulated)
        # A counterexample would invalidate search completeness and its bounds.
        segment = 0
        parts = []
        for node in path:
            segment += node.block_type == 7
            area = node.area if node.block_type in (5, 7) else 0
            parts.append((area, segment, node.block_type))
        signature = tuple(sorted(parts))
        assert groups.setdefault(signature, simulated) == simulated
    selected, report = planner.plan_score(current, 1, policy, state=state)
    assert report['complete'] and len(groups) < len(all_rows)
    assert report['evaluated'] == len(groups)
    assert report['expected_score'] == max(row['expected_score'] for row in all_rows)
    assert report['map_expected_score'] == report['expected_score']
    assert report['map_upper_score'] == max(row['upper_score'] for row in all_rows)
    assert report['map_theoretical_score'] == max(row['theoretical_score'] for row in all_rows)
    assert report['max_ex_battles'] == 3
    assert not report['map_upper_certified'] and report['map_probability_upper_percent'] is None
    assert project_score(selected, 1, 0, state)['economy'] == report['economy']


def test_millions_of_identical_paths_are_collapsed_and_ties_are_reproducible():
    nodes = _map(((4, 4),) * 24)
    trouble = tuple(replace(n, next_ids=n.next_ids[::-1]) for n in reversed(nodes))
    selections = []
    for full_map in (nodes, trouble):
        diagnostics = {}
        chosen = select_route(1, full_map, 1, _policy(), diagnostics=diagnostics)
        info = diagnostics['smart_score']
        assert info['complete'] and info['evaluated'] == 1 and info['samples'] == 0
        selections.append([n.block_id for n in chosen.nodes])
    assert selections[0] == selections[1]


def test_target_changes_the_choice_without_claiming_a_probability(monkeypatch):
    _model(monkeypatch, {3: (4000, 6200, 6800, False), 2: (5200, 5600, 6600, False)})
    plain, first = planner.plan_score(_baseline(), 1, _policy())
    target, info = planner.plan_score(_baseline(), 1, _policy(target_score=5000))
    assert plain.nodes[1].block_type == 3 and first['expected_score'] == 6200
    assert target.nodes[1].block_type == 2 and info['expected_score'] == 5600
    assert info['probability_percent'] is None and info['target_score'] == 5000
    assert info['map_expected_score'] == 6200
    assert info['map_upper_score'] == 6800 and not info['map_upper_certified']


@pytest.mark.parametrize('other,expected', [(23000, 23000), (None, None), (5000, None)])
def test_theoretical_score_is_for_display_only_and_requires_full_coverage(monkeypatch, other, expected):
    _model(monkeypatch, {3: (4000, 6200, 6800, False), 2: (3000, 5000, 5500, False)})
    base = planner.project_score

    def extra(route, *args):
        return dict(base(route, *args), theoretical_score=8000 if route.nodes[1].block_type == 3 else other)

    monkeypatch.setattr(planner, 'project_score', extra)
    chosen, report = planner.plan_score(_baseline(), 1, _policy(target_score=10000))
    assert report['map_theoretical_score'] == expected
    assert report['map_upper_score'] == 6800 and not report['map_upper_certified']
    assert chosen.nodes[1].block_type == 3 and report['theoretical_score'] == 8000


def test_observed_risk_and_target_odds_have_different_roles(monkeypatch):
    _model(monkeypatch, {3: (4000, 6200, 6800, False), 2: (4200, 5600, 6600, False)})
    history = _History({1: (70, 80, 75, 80), 0: (40, 50, 98, 50)})
    safer, plain = planner.plan_score(_baseline(), 1, _policy(), history=history)
    target, info = planner.plan_score(_baseline(), 1, _policy(target_score=5800), history=history)
    assert safer.nodes[1].block_type == 2 and plain['clear_percent'] == 98
    assert plain['probability_percent'] is None and plain['map_probability_upper_percent'] is None
    assert target.nodes[1].block_type == 3 and info['probability_percent'] == 70
    assert info['map_probability_upper_percent'] == 80 and info['samples'] == 80
    assert (5600, 0, 0, 5800) in history.calls and (6200, 1, 0, 5800) in history.calls


@pytest.mark.parametrize('missing', [(10, 35, 100, 29), (None, None, None, 30),
                                    (35, 15, 100, 30), (1, float('nan'), 100, 30)])
def test_any_unknown_route_suppresses_map_probability(monkeypatch, missing):
    _model(monkeypatch, {3: (4000, 6200, 6800, False), 2: (4200, 5600, 6600, False)})
    history = _History({1: (2, 4, 100, 100), 0: missing})
    _, report = planner.plan_score(_baseline(), 1, _policy(target_score=5800), history=history)
    assert report['complete'] and report['map_probability_upper_percent'] is None
    assert not report['map_upper_certified'] and report['map_upper_score'] == 6800


@pytest.mark.parametrize('offset,error,certified', [(14, -200, True), (14, 200, True), (13, -800, False)])
def test_a_clear_worth_44000_cannot_be_undone_by_eighty_forecast_errors(offset, error, certified):
    from pcr_maa.labyrinth.score_run import score_reason

    current = _baseline(_map(difficulty=5), 5)
    policy = _policy(target_score=44000, score_screening='strict', score_min_probability=5)
    state = dict(units=44, relics=40, inventory_verified=True)
    history = ScoreHistory()
    history._residuals[offset, 3] = [error] * 80
    original = project_score(current, 5, offset, state)
    if error < 0:
        previously = history.assess(original['expected_score'], 3, offset, 44000)
        assert previously['probability_percent'] == 0
        assert 4.5 < previously['probability_upper_percent'] < 5
    chosen, info = planner.plan_score(current, 5, policy, offset=offset, state=state, history=history)
    assert chosen is current and info['samples'] == 80 and info['probability_basis'] == 'clear'
    assert info['confirmed_score'] < 44000 == info['map_conservative_score']
    assert info['upper_certified'] is certified and info['map_clear_reaches_target']
    assert info['probability_percent'] == info['probability_upper_percent'] == 100
    assert info['map_probability_upper_percent'] == 100
    assert score_reason(policy, info) == 'possible'


def test_a_certain_clear_score_still_accounts_for_defeats_and_missing_observations():
    current = _baseline(_map(difficulty=5), 5)
    state = dict(units=44, relics=40, inventory_verified=True)
    policy = _policy(target_score=44000)
    history = ScoreHistory()
    history._residuals[14, 3] = [-200] * 60 + [None] * 20
    _, info = planner.plan_score(current, 5, policy, offset=14, state=state, history=history)
    assert info['probability_percent'] == info['clear_percent'] == 75
    assert 83 < info['map_probability_upper_percent'] < 84
    history._incomplete.add((14, 3))
    _, unknown = planner.plan_score(current, 5, policy, offset=14, state=state, history=history)
    assert unknown['samples'] == 80 and unknown['probability_basis'] is None
    assert unknown['probability_percent'] is unknown['map_probability_upper_percent'] is None


def test_same_expected_score_and_ex_count_do_not_share_two_probability_bases(monkeypatch):
    current = _baseline(_map(((6, 5),)))
    _model(monkeypatch, {6: (4000, 5100, 5200, False), 5: (5000, 5100, 5200, False)})
    history = _History({0: (0, 4.6, 100, 80)})
    chosen, info = planner.plan_score(current, 1, _policy(target_score=5000), history=history)
    assert chosen.nodes[1].block_type == 5 and info['probability_percent'] == 100
    assert info['probability_basis'] == 'clear' and info['map_clear_reaches_target']
    assert set(history.calls) == {(5100, 0, 0, 0), (5100, 0, 0, 5000)}
    # The protected branch must still prevent an adverse map-wide bound when
    # the incumbent cannot switch because the score gain is too small.
    retained, later = planner.plan_score(current, 1, _policy(target_score=5000), offset=1, history=history)
    assert retained is current and later['probability_basis'] == 'score'
    assert later['probability_percent'] == 0 and later['map_probability_upper_percent'] == 100
    assert later['map_clear_reaches_target']


@pytest.mark.parametrize('clear,samples', [(None, 80), (100, 29), (33.3, 80)])
def test_guaranteed_clear_score_never_falls_back_to_incompatible_residual_odds(monkeypatch, clear, samples):
    current = _baseline(_map(((3,),)))
    _model(monkeypatch, {3: (4200, 4900, 5000, True)})
    history = _History({1: (0, 4.6, clear, samples)})
    _, info = planner.plan_score(current, 1, _policy(target_score=5000), history=history)
    assert info['probability_percent'] is info['map_probability_upper_percent'] is None
    assert info['clear_percent'] is info['probability_basis'] is None and info['map_clear_reaches_target']


def test_sparse_ex_group_does_not_erase_the_risk_of_other_routes(monkeypatch):
    current = _baseline(_map(((3, 2), (3, 2))))
    _model(monkeypatch, {2: (1000, 6600, 6800, False), 1: (1000, 5800, 6300, False),
                         0: (1000, 4400, 4900, False)},
           selector=lambda r: sum(n.block_type == 3 for n in r.nodes))
    history = _History({2: (5, 10, 10, 80), 1: (65, 72, 92, 95), 0: (None, None, None, 22)})
    _, info = planner.plan_score(current, 1, _policy(target_score=5500), history=history)
    assert info['ex_battles'] == 1 and info['expected_score'] == 5800
    assert info['map_expected_score'] == 6600 and info['probability_percent'] == 65
    assert info['map_probability_upper_percent'] is None


@pytest.mark.parametrize('gain,changed', [(0, False), (199, False), (200, False), (201, True)])
def test_real_fork_requires_more_than_200_even_after_target_reached(monkeypatch, gain, changed):
    _model(monkeypatch, {3: (4000, 5000, 6000, False), 2: (4000, 5000 + gain, 6000, False)},
           confirmed=3500)
    current = _baseline()
    chosen, report = planner.plan_score(current, 1, _policy(target_score=3500), offset=1)
    assert report['changed'] is changed and report['gain'] == (gain if changed else 0)
    assert chosen.nodes[:1] == current.nodes[:1] and (chosen.nodes[1] != current.nodes[1]) is changed
    assert report['confirmed_score'] == 3500


@pytest.mark.parametrize('certified', [False, True])
def test_only_a_certified_shortfall_can_bypass_the_switch_margin(monkeypatch, certified):
    _model(monkeypatch, {3: (4000, 4800, 4900, certified), 2: (4000, 4900, 5100, False)})
    history = _History({1: (0, 2, 60, 100), 0: (60, 70, 80, 100)})
    policy = _policy(target_score=5000, score_screening='strict', score_min_probability=5)
    chosen, report = planner.plan_score(_baseline(), 1, policy, offset=1, history=history)
    assert report['changed'] is certified
    assert report['reason'] == ('target_recovered' if certified else 'insufficient_gain')
    assert report['expected_score'] == (4900 if certified else 4800)
    assert report['ex_battles'] == sum(n.block_type == 3 for n in chosen.nodes)
    assert report['map_probability_upper_percent'] == 70 and not report['map_upper_certified']


def test_never_switch_to_a_certified_impossible_route_for_more_points(monkeypatch):
    _model(monkeypatch, {3: (4000, 4300, 5500, False), 2: (4000, 4900, 4900, True)})
    history = _History({1: (10, 20, 50, 100), 0: (70, 90, 95, 100)})
    current = _baseline()
    chosen, info = planner.plan_score(current, 1, _policy(target_score=5000), offset=1, history=history)
    assert chosen is current and not info['changed'] and info['expected_score'] == 4300
    assert info['map_expected_score'] == 4900 and info['map_upper_score'] == 5500


def test_different_automatic_area_transfers_are_not_clickable_forks(monkeypatch):
    nodes = [replace(n, next_ids=(20101, 20102)) if n.block_id == 10301 else n
             for n in _map(((2,),), ((3, 2),))]
    nodes = [replace(n, next_ids=(20201,)) if n.block_id == 20101 else n for n in nodes]
    nodes.append(Node(20102, 2, 1, 2, 1, (20202,)))
    current = _baseline(nodes)
    _model(monkeypatch, {3: (1000, 3000, 3500, False), 2: (1000, 4500, 4900, False)},
           selector=lambda r: r.nodes[4].block_type)
    chosen, info = planner.plan_score(current, 1, _policy(), offset=3)
    assert chosen is current and info['complete'] and not info['changed']
    assert info['map_expected_score'] == 4500 and info['expected_score'] == 3000


def test_no_return_or_premature_change_to_a_future_branch(monkeypatch):
    current = _baseline(_map(((3, 2), (6, 5))))
    _model(monkeypatch, {(3, 6): (0, 5000, 6000, False), (3, 5): (0, 5500, 6000, False),
                         (2, 6): (0, 3800, 5000, False), (2, 5): (0, 4000, 5000, False)},
           selector=lambda r: tuple(n.block_type for n in r.nodes[1:3]))
    same, before = planner.plan_score(current, 1, _policy(), offset=1)
    assert same is current and before['reason'] == 'same_next' and before['evaluated'] == 4
    changed, now = planner.plan_score(current, 1, _policy(), offset=2)
    assert now['changed'] and changed.nodes[2].block_type == 5 and now['evaluated'] == 2
    assert changed.nodes[:2] == current.nodes[:2]
    fixed, later = planner.plan_score(current, 1, _policy(), offset=3)
    assert fixed is current and not later['changed'] and later['evaluated'] == 1


def test_boss_gate_explicit_transfer_and_global_ex_minimum_apply_together():
    nodes = _map(((3, 2),), ((3, 2),), ((2,), (5, 6), (3,)), difficulty=5)
    # Only the normal branch has an explicit cross-area transfer. The other
    # terminal must not receive an invented edge to the next floor.
    nodes = [replace(n, next_ids=(10302,)) if n.block_id == 10202 else n for n in nodes]
    nodes.append(Node(10302, 1, 3, 2, 6, (20101,)))
    # An illegal jump over column 3 and a Boss excluded by the player.
    nodes = [replace(n, next_ids=n.next_ids + (30401,)) if n.block_id == 30201 else n for n in nodes]
    nodes = [replace(n, next_ids=n.next_ids + (30502,)) if n.block_id == 30401 else n for n in nodes]
    nodes.append(Node(30502, 3, 5, 2, 8, (), 770330101))
    policy = _policy(min_ex_battles=4, third_choice='relic')
    diagnostics = {}
    route = select_route(1, nodes, 5, policy, diagnostics=diagnostics)
    assert diagnostics['smart_score']['max_ex_battles'] == 4
    assert diagnostics['smart_score']['evaluated'] == 1
    assert {10202, 10302, 30302, 30501} <= {n.block_id for n in route.nodes}
    _, info = planner.plan_score(route, 5, policy, offset=5)
    assert info['ex_battles'] == info['max_ex_battles'] == 4
    assert select_route(1, nodes, 5, replace(policy, min_ex_battles=5)) is None


def test_six_ex_is_a_preference_on_difficulty_five_not_an_implicit_minimum(monkeypatch):
    _model(monkeypatch, {3: (1000, 2000, 3000, False), 2: (1000, 2000, 3000, False)})
    for options, expected in (((3, 2), 6), ((2,), 5)):
        nodes = _map((options, (3,), (3,), (3,)), difficulty=5)
        # Start with the lower-EX member of the tie.
        incumbent = select_route(42, nodes, 5, Policy(mode='stable'))
        picked, report = planner.plan_score(incumbent, 5, _policy(), offset=0)
        assert report['complete'] and sum(n.block_type == 3 for n in picked.nodes) == expected


def test_impossible_ex_branches_do_not_use_up_the_search_budget(monkeypatch):
    nodes = _map(((3, 7),) * 12)
    diagnostics = {}
    monkeypatch.setattr(planner, '_MAX_TRANSITIONS', 32)
    picked = select_route(1, nodes, 1, _policy(min_ex_battles=12), diagnostics=diagnostics)
    report = diagnostics['smart_score']
    assert report['complete'] and report['evaluated'] == 1
    assert sum(n.block_type == 3 for n in picked.nodes) == report['max_ex_battles'] == 12


def test_verified_tail_is_evaluated_without_a_fork():
    route = _baseline()
    state = dict(units=8, relics=2, inventory_verified=True)
    for offset in (len(route.nodes) - 1, len(route.nodes)):
        chosen, info = planner.plan_score(route, 1, _policy(), state=state, offset=offset)
        assert chosen is route and info['complete'] and info['evaluated'] == 1
        assert info['map_upper_certified'] and info['map_upper_score'] == info['expected_score']
        _, uncertain = planner.plan_score(route, 1, _policy(), offset=offset,
                                          state=dict(state, pending_rewards=True))
        assert not uncertain['map_upper_certified']


def test_released_suffix_tables_do_not_consume_the_live_storage_budget(monkeypatch):
    route = _baseline(_map(((2,),) * 12))
    expected, report = planner.plan_score(route, 1, _policy())
    assert report['complete']
    # One long linear path needs only two adjacent tables at once. The sum
    # of all historical tables is larger than the live budget.
    monkeypatch.setattr(planner, '_MAX_CELLS', 80)
    assert planner.plan_score(route, 1, _policy()) == (expected, report)
    # A branching graph can still exceed the simultaneous storage limit.
    wide = _baseline(_map(((2, 3, 7),) * 5))
    picked, info = planner.plan_score(wide, 1, _policy())
    assert picked is wide and not info['complete'] and info['reason'] == 'budget_exhausted'


@pytest.mark.parametrize('limit', ['_MAX_TRANSITIONS', '_MAX_CELLS', '_MAX_PROJECTIONS'])
def test_budget_abort_returns_exact_incumbent_and_never_certifies_partial_search(monkeypatch, limit):
    current = _baseline()
    _model(monkeypatch, {3: (3500, 3900, 4000, True), 2: (4000, 6000, 7000, True)})
    monkeypatch.setattr(planner, limit, 1)
    history = _History({1: (0, 2, 60, 100), 0: (60, 70, 80, 100)})
    chosen, info = planner.plan_score(current, 1, _policy(target_score=5000), offset=1, history=history)
    assert chosen is current and not info['complete'] and not info['changed']
    assert info['reason'] == 'budget_exhausted' and info['expected_score'] == 3900
    assert 'map_expected_score' not in info
    assert info['map_upper_score'] is info['map_probability_upper_percent'] is None
    assert not info['map_upper_certified']


def test_a_bad_economic_projection_keeps_the_fallback_but_does_not_mask_an_invalid_route(monkeypatch):
    current = _baseline()
    _model(monkeypatch, {3: (4000, 5000, 5500, True), 2: (4500, 9000, 6000, True)})
    chosen, info = planner.plan_score(current, 1, _policy())
    assert chosen is current and not info['complete'] and info['reason'] == 'projection_unavailable'
    for offset in (True, -1, len(current.nodes) + 1):
        with pytest.raises(ValueError, match='invalid_score_offset'):
            planner.plan_score(current, 1, _policy(), offset=offset)
    with pytest.raises(ValueError, match='invalid_score_route'):
        planner.plan_score(replace(current, nodes=current.nodes[:1] + current.nodes[2:]), 1, _policy())
    with pytest.raises(ValueError, match='map_cycle_or_regression'):
        reverse = replace(current.full_map[1], next_ids=(current.nodes[0].block_id,))
        planner.plan_score(replace(current, full_map=(current.full_map[0], reverse) + current.full_map[2:]),
                           1, _policy())
