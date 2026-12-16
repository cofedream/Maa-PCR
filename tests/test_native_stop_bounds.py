"""Offline native stop and input-classification regressions; no controller."""
from types import SimpleNamespace

import pytest

from pcr_maa import native
from pcr_maa.context_backend import ContextTasker


class Clock:
    def __init__(self):
        self.now = 0
    def monotonic(self):
        return self.now
    def sleep(self, seconds):
        self.now += seconds


class Job:
    job_id = 41
    def __init__(self, *, done=True, succeeded=True, detail=None, failure=None):
        self._done, self.succeeded, self.detail, self.failure = done, succeeded, detail, failure
    @property
    def done(self):
        if self.failure:
            failure, self.failure = self.failure, None
            raise failure
        return self._done
    def wait(self):
        pytest.fail('unbounded SDK wait called')
    def get(self):
        return self.detail


class Tasker:
    inited = True
    stopping = False
    def __init__(self, *, job=None, stop_job=None, events=()):
        self.running = False
        self.job = job or Job(detail=SimpleNamespace(nodes=[]))
        self.stop_job = stop_job or Job()
        self.events = events
        self.posts, self.stops, self.task_sinks, self.context_sinks = [], 0, {}, {}
    def post_task(self, entry):
        self.posts.append(entry)
        self.running = not self.job._done
        for msg, detail in self.events:
            sinks = self.task_sinks if msg.startswith('Tasker.') else self.context_sinks
            for sink in list(sinks.values()):
                sink._on_raw_notification(None, msg, detail)
        return self.job
    def post_stop(self):
        self.stops += 1
        if self.stop_job._done and self.stop_job.succeeded:
            self.running = False
        return self.stop_job
    def add_sink(self, sink):
        self.task_sinks[1] = sink
        return 1
    def remove_sink(self, sid):
        del self.task_sinks[sid]
    def add_context_sink(self, sink):
        self.context_sinks[2] = sink
        return 2
    def remove_context_sink(self, sid):
        del self.context_sinks[sid]


@pytest.fixture(autouse=True)
def isolated(monkeypatch, request):
    # Preserve the process's real quarantine; fake owners live only in this test.
    monkeypatch.setattr(native, '_BLOCKED_TASKERS', [])
    clock = Clock()
    if not request.node.name.startswith('test_sdk_'):
        monkeypatch.setattr(native.time, 'monotonic', clock.monotonic)
        monkeypatch.setattr(native.time, 'sleep', clock.sleep)
        monkeypatch.setattr(native, '_STOP_SLEEP', clock.sleep)
    token = native.RUN_DEADLINE.set(float('inf'))
    yield clock
    native.RUN_DEADLINE.reset(token)


def test_controller_poll_respects_sub_interval_deadline(isolated):
    with pytest.raises(TimeoutError):
        native.wait_job(Job(done=False), seconds=.007)
    assert isolated.now == pytest.approx(.007)


def test_terminal_event_is_only_a_hint_until_the_job_finishes(monkeypatch, isolated):
    events = [(f'Tasker.Task.{status}', dict(task_id=41, entry='probe'))
              for status in ('Starting', 'Succeeded')]
    job = Job(done=False, detail=SimpleNamespace(nodes=[]))
    tasker = Tasker(job=job, events=events)
    monkeypatch.setattr(native, 'Tasker', Tasker)
    def publish_result(delay):
        assert 0 < delay <= .002
        isolated.sleep(delay)
        job._done = True
        tasker.running = False
    monkeypatch.setattr(native.time, 'sleep', publish_result)
    assert native.run(tasker, 'probe')['native_ok']
    assert tasker.posts == ['probe'] and 0 < isolated.now < .05
    assert not tasker.task_sinks and not tasker.context_sinks


def test_failed_proof_registration_removes_first_sink_before_dispatch(monkeypatch):
    tasker = Tasker()
    monkeypatch.setattr(native, 'Tasker', Tasker)
    tasker.add_context_sink = lambda sink: None
    with pytest.raises(RuntimeError, match='proof unavailable before dispatch'):
        native.run(tasker, 'probe')
    assert not tasker.posts and not tasker.task_sinks and not tasker.context_sinks


@pytest.mark.parametrize('intent', ['read', 'required', 'reset'])
def test_stop_at_job_end_never_confirms_or_redispatches(monkeypatch, isolated, intent):
    tasker = Tasker()
    monkeypatch.setattr(native, 'Tasker', Tasker)
    dispatch = tasker.post_task
    def cancel(entry):
        job = dispatch(entry)
        tasker.stopping = True
        return job
    def settle(seconds):
        isolated.sleep(seconds)
        tasker.stopping = False
    tasker.post_task = cancel
    tasker.job.get = lambda: pytest.fail('no lazy SDK lookup while stopping')
    monkeypatch.setattr(native, '_STOP_SLEEP', settle)
    if intent == 'read':
        receipt = native.run(tasker, 'probe')
    else:
        with pytest.raises(RuntimeError, match='outcome unknown') as error:
            native.run(tasker, 'probe', require_input=intent == 'required',
                       reset_hits=('probe',) if intent == 'reset' else ())
        assert not isinstance(error.value, native.NativeInputNotSent)
        receipt = error.value.receipt
    assert not receipt['native_ok'] and not receipt['nodes']
    assert receipt['input_execution'] == 'unknown' and not receipt['native_evidence']['complete']
    with pytest.raises(RuntimeError, match='blocked'):
        native.run(tasker, 'probe')
    assert tasker.posts == ['probe'] and tasker.stops == 0
    assert not tasker.task_sinks and not tasker.context_sinks


def test_unfinished_stop_at_receipt_is_quarantined(monkeypatch, isolated):
    tasker = Tasker()
    monkeypatch.setattr(native, 'Tasker', Tasker)
    def delayed_stop(*args, **kwargs):
        tasker.stopping = tasker.running = True
        kwargs['check']()
        pytest.fail('a cancelled receipt cannot continue')
    monkeypatch.setattr(native, '_receipt', delayed_stop)
    with pytest.raises(RuntimeError, match='outcome unknown'):
        native.run(tasker, 'probe')
    assert native.tasker_blocked(tasker) and 0 < isolated.now <= .3
    assert tasker.posts == ['probe'] and not tasker.task_sinks and not tasker.context_sinks


def test_interruption_in_stop_drain_retains_owner(monkeypatch):
    tasker = Tasker()
    monkeypatch.setattr(native, 'Tasker', Tasker)
    def stop(*args, **kwargs):
        tasker.stopping = True
        kwargs['check']()
    def interrupt(seconds):
        raise KeyboardInterrupt
    monkeypatch.setattr(native, '_receipt', stop)
    monkeypatch.setattr(native, '_STOP_SLEEP', interrupt)
    with pytest.raises(KeyboardInterrupt):
        native.run(tasker, 'probe')
    assert native.tasker_blocked(tasker) and tasker.posts == ['probe'] and tasker.stops == 0
    assert not tasker.task_sinks and not tasker.context_sinks


def test_callback_failure_stops_owner_even_when_native_job_succeeds():
    tasker = Tasker()
    post = tasker.post_task
    def callback_failure(entry):
        tasker._pcr_debug_restore_failed = True
        return post(entry)
    tasker.post_task = callback_failure
    with pytest.raises(RuntimeError, match='outcome unknown') as error:
        native.run(tasker, 'probe')
    assert error.value.native_stop['idle'] and tasker.stops == 1
    with pytest.raises(RuntimeError, match='blocked'):
        native.run(tasker, 'probe')
    assert tasker.posts == ['probe'] and not tasker.task_sinks and not tasker.context_sinks


def test_native_timeout_stop_never_finishes_is_bounded_and_not_reused(isolated):
    tasker = Tasker(job=Job(done=False), stop_job=Job(done=False))
    token = native.RUN_DEADLINE.set(.1)
    try:
        with pytest.raises(RuntimeError, match='Native task exceeded') as caught:
            native.run(tasker, 'Consumer')
    finally:
        native.RUN_DEADLINE.reset(token)
    assert .1 <= isolated.now <= 5.2
    assert caught.value.native_stop['stop_completed'] is False
    assert 'TimeoutError' in caught.value.native_stop['error']
    assert native.tasker_blocked(tasker)
    with pytest.raises(RuntimeError, match='blocked'):
        native.run(tasker, 'Consumer')
    assert native.stop_tasker(tasker) == caught.value.native_stop
    assert tasker.posts == ['Consumer'] and tasker.stops == 1
    assert not tasker.task_sinks and not tasker.context_sinks
    with ContextTasker(SimpleNamespace(tasker=tasker)) as facade:
        with pytest.raises(RuntimeError, match='blocked'):
            native.run(facade, 'Consumer')
    assert tasker.posts == ['Consumer']


def test_quarantined_owner_blocks_live_handle_proxy(isolated):
    tasker = Tasker(job=Job(done=False), stop_job=Job(done=False))
    tasker._handle = 81234
    native.stop_tasker(tasker, seconds=.1)
    proxy = SimpleNamespace(_handle=81234, inited=True, running=True, stopping=False)
    assert native.tasker_blocked(proxy)
    assert any(owner is tasker for owner in native._BLOCKED_TASKERS)
    with ContextTasker(SimpleNamespace(tasker=proxy,
            run_task=lambda _: pytest.fail('quarantined Context reused'))) as facade:
        with pytest.raises(RuntimeError, match='blocked'):
            native.run(facade, 'Consumer')


@pytest.mark.parametrize('stop_failure', [None, RuntimeError('stop status broken'), KeyboardInterrupt('stop interrupted')])
def test_keyboard_interrupt_preserved_with_stop_evidence(stop_failure):
    interrupt = KeyboardInterrupt('primary interruption')
    tasker = Tasker(job=Job(done=False, failure=interrupt),
                    stop_job=Job(done=stop_failure is None, failure=stop_failure))
    with pytest.raises(KeyboardInterrupt) as caught:
        native.run(tasker, 'Consumer')
    assert caught.value is interrupt
    assert tasker.posts == ['Consumer'] and tasker.stops == 1
    assert caught.value.native_stop['idle'] is (stop_failure is None)
    assert native.tasker_blocked(tasker) is (stop_failure is not None)
    if stop_failure:
        assert type(stop_failure).__name__ in caught.value.native_stop['error']


def test_normal_completion_never_posts_stop():
    tasker = Tasker()
    receipt = native.run(tasker, 'Read')
    assert receipt['native_ok'] and tasker.posts == ['Read'] and tasker.stops == 0
    assert not native.tasker_blocked(tasker)


def test_stop_success_requires_idle_and_failed_stop_quarantines():
    tasker = Tasker(stop_job=Job(succeeded=False))
    tasker.running = True
    evidence = native.stop_tasker(tasker)
    assert evidence['stop_completed'] and not evidence['idle'] and native.tasker_blocked(tasker)
    assert tasker.stops == 1


def test_stop_post_exception_keeps_original_error(monkeypatch):
    tasker = Tasker(job=Job(done=False, failure=ValueError('primary job failure')))
    def broken_stop():
        tasker.stops += 1
        raise RuntimeError('stop request failed')
    monkeypatch.setattr(tasker, 'post_stop', broken_stop)
    with pytest.raises(ValueError, match='primary job failure') as caught:
        native.run(tasker, 'Consumer')
    assert 'stop request failed' in caught.value.native_stop['error']
    assert native.tasker_blocked(tasker) and tasker.stops == 1


def test_context_stop_only_posts_once_and_blocks():
    owner = Tasker(stop_job=Job(done=False))
    with ContextTasker(SimpleNamespace(tasker=owner)) as facade:
        evidence = native.stop_tasker(facade)
        assert evidence == dict(requested=True, stop_completed=False, idle=False)
        native.stop_tasker(facade)
        assert owner.stops == 1
        with pytest.raises(RuntimeError, match='blocked'):
            native.run(facade, 'Consumer')


def test_pre_dispatch_deadline_proves_not_sent():
    tasker = Tasker()
    token = native.RUN_DEADLINE.set(0)
    try:
        with pytest.raises(RuntimeError, match='before task input') as caught:
            native.run(tasker, 'Consumer')
    finally:
        native.RUN_DEADLINE.reset(token)
    assert not isinstance(caught.value, native.NativeInputNotSent)
    assert caught.value.receipt['input_execution'] == 'not_sent'
    assert caught.value.receipt['native_evidence']['source'] == 'pre_dispatch'
    assert not tasker.posts and not tasker.stops


def events(*, action=None, finish=True, unpaired=False):
    yield 'Tasker.Task.Starting', dict(task_id=41, entry='Consumer')
    if not unpaired:
        yield 'Node.Recognition.Starting', dict(task_id=41, reco_id=3, name='Guard')
    yield 'Node.Recognition.Failed', dict(task_id=41, reco_id=3, name='Guard')
    if action:
        name, kind = action
        yield 'Node.Action.Starting', dict(task_id=41, action_id=4, name=name)
        yield 'Node.Action.Succeeded', dict(task_id=41, action_id=4, name=name,
            action_details=dict(action_id=4, name=name, action=kind, success=True))
    if finish:
        yield 'Tasker.Task.Succeeded', dict(task_id=41, entry='Consumer')


def receipt_for(*, action=None, finish=True, unpaired=False):
    nodes = []
    if action:
        name, kind = action
        nodes.append(SimpleNamespace(name=name, completed=True, recognition=None,
            action=SimpleNamespace(name=name, success=True, raw_detail=dict(action=kind))))
    tasker = Tasker(job=Job(detail=SimpleNamespace(nodes=nodes)),
                    events=list(events(action=action, finish=finish, unpaired=unpaired)))
    return native.run(tasker, 'Consumer')


@pytest.mark.parametrize('action', [None, ('GuardStop', 'StopTask'), ('Entry', 'DoNothing')])
def test_failed_guard_with_complete_native_events_is_not_sent(action):
    receipt = receipt_for(action=action)
    with pytest.raises(native.NativeInputNotSent) as caught:
        native.require_native_input(receipt, ('ConsumerClick',))
    assert caught.value.receipt is receipt and receipt['input_execution'] == 'not_sent'
    assert receipt['native_evidence']['complete'] and not receipt['native_evidence']['action_started']
    assert receipt['native_evidence'].get('stop_action') == ('GuardStop' if action == ('GuardStop', 'StopTask') else None)


@pytest.mark.parametrize('variant', ['no_events', 'unfinished', 'unpaired', 'partial_input', 'unknown_action'])
def test_missing_or_partial_proof_remains_unknown(variant):
    if variant == 'no_events':
        receipt = native.run(Tasker(), 'Consumer')
    else:
        receipt = receipt_for(finish=variant != 'unfinished', unpaired=variant == 'unpaired',
            action=('OtherClick', 'Click') if variant == 'partial_input'
            else ('UnknownCustom', 'Custom') if variant == 'unknown_action' else None)
    with pytest.raises(RuntimeError, match='outcome unknown') as caught:
        native.require_native_input(receipt, ('ConsumerClick',))
    assert not isinstance(caught.value, native.NativeInputNotSent)
    assert caught.value.receipt is receipt and receipt.get('input_execution') != 'not_sent'


def test_intended_input_returns_receipt():
    receipt = receipt_for(action=('ConsumerClick', 'Click'))
    assert native.require_native_input(receipt, ('ConsumerClick',)) is receipt


@pytest.mark.parametrize('source', ['rejected', 'missing', 'partial', 'click_started', 'other_entry', 'other_task'])
def test_screen_guard_uses_paired_events_even_with_a_timing_collector(source):
    raw = list(events(action=('OtherClick', 'Click') if source == 'click_started' else None,
                      finish=source != 'partial'))
    if source == 'other_entry':
        raw = [(msg, dict(detail, entry='PriorGuard') if 'entry' in detail else detail) for msg, detail in raw]
    if source == 'other_task':
        raw = [(msg, dict(detail, task_id=32)) for msg, detail in raw]
    tasker = Tasker(job=Job(succeeded=False, detail=SimpleNamespace(nodes=[])),
                    events=() if source == 'missing' else raw)
    # This independently maintained legacy counter says "no input" in every
    # case, including when the correlated SDK callbacks recorded a click.
    tasker._labyrinth_input_evidence = {41: dict(entry='Consumer', started=True, finished=True,
        failed=True, recognition_failed=True, action_started=False)}
    with pytest.raises(RuntimeError) as caught:
        native.run(tasker, 'Consumer', reset_hits=('Consumer',), require_input=True)
    assert tasker.posts == ['Consumer']
    receipt = caught.value.receipt
    assert receipt['native_evidence']['source'] == 'native_task_events'
    if source == 'rejected':
        assert isinstance(caught.value, native.NativeInputNotSent)
        assert receipt['input_execution'] == 'not_sent' and receipt['native_evidence']['task_id'] == 41
    else:
        assert not isinstance(caught.value, native.NativeInputNotSent)
        assert 'input_execution' not in receipt


def test_legacy_timing_result_is_preserved_for_callers_that_do_not_opt_in():
    tasker = Tasker(job=Job(succeeded=False, detail=SimpleNamespace(nodes=[])))
    legacy = dict(entry='Consumer', started=True, finished=True, failed=True,
                  recognition_failed=True, action_started=False)
    tasker._labyrinth_input_evidence = {41: legacy}
    with pytest.raises(native.NativeInputNotSent) as caught:
        native.run(tasker, 'Consumer', reset_hits=('Consumer',))
    assert caught.value.receipt['native_evidence'] == legacy


def test_sdk_task_and_guard_stop_proof(tmp_path):
    # A native SavedImages controller verifies notification details, offline only.
    import json
    import numpy as np
    from maa.resource import Resource
    from maa.tasker import Tasker as NativeTasker
    from maa.define import LoggingLevelEnum
    from pcr_maa.replay import SavedImages
    NativeTasker.set_log_dir(tmp_path / 'maa')
    NativeTasker.set_stdout_level(LoggingLevelEnum.Off)
    bundle = tmp_path / 'bundle'
    (bundle / 'pipeline').mkdir(parents=True)
    pipeline = {
        'Consumer': {'next': ['RejectedInput'], 'on_error': ['GuardStop'], 'timeout': 1, 'post_delay': 0},
        'RejectedInput': {'recognition': 'ColorMatch', 'roi': [0,0,1,1],
                          'lower': [255,255,255], 'upper': [255,255,255],
                          'action': 'Click', 'target': [10,10,1,1], 'timeout': 1, 'post_delay': 0},
        'GuardStop': {'action': 'StopTask', 'post_delay': 0},
    }
    (bundle / 'pipeline/test.json').write_text(json.dumps(pipeline), encoding='utf-8')
    resource = Resource()
    assert resource.post_bundle(bundle).wait().succeeded
    controller = SavedImages([[np.zeros((720,1280,3), dtype=np.uint8)]])
    tasker = native.bind(resource, controller)
    receipt = native.run(tasker, 'Consumer')
    assert not controller.clicks and not controller.swipes
    assert not tasker.running
    assert receipt['native_evidence']['stop_action'] == 'GuardStop'
    with pytest.raises(native.NativeInputNotSent):
        native.require_native_input(receipt, ('RejectedInput',))
