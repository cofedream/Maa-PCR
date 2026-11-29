"""Screen move dispatch with SDK-shaped events and node details, without a device."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from pcr_maa import native, player_log
from pcr_maa.labyrinth import screen_map
from test_native_stop_bounds import Job, Tasker


MOVE = 'LabyScreenMapMoveOnce'
PAN = 'LabyScreenMapPanOnce'
GRAPH = dict(region=2, current=0, edges=[[0, 1]], nodes=[
    dict(id=0, kind='normal', box=[250, 200, 140, 168]),
    dict(id=1, kind='event', box=[600, 320, 140, 168]),
])


def move_events(case):
    task = dict(task_id=42 if case == 'other_task' else Job.job_id,
                entry=PAN if case == 'other_entry' else MOVE)
    reco = dict(task_id=task['task_id'], name=task['entry'], reco_id=71)
    action = dict(task_id=task['task_id'], name=task['entry'], action_id=72)
    accepted = case in ('started', 'success')
    events = [('Tasker.Task.Starting', task),
              ('Node.Recognition.Starting', reco),
              ('Node.Recognition.Succeeded' if accepted else 'Node.Recognition.Failed', reco)]
    if accepted:
        events.append(('Node.Action.Starting', action))
    if case == 'success':
        done = dict(action, action_details=dict(action, success=True, action='Click'))
        events.append(('Node.Action.Succeeded', done))
    if case != 'missing_end':
        events.append(('Tasker.Task.Succeeded' if case == 'success' else 'Tasker.Task.Failed', task))
    return [] if case == 'missing_events' else events


def completed_node(entry, raw):
    return SimpleNamespace(name=entry, completed=True, recognition=None,
                           action=SimpleNamespace(name=entry, success=True, raw_detail=raw))


@pytest.mark.parametrize('case', ['rejected', 'started', 'missing_events', 'missing_end',
                                  'other_entry', 'other_task', 'contradictory_node', 'success'])
def test_screen_move_classifies_only_correlated_guard_and_input(monkeypatch, case):
    # Run the production click-frame guard with a reachable or newly disconnected destination.
    # The SDK event stream and the completed job's node rows are separate channels.
    fresh = deepcopy(GRAPH)
    accepted = case in ('started', 'success')
    if not accepted:
        fresh['edges'].clear()
    holder = SimpleNamespace(expected=None, AnalyzeResult=SimpleNamespace,
                             anchor=SimpleNamespace(read_frame=lambda *args, **kwargs: fresh, crop_pairs=set()))
    raw = dict(action='Click', action_id=72, point=[670, 374])
    rows = []
    if case in ('success', 'contradictory_node'):
        rows.append(completed_node(MOVE if case == 'success' else 'AnotherClick', raw))
    job = Job(succeeded=case == 'success', detail=SimpleNamespace(nodes=rows))

    class MoveTasker(Tasker):
        def post_task(self, entry):
            assert entry == MOVE and holder.expected == (GRAPH, 1)
            result = screen_map._ScreenMapRecognition.analyze(
                holder, SimpleNamespace(tasker=self), SimpleNamespace(image=None, node_name=entry))
            assert (result is not None) == accepted
            if result:
                assert result.detail['node']['id'] == 1
            return super().post_task(entry)

    tasker = MoveTasker(job=job, events=move_events(case))
    monkeypatch.setattr(screen_map, '_reader', lambda port: holder)
    receipts = []
    monkeypatch.setattr(player_log, 'observe', lambda receipt, *args: receipts.append(receipt))
    port = SimpleNamespace(tasker=tasker)
    action = dict(type='move', target=1, kind='event')
    before = dict(scene='map', map=GRAPH)
    if case == 'success':
        receipt = screen_map.dispatch(port, action, before)
        assert receipt is receipts[0]
        assert receipt['nodes'][0]['action']['raw'] == raw
        assert receipt['native_evidence']['action_started'] is True
    elif case == 'rejected':
        with pytest.raises(native.NativeInputNotSent) as raised:
            screen_map.dispatch(port, action, before)
        receipt = raised.value.receipt
        assert receipt is receipts[0] and receipt['input_execution'] == 'not_sent'
        proof = receipt['native_evidence']
        assert proof['entry'] == MOVE and proof['task_id'] == receipt['task_id'] == Job.job_id
        assert proof['complete'] and proof['recognition_failed'] and not proof['action_started']
    else:
        with pytest.raises(RuntimeError, match='outcome unknown') as raised:
            screen_map.dispatch(port, action, before)
        assert not isinstance(raised.value, native.NativeInputNotSent)
        assert raised.value.receipt is receipts[0] and 'input_execution' not in receipts[0]
        if case == 'started':
            assert receipts[0]['native_evidence']['action_started'] is True
    assert tasker.posts == [MOVE] and holder.expected is None
    assert not tasker.task_sinks and not tasker.context_sinks


def test_pan_keeps_its_existing_receipt_mode(monkeypatch):
    holder = SimpleNamespace(expected=None)
    calls = []
    real_run = native.run

    def capture(tasker, entry, **options):
        calls.append((entry, options))
        return real_run(tasker, entry, **options)

    monkeypatch.setattr(screen_map, '_reader', lambda port: holder)
    monkeypatch.setattr(native, 'run', capture)
    node = completed_node(PAN, dict(action='Swipe'))
    port = SimpleNamespace(tasker=Tasker(job=Job(detail=SimpleNamespace(nodes=[node]))))
    receipt = screen_map.dispatch(port, dict(type='pan_map'), dict(scene='map', map=GRAPH))
    assert len(calls) == 1
    entry, options = calls[0]
    assert entry == PAN and options['reset_hits'] == (PAN,)
    assert options.get('require_input', False) is False
    assert port.tasker.posts == [PAN] and receipt['nodes'][0]['action']['raw']['action'] == 'Swipe'
    assert holder.expected is None
