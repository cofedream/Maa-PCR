"""Lost smart-score RETIRE responses through production wire, ledger and budget."""
import io

import pytest
import requests

from pcr_maa.labyrinth.owned_runtime import StopSignal
from pcr_maa.labyrinth.restart import is_closed_run_history, pending_intent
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
def test_relogin_keeps_unknown_and_charges_one_reroll(tmp_path, wire, status):
    wire.replies = failure(reply(status=status)) + [top(), top(),
                    created(2, 4), top(2), top(2), resumed(4), top(2)]
    result = screen(tmp_path, wire)
    assert result.outcome == 'score_opening_below_floor', result.logs[-8:]
    assert not wire.replies and wire.calls == ['top', 'enter', 'top', 'retire', 'top', 'top',
                                              'enter', 'top', 'top', 'resume', 'top']
    assert wire.auth.count('ToolSdkLoginRequest') == 1 and wire.waits == [1, .5]
    assert wire.headers[3]['SID'] == 'old-id' and all(h['SID'] == 'new-id' for h in wire.headers[4:])
    pending, history = result.ledger[2:4]
    assert pending['operation'] == 'retire' and pending['enter_id'] == 1
    assert history['evidence']['session_reestablished'] is True
    assert is_closed_run_history(history, pending)
    assert history['evidence']['passports'] == 43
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


@pytest.mark.parametrize('status', [502, 503, 504])
def test_active_original_map_keeps_unresolved_intent_without_second_retire(tmp_path, wire, status):
    wire.replies = failure(reply(status=status)) + [top(1), untouched(), top(1), reply(status=504)]
    result = screen(tmp_path, wire)
    assert result.outcome == 'gateway_active_run' and wire.auth.count('ToolSdkLoginRequest') == 1
    assert wire.calls == ['top', 'enter', 'top', 'retire', 'top']
    assert result.ledger[-1]['state'] == 'in_flight'


@pytest.mark.parametrize('fault', ['account', 'stop', 'debit', 'gift', 'unknown'])
def test_changed_owner_or_missing_refund_blocks_new_opening(tmp_path, wire, fault):
    wire.replies = failure() + [top(), top()]
    stop = StopSignal(io.StringIO())
    if fault == 'account':
        wire.login_viewer = 999
    if fault == 'stop':
        async def cancel(index):
            if index == 2:
                stop.request()
        wire.hook = cancel
    wire.balance = dict(debit=42, gift=44, unknown=None).get(fault, 43)
    result = screen(tmp_path, wire, stop=stop)
    assert result.outcome == {'account': 'adapter_failed', 'stop': 'stopped'}.get(fault, 'passport_unverified')
    assert wire.calls.count('enter') == wire.calls.count('retire') == 1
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
