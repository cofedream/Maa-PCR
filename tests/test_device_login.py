"""Device-token request schema, owner ordering and protocol login (offline only)."""
import asyncio
import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pcr_maa import device_token
from pcr_maa.device_token import bilibili as bilibili_token, oppo as oppo_token, tencent as tencent_token
from pcr_maa.labyrinth import protocol
from pcr_maa.labyrinth.owned_runtime import ConfigurationError, parse_request

# The production client inserts this vendor path when it is constructed; the
# protocol tests import the sync package directly before that.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'vendor' / 'autopcr_sync'))

UID = '123456789'
KEY = 'synthetic-access-key-not-a-real-value'
FUTURE = 4_102_444_800_000
NON_BILIBILI_SERVERS = (
    'cn-xiaomi', 'cn-huawei', 'cn-vivo', 'cn-oppo', 'cn-aligames',
    'cn-4399', 'cn-mumu', 'cn-tencent',
)
UNADAPTED_CHANNEL_SERVERS = tuple(
    server for server in NON_BILIBILI_SERVERS if server not in ('cn-tencent', 'cn-oppo'))


def body(tmp_path, **options):
    adb = tmp_path / 'adb.exe'
    adb.write_bytes(b'offline fixture, never executed')
    value = dict(version=1,
        settings=dict(version=1, goals=[dict(guild_id=1, clears=1)],
                      strategy=dict(auto_database_update=False, response_interval_ms=500)),
        account_id=123, server='cn-bilibili',
        connection=dict(adb_path=str(adb.resolve()), serial='127.0.0.1:65530'),
        token_source='device')
    value.update(options)
    return value


def test_device_token_package_declares_every_labyrinth_server_and_fails_closed_without_reader():
    from pcr_maa.device_token import (
        CHANNEL_UNSUPPORTED, CHANNELS, MODES, READER_SERVERS, SUPPORTED_SERVERS,
        allowed_modes, read_device_token,
    )
    from pcr_maa.labyrinth.servers import SERVERS
    assert SUPPORTED_SERVERS == frozenset(SERVERS)
    assert READER_SERVERS == frozenset(('cn-bilibili', 'cn-tencent', 'cn-oppo'))
    assert tuple(mode.id for mode in MODES) == ('account_password', 'device_token')
    assert [channel.id for channel in CHANNELS if channel.enabled] == ['cn-bilibili', 'cn-tencent', 'cn-oppo']
    assert allowed_modes('cn-bilibili') == frozenset(('account_password', 'device_token'))
    for server in SERVERS:
        if server != 'cn-bilibili':
            assert allowed_modes(server) == frozenset(('device_token',))
        if server not in READER_SERVERS:
            assert read_device_token(server, 'missing-adb.exe', 'serial', 'package',
                                     stopped=lambda: False) == CHANNEL_UNSUPPORTED


def test_static_xiaomi_and_huawei_readers_are_exported_but_not_dispatched():
    from pcr_maa.device_token import (
        ALL_REASONS, CHANNEL_UNSUPPORTED, READER_SERVERS, XiaomiAccount,
        XIAOMI_ONLINE_SESSION_REQUIRED, read_device_token, read_huawei_token,
        read_xiaomi_account, read_xiaomi_token,
    )

    assert XIAOMI_ONLINE_SESSION_REQUIRED == 'device_token_xiaomi_online_session_required'
    assert XIAOMI_ONLINE_SESSION_REQUIRED in ALL_REASONS
    assert 'cn-xiaomi' not in READER_SERVERS and 'cn-huawei' not in READER_SERVERS
    assert read_device_token('cn-xiaomi', 'missing-adb', 'serial', 'package') == CHANNEL_UNSUPPORTED
    assert read_device_token('cn-huawei', 'missing-adb', 'serial', 'package') == CHANNEL_UNSUPPORTED
    assert all(callable(value) for value in (
        read_xiaomi_account, read_xiaomi_token, read_huawei_token,
    ))
    assert repr(XiaomiAccount(4, 'MI', 0, 1, 'synthetic', '', '', '', '', 0,
                             False, False)) == 'XiaomiAccount(<redacted>)'


def test_device_request_parses_without_credentials(tmp_path):
    value = body(tmp_path)
    parsed = parse_request(value)
    try:
        assert parsed.token_source == 'device'
        assert parsed.username == parsed.password == ''
        assert parsed.account_id == 123 and parsed.server == 'cn-bilibili'
        assert 'credentials' not in value
    finally:
        parsed.clear()


def test_device_request_rejects_credentials_and_clears_them(tmp_path):
    secrets = dict(username='fixture-uid', password='fixture-password')
    with pytest.raises(ConfigurationError):
        parse_request(body(tmp_path, credentials=secrets))
    assert secrets == {}


@pytest.mark.parametrize('server', NON_BILIBILI_SERVERS)
def test_every_non_bilibili_channel_parses_only_as_device_request(tmp_path, server):
    parsed = parse_request(body(tmp_path, server=server))
    try:
        assert parsed.token_source == 'device'
        assert parsed.username == parsed.password == ''
        assert parsed.server == server
    finally:
        parsed.clear()


@pytest.mark.parametrize('server', NON_BILIBILI_SERVERS)
@pytest.mark.parametrize('explicit', [False, True])
def test_non_bilibili_password_requests_are_rejected(tmp_path, server, explicit):
    value = body(tmp_path, server=server)
    if explicit:
        value['token_source'] = 'password'
    else:
        value.pop('token_source')
    secrets = dict(username='fixture-uid', password='fixture-password')
    value['credentials'] = secrets
    with pytest.raises(ConfigurationError):
        parse_request(value)
    assert secrets == {}
    value = body(tmp_path, server=server)
    if explicit:
        value['token_source'] = 'password'
    else:
        value.pop('token_source')
    with pytest.raises(ConfigurationError):
        parse_request(value)


@pytest.mark.parametrize('options', [
    {'server': 'cn-unknown'}, {'access_mode': 'screen'},
    {'account_id': None}, {'account_id': '123'}, {'account_id': True},
    {'token_source': 'DEVICE'}, {'token_source': None}, {'token_source': True},
    {'token_source': 1}, {'token_source': ''}, {'token_source': ['device']},
])
def test_invalid_device_combinations_are_rejected(tmp_path, options):
    with pytest.raises(ConfigurationError):
        parse_request(body(tmp_path, **options))


def test_password_mode_is_the_default_and_explicit_password_still_works(tmp_path):
    plain = body(tmp_path)
    plain.pop('token_source')
    plain['credentials'] = dict(username='fixture-uid', password='fixture-password')
    parsed = parse_request(plain)
    try:
        assert parsed.token_source == 'password' and parsed.username == 'fixture-uid'
    finally:
        parsed.clear()
    explicit = body(tmp_path, token_source='password')
    explicit['credentials'] = dict(username='fixture-uid', password='fixture-password')
    parsed = parse_request(explicit)
    try:
        assert parsed.token_source == 'password'
    finally:
        parsed.clear()
    missing = body(tmp_path, token_source='password')
    with pytest.raises(ConfigurationError):
        parse_request(missing)


def test_screen_mode_never_accepts_a_device_token_source(tmp_path):
    value = body(tmp_path, access_mode='screen', keep_old_run=True, token_source='device')
    value.pop('account_id')
    with pytest.raises(ConfigurationError):
        parse_request(value)


# --- protocol client -------------------------------------------------------

def client(token=None):
    return protocol.LabyrinthClient('', '', sdk_token=token)


def token():
    return device_token.DeviceToken(UID, KEY, FUTURE)


def test_client_constructor_rejects_password_login_for_channels_and_bad_tokens():
    from pcr_maa.device_token import DeviceToken
    with pytest.raises(protocol.ProtocolFailure, match='^invalid_configuration$'):
        protocol.LabyrinthClient('user', 'password', sdk_token=DeviceToken(UID, KEY, FUTURE))
    for server in NON_BILIBILI_SERVERS:
        with pytest.raises(protocol.ProtocolFailure, match='^channel_credentials_invalid$'):
            protocol.LabyrinthClient('user', 'password', server=server)
        with pytest.raises(protocol.ProtocolFailure, match='^invalid_configuration$'):
            protocol.LabyrinthClient('user', 'password', server=server, sdk_token=DeviceToken(UID, KEY, FUTURE))
    with pytest.raises(protocol.ProtocolFailure, match='^invalid_configuration$'):
        client(('123', KEY))
    with pytest.raises(protocol.ProtocolFailure, match='^device_token_unreadable$'):
        client(DeviceToken('not-digits', KEY, FUTURE))


@pytest.mark.parametrize('server', NON_BILIBILI_SERVERS)
def test_every_channel_accepts_a_device_token_without_password(server):
    from pcr_maa.device_token import DeviceToken
    value = protocol.LabyrinthClient('', '', server=server, sdk_token=DeviceToken(UID, KEY, FUTURE))
    try:
        assert value._device_token.uid == UID
        assert value.auth.username == value.auth.password == ''
        assert value.auth.headers['DEVICE-ID'] == hashlib.md5(UID.encode('utf-8')).hexdigest()
    finally:
        value.close()


def stub_for_token(monkeypatch, value, calls):
    async def auth_request(request):
        name = type(request).__name__
        calls.append(name)
        if name == 'SourceIniIndexRequest':
            return NS(server=['l3-prod-all-gs-gzlj.bilibiligame.net'])
        assert name == 'SourceIniGetMaintenanceStatusRequest'
        return NS(required_manifest_ver='202610151200', res_ver='10002200')

    async def game_login(uid, key, expected):
        calls.append('game_login')
        assert (uid, key, expected) == (UID, KEY, 123)

    monkeypatch.setattr(value.auth, 'request', auth_request)
    monkeypatch.setattr(value, '_login_game', game_login)


def test_device_token_login_skips_password_and_cache_and_clears_token(monkeypatch, tmp_path):
    from autopcr_sync.core import readonly
    from pcr_maa import sdk_session_store
    calls = []
    holder = token()
    value = protocol.LabyrinthClient('', '', sdk_token=holder, cache_root=tmp_path)

    def forbidden(*args, **kwargs):
        raise AssertionError('password login or token cache must not run in device mode')

    monkeypatch.setattr(readonly, 'login1', forbidden)
    monkeypatch.setattr(sdk_session_store, 'SdkSessionStore', forbidden)
    stub_for_token(monkeypatch, value, calls)
    asyncio.run(value.login(123))
    assert calls == ['SourceIniIndexRequest', 'SourceIniGetMaintenanceStatusRequest', 'game_login']
    assert value.logged_in and value.phase == 'protocol'
    assert (value._sdk_uid, value._sdk_access_key) == (UID, KEY)
    assert holder.uid == holder.access_key == '' and holder.expires == 0
    assert value._device_token is None
    assert value.auth.username == value.auth.password == ''
    assert value.auth.headers['DEVICE-ID'] == hashlib.md5(UID.encode('utf-8')).hexdigest()
    assert not (tmp_path / 'data' / 'auth').exists()
    value.close()
    assert value._sdk_uid == value._sdk_access_key == ''


@pytest.mark.parametrize('server', ['cn-tencent', 'cn-oppo'])
def test_channel_device_token_login_uses_22_digit_uid_and_channel_server(monkeypatch, tmp_path, server):
    from autopcr_sync.core import readonly
    from pcr_maa import sdk_session_store
    tencent_uid = '2026121522324301000000'
    calls = []
    holder = device_token.DeviceToken(tencent_uid, KEY, FUTURE)
    value = protocol.LabyrinthClient('', '', server=server, sdk_token=holder, cache_root=tmp_path,
                                     before_game_login=lambda *args: True)

    async def auth_request(request):
        calls.append(type(request).__name__)
        if type(request).__name__ == 'SourceIniIndexRequest':
            return NS(server=['l1-prod-uo-gs-gzlj.bilibiligame.net'])
        return NS(required_manifest_ver='202610151200', res_ver='10002200')

    async def game_login(uid, key, expected):
        calls.append('game_login')
        assert (uid, key, expected) == (tencent_uid, KEY, 123)

    def forbidden(*args, **kwargs):
        raise AssertionError('password login or token cache must not run in device mode')

    monkeypatch.setattr(readonly, 'login1', forbidden)
    monkeypatch.setattr(sdk_session_store, 'SdkSessionStore', forbidden)
    monkeypatch.setattr(value.auth, 'request', auth_request)
    monkeypatch.setattr(value, '_login_game', game_login)
    asyncio.run(value.login(123))
    assert calls == ['SourceIniIndexRequest', 'SourceIniGetMaintenanceStatusRequest', 'game_login']
    assert value.logged_in and value.phase == 'protocol'
    assert (value._sdk_uid, value._sdk_access_key) == (tencent_uid, KEY)
    assert holder.uid == holder.access_key == '' and holder.expires == 0
    assert value.auth.headers['DEVICE-ID'] == hashlib.md5(tencent_uid.encode('utf-8')).hexdigest()
    assert not (tmp_path / 'data' / 'auth').exists()
    value.close()


@pytest.mark.parametrize('server', ['cn-tencent', 'cn-oppo'])
def test_channel_device_token_rejects_non_decimal_or_overlong_uid(server):
    from pcr_maa.device_token import DeviceToken
    for uid in ('not-digits', '1' * 33):
        with pytest.raises(protocol.ProtocolFailure, match='^device_token_unreadable$'):
            protocol.LabyrinthClient('', '', server=server, sdk_token=DeviceToken(uid, KEY, FUTURE))


def test_device_token_rejection_never_falls_back_to_password(monkeypatch):
    from autopcr_sync.core import readonly
    from autopcr_sync.core.readonly import SdkSessionRejected
    calls = []

    async def rejected(uid, key, expected):
        calls.append(('rejected', uid, key))
        raise SdkSessionRejected('synthetic rejection')

    async def auth_request(request):
        calls.append(type(request).__name__)
        if type(request).__name__ == 'SourceIniIndexRequest':
            return NS(server=['l3-prod-all-gs-gzlj.bilibiligame.net'])
        return NS(required_manifest_ver='202610151200', res_ver='10002200')

    def forbidden(*args, **kwargs):
        raise AssertionError('password login must not run after device token rejection')

    holder = token()
    value = protocol.LabyrinthClient('', '', sdk_token=holder)
    monkeypatch.setattr(readonly, 'login1', forbidden)
    monkeypatch.setattr(value.auth, 'request', auth_request)
    monkeypatch.setattr(value, '_login_game', rejected)
    with pytest.raises(protocol.ProtocolFailure, match='^device_token_rejected$'):
        asyncio.run(value.login(123))
    assert calls == ['SourceIniIndexRequest', 'SourceIniGetMaintenanceStatusRequest', ('rejected', UID, KEY)]
    assert value.phase == 'closed' and not value.logged_in
    assert holder.uid == holder.access_key == ''
    assert value._sdk_uid == value._sdk_access_key == ''
    assert 'SID' not in value.auth.headers


def test_device_token_rejection_on_resume_is_reported_not_retried(monkeypatch):
    from autopcr_sync.core.readonly import SdkSessionRejected
    calls = []
    value = protocol.LabyrinthClient('', '', sdk_token=token())
    stub_for_token(monkeypatch, value, calls)
    asyncio.run(value.login(123))
    assert asyncio.run(value.suspend_for_game()) is True

    async def rejected(uid, key, expected):
        calls.append('resume_rejected')
        raise SdkSessionRejected('synthetic rejection')

    monkeypatch.setattr(value, '_login_game', rejected)
    with pytest.raises(protocol.ProtocolFailure, match='^device_token_rejected$'):
        asyncio.run(value.resume_protocol())
    assert calls[-1] == 'resume_rejected' and calls.count('game_login') == 1
    assert value.phase == 'closed' and not value.logged_in


def test_device_token_resume_uses_only_the_in_memory_token(monkeypatch):
    calls = []
    value = protocol.LabyrinthClient('', '', sdk_token=token())
    stub_for_token(monkeypatch, value, calls)
    asyncio.run(value.login(123))
    assert asyncio.run(value.suspend_for_game()) is True
    value._login_game = None
    stub_for_token(monkeypatch, value, calls)
    assert asyncio.run(value.resume_protocol()) is True
    assert calls.count('game_login') == 2
    assert value.phase == 'protocol' and value.logged_in


# --- owner preflight -------------------------------------------------------

def runtime(tmp_path, monkeypatch, **kwargs):
    from test_labyrinth_owned_startup import runtime as startup_runtime
    return startup_runtime(tmp_path, monkeypatch, **kwargs)


def make_device(owned):
    owned.request.token_source = 'device'
    owned.request.username = owned.request.password = ''


def capture_client(monkeypatch, calls, seen):
    import pcr_maa.labyrinth.protocol as protocol_module

    class Client:
        def __init__(self, username, password, **kwargs):
            calls.append('client')
            seen.append((username, password, kwargs.get('sdk_token')))

        def close(self):
            calls.append('client_close')

    monkeypatch.setattr(protocol_module, 'LabyrinthClient', Client)


def test_owner_reads_device_token_before_controller_and_passes_it_to_client(tmp_path, monkeypatch):
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    seen = []
    token_holder = token()

    def read(adb_path, serial, package, *, stopped):
        calls.append('device_token')
        seen.append((adb_path, serial, package, callable(stopped)))
        return token_holder

    monkeypatch.setattr(bilibili_token, 'read_sdk_token', read)
    capture_client(monkeypatch, calls, [])
    assert owned.run() == dict(outcome='stopped', batch_complete=False)
    assert seen == [('synthetic-adb.exe', '127.0.0.1:65530', 'com.bilibili.priconne', True)]
    assert calls.index('device_token') < calls.index('controller') < calls.index('client')
    stages = [value['stage'] for value in events if 'stage' in value]
    assert stages.index('token_probe') < stages.index('animation_probe') < stages.index('local_cache')
    assert 'stop' not in calls


def test_owner_uses_tencent_exchange_for_tencent_device_request(tmp_path, monkeypatch):
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    owned.request.server = 'cn-tencent'
    seen = []
    clients = []
    holder = device_token.DeviceToken('2026121522324301000000', KEY, FUTURE)

    def read(adb_path, serial, package, *, stopped):
        calls.append('tencent_token')
        seen.append((adb_path, serial, package, callable(stopped)))
        return holder

    def forbidden(*args, **kwargs):
        raise AssertionError('Bilibili reader must not run for cn-tencent')

    monkeypatch.setattr(tencent_token, 'read_tencent_token', read)
    monkeypatch.setattr(bilibili_token, 'read_sdk_token', forbidden)
    monkeypatch.setattr('pcr_maa.labyrinth.app_version.read_installed_version',
                        lambda *args, **kwargs: '11.7.2')
    capture_client(monkeypatch, calls, clients)
    assert owned.run() == dict(outcome='stopped', batch_complete=False)
    assert seen == [('synthetic-adb.exe', '127.0.0.1:65530', 'com.tencent.tmgp.bilibili.priconne', True)]
    assert calls.index('tencent_token') < calls.index('controller') < calls.index('client')
    assert len(clients) == 1 and clients[0][:2] == ('', '')
    issued = clients[0][2]
    assert issued is not None and issued is not holder
    assert (issued.uid, issued.access_key, issued.expires) == ('2026121522324301000000', KEY, FUTURE)
    assert holder.uid == holder.access_key == '' and holder.expires == 0
    assert 'device_token' not in calls
    logs = ' '.join(str(value) for value in events)
    assert KEY not in logs and '2026121522324301000000' not in logs


@pytest.mark.parametrize('code', sorted(tencent_token.REASONS - {tencent_token.STOPPED}))
def test_owner_stops_before_controller_on_tencent_exchange_failure(tmp_path, monkeypatch, code):
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    owned.request.server = 'cn-tencent'
    monkeypatch.setattr(tencent_token, 'read_tencent_token', lambda *a, **k: code)
    monkeypatch.setattr(bilibili_token, 'read_sdk_token',
                        lambda *a, **k: pytest.fail('Bilibili reader ran for cn-tencent'))
    capture_client(monkeypatch, calls, [])
    assert owned.run() == dict(outcome=code, batch_complete=False)
    for forbidden in ('animation', 'controller', 'connect', 'client', 'authenticate', 'batch'):
        assert forbidden not in calls
    assert 'token_probe' in [value['stage'] for value in events if 'stage' in value]


def test_owner_uses_oppo_exchange_for_oppo_device_request(tmp_path, monkeypatch):
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    owned.request.server = 'cn-oppo'
    seen = []
    clients = []
    holder = device_token.DeviceToken('2026121522324301000000', KEY, FUTURE)

    def read(adb_path, serial, package, *, stopped):
        calls.append('oppo_token')
        seen.append((adb_path, serial, package, callable(stopped)))
        return holder

    def forbidden(*args, **kwargs):
        raise AssertionError('another reader must not run for cn-oppo')

    monkeypatch.setattr(oppo_token, 'read_oppo_token', read)
    monkeypatch.setattr(tencent_token, 'read_tencent_token', forbidden)
    monkeypatch.setattr(bilibili_token, 'read_sdk_token', forbidden)
    monkeypatch.setattr('pcr_maa.labyrinth.app_version.read_installed_version',
                        lambda *args, **kwargs: '11.7.2')
    capture_client(monkeypatch, calls, clients)
    assert owned.run() == dict(outcome='stopped', batch_complete=False)
    assert seen == [('synthetic-adb.exe', '127.0.0.1:65530',
                     'com.bilibili.priconne.nearme.gamecenter', True)]
    assert calls.index('oppo_token') < calls.index('controller') < calls.index('client')
    assert len(clients) == 1 and clients[0][:2] == ('', '')
    issued = clients[0][2]
    assert issued is not None and issued is not holder
    assert (issued.uid, issued.access_key, issued.expires) == ('2026121522324301000000', KEY, FUTURE)
    assert holder.uid == holder.access_key == '' and holder.expires == 0
    logs = ' '.join(str(value) for value in events)
    assert KEY not in logs and '2026121522324301000000' not in logs


@pytest.mark.parametrize('code', sorted(oppo_token.REASONS - {oppo_token.STOPPED}))
def test_owner_stops_before_controller_on_oppo_exchange_failure(tmp_path, monkeypatch, code):
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    owned.request.server = 'cn-oppo'
    monkeypatch.setattr(oppo_token, 'read_oppo_token', lambda *a, **k: code)
    monkeypatch.setattr(tencent_token, 'read_tencent_token',
                        lambda *a, **k: pytest.fail('Tencent reader ran for cn-oppo'))
    monkeypatch.setattr(bilibili_token, 'read_sdk_token',
                        lambda *a, **k: pytest.fail('Bilibili reader ran for cn-oppo'))
    capture_client(monkeypatch, calls, [])
    assert owned.run() == dict(outcome=code, batch_complete=False)
    for forbidden in ('animation', 'controller', 'connect', 'client', 'authenticate', 'batch'):
        assert forbidden not in calls
    assert 'token_probe' in [value['stage'] for value in events if 'stage' in value]


@pytest.mark.parametrize('server', UNADAPTED_CHANNEL_SERVERS)
def test_unadapted_channels_stop_with_explicit_reason_before_adb_or_controller(tmp_path, monkeypatch, server):
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    owned.request.server = server
    monkeypatch.setattr(bilibili_token, 'read_sdk_token',
                        lambda *a, **k: pytest.fail('Bilibili reader ran for an unadapted channel'))
    monkeypatch.setattr(tencent_token, 'read_tencent_token',
                        lambda *a, **k: pytest.fail('Tencent reader ran for another channel'))
    monkeypatch.setattr(oppo_token, 'read_oppo_token',
                        lambda *a, **k: pytest.fail('OPPO reader ran for another channel'))
    capture_client(monkeypatch, calls, [])
    assert owned.run() == dict(outcome='device_token_channel_unsupported', batch_complete=False)
    for forbidden in ('animation', 'controller', 'connect', 'client', 'authenticate', 'batch'):
        assert forbidden not in calls
    assert 'token_probe' in [value['stage'] for value in events if 'stage' in value]


def test_owner_has_no_password_after_building_device_client(tmp_path, monkeypatch):
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    seen = []
    monkeypatch.setattr(bilibili_token, 'read_sdk_token', lambda *a, **k: token())
    capture_client(monkeypatch, calls, seen)
    assert owned.run() == dict(outcome='stopped', batch_complete=False)
    assert seen == [('', '', seen[0][2])] and seen[0][2] is not None
    assert owned.request.username == owned.request.password == ''
    assert owned.device_token is None


@pytest.mark.parametrize('code', sorted(bilibili_token.REASONS - {device_token.STOPPED}))
def test_owner_stops_before_controller_web_request_and_input_on_token_failure(tmp_path, monkeypatch, code):
    from pcr_maa.labyrinth import animation_setting
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    monkeypatch.setattr(bilibili_token, 'read_sdk_token', lambda *a, **k: code)
    monkeypatch.setattr(animation_setting, 'ensure_animation_off',
                        lambda *a, **k: pytest.fail('animation probe ran after token failure'))
    capture_client(monkeypatch, calls, [])
    assert owned.run() == dict(outcome=code, batch_complete=False)
    for forbidden in ('animation', 'controller', 'connect', 'client', 'authenticate', 'batch'):
        assert forbidden not in calls
    assert 'token_probe' in [value['stage'] for value in events if 'stage' in value]


def test_owner_maps_reader_stop_to_stopped_and_exception_to_unreadable(tmp_path, monkeypatch):
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    monkeypatch.setattr(bilibili_token, 'read_sdk_token', lambda *a, **k: device_token.STOPPED)
    assert owned.run() == dict(outcome='stopped', batch_complete=False)
    assert 'controller' not in calls
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)

    def broken(*args, **kwargs):
        raise OSError('synthetic reader failure')

    monkeypatch.setattr(bilibili_token, 'read_sdk_token', broken)
    assert owned.run() == dict(outcome='device_token_unreadable', batch_complete=False)
    assert 'controller' not in calls


def test_owner_clears_device_token_when_a_later_step_fails(tmp_path, monkeypatch):
    owned, events, calls = runtime(tmp_path, monkeypatch, resource_timeout=True)
    make_device(owned)
    holder = token()
    monkeypatch.setattr(bilibili_token, 'read_sdk_token', lambda *a, **k: holder)
    assert owned.run() == dict(outcome='runtime_resources_timeout', batch_complete=False)
    assert holder.uid == holder.access_key == '' and holder.expires == 0
    assert owned.device_token is None and 'client' not in calls


def test_owner_log_never_contains_the_token_values(tmp_path, monkeypatch):
    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    monkeypatch.setattr(bilibili_token, 'read_sdk_token', lambda *a, **k: token())
    capture_client(monkeypatch, calls, [])
    owned.run()
    logs = ' '.join(str(value) for value in events)
    assert KEY not in logs and UID not in logs


def test_owner_keeps_device_token_for_pre_action_retries(tmp_path, monkeypatch):
    from pcr_maa.labyrinth.owned_runtime import OwnedRuntime

    owned, events, calls = runtime(tmp_path, monkeypatch)
    make_device(owned)
    monkeypatch.setattr(OwnedRuntime, '_RETRY_WAIT_SECONDS', 0)
    holder = token()
    reads = []

    def read(*args, **kwargs):
        reads.append(1)
        return holder

    monkeypatch.setattr(bilibili_token, 'read_sdk_token', read)
    issued = []

    class Client:
        def __init__(self, username, password, **kwargs):
            calls.append('client')
            sdk_token = kwargs.get('sdk_token')
            issued.append((username, password, sdk_token.uid, sdk_token.access_key, sdk_token.expires))
            # A real login or close consumes only the per-attempt copy.
            sdk_token.clear()

        def close(self):
            calls.append('client_close')

    monkeypatch.setattr(protocol, 'LabyrinthClient', Client)
    batches = []

    def batch(*args):
        batches.append(1)
        owned._progress(dict(stage='opening'))
        if len(batches) < 3:
            return dict(outcome='network_failed', batch_complete=False)
        return dict(outcome='stopped', batch_complete=False)

    owned._run_batch = batch
    assert owned.run() == dict(outcome='stopped', batch_complete=False)
    assert reads == [1]
    assert issued == [('', '', UID, KEY, FUTURE)] * 3
    assert [value['stage'] for value in events if 'stage' in value].count('retrying') == 2
    assert holder.uid == holder.access_key == '' and holder.expires == 0
    assert owned.device_token is None


def test_token_probe_is_not_an_action_stage(tmp_path, monkeypatch):
    owned, events, calls = runtime(tmp_path, monkeypatch)
    owned.device_token = token()
    owned._progress(dict(stage='token_probe'))
    assert owned._action_started is False
    assert owned.request.username == 'synthetic-user'
    assert owned.request.password == 'synthetic-password'
    assert owned.device_token is not None
