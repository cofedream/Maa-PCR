"""Synthetic CPU-only comparison tests. No downloaded weights or running game."""
from copy import deepcopy
from itertools import combinations
from math import comb
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import battle_estimator, battle_search as search


def context(n=7):
    return dict(db_version='test', difficulty=5, area=4, quest_id=700, owned_unit_ids=list(range(1, n + 1)),
                relic_ids=[], mark_stacks=[0] * 5, alpha_rupee=0, revive_available=False)


class View:
    def __init__(self, mode):
        units = {u: dict(talent_id=u % 5 + 1, atk_type=u % 2 + 1, role_id=u % 8 + 1)
                 for u in range(1, 65)}
        self._catalog = SimpleNamespace(rows={'units': units}, version='test')
        self.checks = dict(mode=mode)
        self.batches = []

    def affinity(self, ctx, units):
        return {u: (1. / u, float(u)) for u in units}

    def evaluate_batch(self, ctx, batch):
        self.batches.append(tuple(batch))

        def prediction(team):
            # The append view likes the canonical all-low team; the refreshed one disagrees.
            p = .9 - sum(team) / 1000
            if team == (1, 2, 3, 4, 5):
                p = .99 if self.checks['mode'] == 'append' else .1
            return dict(p_win=p, p_win_epistemic_std=.1, damage_ratio=.75)
        return [prediction(t) for t in batch]


@pytest.fixture
def pair(monkeypatch):
    monkeypatch.setattr(search, 'load_views', lambda *_: (View('append'), View('refresh')))
    result = search.ModelPair()
    assert not result.problem
    return result


def choose(pair, ctx, rejected=(), effective=(), budget=256):
    return pair.search(ctx, rejected, effective, budget, time.monotonic() + 5)


@pytest.mark.parametrize('op', ['lstat', 'open'])
def test_unreadable_model_files_keep_their_own_safe_reason(tmp_path, monkeypatch, op):
    pack = tmp_path / 'feature_pack.json'
    pack.write_bytes(b'not readable')
    original = getattr(type(pack), op)

    def denied(path, *args, **kwargs):
        if path == pack:
            raise PermissionError('private account path')
        return original(path, *args, **kwargs)

    monkeypatch.setattr(type(pack), op, denied)
    pair = search.ModelPair(tmp_path, snapshot=object())
    assert pair.problem == 'model_files_unreadable'
    assert pair.catalog is None and not pair._models


def test_missing_or_edited_bundle_cannot_be_used(tmp_path):
    for data, expected in [(None, 'model_files_missing'), (b'unsafe', 'model_unverified')]:
        if data is not None:
            (tmp_path / 'local-v2.json').write_bytes(data)
        pair = search.ModelPair(tmp_path)
        assert pair.problem == expected and pair.catalog is None and pair._models == ()
        with pytest.raises(search.Unavailable, match=expected):
            choose(pair, context())


@pytest.mark.parametrize('detail,expected', [
    ('onnxruntime_unavailable', 'onnxruntime_unavailable'),
    ('golden_mismatch:field', 'model_unverified'),
    ('private path in runtime error', 'model_unavailable'),
])
def test_loading_errors_do_not_leak_input(detail, expected, monkeypatch):
    def refuse(*_):
        raise RuntimeError(detail)

    monkeypatch.setattr(search, 'load_views', refuse)
    pair = search.ModelPair()
    assert pair.problem == expected
    assert not pair._busy.locked() and not pair._models


def test_catalog_worker_receives_the_pinned_snapshot(monkeypatch):
    db = object()
    caller = threading.get_ident()
    received = []

    def loader(bundle, candidate, *, snapshot):
        received.append((bundle, candidate, snapshot, threading.get_ident()))
        return View('append'), View('refresh')

    monkeypatch.setattr(search, 'load_views', loader)
    result = search.ModelPair('bundle', snapshot=db)
    assert result.problem == '' and len(received) == 1
    assert received[0][:3] == ('bundle', None, db) and received[0][-1] != caller


@pytest.mark.parametrize('reason', ['catalog_database_mismatch', 'catalog_incompatible', 'catalog_unavailable'])
def test_snapshot_failure_keeps_no_partial_models(monkeypatch, reason):
    def refuse(*args, **kwargs):
        raise RuntimeError(reason)

    monkeypatch.setattr(search, 'load_views', refuse)
    result = search.ModelPair(snapshot=object())
    assert result.problem == reason and not result._models and result.catalog is None


@pytest.mark.parametrize('kind,quest_type', [('EX', 2), ('BOSS', 3)])
def test_single_wave_can_use_a_winning_seventh_r3_team(pair, kind, quest_type):
    from pcr_maa.labyrinth.battle_work import BattleWork, Match
    from pcr_maa.labyrinth.calculator import Trial

    class Simulator:
        def open(self):
            pass

        def compare(self, quest, ctx, teams, enhancements, guild, *, equip=False):
            self.teams = teams
            return [Trial(team, 3 if i == 6 else 0, 3, 27, 0, 0) for i, team in enumerate(teams)]

        def cancel(self):
            pass

        def close(self):
            pass

    ctx = context(8)
    pair.catalog.rows['quests'] = {700: dict(quest_id=700, quest_type=quest_type)}
    match = Match(('run', 20502), ctx, kind, 5, (11, 21, 31), 'smart_score', 1, frozenset())
    sim = Simulator()
    work = BattleWork(sim)
    try:
        work.prepare(pair, match).simulation.result(5)
        groups, report = work.decide(pair, match)
    finally:
        work.close()
    assert len(set(sim.teams)) == 10 and report['trials'] == 30
    assert report['simulation'] == 'adopted' and groups == (sim.teams[6],)


@pytest.mark.parametrize('gap,defenders', [(.01, 1), (.08, 2)])
def test_double_defender_only_when_survival_materially_better(pair, gap, defenders):
    ctx = context(6)
    for u, row in pair.catalog.rows['units'].items():
        row['role_id'] = 7 if u in (1, 2) else 1
    def evaluate(ctx, batch):
        results = [dict(p_win=.9 if {1,2} <= set(t) else .9-gap,
                        p_win_epistemic_std=.1, damage_ratio=.85) for t in batch]
        return results, deepcopy(results)
    pair.evaluate_batch = evaluate
    winner, detail = choose(pair, ctx)
    assert detail['finalists'][0] == winner
    assert len({1, 2}.intersection(winner)) == defenders
    assert detail['candidates'] == 6


def test_exhaustive_comparison_uses_weaker_view_and_avoids_same_losses(pair):
    win, detail = choose(pair, context(), effective=(1, 2, 3, 4, 5))
    assert win == (1, 2, 3, 4, 6)
    assert detail['candidates'] == detail['eligible'] == comb(7, 5)
    assert detail['exhaustive'] and detail['estimated_only']
    assert detail['rank_value'] == min(detail['append_score'], detail['refresh_score'])
    next_win, retry = choose(pair, context(), [win[::-1]])
    assert len(set(next_win) & set(win)) == 3
    assert retry['changed_from_nearest_loss'] == 2 and retry['excluded'] == 1
    assert set(retry['candidates_scored']) == set(combinations(range(1, 8), 5)) - {win}
    # A single change remains legal if there are only six members.
    new, data = choose(pair, context(6), [win])
    assert data['changed_from_nearest_loss'] == 1 and new != win
    with pytest.raises(search.Unavailable, match='no_distinct_team'):
        choose(pair, context(5), [(1, 2, 3, 4, 5)])


@pytest.mark.parametrize('n,budget', [(12, 256), (28, 1024), (64, 512)])
def test_search_scores_exact_budget_covers_every_unit_and_is_stable(pair, n, budget):
    ctx = context(n)
    denied = [(1, 2, 3, 4, 6), (1, 3, 4, 5, 7)]
    win, detail = choose(pair, ctx, denied, [1, 2, n], budget)
    assert len(win) == 5 and win not in denied
    assert detail['candidates'] == budget and detail['eligible'] == comb(n, 5) - 2
    assert not detail['exhaustive'] and detail['roster_covered'] == n
    assert len(set(detail['candidates_scored'])) == budget
    assert not set(detail['candidates_scored']).intersection(denied)
    for view in pair._models:
        assert sum(map(len, view.batches[:-1])) == budget and max(map(len, view.batches)) <= 64
        assert view.batches[-1] == (win,)
    assert pair._models[0].batches == pair._models[1].batches
    ctx['owned_unit_ids'].reverse()
    assert choose(pair, ctx, denied, [n, 2, 1], budget) == (win, detail)


@pytest.mark.parametrize('changes', [
    dict(rejected=[(1, 2, 3, 4, 5), (5, 4, 3, 2, 1)]),
    dict(rejected=[(1, 1, 2, 3, 4)]), dict(rejected=[(1, 2, 3, 4, 100)]),
    dict(effective=(999,)), dict(effective=(3, 3)), dict(ctx=context(4)), dict(ctx=context(65)), dict(ctx={}),
    dict(budget=0), dict(budget=True), dict(budget=4097),
])
def test_bad_inputs_never_reach_scoring(pair, changes):
    with pytest.raises(search.Unavailable):
        choose(pair, **{'ctx': context(), **changes})
    assert not any(v.batches for v in pair._models)


@pytest.mark.parametrize('bad', ['score', 'too_few', 'exception', 'affinity'])
def test_incomplete_or_broken_second_view_discards_first(pair, bad, monkeypatch):
    second = pair._models[1]
    original = second.evaluate_batch

    def invalid(ctx, batch):
        valid = original(ctx, batch)
        if len(second.batches) > 1:
            if bad == 'score':
                valid[-1]['p_win'] = float('nan')
            if bad == 'too_few':
                return valid[:-1]
            if bad == 'exception':
                raise ValueError('private data')
        return valid
    monkeypatch.setattr(second, 'evaluate_batch', invalid)
    if bad == 'affinity':
        monkeypatch.setattr(second, 'affinity', lambda c, us: {u: (float('nan'), 0.) for u in us})
    with pytest.raises(search.Unavailable) as err:
        choose(pair, context(16))
    assert 'private' not in str(err.value) and not pair._busy.locked()


def test_winner_must_reproduce_independently_in_both_views(pair, monkeypatch):
    second = pair._models[1]
    original = second.evaluate_batch

    def changed(ctx, batch):
        results = original(ctx, batch)
        if len(batch) == 1:
            results[0]['p_win'] -= .01
        return results

    monkeypatch.setattr(second, 'evaluate_batch', changed)
    with pytest.raises(search.Unavailable, match='prediction_readback_changed'):
        choose(pair, context())


def test_expired_or_concurrent_work_never_reuses_result(pair):
    with pytest.raises(search.Unavailable, match='model_timeout'):
        pair.run_bounded(lambda: pytest.fail('expired job ran'), time.monotonic() - 1)
    with pytest.raises(search.Unavailable, match='invalid_timeout'):
        pair.run_bounded(lambda: pytest.fail('invalid job ran'), float('nan'))
    entered, release = threading.Event(), threading.Event()

    def slow():
        entered.set()
        release.wait(3)
        return 'stale answer'

    try:
        with pytest.raises(search.Unavailable, match='model_timeout'):
            pair.run_bounded(slow, time.monotonic() + .25)
        assert entered.is_set() and pair._busy.locked()
        with pytest.raises(search.Unavailable, match='model_busy'):
            choose(pair, context())
    finally:
        release.set()
        assert pair._busy.acquire(timeout=2)
        pair._busy.release()
    assert pair.run_bounded(lambda: 'fresh', time.monotonic() + 2) == 'fresh'


def test_worker_sees_only_detached_inputs(pair, monkeypatch):
    ctx = context()
    before = deepcopy(ctx)
    rejected = [[1, 2, 3, 4, 5]]
    effective = [6, 7]

    def verify_isolation(copy, denied, preferred, *args):
        assert denied == frozenset({(1, 2, 3, 4, 5)}) and preferred == (6, 7)
        for k, v in copy.items():
            if isinstance(v, list):
                v.clear()
        return 'done'

    monkeypatch.setattr(pair, '_search', verify_isolation)
    assert choose(pair, ctx, rejected, effective) == 'done'
    assert ctx == before


def test_timeout_signals_active_native_call_and_never_reuses_its_options(pair, monkeypatch):
    entered, finished = threading.Event(), threading.Event()
    options = []

    class Options:
        def __init__(self):
            self.stop = threading.Event()
            options.append(self)

        @property
        def terminate(self):
            return self.stop.is_set()

        @terminate.setter
        def terminate(self, value):
            assert value is True
            self.stop.set()

    class Native:
        def run(self, names, inputs, opt):
            assert threading.current_thread().daemon is False
            assert not opt.terminate
            if inputs['stall']:
                entered.set()
                assert opt.stop.wait(3)
                finished.set()
            return []

    monkeypatch.setitem(sys.modules, 'onnxruntime', SimpleNamespace(RunOptions=Options))
    native = Native()

    def task():
        battle_estimator._infer(native, (), {'stall': True})
        # A late successful return must not schedule the next tower.
        return battle_estimator._infer(native, (), {'stall': False})

    with pytest.raises(search.Unavailable, match='model_timeout'):
        pair.run_bounded(task, time.monotonic() + .25)
    assert entered.is_set() and finished.wait(2) and options[0].terminate
    assert pair._busy.acquire(timeout=2)
    pair._busy.release()
    assert pair.run_bounded(lambda: battle_estimator._infer(native, (), {'stall': False}),
                            time.monotonic() + 2) == {}
    assert len(options) == 2 and not options[1].terminate


def test_failed_thread_start_releases_slot(pair, monkeypatch):
    def fail(*_):
        raise RuntimeError('sensitive')

    monkeypatch.setattr(threading.Thread, 'start', fail)
    with pytest.raises(search.Unavailable, match='model_unavailable'):
        choose(pair, context())
    assert not pair._busy.locked()
