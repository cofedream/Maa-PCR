"""Offline gateway faults through the real serialized labyrinth wire client."""
import asyncio
import json
from types import SimpleNamespace

import pytest
import requests

from pcr_maa import player_log
from pcr_maa.labyrinth import protocol


def reply(data=None, *, status=200, viewer=123, headers=None, size=None):
    payload = dict(data_headers=dict(result_code=1, viewer_id=viewer), data=data)
    content = json.dumps(payload).encode() if size is None else b'x' * size
    return SimpleNamespace(status_code=status, content=content, headers=headers or {})


@pytest.fixture
def wire(monkeypatch):
    client = protocol.LabyrinthClient('test-account', 'test-password', content_version='123456789012')
    client._phase = 'protocol'
    client.logged_in = True
    client._session_generation = object()
    client._sdk_uid, client._sdk_access_key = 'test-uid', 'test-access-key'
    client._expected_viewer_id = client.auth.viewer_id = 123
    client.auth.headers.update({'SID': 'old-id', 'REQUEST-ID': 'old-request'})
    client.passports = 43
    probe = SimpleNamespace(balance=43, client=client, generation=client.session_generation, sessions=[],
                            calls=[], headers=[], replies=[], auth=[], waits=[], logs=[],
                            login_error=None, login_viewer=123, hook=None)

    class Session:
        def __init__(self):
            self.closed = False
            probe.sessions.append(self)

        def post(self, url, **kwargs):
            probe.calls.append(url.rsplit('/', 1)[-1])
            probe.headers.append(kwargs['headers'])
            response = probe.replies.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        def close(self):
            self.closed = True

    async def auth(request):
        name = type(request).__name__
        probe.auth.append(name)
        if name == 'ToolSdkLoginRequest':
            assert client.auth.viewer_id == 0 and client.session_generation is None
            assert 'SID' not in client.auth.headers and 'REQUEST-ID' not in client.auth.headers
            assert probe.sessions[0].closed and client._session is None
            assert request.uid == 'test-uid' and request.access_key == 'test-access-key'
            if probe.login_error:
                raise probe.login_error
            return SimpleNamespace(is_risk=False)
        if name == 'CheckGameStartRequest':
            return SimpleNamespace(now_tutorial=True)
        if name == 'LoadIndexRequest':
            items = [] if probe.balance is None else [SimpleNamespace(id=99013, stock=probe.balance)]
            return SimpleNamespace(item_list=items)
        if name == 'HomeIndexRequest':
            client.auth.viewer_id = probe.login_viewer
            client.auth.headers.update({'SID': 'new-id', 'REQUEST-ID': 'new-request'})
        return SimpleNamespace()

    async def delay(seconds):
        probe.waits.append(seconds)
        if probe.hook:
            await probe.hook(len(probe.waits))

    monkeypatch.setattr(requests, 'Session', Session)
    monkeypatch.setattr(client.auth, 'request', auth)
    monkeypatch.setattr(client.auth, 'unpack', json.loads)
    monkeypatch.setattr(protocol.asyncio, 'sleep', delay)
    monkeypatch.setattr(player_log, 'text', probe.logs.append)
    try:
        yield probe
    finally:
        client.close()
        assert all(session.closed for session in probe.sessions)
        assert client._active_task is client._gateway_task is None
        assert all(key not in ''.join(probe.logs) for key in
                   ('test-access-key', 'test-password', 'old-id', 'new-id', 'private-detail'))


def failed_enter(wire, reason, **kwargs):
    with pytest.raises(protocol.ProtocolFailure, match=f'^{reason}$'):
        asyncio.run(wire.client.enter_for_batch(3, 1, **kwargs))
    assert wire.calls.count('enter') == 1 and 'retire' not in wire.calls
    assert wire.client.phase == 'closed' and wire.client.session_generation is None
    assert not wire.client._sdk_access_key and not wire.client._sdk_uid


@pytest.mark.parametrize('status', [502, 503, 504])
def test_gateway_relogin_requires_two_independent_idle_reads(wire, status):
    # The first idle TOP may omit enter_id. The second is the returned proof.
    wire.replies = [reply(status=status, size=253),
                    reply(dict(labyrinth_point=0, labyrinth_reward_received_point=0, labyrinth_enhance_point=0)),
                    reply(dict(enter_id=0, difficulty=1))]
    result = asyncio.run(wire.client.enter_for_batch(3, 1))
    assert type(result) is protocol.IdleAfterGateway and result.top == dict(enter_id=0, difficulty=1)
    assert wire.client.logged_in and wire.client.phase == 'protocol'
    assert wire.client.session_generation is not None and wire.client.session_generation is not wire.generation
    assert wire.auth == ['ToolSdkLoginRequest', 'CheckGameStartRequest', 'LoadIndexRequest', 'HomeIndexRequest']
    assert wire.calls == ['enter', 'top', 'top'] and not wire.replies
    assert wire.waits == [1, .5] and len(wire.sessions) == 2
    assert wire.sessions[0].closed and not wire.sessions[1].closed
    assert [(h['SID'], h['REQUEST-ID']) for h in wire.headers] == [
        ('old-id', 'old-request'), ('new-id', 'new-request'), ('new-id', 'new-request')]
    assert any(f'HTTP {status}' in line and '253' in line for line in wire.logs)


@pytest.mark.parametrize('first_idle', [False, True])
@pytest.mark.parametrize('top,reason', [
    (reply(dict(enter_id=777, guild_id=3, difficulty=1)), 'gateway_active_run'),
    (reply(dict(enter_id=778, guild_id=1, difficulty=5)), 'gateway_active_run'),
    (reply(dict(enter_id=0), viewer=888), 'account_mismatch'),
    (reply(dict(enter_id=False)), 'top_invalid'),
    (reply(dict(enter_id=-1)), 'top_invalid'),
    (reply(dict(guild_id=3)), 'top_invalid'),
    (reply(dict(server_error='private-detail')), 'request_failed'),
    (reply(status=403), 'network_failed'),
    (reply(status=503, headers={'Retry-After': '60'}), 'network_failed'),
])
def test_gateway_reconciliation_never_discards_active_or_uncertain_run(wire, first_idle, top, reason):
    wire.replies = [reply(status=502)] + [reply(dict(enter_id=0))] * first_idle + [top]
    failed_enter(wire, reason)
    assert wire.calls == ['enter'] + ['top'] * (1 + first_idle)
    assert wire.auth.count('ToolSdkLoginRequest') == 1


@pytest.mark.parametrize('failure, viewer, reason', [
    (protocol.ProtocolFailure('protocol_login_timeout'), 123, 'protocol_login_timeout'),
    (RuntimeError('private-detail'), 123, 'protocol_resume_failed'),
    (None, 987, 'account_mismatch'),
    (None, 0, 'account_mismatch'),
])
def test_failed_sdk_relogin_never_posts_another_opening(wire, failure, viewer, reason):
    wire.replies = [reply(status=502)]
    wire.login_error, wire.login_viewer = failure, viewer
    failed_enter(wire, reason)
    assert wire.calls == ['enter'] and wire.auth.count('ToolSdkLoginRequest') == 1


@pytest.mark.parametrize('response, reason', [
    (reply(status=403), 'network_failed'),
    (reply(status=429), 'network_failed'),
    (reply(status=500), 'network_failed'),
    (reply(status=502, headers={'Retry-After': '0'}), 'network_failed'),
    (requests.Timeout('private-detail'), 'network_or_protocol_failed'),
    (reply(dict(enter_id=990, map_list=[])), 'map_invalid'),
])
def test_gateway_path_is_specific_to_bounded_enter_gateway_errors(wire, response, reason):
    wire.replies = [response]
    failed_enter(wire, reason)
    assert wire.calls == ['enter'] and not wire.auth and not wire.waits


@pytest.mark.parametrize('during_readback', [False, True])
def test_oversized_gateway_response_never_retried(wire, during_readback):
    wire.replies = [reply(status=502)] * during_readback + [reply(status=502, size=16 * 1024 * 1024 + 1)]
    failed_enter(wire, 'network_failed')
    assert wire.calls == ['enter'] + ['top'] * during_readback
    assert wire.auth.count('ToolSdkLoginRequest') == int(during_readback)
    assert '超过 16 MiB' in wire.logs[-1] and '将重试' not in wire.logs[-1]


@pytest.mark.parametrize('field, value', [
    ('_sdk_uid', ''), ('_sdk_access_key', ''), ('_expected_viewer_id', 124),
    ('_session_generation', None),
])
def test_gateway_requires_same_authenticated_sdk(wire, field, value):
    wire.replies = [reply(status=502)]
    setattr(wire.client, field, value)
    failed_enter(wire, 'network_failed')
    assert wire.calls == ['enter'] and not wire.auth


@pytest.mark.parametrize('method, args, operation', [
    ('enter', (3, 1), 'enter'), ('retire', (777,), 'retire'),
    ('retire_and_readback', (777,), 'retire'),
])
def test_other_mutations_do_not_inherit_gateway_relogin(wire, method, args, operation):
    wire.replies = [reply(status=502)]
    with pytest.raises(protocol.ProtocolFailure, match='^network_failed$'):
        asyncio.run(getattr(wire.client, method)(*args))
    assert wire.calls == [operation] and not wire.auth and wire.client.phase == 'closed'


def test_gateway_retries_only_readback_once(wire):
    wire.replies = [reply(status=502), reply(status=503), reply(status=502)]
    failed_enter(wire, 'network_failed')
    assert wire.calls == ['enter', 'top', 'top']
    assert wire.auth.count('ToolSdkLoginRequest') == 1


@pytest.mark.parametrize('grant', [True, False])
def test_first_top_uses_post_grant_stock_for_enter_and_refund(wire, grant):
    # Login inventory predates HOME and the first visit to the labyrinth.
    wire.client._first_visit = True
    wire.client.passports, wire.balance = 39, 41
    credit = [dict(id=99013, count=2, stock=41)] if grant else []
    node = dict(block_id=1, area=1, column=1, row=1, block_type=1)
    wire.replies = [reply(dict(enter_id=0, reward_list=credit)),
                    reply(dict(enter_id=877, item_list=[dict(id=99013, stock=40)], map_list=[node])),
                    reply(dict(reward_list=[dict(id=99013, count=1, stock=41)])),
                    reply(dict(enter_id=0)), reply(dict(enter_id=0))]
    client = wire.client
    asyncio.run(client.top())
    assert client.passports == 41
    assert asyncio.run(client.enter_for_batch(5, 5))['enter_id'] == 877
    assert client.passports == 40
    assert asyncio.run(client.retire(877))
    asyncio.run(client.top())
    assert client.passports == 41 and client.refund['expected'] == 41
    assert wire.calls == ['top', 'enter', 'retire', 'top', 'top']
    assert wire.auth == ([] if grant else ['LoadIndexRequest'])


def test_first_top_still_rejects_a_wrong_debit_without_replay(wire):
    wire.client.passports = 39
    wire.replies = [reply(dict(enter_id=0, reward_list=[dict(id=99013, count=2, stock=41)])),
                    reply(dict(enter_id=877, item_list=[dict(id=99013, stock=38)]))]
    asyncio.run(wire.client.top())
    failed_enter(wire, 'passport_unverified')
    assert wire.calls == ['top', 'enter'] and not wire.auth


@pytest.mark.parametrize('method', ['enter', 'enter_for_batch'])
def test_success_does_not_enter_gateway_path(wire, method):
    node = dict(block_id=1, area=1, column=1, row=1, block_type=1)
    wire.replies = [reply(dict(enter_id=877, map_list=[node]))]
    result = asyncio.run(getattr(wire.client, method)(3, 1))
    assert result['enter_id'] == 877 and result['map_list'][0]['block_id'] == 1
    assert wire.calls == ['enter'] and not wire.auth and not wire.waits
    assert wire.client.session_generation is wire.generation and wire.client._gateway_task is None


@pytest.mark.parametrize('stop_at', [1, 2])
def test_close_while_waiting_for_gateway_proof(wire, stop_at):
    async def stop(step):
        if step == stop_at:
            wire.client.close()

    wire.hook = stop
    wire.replies = [reply(status=502), reply(dict(enter_id=0))]
    failed_enter(wire, 'session_closed')
    assert wire.calls == ['enter'] + ['top'] * (stop_at - 1)


@pytest.mark.parametrize('stop_after', ['enter', 'login', 'first_read', 'second_read'])
def test_explicit_stop_during_gateway_prevents_another_action_or_idle_proof(wire, stop_after):
    # Owner cancellation is deferred inside a transaction. The separate signal
    # must also stop readback, including between the last response and its use.
    wire.replies = [reply(status=502)] + [reply(dict(enter_id=0))] * 2

    def stopped():
        return {'enter': len(wire.calls) == 1, 'login': bool(wire.auth),
                'first_read': len(wire.calls) == 2, 'second_read': len(wire.calls) == 3}[stop_after]

    failed_enter(wire, 'stopped', stopped=stopped)
    assert wire.auth.count('ToolSdkLoginRequest') == int(stop_after != 'enter')
    if stop_after == 'login':
        assert wire.auth == ['ToolSdkLoginRequest']
    assert wire.calls == ['enter'] + ['top'] * {'first_read': 1, 'second_read': 2}.get(stop_after, 0)


def test_cancelling_owner_while_login_is_pending_cannot_generate_idle_proof(wire):
    async def wait_for_close(step):
        asyncio.get_running_loop().call_soon(wire.client.close)
        await asyncio.Event().wait()

    wire.hook = wait_for_close
    wire.replies = [reply(status=502)]
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(asyncio.wait_for(wire.client.enter_for_batch(3, 1), timeout=3))
    assert wire.calls == ['enter'] and not wire.auth and wire.client.phase == 'closed'


def test_renewed_generation_must_not_change_between_idle_reads(wire):
    async def change_generation(step):
        if step == 2:
            wire.client._session_generation = object()

    wire.hook = change_generation
    wire.replies = [reply(status=502)] + [reply(dict(enter_id=0))] * 2
    failed_enter(wire, 'account_mismatch')


def test_retire_returns_the_original_idle_readback_and_only_retries_the_read(wire):
    idle = dict(enter_id=0, guild_id=3, labyrinth_enhance_node_list=[11, 21])
    wire.replies = [reply(dict(reward_list=[dict(id=99013, count=1, stock=44)])), reply(status=502), reply(idle)]
    assert asyncio.run(wire.client.retire_and_readback(777)) == idle
    assert wire.calls == ['retire', 'top', 'top'] and not wire.auth
    assert wire.client.session_generation is wire.generation


def test_another_operation_cannot_use_the_recovery_session_while_it_is_rebound(wire):
    async def concurrent(step):
        with pytest.raises(protocol.ProtocolFailure, match='^operation_in_progress$'):
            await wire.client.enter_for_batch(3, 1)

    wire.hook = concurrent
    wire.replies = [reply(status=502), reply(dict(enter_id=0)), reply(dict(enter_id=0))]
    assert type(asyncio.run(wire.client.enter_for_batch(3, 1))) is protocol.IdleAfterGateway
    assert wire.calls == ['enter', 'top', 'top']


def test_owner_stop_cancels_inner_read_retry(wire):
    wire.replies = [reply(status=502), reply(status=502), reply(dict(enter_id=0))]
    failed_enter(wire, 'stopped', stopped=lambda: len(wire.waits) >= 2)
    assert wire.calls == ['enter', 'top']


@pytest.mark.parametrize('after', [None, 0, 42, 43, 45, 100, True])
def test_empty_top_alone_cannot_prove_a_refund(wire, after):
    wire.replies = [reply({}), reply(dict(enter_id=0))]
    wire.balance = after
    with pytest.raises(protocol.ProtocolFailure, match='passport_unverified'):
        asyncio.run(wire.client.retire(777))
    assert wire.calls == ['retire', 'top'] and wire.auth == ['LoadIndexRequest']
    assert wire.client.phase == 'closed' and wire.client.refund is None


@pytest.mark.parametrize('bad', [dict(count=0), dict(count=True), dict(stock=43), dict(stock=None)])
def test_inconsistent_refund_is_not_overridden_by_another_read(wire, bad):
    row = dict(id=99013, count=1, stock=44)
    row.update(bad)
    wire.replies = [reply(dict(reward_list=[row])), reply(dict(enter_id=0))]
    with pytest.raises(protocol.ProtocolFailure, match='passport_unverified'):
        asyncio.run(wire.client.retire(777))
    assert not wire.auth and wire.calls == ['retire', 'top']


def test_startup_refund_can_use_missing_reward_inventory_readback(wire):
    wire.balance = 44
    wire.replies = [reply({}), reply(dict(enter_id=0))]
    assert asyncio.run(wire.client.retire(777)) is True
    assert wire.client.refund == dict(enter_id=777, after=44, expected=44, source='inventory')
    assert wire.calls == ['retire', 'top'] and wire.auth == ['LoadIndexRequest']


@pytest.mark.parametrize('before', [99, None])
def test_unknown_or_full_inventory_prevents_retire(wire, before):
    wire.client.passports = before
    with pytest.raises(protocol.ProtocolFailure, match='passport_unverified'):
        asyncio.run(wire.client.retire(777))
    assert wire.calls == []


def test_refund_must_stay_in_same_game_day(wire, monkeypatch):
    monkeypatch.setattr(protocol, '_game_day', lambda: wire.client._balance_day + 1)
    with pytest.raises(protocol.ProtocolFailure, match='passport_unverified'):
        asyncio.run(wire.client.retire(777))
    assert wire.calls == []
