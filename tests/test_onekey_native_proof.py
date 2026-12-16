"""The three historic closure paths must not authorize one another."""
import json

import pytest

from pcr_maa.navigation_abort import verify_native
from pcr_maa.onekey_reconcile import native_no_consumer, navigation_detail


DAY = '2026-11-03'
DEVICE = '12700116384'


def timeline(op='enter', *, sent=True, device=DEVICE, freeze=False):
    entry, target = 'OneKeyDo_' + op, 'OneKeyInput_' + op
    binding = dict(task_id=11, entry=entry, uuid=device, hash='session')
    resource = dict(res_id=12, type=1, path='resource', hash='')
    events = [('Resource.Loading.Starting', resource), ('Resource.Loading.Succeeded', dict(resource, hash='r')),
              ('Tasker.Task.Starting', binding)]
    nodes = []

    def action(aid, name, kind):
        marker = dict(name=name, task_id=11, action_id=aid)
        raw = navigation_detail(name)
        proof = dict(name=name, action_id=aid, action=kind, success=True, detail=raw)
        events.extend([('Node.Action.Starting', marker), ('Node.Action.Succeeded', dict(marker, action_details=proof))])
        nodes.append(dict(name=name, completed=True, action=dict(name=name, success=True, raw=raw)))

    action(1, entry, 'DoNothing')
    guard = dict(name=target, task_id=11, reco_id=9)
    events.extend([('Node.Recognition.Starting', guard),
                   ('Node.Recognition.Succeeded' if sent else 'Node.Recognition.Failed', guard)])
    if sent:
        action(2, target, 'Click')
    else:
        nodes.append(dict(name='', completed=False, action=None))
        action(2, 'OneKeyStop', 'StopTask')
    if freeze:
        wait = dict(task_id=11, wf_id=12, name=target, phase='post', focus=None, roi=[240, 25, 810, 650],
                    param=dict(time=200, threshold=0.98, method=5, rate_limit=100, timeout=2500))
        events.extend([('Node.WaitFreezes.Starting', wait),
                       ('Node.WaitFreezes.Succeeded', dict(wait, reco_ids=[], elapsed=350))])
    events.append(('Tasker.Task.Succeeded', binding))
    return events, [dict(entry=entry, native=dict(task_id=11, native_ok=True, nodes=nodes))]


def log(events):
    rows = [f'[{DAY} 10:15] !!!OnEventNotify!!! [msg={msg}] [details={json.dumps(d)}]' for msg, d in events]
    return ('[Logger] MAA Process Start\n' + '\n'.join(rows) + '\n[Logger] Close log\n').encode()


def test_navigation_uses_supplied_binding_and_requires_envelope_and_resources():
    events, receipts = timeline(device='another')
    assert verify_native(log(events), receipts, DAY, 'another') == ['completed']
    with pytest.raises(ValueError, match='native_device_binding'):
        native_no_consumer(log(events), receipts, DAY, settings_abort=True)
    with pytest.raises(ValueError, match='incomplete_log_envelope'):
        verify_native(log(events)[:-1], receipts, DAY, 'another')
    with pytest.raises(ValueError, match='incomplete_native_task_coverage'):
        verify_native(log(events[2:]), receipts, DAY, 'another')


def test_stop_is_bound_to_the_right_kind_of_guard():
    events, receipts = timeline(sent=False)
    assert verify_native(log(events), receipts, DAY, DEVICE) == ['not_started']
    with pytest.raises(ValueError, match='stop_without_complete_failed_guard'):
        native_no_consumer(log(events), receipts, DAY)
    events, receipts = timeline('onekey', sent=False)
    assert native_no_consumer(log(events), receipts, DAY) is None
    for check in (lambda: verify_native(log(events), receipts, DAY, DEVICE),
                  lambda: native_no_consumer(log(events), receipts, DAY, settings_abort=True)):
        with pytest.raises(ValueError, match='consumer_or_unknown_action_started|unexpected_settings_abort_action'):
            check()


def test_post_enter_wait_is_not_legal_for_navigation():
    events, receipts = timeline(freeze=True)
    assert native_no_consumer(log(events), receipts, DAY, settings_abort=True) is None
    with pytest.raises(ValueError, match='unrecognized_or_failed_native_event'):
        verify_native(log(events), receipts, DAY, DEVICE)
    with pytest.raises(ValueError, match='unfinished_wait_freezes'):
        native_no_consumer(log(events[:-2] + events[-1:]), receipts, DAY, settings_abort=True)


@pytest.mark.parametrize('fault', ['action', 'task', 'receipt', 'target', 'order', 'nested', 'duplicate', 'unsent'])
def test_invalid_evidence_never_yields_a_valid_navigation_or_settings_closure(fault):
    events, receipts = timeline()
    if fault == 'action':
        events[6][1]['action_id'] = 1
    elif fault == 'task':
        events[7][1]['task_id'] = 17
    elif fault == 'receipt':
        receipts[0]['native']['task_id'] = True
    elif fault == 'target':
        events[8][1]['action_details']['detail']['point'][1] += 1
    elif fault == 'order':
        receipts[0]['native']['nodes'].reverse()
    elif fault == 'nested':
        events[6][1]['node_details'] = dict(action_id=7)
    elif fault == 'duplicate':
        events.insert(7, events[6])
    elif fault == 'unsent':
        events[6] = ('Node.Recognition.Failed', events[6][1])
    for check in (lambda: verify_native(log(events), receipts, DAY, DEVICE),
                  lambda: native_no_consumer(log(events), receipts, DAY, settings_abort=True)):
        with pytest.raises(ValueError):
            check()
