"""Account-protocol route planning on synthetic full maps, without a game session."""
from dataclasses import replace
from itertools import product
import json
import random

import pytest

from pcr_maa.labyrinth.route_planning import summarize_route
from pcr_maa.labyrinth.routes import Node, Policy, max_ex_battles, select_route


def _floor(area, *branches, terminal=6, boss=None):
    """Separate lanes out of one start, joined at the last column."""
    assert len({len(branch) for branch in branches}) == 1
    last = len(branches[0]) + 2
    key = lambda col, row: 10000 * area + col * 100 + row
    yield Node(key(1, 1), area, 1, 1, 1, tuple(key(2, i + 1) for i in range(len(branches))))
    for row, branch in enumerate(branches, 1):
        for col, kind in enumerate(branch, 2):
            child = key(col + 1, row if col + 1 < last else 1)
            yield Node(key(col, row), area, col, row, kind, (child,))
    yield Node(key(last, 1), area, last, 1, terminal, (), boss)


def _map(first=((2,),), second=((3,),), third=((7,),), *, difficulty=1):
    nodes = [*_floor(1, *first), *_floor(2, *second, terminal=4),
             *_floor(3, *third, terminal=8, boss=770330401)]
    if difficulty > 1:
        nodes.extend(_floor(4, (4,), terminal=7))
        nodes.extend(_floor(5, (6,), terminal=8, boss=770530301))
    return nodes


def _pick(nodes, mode='score', difficulty=1, **settings):
    return select_route(42, nodes, difficulty, Policy(mode=mode, **settings))


def _chosen(route, area=1):
    return [node.block_type for node in route.nodes if node.area == area][1:-1]


@pytest.mark.parametrize('field, bad', [
    ('min_ex_battles', -1), ('min_ex_battles', True), ('min_ex_battles', 37),
    ('min_ex_battles', 2.5), ('target_score', -1), ('target_score', True),
    ('target_score', 1_000_000), ('target_score', '52000'),
])
def test_new_thresholds_are_bounded_integers(field, bad):
    with pytest.raises(ValueError):
        Policy(**{field: bad})


def test_limits_exclude_every_start_and_required_boss():
    assert max_ex_battles(1) == 16
    assert [max_ex_battles(d) for d in range(2, 6)] == [29] * 4
    for difficulty in (0, True, 6):
        with pytest.raises(ValueError):
            max_ex_battles(difficulty)
    with pytest.raises(ValueError, match='min_ex'):
        _pick(_map(), min_ex_battles=17)
    with pytest.raises(ValueError, match='min_ex'):
        _pick(_map(difficulty=5), difficulty=5, min_ex_battles=30)


@pytest.mark.parametrize('mode', ['value', 'template', 'stable', 'fast'])
def test_stored_score_options_do_not_filter_other_modes(mode):
    if mode == 'template':
        from test_labyrinth import map_nodes
        nodes = map_nodes(template=True)
    else:
        nodes = _map()
    assert _pick(nodes, mode, min_ex_battles=36, target_score=999_999) == _pick(nodes, mode)


@pytest.mark.parametrize('branches', [((6,), (3,)), ((3,), (6,))])
def test_score_does_not_let_the_first_row_decide_between_ex_and_relic(branches):
    nodes = _map(first=branches)
    assert _chosen(_pick(nodes, target_score=999_999)) == [3]
    assert _chosen(_pick(nodes, 'stable')) == [6]
    assert _chosen(_pick(nodes, 'fast')) == [6]
    # Older strategies retain their existing ties and thresholds.
    assert _chosen(_pick(nodes, 'value')) == list(branches[0])


def test_speed_and_support_treat_an_extra_normal_battle_differently():
    nodes = _map(first=((2, 4), (6, 5), (3, 3)))
    assert _chosen(_pick(nodes, 'stable')) == [2, 4]
    assert _chosen(_pick(nodes, 'fast')) == [6, 5]
    assert _chosen(_pick(nodes)) == [3, 3]


def test_score_looks_past_the_first_encounter_and_is_reproducible():
    nodes = _map(first=((3, 5, 5), (4, 3, 3), (4, 3, 3)))
    expected = _pick(nodes).nodes
    assert expected[1].row == 2
    rng = random.Random(17)
    for _ in range(10):
        rng.shuffle(nodes)
        shuffled = [replace(node, next_ids=tuple(reversed(node.next_ids))) for node in nodes]
        assert [n.block_id for n in _pick(shuffled).nodes] == [n.block_id for n in expected]


def test_ex_requirement_is_global_and_keeps_a_lower_scoring_viable_path():
    # Five links are worth more estimated collection points than one EX drop.
    # The EX floor may nevertheless need that branch to satisfy the explicit minimum.
    nodes = _map(first=((3, 5, 5, 5, 5), (4, 4, 4, 4, 4)))
    assert _chosen(_pick(nodes, min_ex_battles=1)) == [4] * 5
    assert _chosen(_pick(nodes, min_ex_battles=2)) == [3, 5, 5, 5, 5]
    assert _pick(nodes, min_ex_battles=3) is None


def test_ex_requirement_counts_a_route_not_inaccessible_or_parallel_ex_nodes():
    nodes = _map(first=((3, 5), (5, 3)), second=((2,),))
    nodes.append(Node(10209, 1, 2, 9, 3, (10302,)))
    assert _pick(nodes, min_ex_battles=2) is None
    assert _pick(nodes, min_ex_battles=1) is not None


@pytest.mark.parametrize('mode', ['stable', 'fast', 'score'])
def test_boss_and_third_choice_apply_before_route_preferences(mode):
    nodes = _map(third=((3, 5), (2, 6)), difficulty=5)
    assert _chosen(_pick(nodes, mode, 5, third_choice='event'), 3) == [3, 5]
    assert _chosen(_pick(nodes, mode, 5, third_choice='relic'), 3) == [2, 6]
    assert _pick(nodes, mode, 5, area3_bosses=(301206,)) is None
    assert _pick(nodes, mode, 5, area5_bosses=(302501,)) is None
    assert _pick(nodes, mode, 5, area3_bosses=(), area5_bosses=()) is not None
    assert _pick(nodes, mode, 5, allowance=0, perfect_start=False) == _pick(nodes, mode, 5)


def test_preference_cannot_be_satisfied_by_skipping_the_decision_column():
    nodes = _map(third=((2, 5), (2, 6)))
    nodes = [replace(n, next_ids=(30401,)) if n.block_id == 30202 else n for n in nodes]
    assert _pick(nodes, third_choice='relic') is None
    assert _pick(nodes, third_choice='event') is not None
    assert _pick(nodes, third_choice='either') is not None


def test_summary_separates_score_for_a_clear_from_unconfirmed_rewards():
    route = _pick(_map())
    summary = summarize_route(route, 1)
    assert summary['moves'] == 6
    assert summary['normal_battles'] == summary['ex_battles'] == summary['boss_battles'] == 1
    assert summary['relic_nodes'] == summary['shops'] == 1
    assert summary['route_score'] == 3 * 500 + 6 * 100 + 100 + 1000 + 1500
    # Three opening characters, a normal + EX recruit, three link recruits,
    # one EX relic and a relic node. No assumed final Boss or shopping drops.
    assert summary['assumed_reward_score'] == 8 * 100 + 2 * 200
    assert summary['estimated_score'] == 5900
    assert json.loads(json.dumps(summary)) == summary


@pytest.mark.parametrize('difficulty, rate', [(2, 120), (3, 140), (4, 170), (5, 200)])
def test_five_area_summary_counts_intermediate_and_final_boss_separately(difficulty, rate):
    route = _pick(_map(difficulty=difficulty), difficulty=difficulty)
    summary = summarize_route(route, difficulty)
    assert summary['route_score'] == (5 * 500 + 10 * 100 + 100 + 1000 + 2 * 1500) * rate // 100
    # The extra link, relic and third-area Boss add five characters and two relics.
    assert summary['assumed_reward_score'] == (13 * 100 + 4 * 200) * rate // 100
    assert summary['estimated_score'] == summary['route_score'] + summary['assumed_reward_score']
    assert summary['boss_battles'] == summary['shops'] == 2


def test_cross_area_links_do_not_invent_a_shortcut_or_move_past_a_dead_end():
    nodes = _map()
    # Two ends. Only the lower-scoring one has a transition to the next area.
    nodes = [replace(n, next_ids=(10301, 10302)) if n.block_id == 10201 else n for n in nodes]
    nodes.append(Node(10302, 1, 3, 2, 5, (20101,)))
    route = _pick(nodes)
    assert route.nodes[2].block_id == 10302
    assert route.nodes[3].block_id == 20101
    assert sum(n.block_type == 1 for n in route.nodes) == 3
    assert route.payload()['map_list'] == [n.payload() for n in nodes]
    for child in (30101, 20201):
        invalid = [replace(n, next_ids=(child,)) if n.block_id == 10302 else n for n in nodes]
        with pytest.raises(ValueError):
            _pick(invalid)


def test_missing_map_or_impossible_start_stops_instead_of_filtering():
    for invalid in (
        [n for n in _map() if n.area != 2],
        [replace(n, block_type=6) if n.block_id == 20101 else n for n in _map()],
        [replace(n, next_ids=()) if n.block_id == 20201 else n for n in _map()],
        [replace(n, quest_id=None) if n.block_type == 8 else n for n in _map()],
        [replace(n, column=10**10) if n.block_id == 20301 else n for n in _map()],
    ):
        with pytest.raises(ValueError):
            _pick(invalid)


def test_protocol_only_and_no_mid_run_takeover():
    for fields in ({'source': 'visual'}, {'current_block_id': 10101}):
        with pytest.raises(ValueError):
            select_route(42, _map(), 1, Policy(mode='score'), **fields)


def test_snapshot_validation_bounds_untrusted_columns_before_allocating(monkeypatch):
    from pcr_maa.labyrinth import routes
    from pcr_maa.labyrinth.snapshots import OpeningSnapshot

    def bounded_range(*args):
        assert len(range(*args)) <= 1000
        return range(*args)

    monkeypatch.setattr(routes, 'range', bounded_range, raising=False)
    nodes = [replace(n, column=10**10) if n.block_id == 20301 else n for n in _map()]
    with pytest.raises(ValueError, match='incomplete_map'):
        OpeningSnapshot.read(1, 42, dict(guild_id=1, enter_id=42, difficulty=1),
                             dict(guild_id=1, block_id=0, map_list=[n.payload() for n in nodes]))


def test_diagnostics_explain_real_filter_not_only_the_chosen_path():
    nodes = _map(first=((3, 3), (6, 6)), third=((3, 5), (2, 6)))
    info = {}
    route = select_route(42, nodes, 1, Policy(mode='stable'), diagnostics=info)
    # Stable avoids two optional EXs. The third-area EX leads to the wrong
    # preference and the second-area one is forced.
    assert summarize_route(route, 1)['ex_battles'] == 1
    assert info == {'reason': 'selected', 'max_reachable_ex': 3}
    assert select_route(42, nodes, 1, Policy(mode='score', min_ex_battles=4), diagnostics=info) is None
    assert info == {'reason': 'ex_minimum', 'max_reachable_ex': 3}
    assert select_route(42, nodes, 1, Policy(mode='score', area3_bosses=(301206,)), diagnostics=info) is None
    assert info == {'reason': 'boss_or_choice', 'max_reachable_ex': 0}
    select_route(42, nodes, 1, diagnostics=info)
    assert info == {}


def test_cross_area_maximum_is_not_the_sum_of_separately_best_floors():
    # The EX exit from area 1 cannot reach the EX entrance to area 2.
    nodes = _map(second=((3,), (2,)), third=((2,),))
    links = {10201: (10301, 10302), 10301: (20101,), 20101: (20201,)}
    nodes = [replace(n, next_ids=links[n.block_id]) if n.block_id in links else n for n in nodes]
    nodes.extend((Node(10302, 1, 3, 2, 3, (20102,)), Node(20102, 2, 1, 2, 1, (20202,))))
    info = {}
    assert select_route(42, nodes, 1, Policy(mode='score', min_ex_battles=2), diagnostics=info) is None
    assert info == {'reason': 'ex_minimum', 'max_reachable_ex': 1}
    assert _pick(nodes, min_ex_battles=1)


def test_global_score_and_ex_floor_match_exhaustive_small_maps():
    rng = random.Random(2304)
    # Independent brute-force oracle on small, interwoven protocol maps.
    for _ in range(30):
        lanes = [tuple(tuple(rng.choice((2, 3, 4, 5, 6, 7)) for _ in range(3))
                       for _ in range(2)) for area in range(3)]
        nodes = _map(*lanes)
        by_id = {}
        for node in nodes:
            if node.column in (2, 3) and rng.randrange(2):
                node = replace(node, next_ids=(node.area * 10000 + 100 * (node.column + 1) + 1,
                                               node.area * 10000 + 100 * (node.column + 1) + 2))
            by_id[node.block_id] = node

        def paths(uid):
            node = by_id[uid]
            if not node.next_ids:
                yield (node,)
            for child in node.next_ids:
                for suffix in paths(child):
                    yield (node, *suffix)

        def estimate(path):
            kinds = [node.block_type for floor in path for node in floor]
            points = sum({1: 0, 2: 300, 3: 1400, 4: 400, 5: 100,
                          6: 300, 7: 100, 8: 1600}[kind] for kind in kinds)
            return kinds.count(3), points + 3 * 500 + 3 * 100

        all_paths = [estimate(path) for path in product(paths(10101), paths(20101), paths(30101))]
        expected_ex = max(count for count, _ in all_paths)
        for minimum in range(expected_ex + 2):
            policy = Policy(mode='score', min_ex_battles=minimum, third_choice='either')
            info = {}
            route = select_route(42, by_id.values(), 1, policy, diagnostics=info)
            assert info['max_reachable_ex'] == expected_ex
            if minimum > expected_ex:
                assert route is None
            else:
                assert route is not None
                best = max(score for count, score in all_paths if count >= minimum)
                summary = summarize_route(route, 1)
                assert summary['estimated_score'] == best
                assert summary['ex_battles'] >= minimum
