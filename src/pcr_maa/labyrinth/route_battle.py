"""Bounded, read-only comparisons on an accepted protocol route.

The fast score pass may combine identical economic outcomes. At a real fork,
recover the near-term enemy alternatives for the chosen economic path. Never
load an estimator, infer hidden quests or read the screen while doing this.
"""
from __future__ import annotations

from dataclasses import replace
from math import isfinite
from time import monotonic

from .battle_difficulty import boss_matches, valid_area
from .route_geometry import can_move
from .route_planning import BOSS, EX, SHOP, START

_HORIZON = 4
_MAX_STATES = 128
_MAX_QUESTS = 6
_SECONDS = .20
_WIN_GAIN = .05
_TIME_GAIN = 5.


def battle_inputs(actions, route, current):
    """Capture at the settled node only. Actual play still needs its own verification."""
    from .event_battle import verified_inventory
    data = verified_inventory(actions, route, current)
    if 'unavailable_reason' in data:
        return data
    return dict(data, enter_id=route.enter_id, block_id=current.block_id,
                boss_mode=getattr(actions.batch.settings.strategy, 'boss_mode', None))


def battle_context(models, node, *, difficulty, owned, relic_ids, stacks, gold, revive_available):
    """Validate an exact quest and a concrete (possibly simulated) collection.

    Role and relic decisions may compare counterfactual inventories with this
    same check. This function does no inference and grants no input permission.
    """
    from .battle_runtime import _MARKS
    from .battle_search import Unavailable
    from .event_battle import _unit_ids

    if models is None or models.problem or not models.catalog:
        raise Unavailable('model_unavailable')
    catalog = models.catalog
    if (not valid_area(difficulty, node.area) or node.block_type not in (EX, BOSS)
            or type(node.quest_id) is not int or node.quest_id <= 0):
        raise Unavailable('unknown_quest')
    quest = catalog.rows['quests'].get(node.quest_id)
    if (not quest or quest.get('quest_id') != node.quest_id or quest.get('area') != node.area
            or quest.get('quest_type') != (2 if node.block_type == EX else 3)
            or node.block_type == BOSS and not boss_matches(quest, difficulty)):
        raise Unavailable('quest_context_mismatch')
    if (not isinstance(owned, (list, tuple, set, frozenset)) or not 5 <= len(owned) <= 64
            or not isinstance(relic_ids, (list, tuple, set, frozenset)) or not 1 <= len(relic_ids) <= 32
            or not isinstance(stacks, dict) or type(gold) is not int or not 0 <= gold <= 9_999_999
            or type(revive_available) is not bool or revive_available and 50002 not in relic_ids):
        raise Unavailable('inventory_unverified')
    units = _unit_ids(owned)
    if (any(type(uid) is not int or uid not in catalog.rows['units'] for uid in units)
            or len(set(units)) != len(units)):
        raise Unavailable('invalid_roster_or_team')
    if (any(type(uid) is not int or uid not in catalog.rows['relics'] for uid in relic_ids)
            or len(set(relic_ids)) != len(relic_ids)):
        raise Unavailable('unknown_relic')
    items = sorted(relic_ids)
    marks = [stacks.get(k) for k in _MARKS]
    if (any(type(v) is not int or not 0 <= v <= 30 for v in marks)
            or marks != models.mark_stacks_for_relics(items)):
        raise Unavailable('mark_stacks_mismatch')
    return dict(db_version=catalog.version, area=node.area, difficulty=difficulty,
                owned_unit_ids=sorted(units), relic_ids=items, mark_stacks=marks,
                quest_id=node.quest_id, alpha_rupee=gold, revive_available=revive_available)


def evaluate_encounter(models, node, *, difficulty, owned, relic_ids, stacks, gold, revive_available, team=()):
    """Return single-team probability and win time in the caller's bounded worker."""
    from .battle_search import Unavailable
    from .event_battle import _unit_ids, predict_quest

    context = battle_context(models, node, difficulty=difficulty, owned=owned, relic_ids=relic_ids,
                             stacks=stacks, gold=gold, revive_available=revive_available)
    group = tuple(_unit_ids(team))
    if group and (len(group) != 5 or any(type(u) is not int for u in group)
                  or len(set(group)) != 5 or not set(group) <= set(context['owned_unit_ids'])):
        raise Unavailable('invalid_roster_or_team')
    return predict_quest(models, context, group, models.catalog.rows['quests'][node.quest_id])


def _advantage(delta, saved):
    return (type(delta) in (int, float) and type(saved) in (int, float)
            and 0 <= delta <= 1 and isfinite(saved) and abs(saved) <= 90
            and (delta + 1e-12 >= _WIN_GAIN or saved >= _TIME_GAIN))


def verified_switch(report):
    """An equivalent-score exception must carry a complete comparison."""
    before, after = report.get('battle_quest_before'), report.get('battle_quest_after')
    return (report.get('complete') is True and report.get('changed') is True
            and type(report.get('offset')) is int and report['offset'] > 0
            and report.get('reason') == 'battle_advantage'
            and report.get('battle_comparison') == 'verified'
            and type(before) is int and type(after) is int and min(before, after) > 0 and before != after
            and type(report.get('gain')) is int and report['gain'] == 0
            and _advantage(report.get('battle_win_delta'), report.get('battle_seconds_saved')))



def _nearby(route, offset, nodes, edges, roots):
    """Recover legal equal-economy suffixes even after the fast pass coalesced them.

    Match the exact sequence of columns, areas and node types. A different
    known quest may replace only the next critical fight before another shop.
    Require reconvergence on the same suffix within the horizon. Because the
    full prefix and all block types match, EX counts, hard gates, and shop
    budgets are preserved; the caller still checks the final projection.
    """
    current = route.nodes[offset - 1]
    end = min(len(route.nodes), offset + _HORIZON)
    fight = None
    for i in range(offset, end):
        node = route.nodes[i]
        if node.area != current.area or node.block_type in (START, SHOP):
            break
        if node.block_type in (EX, BOSS):
            fight = i
            break
    if fight is None:
        return None, {}, 'no_nearby_battle'
    if type(route.nodes[fight].quest_id) is not int:
        return None, {}, 'unknown_quest'
    # The frontier distinguishes competing enemy identities, never every path.
    frontier = {(uid, None, uid == route.nodes[offset].block_id): () for uid in roots
                if can_move(current, nodes[uid])}
    seen = 0
    variants = {}
    deferred = set()
    for i in range(offset, end):
        reference = route.nodes[i]
        if not frontier or reference.area != current.area or reference.block_type in (START, SHOP):
            break
        following = route.nodes[i + 1].block_id if i + 1 < len(route.nodes) else None
        next_states = {}
        for (uid, qid, incumbent), path in frontier.items():
            node = nodes[uid]
            if (node.area != reference.area or node.column != reference.column
                    or node.block_type != reference.block_type):
                continue
            if i == fight:
                if type(node.quest_id) is not int or node.quest_id == reference.quest_id:
                    continue
                qid = node.quest_id
            elif node.quest_id != reference.quest_id:
                continue
            part = path + (node,)
            if qid is not None and following in edges[uid]:
                if incumbent:
                    deferred.add(qid)
                elif qid not in variants:
                    variants[qid] = replace(route, nodes=route.nodes[:offset] + part + route.nodes[i+1:])
                    if len(variants) >= _MAX_QUESTS:
                        return None, {}, 'battle_budget'
                continue
            for child in edges[uid]:
                if child is None:
                    continue
                seen += 1
                if seen > _MAX_STATES:
                    return None, {}, 'battle_budget'
                next_states.setdefault((child, qid, incumbent), part)
        frontier = next_states
    # A better fight still reachable via the incumbent next hop can wait
    # for its own fork and a more recent inventory observation.
    for qid in deferred:
        variants.pop(qid, None)
    return fight, variants, 'no_comparable_quest'


def refine_fork(route, offset, difficulty, state, nodes, edges, roots):
    """Compare a bounded set of single-team predictions or use the economic result."""
    def keep(reason):
        return route, dict(route_battle_reason=reason)

    if (not offset or route.source != 'protocol' or len(roots) < 2
            or not isinstance(state, dict) or not isinstance(state.get('route_battle'), dict)):
        return keep('no_fork')
    data = state['route_battle']
    models = data.get('models')
    if models is None:
        return keep(data.get('unavailable_reason') or 'model_unavailable')
    if (data.get('enter_id') != route.enter_id or data.get('block_id') != route.nodes[offset - 1].block_id
            or data.get('difficulty') != difficulty or state.get('inventory_verified') is not True
            or state.get('gold_verified') is not True or state.get('conflict')
            or type(data.get('owned')) is not tuple or len(data['owned']) != state.get('units')
            or type(data.get('relic_ids')) is not tuple or len(data['relic_ids']) != state.get('relics')
            or data.get('gold') != state.get('gold')):
        return keep('inventory_unverified')
    index, variants, reason = _nearby(route, offset, nodes, edges, roots)
    if not variants:
        return keep(reason)
    first = route.nodes[index]
    if first.block_type == BOSS and data.get('boss_mode') != 'single':
        return keep('multi_team_boss')
    from .battle_search import Unavailable
    # Workers only receive detached observations. No model result may leak
    # from one fork to another after a recruit, purchase, or inventory change.
    facts = {k: data.get(k) for k in ('difficulty', 'owned', 'relic_ids', 'gold', 'revive_available')}
    facts['stacks'] = dict(data['stacks']) if isinstance(data.get('stacks'), dict) else None
    quests = (first,) + tuple(candidate.nodes[index] for candidate in variants.values())
    deadline = monotonic() + _SECONDS

    def predict():
        values = {}
        for node in quests:
            if monotonic() >= deadline:
                raise Unavailable('model_timeout')
            probability, seconds = evaluate_encounter(models, node, **facts)
            if not (0 <= probability <= 1 and 0 <= seconds <= 90):
                raise Unavailable('invalid_model_value')
            values[node.quest_id] = probability, seconds
        return values

    try:
        scores = models.run_bounded(predict, deadline)
        if monotonic() >= deadline:
            return keep('model_timeout')
    except Unavailable as exc:
        return keep(str(exc))
    except (ArithmeticError, AttributeError, LookupError, OSError, RuntimeError, TypeError, ValueError):
        return keep('model_unavailable')
    win, elapsed = scores[first.quest_id]
    leaders = []
    for qid, candidate in variants.items():
        other, seconds = scores[qid]
        delta, saved = other - win, elapsed - seconds
        if _advantage(delta, saved):
            leaders.append((delta, saved, -qid, candidate))
    if not leaders:
        return keep('no_battle_gain')
    delta, saved, _, selected = max(leaders)
    return selected, dict(battle_comparison='verified', route_battle_reason='single_team_forecast',
                          battle_win_delta=delta, battle_seconds_saved=saved,
                          battle_quest_before=first.quest_id, battle_quest_after=selected.nodes[index].quest_id)
