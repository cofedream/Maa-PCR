"""Bounded CPU comparison of five-person teams using the two CN feature views.

All work here receives detached game facts. No worker may use a controller,
write a ledger, or publish a decision. A caller alone can adopt the result.
"""
from __future__ import annotations

from collections import deque
from itertools import combinations
from math import comb, isfinite
import queue
import threading
import time

from .battle_estimator import InferenceAttempt
from .battle_inference import CONTEXT_FIELDS, load_views


class Unavailable(Exception):
    """Only bounded reason codes leave the selector."""


def _require(ok, code):
    if not ok:
        raise Unavailable(code)


def _canonical(group):
    return tuple(sorted(group))


def _round_robin(streams):
    pending = deque(iter(items) for items in streams)
    while pending:
        current = pending.popleft()
        item = next(current, None)
        if item is not None:
            yield item
            pending.append(current)


def _seeds(order, speed, rows, effective):
    # No hard lock. Every role, including ones outside a rule-based shortlist, gets a trial.
    for x in order:
        yield (x, *[u for u in order if u != x][:4])
    for ranking in (order, speed):
        for i in range(len(ranking)):
            yield tuple((ranking[i:] + ranking[:i])[:5])
        for field, values in (('talent_id', range(1, 6)), ('atk_type', (1, 2)),
                              ('role_id', range(1, 9))):
            for v in values:
                group = [u for u in ranking if rows[u][field] == v]
                if group:
                    yield tuple((group + [u for u in ranking if u not in group])[:5])
    for u in sorted(effective):
        yield (u, *[v for v in speed if u != v][:4])
    yield from combinations(order[:10], 5)


def _swaps(seed, order, count):
    active = set(seed)
    choices = [u for u in order if u not in active]
    for incoming in combinations(choices, count):
        for outgoing in combinations(seed, count):
            yield tuple(active.difference(outgoing).union(incoming))


def extra_tanks(team, units):
    # CN role 7 is a defender, even when the character also buffs or debuffs.
    return max(0, sum(units.get(u, {}).get('role_id') == 7 for u in team) - 1)


def _dual_score(a, b):
    # Both views share the same weights. This is an ordering key, never a confidence interval.
    return (min(a['p_win'], b['p_win']), -max(a['p_win_epistemic_std'], b['p_win_epistemic_std']),
            min(a['damage_ratio'], b['damage_ratio']))


def _check_time(deadline):
    _require(time.monotonic() < deadline, 'model_timeout')


def _safe_error(exc):
    if isinstance(exc, Unavailable):
        code = str(exc)
        if code.isascii() and 0 < len(code) <= 64 and code.replace('_', '').replace(':', '').isalnum():
            return code
        return 'model_unavailable'
    text = str(exc)
    if text.startswith(('wrong_digest:', 'golden_mismatch:', 'golden_tensor_set_mismatch')):
        return 'model_unverified'
    if text.startswith('missing_regular_file:'):
        return 'model_files_missing'
    if text.startswith('unreadable_file:') or isinstance(exc, PermissionError):
        return 'model_files_unreadable'
    allowed = {'mark_stacks_mismatch', 'duplicate_relic', 'unknown_relic', 'revive_without_relic',
               'unknown_quest', 'quest_context_mismatch', 'database_version_mismatch',
               'unsupported_training_difficulty', 'nonfinite_model_output', 'invalid_model_value',
               'onnx_run_failed', 'invalid_roster_or_team', 'invalid:alpha_rupee', 'invalid:mark_stacks',
               'invalid:relic_ids', 'invalid:revive_available', 'invalid:owned_unit_ids',
               'onnxruntime_unavailable', 'onnx_session_load_failed', 'invalid_model_shape',
               'model_unverified', 'incompatible_feature_pack', 'invalid_bundle_path',
               'onnx_telemetry_disable_failed', 'model_timeout', 'catalog_database_mismatch',
               'catalog_incompatible', 'catalog_unavailable'}
    return text if text in allowed else 'model_unavailable'


def _bounded(lock, function, deadline):
    """A timeout abandons the result. Keep the slot until native execution has actually returned."""
    _require(type(deadline) in (int, float) and isfinite(deadline), 'invalid_timeout')
    _check_time(deadline)
    answer = queue.Queue(maxsize=1)
    attempt = InferenceAttempt()

    def run():
        try:
            _check_time(deadline)
            result = attempt.run(function)
        except Exception as exc:
            result = Unavailable(_safe_error(exc))
        finally:
            lock.release()
        answer.put(result)

    _require(lock.acquire(blocking=False), 'model_busy')
    try:
        # CPU sessions must finish unwinding before interpreter teardown.
        threading.Thread(target=run, name='labyrinth-battle-model', daemon=False).start()
    except Exception:
        lock.release()
        raise Unavailable('model_unavailable') from None
    try:
        result = answer.get(timeout=max(0., deadline - time.monotonic()))
    except queue.Empty:
        attempt.cancel()
        raise Unavailable('model_timeout') from None
    except BaseException:
        attempt.cancel()
        raise
    _check_time(deadline)
    if isinstance(result, Unavailable):
        raise result
    return result


class ModelPair:
    """One validated session pair for the run. A failed load leaves no usable partial model."""

    def __init__(self, bundle_dir=None, candidate_path=None, *, snapshot=None, pin=None):
        self.problem = 'model_unavailable'
        self.catalog = None
        self.checks = {}
        self._models = ()
        self._busy = threading.Lock()
        try:
            # The inference worker does not inherit the account owner's context.
            # Keep the exact verified snapshot even if a new database arrives.
            options = {} if snapshot is None else dict(snapshot=snapshot)
            if pin is not None:
                options['pin'] = pin
            models = _bounded(self._busy, lambda: load_views(bundle_dir, candidate_path, **options),
                              time.monotonic() + 12)
            self.catalog = models[0]._catalog
            self.checks = models[0].checks
            self._models = models
            self.problem = ''
        except Exception as exc:
            self.problem = _safe_error(exc)

    def run_bounded(self, function, deadline):
        """Run a pure CPU scoring operation exclusively on this pair."""
        _require(not self.problem, self.problem)
        return _bounded(self._busy, function, deadline)

    def mark_stacks_for_relics(self, relic_ids):
        _require(not self.problem, self.problem)
        return self._models[0].mark_stacks_for_relics(relic_ids)

    def calibration_rows(self, bucket):
        _require(not self.problem, self.problem)
        fit = self._models[0]._model._calibration['buckets'].get(bucket)
        return fit.get('count') if fit else None

    def _affinity(self, adapter, context, units):
        values = adapter.affinity(context, units)
        _require(all(isfinite(v) for pair in values.values() for v in pair), 'nonfinite_model_output')
        return values

    def affinities(self, context, units):
        _require(not self.problem, self.problem)
        _require(list(units) == sorted(context['owned_unit_ids']), 'invalid_roster_or_team')
        return [self._affinity(m, context, units) for m in self._models]

    def evaluate_batch(self, context, batch):
        _require(not self.problem, self.problem)
        both = tuple(m.evaluate_batch(context, batch) for m in self._models)
        _require(len(both) == 2 and all(len(scores) == len(batch) for scores in both), 'bad_candidate_count')
        return both

    def search(self, context, rejected, effective, budget, deadline):
        """Score the whole budget or reject the search. A late worker sees only its own copies."""
        _require(type(budget) is int and 1 <= budget <= 4096, 'invalid_search_limits')
        _require(type(context) is dict and context.keys() == CONTEXT_FIELDS, 'incomplete_context')
        inputs = {k: v.copy() if type(v) is list else v for k, v in context.items()}
        units = inputs['owned_unit_ids']
        _require(type(units) is list and 5 <= len(units) <= 64 and all(type(u) is int for u in units)
                 and len(set(units)) == len(units), 'invalid_roster_or_team')
        _require(type(rejected) in (list, tuple, set, frozenset) and len(rejected) <= 128
                 and all(type(t) in (list, tuple) and len(t) == 5 and all(type(u) is int for u in t)
                         and len(set(t)) == 5 and set(t) <= set(units) for t in rejected), 'bad_defeat_history')
        excluded = frozenset(_canonical(t) for t in rejected)
        _require(len(excluded) == len(rejected), 'bad_defeat_history')
        _require(type(effective) in (list, tuple, set, frozenset) and len(effective) <= len(units)
                 and all(type(u) is int for u in effective) and len(set(effective)) == len(effective)
                 and set(effective) <= set(units),
                 'invalid_effective_units')
        favored = tuple(effective)
        return self.run_bounded(lambda: self._search(inputs, excluded, favored, budget, deadline), deadline)

    def _search(self, context, rejected, effective, budget, deadline):
        _check_time(deadline)
        units = sorted(context['owned_unit_ids'])
        quest_type = self.catalog.rows.get('quests', {}).get(context['quest_id'], {}).get('quest_type')
        total = comb(len(units), 5)
        legal = total - len(rejected)
        _require(legal > 0, 'no_distinct_team')
        maximum = min(budget, legal)
        losses = [set(t) for t in rejected]
        scores = {}
        seen = set(rejected)

        def priority(t):
            # If candidates exist, avoid retries with only one change from a previous loss.
            diversity = min((5 - len(previous.intersection(t)) for previous in losses), default=5)
            return (min(diversity, 2), *_dual_score(*scores[t]), tuple(-u for u in t))

        def collect(source, n):
            picked = []
            for i, raw in enumerate(source):
                if not i % 128:
                    _check_time(deadline)
                t = _canonical(raw)
                if t in seen:
                    continue
                _require(len(t) == len(set(t)) == 5 and set(t) <= set(units), 'bad_candidate')
                seen.add(t)
                picked.append(t)
                if len(picked) == n:
                    break
            for offset in range(0, len(picked), 64):
                batch = picked[offset:offset + 64]
                _check_time(deadline)
                both = self.evaluate_batch(context, batch)
                for t, x, y in zip(batch, *both, strict=True):
                    _require(all(isfinite(s[k]) and 0 <= s[k] <= 1 for s in (x, y)
                                 for k in ('p_win', 'p_win_epistemic_std', 'damage_ratio')), 'invalid_model_value')
                    scores[t] = (x, y)

        if legal <= budget:
            collect(combinations(units, 5), legal)
        else:
            anchors = self.affinities(context, units)

            def ordered(i):
                return sorted(units, key=lambda u: (-sum(x[u][i] for x in anchors), u))
            order, speed = ordered(0), ordered(1)
            # The effective filter only seeded one fast team per visible unit.
            # With a known opponent, seed every joined unit without scrolling the UI.
            anchors_for_speed = units if not effective and quest_type in (2, 3) else effective
            collect(_seeds(order, speed, self.catalog.rows['units'], anchors_for_speed), min(maximum, max(192, budget // 4)))
            for step in range(2):
                left = maximum - len(scores)
                if not left:
                    break
                ranked = sorted(scores, key=priority, reverse=True)
                beam = ranked[:4]
                for team in ranked[4:]:
                    if all(len(set(team).intersection(old)) <= 3 for old in beam):
                        beam.append(team)
                    if len(beam) >= 8:
                        break
                streams = [_swaps(t, order, n) for t in beam for n in (1, 2)]
                collect(_round_robin(streams), max(1, left // (2 - step)))
            if len(scores) < maximum:
                collect(combinations(order, 5), maximum - len(scores))
        _check_time(deadline)
        _require(bool(scores) and len(scores) == maximum, 'incomplete_search')
        covered = len(set().union(*scores))
        _require(maximum == legal or covered == len(units), 'incomplete_roster_coverage')
        winner = max(scores, key=priority)
        roster = self.catalog.rows['units']
        # Preserve a materially higher survival estimate and retry diversity.
        # Within two percentage points, free the second tank slot for damage.
        floor = priority(winner)[1] - .02
        diversity = priority(winner)[0]
        balanced = [t for t in scores if not extra_tanks(t, roster)
                    and min(x['p_win'] for x in scores[t]) >= floor
                    and (not losses or priority(t)[0] == diversity)]
        if extra_tanks(winner, roster) and balanced:
            winner = max(balanced, key=priority)
        a, b = scores[winner]
        # A batched candidate may have occupied non-leading roster slots. Confirm
        # it independently with the same candidate-first layout as the golden data.
        _check_time(deadline)
        for previous, fresh in zip((a, b), self.evaluate_batch(context, [winner]), strict=True):
            _require(all(abs(previous[k] - fresh[0][k]) < 1e-4
                         for k in ('p_win', 'p_win_epistemic_std', 'damage_ratio')),
                     'prediction_readback_changed')
        _check_time(deadline)
        # One calculator batch holds 32 trials. EX and Boss have one known
        # wave (10 teams x 3 seeds), ordinary battles use three (3 x 3 x 3).
        limit = 10 if quest_type in (2, 3) else 3
        ordered_teams = sorted(scores, key=priority, reverse=True)
        finalists = list(dict.fromkeys([winner, *ordered_teams[:limit]]))[:limit]
        if quest_type == 1:
            # Give a fast ordinary team a place in the simulation, as long
            # as both estimates are close to the strongest team's odds.
            floor = min(.95, min(a['p_win'], b['p_win']))
            safe = [t for t in (balanced or scores) if min(v['p_win'] for v in scores[t]) >= floor]
            fastest = max(safe or [winner], key=lambda t: min(v['win_remaining_seconds'] for v in scores[t]))
            if fastest not in finalists:
                finalists[-1] = fastest
        return winner, dict(
            candidates=len(scores), eligible=legal, excluded=len(rejected), exhaustive=len(scores) == legal,
            roster_covered=covered,
            changed_from_nearest_loss=min((5 - len(x.intersection(winner)) for x in losses), default=None),
            rank_value=min(a['p_win'], b['p_win']), append_score=a['p_win'], refresh_score=b['p_win'],
            estimated_only=True, candidates_scored=tuple(scores),
            finalists=tuple(finalists),
        )
