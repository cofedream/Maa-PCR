"""Pure opening plans for an already validated protocol map.

An estimate is conditional on clearing the indicated route. It must never serve
as a settlement, a win probability, or permission to retire a run.
"""
from collections import Counter
from dataclasses import dataclass, replace

from .routes import BOSSES, PLANNED_MODES, Node, Policy, Route, select_route


START, NORMAL, EX, LINK, EVENT, RELIC, SHOP, BOSS = range(1, 9)

# CN master 202612111840. labyrinth_setting 201..205 (area), 211..215
# (non-start block), 221..225 (unit, relic, normal, EX, Boss) and
# labyrinth_difficulty_data.score_rate. Only the current five difficulties.
AREA_POINTS, MOVE_POINTS = 500, 100
ROLE_POINTS, RELIC_POINTS = 100, 200
WIN_POINTS = {NORMAL: 100, EX: 1000, BOSS: 1500}
RATES = (100, 120, 140, 170, 200)


def _reward_points(kind: int, final_area: bool) -> int:
    """Expected collection only. No purchases, event rolls or guild bonuses."""
    if kind == NORMAL:
        return ROLE_POINTS
    if kind == EX:
        return ROLE_POINTS + RELIC_POINTS
    if kind == BOSS and not final_area:
        return 2 * ROLE_POINTS + RELIC_POINTS
    if kind == LINK:
        return 3 * ROLE_POINTS
    if kind == RELIC:
        return RELIC_POINTS
    return 0


def summarize_route(route: Route, difficulty: int) -> dict[str, int]:
    """Split points from clearing known nodes from assumptions about drops."""
    if type(difficulty) is not int or not 1 <= difficulty <= len(RATES):
        raise ValueError('invalid_difficulty')
    rate = RATES[difficulty - 1]
    counts = Counter(node.block_type for node in route.nodes)
    final_area = 3 if difficulty == 1 else 5
    moves = len(route.nodes) - counts[START]
    clear = len({node.area for node in route.nodes}) * AREA_POINTS + moves * MOVE_POINTS
    clear += sum(counts[kind] * points for kind, points in WIN_POINTS.items())
    # Assume the three opening recruits. Even advertised rewards may be
    # duplicates or unavailable. Do not turn them into confirmed inventory.
    drops = 3 * ROLE_POINTS + sum(
        _reward_points(node.block_type, node.area == final_area) for node in route.nodes)
    direct = clear * rate // 100
    estimated = (clear + drops) * rate // 100
    return dict(estimated_score=estimated, route_score=direct,
                assumed_reward_score=estimated - direct, moves=moves,
                normal_battles=counts[NORMAL], ex_battles=counts[EX],
                boss_battles=counts[BOSS], shops=counts[SHOP], relic_nodes=counts[RELIC])


def compare_routes(nodes: tuple[Node, ...], difficulty: int, policy: Policy) -> dict[str, dict]:
    """Compare identical opening maps, preserving Boss filters and third-column choices.

    Only a score run can set the minimum EX count. Nothing here opens a game
    or supplies an action to the executor. Block IDs are local to this map.
    """
    if not 1 <= len(nodes) <= 256 or any(len(node.next_ids) > 16 for node in nodes):
        raise ValueError('invalid_replay_size')
    result = {}
    for mode in PLANNED_MODES:
        use_minimum = mode == policy.mode == 'score'
        variant = replace(policy, mode=mode, target_score=0,
                          min_ex_battles=policy.min_ex_battles if use_minimum else 0)
        route = select_route(1, nodes, difficulty, variant)
        if route is not None:
            result[mode] = dict(summarize_route(route, difficulty),
                                block_ids=[node.block_id for node in route.nodes])
    return result


def _rank(node: Node, final_area: int, mode: str) -> tuple[int, ...]:
    kind = node.block_type
    fight = int(kind in WIN_POINTS)
    move = int(kind != START)
    reward = _reward_points(kind, node.area == final_area)
    if mode == 'stable':
        # Fewer map EX first. The earlier a link or relic is available, the
        # more areas it can help in. Events may introduce extra battles.
        support = reward * (final_area + 1 - node.area) if kind in (LINK, RELIC) else 0
        return -(kind == EX), support, -(kind == EVENT), -fight, -move
    if mode == 'fast':
        return -fight, -(kind in (EVENT, SHOP)), -move, -(kind == EX), reward
    # Area clear points, opening recruits and difficulty rate are constant
    # across all complete paths. target_score is a display reference only.
    score = move * MOVE_POINTS + WIN_POINTS.get(kind, 0) + reward
    return score, -fight, -(kind == EVENT), -move


def _layout(by_id: dict[int, Node], areas: tuple[int, ...], policy: Policy):
    ends, starts, gates = {}, {}, {}
    for area in areas:
        floor = [node for node in by_id.values() if node.area == area]
        columns = {node.column for node in floor}
        ends[area] = max(columns)
        if min(columns) != 1 or len(columns) != ends[area] or ends[area] < 2:
            raise ValueError('incomplete_map')
        if any((n.column == 1) != (n.block_type == START) for n in floor):
            raise ValueError('invalid_area_start')
        starts[area] = tuple(n.block_id for n in floor if n.column == 1)
        if area in BOSSES and policy.third_choice != 'either':
            kinds = {n.block_type for n in floor if n.column == 3}
            if {RELIC, EVENT} <= kinds:
                gates[area] = RELIC if policy.third_choice == 'relic' else EVENT

    # A server may omit all inter-area links. In that case the game transfers
    # to a unique next start. When it declares links, never invent another one.
    explicit = set()
    for node in by_id.values():
        for uid in node.next_ids:
            child = by_id[uid]
            if child.area != node.area:
                if (node.column != ends[node.area] or child.area != node.area + 1
                        or child.block_type != START):
                    raise ValueError('invalid_area_transition')
                explicit.add(node.area)
    if any(len(starts[area]) != 1 and area - 1 not in explicit for area in areas):
        raise ValueError('invalid_area_start')
    implicit = {area: starts[area + 1] for area in areas[:-1] if area not in explicit}
    return ends, starts[1][0], implicit, gates


@dataclass(frozen=True, slots=True)
class _Step:
    node: Node
    rank: tuple[int, ...]
    tail: '_Step | None'


def plan_route(by_id: dict[int, Node], areas: tuple[int, ...], policy: Policy,
               *, diagnostics: dict | None = None) -> tuple[Node, ...] | None:
    """Best complete path for the requested mode and global minimum EX count.

    Work backwards over declared edges. Keep one best suffix per attainable EX
    count, merging counts at the requested minimum. This avoids enumerating
    paths or ruling out a better prefix on a different floor. Unreachable maps
    must stop rather than be mistaken for a player-requested reroll.
    """
    ends, start, implicit, gates = _layout(by_id, areas, policy)
    minimum = policy.min_ex_battles if policy.mode == 'score' else 0
    final = areas[-1]
    reachable = {None}
    plans = {None: {0: None}}
    max_ex = {None: 0}

    def order(uid):
        node = by_id[uid]
        return node.area, node.column, node.row, uid

    for uid in sorted(by_id, key=order, reverse=True):
        node = by_id[uid]
        end = node.column == ends[node.area]
        if (node.block_type == BOSS) != (end and node.area in BOSSES):
            continue
        if node.block_type == BOSS and (type(node.quest_id) is not int or node.quest_id <= 0):
            continue
        if end and node.area == final:
            children = (None,)
        elif end and node.area in implicit:
            children = implicit[node.area]
        else:
            children = sorted(node.next_ids, key=order)
        if not any(child in reachable for child in children):
            continue
        reachable.add(uid)
        if end and not policy.boss_matches(node.area, (node,)):
            continue
        gate = gates.get(node.area)
        if gate and node.column == 3 and node.block_type != gate:
            continue
        rank = _rank(node, final, policy.mode)
        best = {}
        maximum = -1
        for child in children:
            if gate and node.column < 3 and by_id[child].column > 3:
                continue
            if child not in max_ex:
                continue
            maximum = max(maximum, max_ex[child] + (node.block_type == EX))
            for count, tail in plans[child].items():
                ex = min(minimum, count + (node.block_type == EX))
                combined = rank if tail is None else tuple(a + b for a, b in zip(rank, tail.rank))
                if ex not in best or combined > best[ex].rank:
                    best[ex] = _Step(node, combined, tail)
        if best:
            plans[uid] = best
            max_ex[uid] = maximum

    if start not in reachable:
        raise ValueError('map_unreachable')
    step = plans.get(start, {}).get(minimum)
    if diagnostics is not None:
        reason = 'selected' if step is not None else 'ex_minimum' if start in max_ex else 'boss_or_choice'
        diagnostics.update(reason=reason, max_reachable_ex=max_ex.get(start, 0))
    if step is None:
        return None
    path = []
    while step is not None:
        path.append(step.node)
        step = step.tail
    return tuple(path)
