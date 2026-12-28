"""Bounded search for three disjoint Boss teams.

R3 scores a single team against a fresh wave. The portfolio objective is an
ordering heuristic only. It does not predict carry-over damage or a joint win.
"""
from itertools import combinations, islice
import math
import random

from .battle_difficulty import boss_matches, valid_area
from .battle_search import _check_time, _require, _round_robin, _seeds, extra_tanks

_VALUES = ('damage_ratio', 'p_win', 'p_wipe', 'p_timeout', 'p_win_epistemic_std')


def _metrics(first, second, bucket):
    for row in (first, second):
        _require(row['bucket'] == bucket, 'unexpected_model_bucket')
        _require(all(math.isfinite(row[k]) and 0 <= row[k] <= 1 for k in _VALUES),
                 'invalid_model_value')
    damage = min(first['damage_ratio'], second['damage_ratio'])
    win = min(first['p_win'], second['p_win'])
    survive = 1 - max(first['p_wipe'], second['p_wipe'])
    return .70 * damage + .25 * win + .05 * survive, damage, win, survive


def _partitions(order, speed):
    # Always seed full trios even at exactly 15 members.
    for ranking in (order, speed):
        for group in range(3):
            yield tuple(ranking[group:15:3])
        for group in range(3):
            yield tuple(ranking[5 * group:5 * group + 5])
    rng = random.Random(2503)
    while True:
        ranking = order if rng.randrange(2) else speed
        pool = rng.sample(ranking[:rng.randint(15, len(ranking))], 15)
        for i in range(0, 15, 5):
            yield tuple(pool[i:i + 5])


def _swaps(trio, units):
    reserves = sorted(set(units).difference(*trio))
    for i in range(5):
        for left, right in combinations(trio, 2):
            for j in range(5):
                yield (*left[:i], *left[i + 1:], right[j])
                yield (*right[:j], *right[j + 1:], left[i])
        for uid in reserves:
            for team in trio:
                yield (*team[:i], *team[i + 1:], uid)


def _indices(mask, limit):
    while mask and limit:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit
        limit -= 1


def _search(models, context, rejected, deadline, limit=4096):
    units = sorted(context['owned_unit_ids'])
    rows = models.catalog.rows
    qid = context['quest_id']
    quest = rows['quests'].get(qid) if type(qid) is int else None
    _require(valid_area(context['difficulty'], context['area']) and boss_matches(quest, context['difficulty'])
             and quest['quest_id'] == qid and quest['area'] == context['area'], 'boss_difficulty_mismatch')
    _require(15 <= len(units) <= 64 and len(set(units)) == len(units)
             and set(units) <= rows['units'].keys(), 'need_15_to_64_units')
    affinity = models.affinities(context, units)

    def rank(i):
        return sorted(units, key=lambda u: (-sum(x[u][i] for x in affinity), u))

    order, speed = rank(0), rank(1)
    scores, outputs, crowding = {}, {}, {}
    seen = set(rejected)

    def collect(source, count):
        todo = []
        for i, team in enumerate(source):
            if i % 128 == 0:
                _check_time(deadline)
            if len(todo) >= count:
                break
            team = tuple(sorted(team))
            if team in seen:
                continue
            _require(len(team) == len(set(team)) == 5 and set(team) <= set(units), 'bad_candidate')
            seen.add(team)
            todo.append(team)
        for i in range(0, len(todo), 64):
            _check_time(deadline)
            batch = todo[i:i + 64]
            views = models.evaluate_batch(context, batch)
            for team, a, b in zip(batch, *views, strict=True):
                scores[team] = _metrics(a, b, quest['bucket'])
                crowding[team] = .02 * extra_tanks(team, rows['units'])
                outputs[team] = tuple(row[k] for row in (a, b) for k in _VALUES)

    def ranked():
        return sorted(scores, key=lambda t: (crowding[t] - scores[t][0], -scores[t][1], -scores[t][2], t))

    def lead_rank(team):
        return scores[team][2] - crowding[team], scores[team][1]

    best = None
    leads = {}
    tested = 0

    def compare():
        nonlocal best, tested
        _check_time(deadline)
        teams = ranked()
        blocked = {u: 0 for u in units}
        for i, team in enumerate(teams):
            for u in team:
                blocked[u] |= 1 << i
        compatible = []
        for team in teams:
            mask = (1 << len(teams)) - 1
            for u in team:
                mask &= ~blocked[u]
            compatible.append(mask)
        anchors = list(range(min(72, len(teams))))
        for field in (1, 2):
            anchors.extend(sorted(range(len(teams)), key=lambda i: -scores[teams[i]][field])[:12])
        for i in dict.fromkeys(anchors):
            _check_time(deadline)
            for j in _indices(compatible[i], 16):
                for k in _indices(compatible[i] & compatible[j], 5):
                    trio = teams[i], teams[j], teams[k]
                    metrics = [scores[t] for t in trio]
                    damage = [s[1] for s in metrics]
                    value = (.58 * sum(damage) / 3 + .18 * min(damage)
                             + .20 * max(s[2] for s in metrics) + .04 * min(s[3] for s in metrics)
                             - sum(crowding[t] for t in trio) / 3)
                    tested += 1
                    if best is None or value > best[0]:
                        best = value, trio
                    lead = max(trio, key=lead_rank)
                    if lead not in leads or value > leads[lead][0]:
                        leads[lead] = value, (lead, *(t for t in trio if t != lead))
        _require(best is not None, 'no_disjoint_trio')
        return best[1]

    seeds = _seeds(order, speed, rows['units'], ())
    collect(_round_robin([islice(_partitions(order, speed), limit), seeds]), int(.35 * limit))
    trio = compare()
    streams = []
    for top in [*trio, *ranked()[:5]]:
        used = set(top)
        other = next((t for t in ranked() if used.isdisjoint(t)), ())
        for skip in (used, used | set(other)):
            streams.append(_seeds([u for u in order if u not in skip], [u for u in speed if u not in skip],
                                  rows['units'], ()))
    collect(_round_robin(streams), int(.31 * limit))
    trio = compare()
    for _ in range(3):
        prior = len(scores)
        collect(_swaps(trio, units), limit - len(scores))
        if len(scores) == prior:
            break
        previous, trio = trio, compare()
        if set(previous) == set(trio) or len(scores) >= limit:
            break
    _check_time(deadline)
    final = sorted(trio, key=lead_rank, reverse=True)
    # A first-team kill pays extra only before the last area. Keep two
    # disjoint reserves even if the lead looks strong.
    ordered = sorted(leads, key=lambda t: (lead_rank(t)[0], leads[t][0]), reverse=True)
    if quest['area'] == 3 and context['difficulty'] > 1 and scores[ordered[0]][2] >= .8:
        final = list(leads[ordered[0]][1])
    alternatives = [tuple(final)] + [leads[t][1] for t in ordered if t != final[0]][:2]
    _require(len(set().union(*final)) == 15, 'invalid_final_teams')
    _require(set().union(*scores) == set(units), 'incomplete_roster_coverage')
    # Confirm the three finalists together in a new batch before touching the team page.
    for team, a, b in zip(final, *models.evaluate_batch(context, final), strict=True):
        _metrics(a, b, quest['bucket'])
        fresh = (row[k] for row in (a, b) for k in _VALUES)
        _require(all(abs(x - y) < 2e-5 for x, y in zip(outputs[team], fresh, strict=True)),
                 'prediction_readback_changed')
    return final, dict(candidates=len(scores), portfolio_comparisons=tested, excluded=len(rejected),
                       alternatives=tuple(alternatives),
                       roster_covered=len(units), estimated_only=True)


def fill_reserves(models, context, leads, rejected, deadline):
    """Fewer than 15 roles. Keep each R3 lead and rank the full reserve on the original roster."""
    context = {k: v.copy() if type(v) is list else v for k, v in context.items()}
    units = set(context['owned_unit_ids'])
    bucket = models.catalog.rows['quests'][context['quest_id']]['bucket']

    def compare():
        result = []
        tested = 0
        for lead in leads:
            left = sorted(units.difference(lead))
            lineup = [lead]
            if len(left) >= 5:
                candidates = [t for t in combinations(left, 5) if t not in rejected]
                scores = {}
                for offset in range(0, len(candidates), 64):
                    _check_time(deadline)
                    teams = candidates[offset:offset+64]
                    for team, a, b in zip(teams, *models.evaluate_batch(context, teams), strict=True):
                        scores[team] = _metrics(a, b, bucket)
                if not scores:
                    continue
                tested += len(scores)
                second = max(scores, key=scores.get)
                lineup.append(second)
                left = sorted(set(left).difference(second))
            if left:
                lineup.append(tuple(left))
            result.append(tuple(lineup))
        _require(result, 'no_distinct_team')
        return tuple(result), tested

    return models.run_bounded(compare, deadline)


def search_trio(models, context, rejected, deadline):
    """Keep the native worker detached from the UI, selection state and live roster."""
    facts = {k: v.copy() if type(v) is list else v for k, v in context.items()}
    excluded = frozenset(rejected)
    return models.run_bounded(lambda: _search(models, facts, excluded, deadline), deadline)
