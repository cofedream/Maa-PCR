"""Forward-only score planning for a validated account-protocol route.

Scores are conditional on clearing the route. A scenario estimate alone cannot
prove that a target is impossible. Only the caller can decide to end a run.
"""
from collections import Counter
from dataclasses import replace
from operator import itemgetter

from .route_geometry import can_move
from .route_planning import BOSS, EVENT, EX, SHOP, _layout
from .routes import BOSSES, SMART_MODE, Node, Policy, Route, select_route
from .run_statistics import _MIN_SAMPLES
from .score_economy import OpeningProjections, project_score
from .score_history import _wilson_upper
from .score_screening import advise, calibration, competitive_floor, opening_floor, potential, qualifying_score, route_floor


# Bound both work on the DAG and the number of economic projections. Reaching
# a limit invalidates the entire comparison, including any apparent map bound.
_MAX_TRANSITIONS = 150_000
_MAX_PROJECTIONS = 12_000
_MAX_CELLS = 4_000_000
_SCORE_FIELDS = ('confirmed_score', 'conservative_score', 'expected_score', 'upper_score')
_scores = itemgetter(*_SCORE_FIELDS)


class _BudgetExceeded(Exception):
    pass


def _forward(route, difficulty, policy, offset):
    """Check the incumbent, then restrict all alternatives to its completed prefix."""
    # Callers normally get this fallback from select_route. Recheck the graph
    # for a resumed route too, before trusting node identity or traversing edges.
    if select_route(route.enter_id, route.full_map, difficulty, replace(policy, mode='score'),
                    source=route.source) is None:
        raise ValueError('invalid_score_route')
    nodes = {n.block_id: n for n in route.full_map}
    areas = (1, 2, 3) if difficulty == 1 else (1, 2, 3, 4, 5)
    ends, start, implicit, gates = _layout(nodes, areas, policy)
    preferred = {n.block_id: child.block_id for n, child in zip(route.nodes, route.nodes[1:])}
    edges = {}
    maximum = {None: 0}
    # Children are processed first. Only keep suffixes that reach an allowed
    # final Boss. Preserve the incumbent on a tie, then use a stable map order.
    order = sorted(nodes, key=lambda uid: (nodes[uid].area, nodes[uid].column, nodes[uid].row, uid))
    for uid in reversed(order):
        node = nodes[uid]
        end = node.column == ends[node.area]
        if (node.block_type == BOSS) != (end and node.area in BOSSES):
            continue
        if node.block_type == BOSS and (type(node.quest_id) is not int or node.quest_id <= 0
                                        or not policy.boss_matches(node.area, (node,))):
            continue
        gate = gates.get(node.area)
        if gate and node.column == 3 and node.block_type != gate:
            continue
        if end and node.area == areas[-1]:
            children = (None,)
        else:
            ids = implicit[node.area] if end and node.area in implicit else node.next_ids
            children = tuple(sorted(
                (c for c in ids if c in maximum and not (gate and node.column < 3 < nodes[c].column)),
                key=lambda c: (c != preferred.get(uid), nodes[c].column, nodes[c].row, c)))
        if children:
            edges[uid] = children
            maximum[uid] = max(maximum[c] for c in children) + (node.block_type == EX)

    allowed = (start,)
    for node in route.nodes:
        if node.block_id not in allowed or node != nodes.get(node.block_id) or node.block_id not in edges:
            raise ValueError('invalid_score_route')
        allowed = edges[node.block_id]
    prefix_ex = sum(node.block_type == EX for node in route.nodes[:offset])
    if allowed != (None,) or sum(node.block_type == EX for node in route.nodes) < policy.min_ex_battles:
        raise ValueError('invalid_score_route')
    choices = edges[route.nodes[offset - 1].block_id] if offset else (start,)
    roots = tuple(c for c in choices if prefix_ex + maximum[c] >= policy.min_ex_battles)
    # A hard EX minimum can rule out whole subgraphs before the economic
    # search. Keep an edge if even one reachable prefix can still use it.
    before = {uid: prefix_ex for uid in roots}
    reachable = {}
    for uid in order:
        if uid not in before:
            continue
        count = before[uid] + (nodes[uid].block_type == EX)
        reachable[uid] = tuple(c for c in edges[uid] if count + maximum[c] >= policy.min_ex_battles)
        for child in reachable[uid]:
            before[child] = max(before.get(child, 0), count)
    return nodes, reachable, roots, prefix_ex + max(maximum[c] for c in roots)


def _candidates(route: Route, offset: int, minimum: int, nodes: dict[int, Node], edges, roots):
    """One representative per distinct economic outcome, never per complete path.

    Between shops, battle income and guaranteed drops depend only on counts.
    Events depend on their area, shops on both area and order. Encode counts
    in base (map size + 1) so distinct wallets cannot collide.
    """
    weights = tuple((len(nodes) + 1) ** kind for kind in range(BOSS + 6))
    states = {None: {(0,): ()}}
    # Each parent copies its child tails into new tuples. Drop a child table
    # after its last consumer, keeping the roots for the ordered final pass.
    consumers = Counter(child for children in edges.values() for child in children)
    consumers.update(roots)
    # Charge the storage limit only for tables still in memory. The
    # transition and projection limits independently bound total work.
    table_cells = {None: 0}
    transitions = cells = 0
    for uid in reversed(edges):  # _forward inserts the live subgraph in topological order
        node = nodes[uid]
        kind = node.block_type
        boundary = (0, -node.area) if kind == SHOP else None
        delta = weights[BOSS + node.area if kind == EVENT else kind]
        result = {}
        size = 0
        for child in edges[uid]:
            transitions += len(states[child])
            if transitions > _MAX_TRANSITIONS:
                raise _BudgetExceeded
            for key, tail in states[child].items():
                new_key = boundary + key if boundary else (key[0] + delta,) + key[1:]
                if new_key not in result:
                    size += len(new_key) + len(tail) + 1
                    if cells + size > _MAX_CELLS:
                        raise _BudgetExceeded
                    result[new_key] = (node,) + tail
            consumers[child] -= 1
            if not consumers[child]:
                del states[child]
                cells -= table_cells.pop(child)
        states[uid] = result
        table_cells[uid] = size
        cells += size

    prefix = route.nodes[:offset]
    needed = minimum - sum(n.block_type == EX for n in prefix)
    seen = set()
    for root in roots:
        for key, suffix in states[root].items():
            if key in seen or (needed > 0 and sum(n.block_type == EX for n in suffix) < needed):
                continue
            seen.add(key)
            if len(seen) > _MAX_PROJECTIONS:
                raise _BudgetExceeded
            yield Route(route.enter_id, prefix + suffix, route.full_map, route.source)


def _assess(history, expected, ex, offset, target, *, clear_only=False):
    values = dict(probability_percent=None, probability_upper_percent=None, clear_percent=None,
                  samples=0, probability_basis=None)
    if history is None:
        return values
    try:
        # A guaranteed score on a clear cannot be reduced by a past forecast
        # error. Request just the same-stage, same-EX clear sample in that case.
        result = history.assess(expected, ex, offset, 0 if clear_only else target)
    except (LookupError, OSError, TypeError, ValueError, ArithmeticError):
        return values
    if type(result) is not dict or type(result.get('samples')) is not int or result['samples'] < 0:
        return values
    values['samples'] = result['samples']
    if result['samples'] < _MIN_SAMPLES:
        return values
    clear = result.get('clear_percent')
    if type(clear) in (int, float) and 0 <= clear <= 100:
        values['clear_percent'] = clear
    if clear_only:
        if values['clear_percent'] is not None:
            n = values['samples']
            wins = round(clear * n / 100)
            # Never infer a count from a rounded display percentage.
            if abs(100 * wins / n - clear) <= 1e-9:
                values.update(probability_percent=clear, probability_upper_percent=_wilson_upper(wins, n),
                              probability_basis='clear')
            else:
                values['clear_percent'] = None
        return values
    p, high = result.get('probability_percent'), result.get('probability_upper_percent')
    if target > 0 and type(p) in (int, float) and type(high) in (int, float) and 0 <= p <= high <= 100:
        values.update(probability_percent=p, probability_upper_percent=high, probability_basis='score')
    return values


def _clear_reaches_target(row, target):
    return target > 0 and (row['conservative_score'] >= target
                           or row['upper_certified'] and row['upper_score'] >= target)


def _impossible(row, target):
    return row['upper_certified'] and row['upper_score'] < target


def _compare(rows, difficulty, policy, active_target, *, minimum_expected=0):
    """Retain one leader per kind of evidence, without storing every shop simulation."""
    smart = policy.score_screening == 'smart'
    relative = (policy.split_budget and not policy.opening_min_score
                and 0 < minimum_expected < opening_floor(policy.target_score))

    def rank(row, odds, clears):
        expected = row['calibrated_score'] if smart else row['expected_score']
        if odds:
            chance = row['probability_percent']
        elif smart:
            chance = potential(row, active_target)
        else:
            chance = sum(row[key] >= active_target for key in _SCORE_FIELDS[1:]) if active_target else 0
        screened = (active_target and policy.score_screening == 'strict'
                    and row['probability_upper_percent'] is not None
                    and row['probability_upper_percent'] < policy.score_min_probability)
        # This risk adjustment is for ranking only. Publish the original
        # conditional score separately from the observed clear rate.
        adjusted = expected * row['clear_percent'] if clears else expected
        # Apply the raw floor before any statistical adjustment, both inside
        # a cohort and when comparing its leader with the other cohorts.
        # If no route qualifies, preserve the previous ranking for the report.
        value = qualifying_score(row, adaptive=policy.split_budget and not policy.opening_min_score)
        floor = route_floor(row, policy.target_score, minimum_expected) if relative else minimum_expected
        return (value >= floor,
                not _impossible(row, active_target), not screened, chance, adjusted, expected,
                difficulty == 5 and row['ex_battles'] >= 6, row['conservative_score'],
                -row.get('risk', 0), row['upper_score'])

    leaders = {}
    upper = expected = conservative = margin = 0
    clear_reaches_target = observed_hit = False
    certified = True
    probability = theoretical = 0
    for route, row in rows:
        upper = max(upper, row['upper_score'])
        margin = max(margin, row.get('opening_margin', 0))
        expected = max(expected, row['expected_score'])
        conservative = max(conservative, row['conservative_score'])
        clear_reaches_target |= _clear_reaches_target(row, policy.target_score)
        # A mature cohort can contradict an optimistic model even if another
        # route has no history. Preserve this positive evidence separately.
        observed_hit |= (row['probability_percent'] or 0) > 0
        certified = certified and row['upper_certified']
        high = row['probability_upper_percent']
        probability = max(probability, high) if probability is not None and high is not None else None
        # An explanatory scenario cannot certify the ceiling or decide a switch.
        theory = row.get('theoretical_score')
        if type(theory) is not int or theory < row['upper_score']:
            theoretical = None
        elif theoretical is not None:
            theoretical = max(theoretical, theory)

        # Compare observed odds and clear rates where available. A single
        # sparse EX group must not erase evidence about the other groups.
        group = (bool(active_target) and row['probability_percent'] is not None,
                 row['clear_percent'] is not None)
        value = rank(row, *group)
        if group not in leaders or value > leaders[group][0]:
            leaders[group] = value, route, row

    # Compare the leaders on common evidence. Missing history has no assigned
    # probability, and just one such route suppresses the map-wide bound.
    odds = all(group[0] for group in leaders)
    clears = all(group[1] for group in leaders)
    _, best, forecast = max(leaders.values(), key=lambda item: rank(item[2], odds, clears))
    bounds = dict(map_upper_score=upper, map_upper_certified=certified, map_expected_score=expected,
                  map_probability_upper_percent=probability, map_theoretical_score=theoretical,
                  map_conservative_score=conservative, map_clear_reaches_target=clear_reaches_target)
    if smart and margin:
        bounds.update(map_opening_margin=margin, map_observed_hit=observed_hit)
    return best, forecast, bounds


def _decision(route, old, candidate, new, offset, target, fork):
    if candidate.nodes == route.nodes:
        return False, 'unchanged'
    if not offset:
        return True, 'selected'
    if (not fork or route.nodes[offset] == candidate.nodes[offset]
            or not can_move(route.nodes[offset - 1], candidate.nodes[offset])):
        return False, 'same_next'
    if _impossible(old, target) and not _impossible(new, target):
        return True, 'target_recovered'
    if _impossible(new, target) and not _impossible(old, target):
        return False, 'unchanged'
    p, previous = new['probability_percent'], old['probability_percent']
    if target and p is not None and previous is not None and p < previous:
        return False, 'lower_probability'
    if new['expected_score'] <= old['expected_score'] + 200:
        return False, 'insufficient_gain'
    return True, 'selected'


def plan_score(route: Route, difficulty: int, policy: Policy, *, offset: int = 0,
               state=None, history=None) -> tuple[Route, dict]:
    """Evaluate every legal continuation; switch only at a genuine forward fork."""
    if type(offset) is not int or not 0 <= offset <= len(route.nodes):
        raise ValueError('invalid_score_offset')
    nodes, edges, roots, maximum = _forward(route, difficulty, policy, offset)
    if isinstance(state, dict) and state.get('revived_blocks'):
        # All continuations share this prefix. Its unresolved battle score is
        # not comparable to an ordinary map victory at the same offset.
        history = None
    target = policy.target_score
    smart = policy.score_screening == 'smart'
    if smart and (state is None or isinstance(state, dict) and not state.get("smart_scenarios")):
        state = dict(state or {}, smart_scenarios=True)
    assessments = {}
    evidence = {}
    report = dict(forecast_version=1, target_score=target, offset=offset, complete=False, changed=False,
                  gain=0, evaluated=0, max_ex_battles=maximum, map_upper_score=None,
                  map_upper_certified=False, map_probability_upper_percent=None,
                  ex_battles=sum(n.block_type == EX for n in route.nodes),
                  upper_certified=False, **dict.fromkeys(_SCORE_FIELDS),
                  **_assess(None, 0, 0, offset, target))

    def project(candidate):
        row = project_score(candidate, difficulty, offset, state)
        earned, low, expected, high = _scores(row)
        if not offset and getattr(state, 'last_nodes', None) is candidate.nodes:
            ex_count = state.last_kinds.count(EX)
        else:
            ex_count = sum(n.block_type == EX for n in candidate.nodes)
        if (type(earned) is not int or type(low) is not int or type(expected) is not int or type(high) is not int
                or not 0 <= earned <= low <= expected <= high
                or type(row['upper_certified']) is not bool or type(row['ex_battles']) is not int
                or row['ex_battles'] != ex_count):
            raise ValueError('invalid_score_projection')
        clear_only = _clear_reaches_target(row, target)
        key = row['expected_score'], row['ex_battles'], clear_only
        if key not in assessments:
            assessments[key] = _assess(history, row['expected_score'], row['ex_battles'],
                                       offset, target, clear_only=clear_only)
        if smart:
            ex = row['ex_battles']
            if ex not in evidence:
                evidence[ex] = calibration(history, offset, ex)
            advise(row, evidence[ex], offset)
        report['evaluated'] += 1
        row.update(assessments[key])
        return row

    def forecasts(old):
        yield route, old
        for candidate in _candidates(route, offset, policy.min_ex_battles, nodes, edges, roots):
            if candidate.nodes != route.nodes:
                yield candidate, project(candidate)

    old = {}
    try:
        if not offset and not isinstance(state, OpeningProjections) and (state is None or isinstance(state, dict)):
            state = OpeningProjections(state)
        old = project(route)
        active = target if old['confirmed_score'] < target else 0
        minimum_expected = policy.opening_min_score if not offset else 0
        if (not minimum_expected and not offset and policy.mode == SMART_MODE and smart
                and policy.score_action in ('opening', 'continuous') and policy.score_max_rerolls > 0
                and state.get('allow_opening_reroll', True) is True):
            minimum_expected = competitive_floor(target, state.get('opening_peers'),
                                                 selective=state.get('selective_opening', False))
        best, forecast, bounds = _compare(forecasts(old), difficulty, policy, active,
                                          minimum_expected=minimum_expected)
    except _BudgetExceeded:
        return route, dict(report, **old, reason='budget_exhausted')
    except (LookupError, OSError, TypeError, ValueError, ArithmeticError):
        return route, dict(report, **old, reason='projection_unavailable')

    changed, reason = _decision(route, old, best, forecast, offset, active, len(roots) > 1)
    if offset and isinstance(state, dict) and (state.get('normal_samples') or state.get('ex_samples')):
        from .score_returns import preview
        # A wallet projection is a secondary check only. It cannot trigger a
        # switch, undo recovery of a certified target, or change the odds.
        reference = preview(best if changed else route, difficulty, offset, state)
        if changed and reason == 'selected' and reference:
            current = preview(route, difficulty, offset, state)
            if current:
                gain = reference['pace_score'] - current['pace_score']
                if gain <= 200:
                    changed, reason, reference = False, 'pace_hold', current
                    report['pace_gain'] = gain
        report.update(reference)
    report.update(forecast if changed else old)
    if not offset and minimum_expected and state.get("opening_peers") is not None:
        report.update(opening_threshold=route_floor(report, target, minimum_expected),
                      opening_comparisons=len(state['opening_peers']))
    if not offset and getattr(state, 'last_nodes', None) is not None:
        # The caller owns its explanation, including the two nested ledgers.
        from copy import deepcopy
        for key in ('economy', 'upper_economy'):
            if key in report:
                report[key] = deepcopy(report[key])
        state.last_nodes = None
    report.update(complete=True, changed=changed, reason=reason,
                  gain=report['expected_score'] - old['expected_score'], **bounds)
    # Reroll maps stay on the original economic fast path. Once an actual
    # fork is reached, recover any equal-score paths with different known
    # enemies that the economic key did not need to distinguish.
    if (offset and smart and policy.mode == SMART_MODE and not changed and len(roots) > 1
            and isinstance(state, dict) and 'route_battle' in state
            and reason in ('unchanged', 'same_next', 'insufficient_gain')):
        from .route_battle import refine_fork
        alternative, details = refine_fork(route, offset, difficulty, state, nodes, edges, roots)
        if alternative is not route:
            try:
                comparison = project(alternative)
            except (LookupError, OSError, TypeError, ValueError, ArithmeticError):
                comparison = None
            if comparison == old:
                report.update(details, changed=True, reason='battle_advantage')
                return alternative, report
            details = dict(route_battle_reason='economy_changed')
        report.update(details)
    return best if changed else route, report
