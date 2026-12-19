"""Offline checks for the OPPO GCSDK ticket/UO device-token exchange."""
import base64
import hashlib
import json
import struct
from pathlib import Path
from types import SimpleNamespace as NS
from xml.sax.saxutils import escape

import pytest
from Crypto.Cipher import AES

from pcr_maa.device_token import oppo as oo

PKG = 'com.bilibili.priconne.nearme.gamecenter'
NOW = 1_800_000_000_000
UID = '2026121522324301000000'
SESSION = 'synthetic-session-id-for-offline-test'
TICKET = 'synthetic-oppo-ticket-value'
ALTID = 'g202612190000000001'
NICKNAME = '测试昵称'
CRYPT_UID = 'c3ludGhldGljLWNyeXB0VWlk'


def _utf(value):
    raw = value.encode('ascii')
    return len(raw).to_bytes(2, 'big') + raw


def _serial_string(value):
    raw = value.encode('ascii')
    return b'\x74' + len(raw).to_bytes(2, 'big') + raw


def java_map(entries):
    """Serialize exactly the HashMap<String,String> shape written by GCSDK."""
    out = bytearray(b'\xac\xed\x00\x05')
    out += b'\x73\x72' + _utf('java.util.HashMap') + oo.HASHMAP_SUID + b'\x03\x00\x02'
    out += b'F' + _utf('loadFactor') + b'I' + _utf('threshold')
    out += b'\x78\x70' + struct.pack('>fI', 0.75, 12)
    out += b'\x77\x08' + (16).to_bytes(4, 'big') + len(entries).to_bytes(4, 'big')
    for key, value in entries:
        out += _serial_string(key) + _serial_string(value)
    out += b'\x78'
    return bytes(out)


def encrypt_account(account):
    raw = json.dumps(account, ensure_ascii=False).encode('utf-8')
    raw += b'\x00' * (-len(raw) % 16)
    encrypted = AES.new(oo.AES_KEY, AES.MODE_CBC, iv=oo.AES_KEY).encrypt(raw)
    return base64.b64encode(encrypted).decode('ascii')


def account(**overrides):
    value = {
        'channel': 0, 'cryptUid': CRYPT_UID, 'lastLoginDate': NOW, 'lastLoginUser': True,
        'loginTimes': 1, 'recentAltId': ALTID, 'ticket': TICKET, 'tokenKey': 'synthetic-token-key',
        'uid': '123456789', 'username': NICKNAME,
    }
    value.update(overrides)
    return value


def make_files(tmp_path, *, accounts=None, meta_bytes=None, device_data=None, age=31):
    accounts = [account()] if accounts is None else accounts
    if meta_bytes is None:
        meta_bytes = java_map([(CRYPT_UID, encrypt_account(item)) for item in accounts])
    info = {'udid': 'synthetic-udid', 'bd_id': 'synthetic-bd-id',
            'old_buvid': 'synthetic-buvid', 'cur_buvid': 'synthetic-buvid', 'oaid': ''}
    if device_data is None:
        device_data = ('<map><string name="bd_info_cache">' + escape(json.dumps(info))
                       + '</string></map>')
    open_prefs = '<map>'
    if age is not None:
        open_prefs += f'<int name="SP_KEY_ANTI_AGE" value="{age}"/>'
    open_prefs += '</map>'
    return {
        oo.ACCOUNT_PREFS.format(package=PKG): meta_bytes,
        oo.DEVICE_DATA.format(package=PKG): device_data.encode('utf-8'),
        oo.NEARME_PREFS.format(package=PKG): open_prefs.encode('utf-8'),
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
    return oo.read_oppo_token('synthetic-adb.exe', '127.0.0.1:65530', PKG, **options), adb, post


def test_reads_gcsdk_account_and_returns_uid_session(tmp_path):
    token, adb, post = read(tmp_path)
    assert isinstance(token, oo.DeviceToken)
    assert (token.uid, token.access_key, token.expires) == (UID, SESSION, 0)
    assert UID not in repr(token) and SESSION not in repr(token)
    assert UID not in str(token) and SESSION not in str(token)
    token.clear()
    assert token.uid == token.access_key == '' and token.expires == 0
    assert len(adb.pulled) == 3
    assert post.calls and all(call['url'] == oo.EXCHANGE_URL for call in post.calls)


def test_exchange_request_matches_oppo_uo_fields_and_signature(tmp_path):
    token, adb, post = read(tmp_path)
    form = post.calls[0]['data']
    headers = post.calls[0]['headers']
    assert form['app_id'] == oo.APP_ID == '4058'
    assert form['cp_id'] == '1' and form['channel_id'] == '17'
    assert form['sdk_version'] == '3.5.6' and form['channel_sdk_version'] == '2.0.0.1'
    assert form['channel_sdk_type'] == '0'
    assert form['channel_user_id'] == ALTID
    assert form['oppo_ssoid'] == ALTID
    assert form['channel_token'] == TICKET
    assert form['channel_username'] == NICKNAME
    assert form['age'] == '31' and form['auth_stats'] == '0'
    assert form['udid'] == 'synthetic-udid' and form['bd_id'] == 'synthetic-bd-id'
    assert 'tencent_type' not in form and 'oaid' not in form and 'appkey' not in form
    assert headers['User-Agent'] == 'Mozilla/5.0 UO-SDK-Client'
    assert headers['X-Game-Trace-Id'] and headers['X-Game-Request-Id']
    unsigned = {key: value for key, value in form.items() if key != 'sign'}
    excluded = {'item_name', 'item_desc', 'feign_sign', 'token', 'sign', 'appkey'}
    content = ''.join(str(unsigned[key]) for key in sorted(unsigned)
                      if key.lower() not in excluded and str(unsigned[key]) != '')
    assert form['sign'] == hashlib.md5((content + oo.APP_KEY).encode('utf-8')).hexdigest()


def test_uses_only_read_only_adb_commands_and_removes_temporary_copies(tmp_path):
    token, adb, post = read(tmp_path)
    assert isinstance(token, oo.DeviceToken)
    for call in adb.calls:
        assert call[0] in ('root', 'wait-for-device', 'pull') or call[:2] == ['shell', 'id'] \
            or call[:2] == ['shell', 'ls']
    assert not any(any(word in ' '.join(call) for word in ('am ', 'force-stop', 'start', 'input', 'tap', 'swipe'))
                   for call in adb.calls)
    for _, local in adb.pulled:
        assert not Path(local).exists() and not Path(local).parent.exists()


def test_root_is_requested_only_when_needed_and_failure_skips_pulls(tmp_path):
    token, adb, post = read(tmp_path)
    assert adb.calls[:2] == [['shell', 'id'], ['root']]
    assert isinstance(token, oo.DeviceToken)
    second = tmp_path / 'second'; second.mkdir()
    token, adb, post = read(second, adb_kwargs={'root_result': 1})
    assert token == oo.ROOT_UNAVAILABLE and not adb.pulled and not post.calls


@pytest.mark.parametrize('remote_key', ['ACCOUNT_PREFS', 'DEVICE_DATA', 'NEARME_PREFS'])
def test_missing_required_device_files_are_fixed_reasons(tmp_path, remote_key):
    files = make_files(tmp_path)
    missing = getattr(oo, remote_key).format(package=PKG)
    result, adb, post = read(tmp_path, files=files, adb_kwargs={'missing': [missing]})
    assert result == oo.DATABASE_MISSING and not post.calls


@pytest.mark.parametrize('accounts,expected', [
    ([account(lastLoginUser=False)], oo.DATABASE_MISSING),
    ([account(lastLoginUser=True), account(lastLoginUser=True)], oo.AMBIGUOUS),
])
def test_no_or_multiple_active_accounts_do_not_exchange(tmp_path, accounts, expected):
    result, adb, post = read(tmp_path, files=make_files(tmp_path, accounts=accounts))
    assert result == expected and not post.calls


def test_unique_active_account_is_selected_among_multiple(tmp_path):
    other = account(lastLoginUser=False, ticket='other-ticket', recentAltId='g-other', username='other')
    active = account(lastLoginUser=True)
    total = make_files(tmp_path, accounts=[other, active])
    token, adb, post = read(tmp_path, files=total)
    assert isinstance(token, oo.DeviceToken)
    form = post.calls[0]['data']
    assert form['channel_token'] == TICKET and form['channel_user_id'] == ALTID
    assert form['channel_username'] == NICKNAME


@pytest.mark.parametrize('meta_bytes', [
    b'', b'not-java', b'\xac\xed\x00\x05\x73\x72', java_map([(CRYPT_UID, 'not-base64!!')]),
    java_map([(CRYPT_UID, base64.b64encode(b'x' * 32).decode())]),
    java_map([(CRYPT_UID, encrypt_account({'lastLoginUser': True}))]),
    java_map([(CRYPT_UID, encrypt_account(account(ticket='')))]),
    java_map([(CRYPT_UID, encrypt_account(account(recentAltId='')))]),
])
def test_invalid_encrypted_account_is_schema_unknown(tmp_path, meta_bytes):
    result, adb, post = read(tmp_path, files=make_files(tmp_path, meta_bytes=meta_bytes))
    assert result == oo.SCHEMA_UNKNOWN and not post.calls


@pytest.mark.parametrize('device_data', [
    '<map></map>', '<map><string name="bd_info_cache">not-json</string></map>',
    '<map><string name="bd_info_cache">' + escape(json.dumps({'udid': 'u'})) + '</string></map>',
])
def test_invalid_device_info_is_schema_unknown(tmp_path, device_data):
    files = make_files(tmp_path, device_data=device_data)
    result, adb, post = read(tmp_path, files=files)
    assert result == oo.SCHEMA_UNKNOWN and not post.calls


@pytest.mark.parametrize('age', ['not-a-number', '200', '-1'])
def test_invalid_age_is_schema_unknown(tmp_path, age):
    result, adb, post = read(tmp_path, files=make_files(tmp_path, age=age))
    assert result == oo.SCHEMA_UNKNOWN and not post.calls


def test_missing_age_defaults_to_zero_and_optional_fields_follow_account(tmp_path):
    files = make_files(tmp_path, accounts=[account(username='')], age=None)
    token, adb, post = read(tmp_path, files=files)
    assert isinstance(token, oo.DeviceToken)
    form = post.calls[0]['data']
    assert form['age'] == '0' and 'channel_username' not in form


def test_nonempty_oaid_is_included_in_exchange(tmp_path):
    info = {'udid': 'synthetic-udid', 'bd_id': 'synthetic-bd-id',
            'old_buvid': 'synthetic-buvid', 'cur_buvid': 'synthetic-buvid',
            'oaid': 'synthetic-oaid'}
    device_data = ('<map><string name="bd_info_cache">' + escape(json.dumps(info))
                   + '</string></map>')
    token, adb, post = read(tmp_path, files=make_files(tmp_path, device_data=device_data))
    assert isinstance(token, oo.DeviceToken)
    assert post.calls[0]['data']['oaid'] == 'synthetic-oaid'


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
    assert result == oo.EXCHANGE_FAILED
    assert len(post.calls) == 1


def test_stopped_and_timeout_map_to_fixed_reasons(tmp_path):
    files = make_files(tmp_path)
    stopped = [False]
    result, adb, post = read(tmp_path, files=files,
                             adb_kwargs={'stopped': stopped}, stopped=lambda: stopped[0])
    assert result == oo.STOPPED and not post.calls
    clock = [0.0]
    result, adb, post = read(tmp_path, files=files, clock=lambda: clock[0],
                             adb_kwargs={'clock': clock, 'step': 100.0}, budget=30.0)
    assert result == oo.TIMEOUT and not post.calls


def test_missing_adb_path_is_reported_without_running(tmp_path):
    result = oo.read_oppo_token(str(tmp_path / 'missing-adb.exe'), 'serial', PKG,
                                now_ms=NOW, clock=lambda: 0.0)
    assert result == oo.ADB_MISSING


def test_invalid_package_is_schema_unknown(tmp_path):
    result = oo.read_oppo_token('synthetic-adb.exe', 'serial', 'bad package!', now_ms=NOW)
    assert result == oo.SCHEMA_UNKNOWN
