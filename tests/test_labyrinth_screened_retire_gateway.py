"""Lost smart-score RETIRE responses through production wire, ledger and budget."""
import io

import pytest
import requests

from pcr_maa.labyrinth.owned_runtime import StopSignal
from pcr_maa.labyrinth.restart import is_closed_run_history, is_superseded_history, pending_intent
from pcr_maa.preset_execution import Journal
from test_labyrinth_fast_opening import created, nodes, resumed, run, top
from test_labyrinth_gateway_readback import reply, wire


def untouched(**fields):
    data = dict(guild_id=3, block_id=101, status=dict(type=1), unit_list=[], deck_list=[], map_list=nodes(4))
    return reply(dict(data, **fields))


def failure(response=None):
    return [top(), created(1, 4), top(1), response or reply(status=502, size=253)]


def screen(tmp_path, wire, **kwargs):
    return run(tmp_path, wire, target=50000, limit=1, **kwargs)


@pytest.mark.parametrize('status', [502, 503, 504])
@pytest.mark.parametrize('active', [False, True])
def test_relogin_keeps_unknown_and_charges_one_reroll(tmp_path, wire, status, active):
    wire.replies = (failure(reply(status=status)) +
                    ([top(1), untouched(), top(1), reply({}), top()] if active else [top(), top()]) +
                    [created(2, 4), top(2), top(2), resumed(4), top(2)])
    result = screen(tmp_path, wire)
    assert result.outcome == 'score_opening_below_floor', result.logs[-8:]
    assert not wire.replies and wire.calls == ['top', 'enter', 'top', 'retire'] + (
        ['top', 'resume', 'top', 'retire', 'top'] if active else ['top', 'top']
    ) + ['enter', 'top', 'top', 'resume', 'top']
    assert wire.auth.count('ToolSdkLoginRequest') == 1 and wire.waits == [1, .5]
    assert wire.headers[3]['SID'] == 'old-id' and all(h['SID'] == 'new-id' for h in wire.headers[4:])
    pending, history = result.ledger[2:4]
    assert pending['operation'] == 'retire' and pending['enter_id'] == 1
    assert history['evidence']['session_reestablished'] is True
    if active:
        assert is_superseded_history(history, pending)
        new, done = result.ledger[4:6]
        assert new['operation'] == 'retire' and new['enter_id'] == 1
        assert new['previous_operation_id'] == pending['operation_id'] != new['operation_id']
        assert done['operation_id'] == new['operation_id'] and done['result']['idle_verified'] is True
    else:
        assert is_closed_run_history(history, pending)
    journal = Journal(tmp_path)
    with journal.locked():
        assert pending_intent(journal, result.port.binding, preflight=True) is None
    retries = [r for r in result.events if r['stage'] == 'score_retry']
    assert len(retries) == retries[0]['rerolls'] == 1
    assert retries[0]['operation_id'] == pending['operation_id']
    assert len([r for r in result.events if r['stage'] == 'score_ticket']) == 2
    assert not any(r['stage'] == 'score_gateway_retry' for r in result.events)


@pytest.mark.parametrize('proof', [
    [top(2)], [top(), top(1)], [top(1), untouched(), top()], [top(1), untouched(), top(2)],
    [top(1, difficulty=2), untouched(), top(1)], [top(1), untouched(), top(1, unlocks=[])],
    [top(1, unlocks=[]), untouched(), top(1, unlocks=[])],
    *([top(1), untouched(**change), top(1)] for change in (
        dict(map_list=nodes(1)), dict(guild_id=4), dict(enter_id=2), dict(difficulty=2),
        dict(unit_list=[1]), dict(deck_list=[1]), dict(unit_list=None),
        dict(block_id=102), dict(block_id=0), dict(status=None),
        dict(status=dict(type=5)), dict(status=dict(type=True)))),
])
def test_uncertain_or_progressed_run_never_retires_again(tmp_path, wire, proof):
    wire.replies = failure() + proof
    result = screen(tmp_path, wire)
    assert result.outcome == 'gateway_active_run'
    assert result.ledger[-1]['state'] == 'in_flight'
    assert wire.calls.count('retire') == wire.calls.count('enter') == 1


@pytest.mark.parametrize('response', [
    reply(status=503, headers={'Retry-After': '0'}), reply(status=502, headers={'Retry-After': ''}),
    reply(status=429), reply(status=500), requests.Timeout('offline'),
])
def test_unsupported_errors_stop_immediately(tmp_path, wire, response):
    wire.replies = failure(response)
    result = screen(tmp_path, wire)
    assert result.outcome in ('network_failed', 'network_or_protocol_failed')
    assert not wire.auth and wire.calls == ['top', 'enter', 'top', 'retire']
    assert result.ledger[-1]['state'] == 'in_flight'


@pytest.mark.parametrize('mode', ['template', 'smart_score'])
def test_hard_filters_cannot_authorize_recovery(tmp_path, wire, mode):
    wire.replies = [top(), created(1), top(1), reply(status=502)]
    result = screen(tmp_path, wire, mode=mode)
    assert result.outcome == 'network_failed' and not wire.auth
    assert result.ledger[-1]['state'] == 'in_flight'


def test_second_failure_is_not_retried(tmp_path, wire):
    wire.replies = failure() + [top(1), untouched(), top(1), reply(status=504)]
    result = screen(tmp_path, wire)
    assert result.outcome == 'network_failed' and wire.auth.count('ToolSdkLoginRequest') == 1
    assert wire.calls.count('enter') == 1 and wire.calls.count('retire') == 2
    assert is_superseded_history(result.ledger[3], result.ledger[2])
    assert result.ledger[-1]['state'] == 'in_flight'


@pytest.mark.parametrize('fault', ['account', 'stop', 'intervening', 'pause', 'session'])
def test_changed_owner_or_stale_proof_blocks_new_retirement(tmp_path, wire, fault):
    wire.replies = failure() + [top(1), untouched(), top(1)]
    stop = StopSignal(io.StringIO())
    if fault == 'account':
        wire.login_viewer = 999
    if fault == 'stop':
        async def cancel(index):
            if index == 2:
                stop.request()
        wire.hook = cancel

    def change(line, port):
        if '独立撤退' in line:
            if fault == 'intervening':
                port.client.request_sequence += 1
            if fault == 'pause':
                stop.paused_seconds += 1
            if fault == 'session':
                port.client._session_generation = object()

    result = screen(tmp_path, wire, hook=change, stop=stop)
    assert result.outcome == {'account': 'adapter_failed', 'stop': 'stopped'}.get(fault, 'restart_state_changed')
    assert wire.calls.count('enter') == wire.calls.count('retire') == 1


def test_stale_resume_never_grants_new_operation(tmp_path, wire, monkeypatch):
    from pcr_maa.labyrinth import protocol
    monkeypatch.setattr(protocol, 'monotonic', lambda: 0.)
    wire.replies = failure() + [top(1), untouched(), top(1)]
    result = screen(tmp_path, wire)
    assert result.outcome == 'restart_state_changed' and wire.calls.count('retire') == 1
    assert result.ledger[-1]['state'] == 'in_flight'


@pytest.mark.parametrize('oversized', [False, True])
def test_only_a_bounded_retire_gateway_response_can_trigger_relogin(tmp_path, wire, oversized):
    if oversized:
        wire.replies = failure(reply(status=502, size=16 * 1024 * 1024 + 1))
    else:
        wire.replies = failure(reply({})) + [reply(status=502), reply(status=502)]
    result = screen(tmp_path, wire)
    assert result.outcome == 'network_failed' and not wire.auth
    assert result.ledger[-1]['state'] == 'in_flight' and wire.calls.count('retire') == 1
