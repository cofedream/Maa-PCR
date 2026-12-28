"""Read-only, bounded LimingjieNN estimates for the arena event choices.

A choice announces only a battle class. An area sample is a comparison of
known catalog encounters, not an observation of the next enemy. No estimate
here can prepare a team, open a panel or authorize a game action.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import time

from .battle_difficulty import valid_area
from .event_outcomes import BATTLES

_BUDGET_SECONDS = .25


@dataclass(frozen=True, slots=True)
class BattleRisk:
    win_probability: float
    source: str
    reason: str
    samples: int
    # Expected in-game elapsed seconds conditional on victory, not wall time.
    win_seconds: float | None = None


def bound_models(actions):
    """Return the loaded pair only while the run owner and database are unchanged."""
    from ..database import DATABASE_SNAPSHOT

    planner = getattr(actions, 'battle_planner', None)
    models = getattr(planner, 'models', None)
    batch = getattr(actions, 'batch', None)
    strategy = getattr(getattr(batch, 'settings', None), 'strategy', None)
    if getattr(strategy, 'use_battle_model', None) is False:
        return None, 'model_disabled'
    if models is None or getattr(models, 'problem', '') or getattr(models, 'catalog', None) is None:
        return None, 'model_unavailable'
    status = getattr(planner, 'status', None)
    database = getattr(status, 'database', None)
    if (getattr(strategy, 'use_battle_model', None) is not True
            or getattr(planner, 'actions', None) is not actions
            or getattr(batch, '_battle_support', None) is not status
            or getattr(status, 'models', None) is not models or database is None
            or DATABASE_SNAPSHOT.get() is not database
            or database.version != models.catalog.version):
        return None, 'model_binding_changed'
    return models, ''


def verified_inventory(actions, route, current):
    """Detach only complete inventory at this confirmed map node, without a new read."""
    from .battle_runtime import _counts, _roles

    models, reason = bound_models(actions)
    if models is None:
        return dict(unavailable_reason=reason)
    if (route.source != 'protocol' or route.enter_id != actions.enter_id
            or current is None or not any(point is current for point in route.nodes)):
        return dict(unavailable_reason='map_binding_changed')
    planner = actions.battle_planner
    difficulty = actions.batch.settings.difficulty
    if not valid_area(difficulty, current.area):
        return dict(unavailable_reason='area_mismatch')
    counts = _counts(actions, route, current)
    roster = _roles(actions)
    relics = planner.known_relics.union(actions.owned_relic_ids)
    if (not counts or len(roster) != counts[0] or len(relics) != counts[1]
            or actions.stack_conflicts or type(planner.used_revive) is not bool
            or any(type(r) is not int for r in relics)):
        return dict(unavailable_reason='inventory_unverified')
    # actions.team belongs to the previous fight, never to this event.
    return dict(models=models, difficulty=difficulty, owned=roster, relic_ids=tuple(sorted(relics)),
                stacks=dict(actions.stacks), gold=counts[2],
                revive_available=50002 in relics and not planner.used_revive)


def battle_inputs(actions, route, node):
    """Bind the arena event to its immediately preceding, connected node."""
    nodes = route.nodes
    i = next((i for i, value in enumerate(nodes) if value is node), None)
    if (not i or node.block_type not in (4, 5) or nodes[i - 1].area != node.area
            or node.block_id not in nodes[i - 1].next_ids):
        return dict(unavailable_reason='map_binding_changed')
    data = verified_inventory(actions, route, nodes[i - 1])
    return data if 'unavailable_reason' in data else dict(data, area=node.area)


def _unit_ids(values):
    """The account runner uses four-digit character IDs; the model uses unit IDs."""
    return [int(u) * 100 + 1 if type(u) is str and len(u) == 4 and u.isascii() and u.isdigit()
            else u for u in values]


def _quest_sample(quests, area, kind, exact):
    """Sample normal waves and cover all EX waves, unless the exact quest is known."""
    def eligible(row):
        return row['area'] == area and row['quest_type'] == kind

    if exact is not None:
        if type(exact) is not int or exact not in quests or not eligible(quests[exact]):
            return ()
        return ((quests[exact], 1),)
    rows = sorted((q for q in quests.values() if eligible(q)),
                  key=lambda q: (q['wave_total_hp'], q['quest_id']))
    if kind == 2:
        # Robot, ordinary and paired EX waves have very different outcomes
        # even at comparable HP. Cover all 12–14 real entries, not one per class.
        return tuple((q, 1) for q in rows)
    # Use the median of each fifth of the normal HP range. Weight by group
    # size, not assumed game spawn rates. There are 36 normal entries per area.
    groups = [rows[i * len(rows) // 5:(i + 1) * len(rows) // 5] for i in range(5)]
    return tuple((group[len(group) // 2], len(group)) for group in groups if group)


def _candidates(models, context, team):
    if team:
        return (team,)
    units = context['owned_unit_ids']
    if len(units) == 5:
        return (tuple(units),)
    # Borrow the two orderings from ModelPair.search. Affinity only proposes a
    # legal team; win probabilities always come from the calibrated output.
    views = models.affinities(context, units)
    candidates = []
    for i in (0, 1):
        ranked = sorted(units, key=lambda u: (-sum(v[u][i] for v in views), u))
        candidate = tuple(sorted(ranked[:5]))
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


def _predict(models, context, choices, quest):
    from .battle_search import Unavailable

    append, refresh = models.evaluate_batch(context, choices)
    scores = []
    for a, b in zip(append, refresh, strict=True):
        for result in (a, b):
            if (not 0 <= result['p_win'] <= 1
                    or not 0 <= result['win_remaining_seconds'] <= quest['limit_time']):
                raise Unavailable('invalid_model_value')
        # Use the same conservative ranking as the live selector. The two
        # feature views share weights and are not independent observations.
        scores.append((min(a['p_win'], b['p_win']),
                       min(a['win_remaining_seconds'], b['win_remaining_seconds'])))
    win, remaining = max(scores)
    return win, quest['limit_time'] - remaining


def predict_quest(models, context, team, quest):
    """Evaluate one quest inside the caller's bounded model operation."""
    return _predict(models, context, _candidates(models, context, team), quest)


def _estimate(models, context, team, samples, exact, deadline):
    from .battle_search import Unavailable

    if models.mark_stacks_for_relics(context['relic_ids']) != context['mark_stacks']:
        raise Unavailable('mark_stacks_mismatch')
    result = {}
    seen = {}
    for choice, pool in samples.items():
        signature = (choice in exact, tuple((q['quest_id'], weight) for q, weight in pool))
        if signature in seen:
            result[choice] = seen[signature]
            continue
        total = wins = seconds = 0.
        # Use the same candidate(s) throughout each combat class. Re-running
        # Tower A for every hypothetical enemy can exhaust the event budget.
        representatives = {}
        for q, _ in pool:
            representatives.setdefault(q['bucket'], []).append(q)
        candidates = {}
        for quest, weight in pool:
            if time.monotonic() >= deadline:
                raise Unavailable('model_timeout')
            bucket = quest['bucket']
            if bucket not in candidates:
                group = representatives[bucket]
                mid = group[len(group) // 2]['quest_id']
                candidates[bucket] = _candidates(models, dict(context, quest_id=mid), team)
            win, elapsed = _predict(models, dict(context, quest_id=quest['quest_id']), candidates[bucket], quest)
            total += weight
            wins += weight * win
            seconds += weight * win * elapsed
        source = 'nn_' + ('team_' if team else 'candidate_') + ('quest' if choice in exact else 'pool')
        reason = 'trained_on_difficulty_5' if context['difficulty'] != 5 else ''
        result[choice] = BattleRisk(wins / total, source, reason, len(pool),
                                    seconds / wins if wins else None)
        seen[signature] = result[choice]
    return result


def estimate_event_battles(choice_ids, *, models=None, difficulty=None, area=None, owned=(),
                           team=(), relic_ids=None, stacks=None, gold=None, revive_available=None,
                           quest_ids=None, normal_win_rate=95, extreme_win_rate=70, deadline=None,
                           unavailable_reason=''):
    """Score the eligible arena branches together, sharing one 250 ms CPU deadline.

    Caller-supplied quest IDs, when available, must already be verified for
    this choice. Never replace contradictory evidence with a catalog sample.
    The optional deadline is an absolute time.monotonic() value.
    """
    end = time.monotonic() + _BUDGET_SECONDS
    # The same event can recur in later areas. Take its class from the
    # master data and the area from this node, never from its numeric ID.
    choices = {c: 1 if BATTLES[c][0] else 2 for c in choice_ids if type(c) is int and c in BATTLES}
    if not choices:
        return {}
    rates = {1: normal_win_rate, 2: extreme_win_rate}
    if any(type(value) is not int or not 0 <= value <= 100 for value in rates.values()):
        raise ValueError('invalid_event_win_rate')

    def fallback(reason):
        return {c: BattleRisk(rates[k] / 100, 'settings', reason, 0) for c, k in choices.items()}

    if (unavailable_reason or getattr(models, 'problem', '') or getattr(models, 'catalog', None) is None
            or not callable(getattr(models, 'run_bounded', None))):
        return fallback(unavailable_reason or 'model_unavailable')
    if deadline is not None:
        if type(deadline) not in (int, float) or not math.isfinite(deadline):
            return fallback('invalid_deadline')
        end = min(end, deadline)
    if time.monotonic() >= end:
        return fallback('model_timeout')
    if not valid_area(difficulty, area):
        return fallback('area_mismatch')
    if (not isinstance(owned, (list, tuple)) or not 5 <= len(owned) <= 64
            or not isinstance(team, (list, tuple)) or len(team) not in (0, 5)
            or not isinstance(relic_ids, (list, tuple)) or len(relic_ids) > 32
            or any(type(r) is not int for r in relic_ids) or len(set(relic_ids)) != len(relic_ids)
            or not isinstance(stacks, dict) or type(gold) is not int or not 0 <= gold < 2**31
            or type(revive_available) is not bool or revive_available and 50002 not in relic_ids):
        return fallback('inventory_unverified')
    from .battle_runtime import _MARKS
    from .battle_search import Unavailable

    marks = [stacks.get(mark) for mark in _MARKS]
    if any(type(v) is not int or not 0 <= v <= 30 for v in marks):
        return fallback('inventory_unverified')
    units, team = _unit_ids(owned), tuple(_unit_ids(team))
    catalog = models.catalog
    if (any(type(u) is not int or u not in catalog.rows['units'] for u in [*units, *team])
            or len(set(units)) != len(units) or len(set(team)) != len(team) or not set(team) <= set(units)):
        return fallback('invalid_roster_or_team')
    exact = {} if quest_ids is None else quest_ids
    if (not isinstance(exact, dict)
            or any(type(k) is not int or type(v) is not int for k, v in exact.items())):
        return fallback('quest_mismatch')
    samples = {c: _quest_sample(catalog.rows['quests'], area, kind, exact.get(c))
               for c, kind in choices.items()}
    if not all(samples.values()):
        return fallback('quest_mismatch')
    context = dict(db_version=catalog.version, area=area, difficulty=difficulty,
                   owned_unit_ids=sorted(units), relic_ids=list(relic_ids), mark_stacks=marks,
                   alpha_rupee=gold, revive_available=revive_available)
    try:
        # Only detached values and the already loaded model cross this boundary.
        # Do not compare a partial NN result with the other branch's fallback.
        known = frozenset(exact)
        return models.run_bounded(lambda: _estimate(models, context, team, samples, known, end), end)
    except Unavailable as exc:
        return fallback(str(exc))
