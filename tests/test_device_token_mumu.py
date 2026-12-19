"""Offline checks for the statically implemented, *not device-tested* MuMu reader.

The encrypted fixtures are synthetic.  The Java serialization shape and key
derivation were cross-checked against the decompiled ``t1``/``m2`` logic; no
real MuMu account, database, game token or UO response is used here.
"""
import hashlib
import json
import sqlite3
import struct
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS
from xml.sax.saxutils import escape

import pytest
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from pcr_maa.device_token import (
    CHANNEL_UNSUPPORTED, READER_SERVERS, read_device_token, read_mumu_token,
)
from pcr_maa.device_token import mumu as mm

PKG = 'com.bilibili.priconne.yofun.mumu'
NOW = 1_800_000_000_000
UID = '2026121522324301000000'
SESSION = 'synthetic-session-id-for-offline-test'
ANDROID_ID = '0123456789abcdef'
# Independent Java implementation of m2.a(context)/m2.a(String) for ANDROID_ID.
KEY = bytes.fromhex('b65c78d78672a8b48f5f55dbee1f7176')
JAVA_FIXTURE_SHA256 = 'deae8833a0221c1725d2300af4f18b621e2f7ab41c0955b566bf23e459b712d8'
USER_TOKEN = 'synthetic-user-token'
GAME_UID = 'synthetic-game-uid'
GAME_TOKEN = 'synthetic-game-token'
PLATFORM_TOKEN = 'synthetic-platform-token'
MATRIX_TOKEN = 'synthetic-matrix-token'
NICKNAME = 'Tester'
ACCOUNT_UID = 123456789


def mutf8(text):
    """Encode one Python string as Java's modified UTF-8 for a TC_STRING."""
    out = bytearray()
    for char in text:
        code = ord(char)
        if code > 0xffff:
            code -= 0x10000
            units = (0xd800 + (code >> 10), 0xdc00 + (code & 0x3ff))
        else:
            units = (code,)
        for unit in units:
            if 0x0001 <= unit <= 0x7f:
                out.append(unit)
            elif unit <= 0x7ff:
                out += bytes((0xc0 | (unit >> 6), 0x80 | (unit & 0x3f)))
            else:
                out += bytes((0xe0 | (unit >> 12), 0x80 | ((unit >> 6) & 0x3f),
                              0x80 | (unit & 0x3f)))
    return bytes(out)


def serial_utf(text):
    raw = mutf8(text)
    return len(raw).to_bytes(2, 'big') + raw


def serial_string(value):
    if value is None:
        return b'\x70'
    raw = mutf8(value)
    return b'\x74' + len(raw).to_bytes(2, 'big') + raw


def serialize_t1(**overrides):
    """Serialize the exact t1 stream shape for a synthetic account."""
    fields = {
        'uid': ACCOUNT_UID,
        'username': NICKNAME,
        'game_uid': GAME_UID,
        'user_token': USER_TOKEN,
        'game_token': GAME_TOKEN,
        'platform_token': PLATFORM_TOKEN,
        'mobile': '',
        'matrix_token': MATRIX_TOKEN,
        'prior_login': True,
        'login': True,
        'bind_mobile': False,
        'set_password': True,
        'registered': False,
        'last_password_login': False,
        'bind_wechat': False,
    }
    fields.update(overrides)
    out = bytearray(b'\xac\xed\x00\x05\x73\x72')
    out += serial_utf(mm.T1_CLASS) + struct.pack('>q', mm.T1_SUID) + b'\x02'
    out += len(mm.T1_FIELDS).to_bytes(2, 'big')
    first_type = True
    for typecode, name, type_name in mm.T1_FIELDS:
        out += typecode.encode('ascii') + serial_utf(name)
        if typecode == 'L':
            if first_type:
                out += b'\x74' + serial_utf(type_name)
                first_type = False
            else:
                out += b'\x71' + struct.pack('>I', 0x7e0001)
    out += b'\x78\x70' + struct.pack('>i', fields['uid'])
    for name in ('prior_login', 'login', 'bind_mobile', 'set_password',
                 'registered', 'last_password_login', 'bind_wechat'):
        out += bytes((1 if fields[name] else 0,))
    string_values = {
        'b': fields['user_token'], 'c': fields['username'], 'd': fields['game_token'],
        'e': fields['platform_token'], 'f': fields['game_uid'], 'g': fields['mobile'],
        'o': fields['matrix_token'],
    }
    for name in mm.T1_STRING_FIELDS:
        out += serial_string(string_values[name])
    return bytes(out)


def encrypt_serialized(serialized):
    encrypted = AES.new(KEY, AES.MODE_CBC, iv=b'\x00' * 16).encrypt(pad(serialized, 16))
    return encrypted


def encrypted_account(**overrides):
    return encrypt_serialized(serialize_t1(**overrides))


def row(flag=1, sdk_key='synthetic-sdk-key', blob=None):
    return (flag, sdk_key, encrypted_account() if blob is None else blob)


def make_db(tmp_path, rows):
    root = Path(tempfile.mkdtemp(dir=tmp_path))
    path = root / 'mumu_sdk.db'
    connection = sqlite3.connect(path)
    connection.execute(
        'create table MUMU_SDK_1(_id integer primary key autoincrement, '
        'sdk_flag INTEGER, sdk_key TEXT, sdk_info TEXT)')
    connection.executemany(
        'insert into MUMU_SDK_1(sdk_flag, sdk_key, sdk_info) values(?, ?, ?)', rows)
    connection.commit()
    connection.close()
    return path.read_bytes()


def device_info(**overrides):
    info = {
        'android_id': ANDROID_ID,
        'oaid': 'synthetic-oaid',
        'udid': 'synthetic-udid',
        'bd_id': 'synthetic-bd-id',
        'old_buvid': 'synthetic-old-buvid',
        'cur_buvid': 'synthetic-cur-buvid',
    }
    info.update(overrides)
    return info


def device_xml(info=None):
    info = device_info() if info is None else info
    return ('<map><string name="bd_info_cache">' + escape(json.dumps(info))
            + '</string></map>')


def make_files(tmp_path, *, rows=None, info=None, xml=None):
    rows = [row()] if rows is None else rows
    raw_xml = device_xml(info) if xml is None else xml
    return {
        mm.DATABASE.format(package=PKG): make_db(tmp_path, rows),
        mm.DEVICE_DATA.format(package=PKG): raw_xml.encode('utf-8'),
    }


class Adb:
    """Fake adb: serves remote fixtures on pull and records every command."""

    def __init__(self, files, *, missing=(), root_result=0, clock=None, step=0.0, stopped=None):
        self.files = files
        self.missing = set(missing)
        self.root_result = root_result
        self.clock = clock
        self.step = step
        self.stopped = stopped
        self.is_root = False
        self.calls = []
        self.pulled = []

    def __call__(self, args, *, timeout):
        self.calls.append(list(args))
        if self.clock is not None:
            self.clock[0] += self.step
        if args[:2] == ['shell', 'id']:
            return NS(returncode=0, stdout='uid=0(root)' if self.is_root else 'uid=2000(shell)', stderr='')
        if args == ['root']:
            if self.root_result == 0:
                self.is_root = True
            return NS(returncode=self.root_result, stdout='restarting adbd', stderr='')
        if args == ['wait-for-device']:
            return NS(returncode=0, stdout='', stderr='')
        if args and args[0] == 'pull':
            if self.stopped is not None:
                self.stopped[0] = True
            remote, local = args[1], args[2]
            if remote in self.missing or remote not in self.files:
                return NS(returncode=1, stdout='adb: error: failed to stat remote object', stderr='')
            Path(local).write_bytes(self.files[remote])
            self.pulled.append((remote, local))
            return NS(returncode=0, stdout='1 file pulled', stderr='')
        if args[:2] == ['shell', 'ls']:
            if args[2] in self.missing or args[2] not in self.files:
                return NS(returncode=1, stdout='', stderr='No such file or directory')
            return NS(returncode=0, stdout=args[2], stderr='')
        raise AssertionError('unexpected adb call: %r' % (args,))


class Post:
    def __init__(self, *, payload=None, status=200, text=None, error=None):
        self.payload = {'code': 0, 'user_id': UID, 'session_id': SESSION} if payload is None else payload
        self.status = status
        self.text = None if text is None else text
        self.error = error
        self.calls = []

    def __call__(self, url, *, data, headers, timeout):
        self.calls.append(dict(url=url, data=dict(data), headers=dict(headers), timeout=timeout))
        if self.error is not None:
            raise self.error
        text = self.text if self.text is not None else json.dumps(self.payload)
        return NS(status_code=self.status, text=text)


def read(tmp_path, *, files=None, adb_kwargs=None, post=None, **kwargs):
    files = make_files(tmp_path) if files is None else files
    adb = Adb(files, **(adb_kwargs or {}))
    post = Post() if post is None else post
    options = dict(runner=adb, post=post, now_ms=NOW, clock=lambda: 0.0)
    options.update(kwargs)
    return read_mumu_token('synthetic-adb.exe', '127.0.0.1:65530', PKG, **options), adb, post


def expected_sign(form):
    excluded = {'item_name', 'item_desc', 'feign_sign', 'token', 'sign', 'appkey'}
    content = ''.join(str(form[key]) for key in sorted(form)
                      if key.lower() not in excluded and str(form[key]) != '')
    return hashlib.md5((content + mm.APP_KEY).encode('utf-8')).hexdigest()


def test_reads_static_account_shape_and_returns_uid_session(tmp_path):
    token, adb, post = read(tmp_path)
    assert isinstance(token, mm.DeviceToken)
    assert (token.uid, token.access_key, token.expires) == (UID, SESSION, 0)
    assert UID not in repr(token) and SESSION not in repr(token)
    token.clear()
    assert token.uid == token.access_key == '' and token.expires == 0
    assert post.calls and all(call['url'] == mm.EXCHANGE_URL for call in post.calls)
    assert [Path(remote).name for remote, _ in adb.pulled] == ['mumu_sdk.db', 'device_data.xml']


def test_key_derivation_matches_independent_java_vector():
    assert mm._derive_key(ANDROID_ID) == KEY


def test_serialized_t1_matches_independent_java_fixture_bytes():
    # Compiled directly from the decompiled t1 source and serialized with JDK 21.
    assert hashlib.sha256(serialize_t1()).hexdigest() == JAVA_FIXTURE_SHA256
    assert mm._read_t1(serialize_t1())['game_token'] == GAME_TOKEN


def test_exchange_request_matches_static_mumu_uo_fields_and_signature(tmp_path):
    files = make_files(tmp_path)
    token, adb, post = read(tmp_path, files=files)
    assert isinstance(token, mm.DeviceToken)
    form = post.calls[0]['data']
    headers = post.calls[0]['headers']
    raw_info = json.dumps(device_info())
    assert form['app_id'] == mm.APP_ID == '4058'
    assert form['cp_id'] == '1' and form['channel_id'] == '65'
    assert form['sdk_version'] == '3.5.6' and form['channel_sdk_version'] == '1.9.0'
    assert form['channel_sdk_type'] == '0' and form['auth_stats'] == '0' and form['age'] == '0'
    assert form['channel_user_id'] == GAME_UID
    assert form['channel_token'] == GAME_TOKEN
    assert form['channel_username'] == NICKNAME
    assert form['channel_user_id'] != str(ACCOUNT_UID)
    assert form['channel_token'] != USER_TOKEN
    assert form['timestamp'] == str(NOW)
    assert form['udid'] == '' and form['auth_info_type'] == '' and form['auth_info'] == ''
    assert form['oaid'] == 'synthetic-oaid'
    assert form['bd_info'] == raw_info
    assert form['bd_id'] == 'synthetic-bd-id'
    assert form['oldBuvid'] == 'synthetic-old-buvid'
    assert form['curBuvid'] == 'synthetic-cur-buvid'
    assert 'appkey' not in form and form['sign'] == expected_sign(form)
    assert headers['User-Agent'] == 'Mozilla/5.0 UO-SDK-Client'
    assert headers['X-Game-Trace-Id'] and headers['X-Game-Request-Id']


def test_selects_unique_active_row_among_inactive_accounts(tmp_path):
    inactive = row(flag=0, sdk_key='inactive', blob=encrypted_account(
        game_uid='inactive-game-uid', game_token='inactive-game-token'))
    files = make_files(tmp_path, rows=[inactive, row(flag=1, sdk_key='active')])
    token, adb, post = read(tmp_path, files=files)
    assert isinstance(token, mm.DeviceToken)
    assert post.calls[0]['data']['channel_user_id'] == GAME_UID
    assert post.calls[0]['data']['channel_token'] == GAME_TOKEN


def test_no_active_or_multiple_active_rows_fail_closed(tmp_path):
    result, adb, post = read(tmp_path, files=make_files(tmp_path, rows=[]))
    assert result == mm.DATABASE_MISSING and not post.calls
    result, adb, post = read(tmp_path, files=make_files(tmp_path, rows=[row(flag=0)]))
    assert result == mm.DATABASE_MISSING and not post.calls
    result, adb, post = read(tmp_path, files=make_files(tmp_path, rows=[
        row(flag=1, sdk_key='one'), row(flag=1, sdk_key='two')]))
    assert result == mm.AMBIGUOUS and not post.calls


def test_logged_out_active_row_is_missing_but_inconsistent_flags_are_schema_unknown(tmp_path):
    result, adb, post = read(tmp_path, files=make_files(tmp_path, rows=[
        row(flag=1, blob=encrypted_account(login=False))]))
    assert result == mm.DATABASE_MISSING and not post.calls
    result, adb, post = read(tmp_path, files=make_files(tmp_path, rows=[
        row(flag=1, blob=encrypted_account(prior_login=False))]))
    assert result == mm.SCHEMA_UNKNOWN and not post.calls


@pytest.mark.parametrize('blob', [
    b'', b'not encrypted', b'x' * 16,
    encrypt_serialized(b'not-java'),
    encrypt_serialized(serialize_t1() + b'extra'),
    encrypted_account(game_token=''),
    encrypted_account(game_uid=''),
    encrypted_account(game_token='has space'),
    encrypted_account(username='bad\nname'),
])
def test_invalid_encrypted_or_decoded_account_is_schema_unknown(tmp_path, blob):
    result, adb, post = read(tmp_path, files=make_files(tmp_path, rows=[row(blob=blob)]))
    assert result == mm.SCHEMA_UNKNOWN and not post.calls


def test_wrong_serialized_version_uid_is_schema_unknown(tmp_path):
    wire = bytearray(serialize_t1())
    offset = 8 + len(mm.T1_CLASS.encode('ascii'))
    wire[offset] ^= 1
    result, adb, post = read(tmp_path, files=make_files(
        tmp_path, rows=[row(blob=encrypt_serialized(bytes(wire)))]))
    assert result == mm.SCHEMA_UNKNOWN and not post.calls


def test_mutf8_nickname_with_emoji_surrogate_pair_round_trips(tmp_path):
    nickname = '测试昵称😀'
    token, adb, post = read(tmp_path, files=make_files(
        tmp_path, rows=[row(blob=encrypted_account(username=nickname))]))
    assert isinstance(token, mm.DeviceToken)
    assert post.calls[0]['data']['channel_username'] == nickname


def test_null_username_is_omitted_like_client_user_param(tmp_path):
    token, adb, post = read(tmp_path, files=make_files(
        tmp_path, rows=[row(blob=encrypted_account(username=None))]))
    assert isinstance(token, mm.DeviceToken)
    assert 'channel_username' not in post.calls[0]['data']


def test_missing_oaid_is_sent_as_empty_field(tmp_path):
    info = device_info()
    del info['oaid']
    token, adb, post = read(tmp_path, files=make_files(tmp_path, info=info))
    assert isinstance(token, mm.DeviceToken)
    assert post.calls[0]['data']['oaid'] == ''


@pytest.mark.parametrize('info', [
    device_info(android_id=''),
    device_info(android_id='short'),
    device_info(android_id='9774d56d682e549c'),
    device_info(bd_id=''),
    device_info(old_buvid=None),
    device_info(cur_buvid=123),
    device_info(oaid=123),
])
def test_invalid_device_info_is_schema_unknown(tmp_path, info):
    result, adb, post = read(tmp_path, files=make_files(tmp_path, info=info))
    assert result == mm.SCHEMA_UNKNOWN and not post.calls


@pytest.mark.parametrize('raw_xml', [
    '<map></map>',
    '<map><string name="bd_info_cache">not-json</string></map>',
    '<map><string name="bd_info_cache">[1,2]</string></map>',
])
def test_wrong_device_xml_shape_is_schema_unknown(tmp_path, raw_xml):
    result, adb, post = read(tmp_path, files=make_files(tmp_path, xml=raw_xml))
    assert result == mm.SCHEMA_UNKNOWN and not post.calls


def test_malformed_device_xml_is_unreadable(tmp_path):
    result, adb, post = read(tmp_path, files=make_files(tmp_path, xml='<map>'))
    assert result == mm.UNREADABLE and not post.calls


def test_uses_only_read_only_adb_commands_and_removes_temporary_copies(tmp_path):
    token, adb, post = read(tmp_path)
    assert isinstance(token, mm.DeviceToken)
    for call in adb.calls:
        assert call[0] in ('root', 'wait-for-device', 'pull') or call[:2] == ['shell', 'id'] \
            or call[:2] == ['shell', 'ls']
    assert not any(any(word in ' '.join(call) for word in ('am ', 'force-stop', 'start', 'input', 'tap', 'swipe'))
                   for call in adb.calls)
    for _, local in adb.pulled:
        assert not Path(local).exists() and not Path(local).parent.exists()


def test_root_failure_skips_pulls_and_exchange(tmp_path):
    token, adb, post = read(tmp_path, adb_kwargs={'root_result': 1})
    assert token == mm.ROOT_UNAVAILABLE and not adb.pulled and not post.calls


@pytest.mark.parametrize('remote_key', ['DATABASE', 'DEVICE_DATA'])
def test_missing_required_device_files_are_fixed_reasons(tmp_path, remote_key):
    files = make_files(tmp_path)
    missing = getattr(mm, remote_key).format(package=PKG)
    result, adb, post = read(tmp_path, files=files, adb_kwargs={'missing': [missing]})
    assert result == mm.DATABASE_MISSING and not post.calls


@pytest.mark.parametrize('post', [
    Post(error=OSError('synthetic network failure')),
    Post(status=500, payload={}),
    Post(text='not json'),
    Post(payload={'code': -400, 'message': '账号登录失败'}),
    Post(payload={'code': -3, 'message': 'sign error'}),
    Post(payload={'code': 0, 'user_id': UID}),
    Post(payload={'code': 0, 'user_id': UID, 'session_id': ''}),
    Post(payload={'code': 0, 'user_id': 'bad', 'session_id': SESSION}),
])
def test_exchange_failures_return_fixed_reason(tmp_path, post):
    result, adb, post = read(tmp_path, post=post)
    assert result == mm.EXCHANGE_FAILED
    assert len(post.calls) == 1


def test_stopped_and_timeout_map_to_fixed_reasons(tmp_path):
    files = make_files(tmp_path)
    stopped = [False]
    result, adb, post = read(tmp_path, files=files,
                             adb_kwargs={'stopped': stopped}, stopped=lambda: stopped[0])
    assert result == mm.STOPPED and not post.calls
    clock = [0.0]
    result, adb, post = read(tmp_path, files=files, clock=lambda: clock[0],
                             adb_kwargs={'clock': clock, 'step': 100.0}, budget=30.0)
    assert result == mm.TIMEOUT and not post.calls


def test_missing_adb_path_is_reported_without_running(tmp_path):
    result = mm.read_mumu_token(str(tmp_path / 'missing-adb.exe'), 'serial', PKG,
                                now_ms=NOW, clock=lambda: 0.0)
    assert result == mm.ADB_MISSING


def test_invalid_package_is_schema_unknown(tmp_path):
    result = mm.read_mumu_token('synthetic-adb.exe', 'serial', 'bad package!', now_ms=NOW)
    assert result == mm.SCHEMA_UNKNOWN


def test_unverified_reader_is_exported_but_not_enabled_or_dispatched():
    assert mm.read_mumu_token is read_mumu_token
    assert 'cn-mumu' not in READER_SERVERS
    assert read_device_token('cn-mumu', 'missing-adb', 'serial', PKG) == CHANNEL_UNSUPPORTED
