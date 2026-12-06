from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_unissued_move_trace as archive


SOURCE = '1' * 64
OWNER = 'b' * 32
BINDING = {'server': 'cn', 'device': '127.0.0.1:5555', 'account_id': 42}
MAP, MOVE = 'LabyScreenMapRead', 'LabyScreenMapMoveOnce'
DEVICE = {'uuid': '1270015555', 'hash': 'controller'}
PROCESS = b'[Px17][Tx8] '
STOP = b'[Px17][Tx9] '


def _event(event, **payload):
    return (PROCESS + b'[MaaNS::EventDispatcher::notify] !!!OnEventNotify!!! [handle=true] [msg='
            + event.encode() + b'] [details=' + json.dumps(payload, separators=(',', ':')).encode() + b']')


def _capture():
    start = dict(id=0, active=False, kind='battle', box=[11, 22, 33, 44])
    target = dict(id=3, active=True, kind='link', box=[54, 65, 76, 87])
    other = dict(id=4, active=True, kind='event', box=[54, 110, 76, 87])
    graph = dict(frame_sha256=SOURCE, region=2, current=0, edges=[[0, 3], [0, 4]],
                 gold=800, unit_count=17, relic_count=4, nodes=[start, target, other])
    seen = dict(scene='map', handler='map', frame=SOURCE, region=2, map_read_id=101,
                choices=[3, 4], map=deepcopy(graph))
    seen['map']['nodes'][1]['block_id'] = None
    pending = dict(id='c'*32, action={'type': 'move', 'target': 3, 'kind': 'link'}, before=seen)
    store = SimpleNamespace(binding=BINDING, pending=pending, run_id='a'*32)
    log = [
        PROCESS + b'[args_=["-s","127.0.0.1:5555","shell","cat"]]',
        _event('Node.PipelineNode.Succeeded', task_id=101, name=MAP,
               action_details={'action': 'DoNothing', 'success': True},
               reco_details={'name': MAP, 'detail': {'best': {'detail': graph}}}),
        _event('Tasker.Task.Succeeded', task_id=101, entry=MAP, **DEVICE),
        _event('Tasker.Task.Starting', task_id=102, entry=MOVE, **DEVICE),
        _event('Node.PipelineNode.Starting', task_id=102, node_id=201, name=MOVE),
        _event('Node.Recognition.Starting', task_id=102, reco_id=301, name=MOVE),
        STOP + b'[MaaTaskerPostStop] [tasker=true] | enter',
        STOP + b'[MaaNS::TaskNS::Context::create] [id=104] [tasker=true]',
        _event('Node.Recognition.Succeeded', task_id=102, reco_id=301, name=MOVE,
               reco_details={'detail': {'best': {'detail': {'node': target, 'region': 2}}}}),
        PROCESS + b'need_to_stop [pretask.name=LabyScreenMapMoveOnce] [task_id_=102]',
        _event('Tasker.Task.Succeeded', task_id=102, entry=MOVE, **DEVICE),
        _event('Tasker.Task.Starting', task_id=104, entry='MaaTaskerPostStop', **DEVICE),
        _event('Tasker.Task.Succeeded', task_id=104, entry='MaaTaskerPostStop', **DEVICE),
        PROCESS + b'[Logger] Close log',
    ]
    return store, log


def _write(root, log, owner=OWNER):
    path = root / '.runtime/labyrinth-work/runs' / owner / 'native/maa/maafw.log'
    path.parent.mkdir(parents=True)
    raw = b'\n'.join(log)
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


def test_stopped_source_and_target_are_proven_by_native_archive(tmp_path):
    store, log = _capture()
    digest = _write(tmp_path, log)
    proof = archive.read_stopped_move(tmp_path, store, BINDING, checkpoint=lambda: None)
    assert proof['reason'] == 'operator_stop_before_input'
    assert (proof['run_id'], proof['operation_id'], proof['binding']) == (store.run_id, store.pending['id'], BINDING)
    assert (proof['map_read_id'], proof['source_frame'], proof['target'], proof['target_kind']) == (101, SOURCE, 3, 'link')
    assert (proof['task_id'], proof['stop_task_id'], proof['sdk_sha256'], proof['owner_run']) == (102, 104, digest, OWNER)
    assert proof['native_evidence']['complete'] is True and proof['native_evidence']['action_started'] is False


@pytest.mark.parametrize('case', [
    'wrong_binding', 'source', 'target', 'action', 'late_stop', 'wrong_stop', 'wrong_stop_thread',
    'no_cancel', 'missing_callback', 'duplicate_archive', 'wrong_process', 'open_log',
])
def test_stopped_archive_refuses_incomplete_or_conflicting_proof(tmp_path, case):
    store, log = _capture()
    binding = BINDING
    if case == 'wrong_binding':
        binding = dict(BINDING, account_id=43)
    elif case == 'source':
        log[1] = log[1].replace(SOURCE.encode(), b'0' * 64)
    elif case == 'target':
        log[8] = log[8].replace(b'"id":3', b'"id":4')
    elif case == 'action':
        log.insert(9, _event('Node.Action.Starting', task_id=102, name=MOVE))
    elif case == 'late_stop':
        log[6:9] = log[8:9] + log[6:8]
    elif case == 'wrong_stop':
        log[7] = log[7].replace(b'[id=104]', b'[id=105]')
    elif case == 'wrong_stop_thread':
        log[7] = log[7].replace(b'[Tx9]', b'[Tx10]')
    elif case == 'no_cancel':
        del log[9]
    elif case == 'missing_callback':
        del log[8]
    elif case == 'duplicate_archive':
        _write(tmp_path, log, 'd'*32)
    elif case == 'wrong_process':
        log[9] = log[9].replace(b'[Px17]', b'[Px18]')
        log[10] = log[10].replace(b'[Px17]', b'[Px18]')
    elif case == 'open_log':
        del log[-1]
    _write(tmp_path, log)
    assert archive.read_stopped_move(tmp_path, store, binding, checkpoint=lambda: None) is None
