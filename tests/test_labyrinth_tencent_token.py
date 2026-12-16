"""Offline checks for the 应用宝 YSDK/UO device-token exchange."""
import hashlib
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace as NS
from xml.sax.saxutils import escape

import pytest

from pcr_maa.labyrinth import tencent_token as tt

PKG = 'com.tencent.tmgp.bilibili.priconne'
NOW = 1_800_000_000_000
UID = '2026121522324301000000'
SESSION = 'synthetic-session-id-for-offline-test'
OPENID = 'synthetic-open-id'
QQ_OPENID = 'SYNTHETICQQOPENID000000000000000'
QQ_NICKNAME = 'synthetic-qq-nickname'
COOKIE_TOKEN = 'synthetic-real-ysdk-access-token'
NICKNAME = 'synthetic-nickname'


def build_sqlite(path, script, rows):
    con = sqlite3.connect(path)
    try:
        con.executescript(script)
        for sql, values in rows:
            con.execute(sql, values)
        con.commit()
    finally:
        con.close()
    return Path(path).read_bytes()


def make_files(tmp_path, *, cookie_rows=None, wx_rows=None, qq_rows=None, device_data=None):
    cookie_rows = [('.qq.com', 'access_token', COOKIE_TOKEN), ('.bilibili.com', 'buvid3', 'ignored')] \
        if cookie_rows is None else cookie_rows
    wx_rows = [(OPENID, NOW / 1000 + 7200, NICKNAME, 1)] if wx_rows is None else wx_rows
    cookies = build_sqlite(
        tmp_path / 'Cookies',
        'CREATE TABLE cookies(host_key TEXT, name TEXT, value TEXT);',
        [('INSERT INTO cookies VALUES (?,?,?)', row) for row in cookie_rows])
    wxuser = build_sqlite(
        tmp_path / 'WXUser',
        'CREATE TABLE wx_user_info(open_id TEXT, access_token_expire REAL, nickname TEXT, is_active INTEGER);',
        [('INSERT INTO wx_user_info VALUES (?,?,?,?)', row) for row in wx_rows])
    qq_rows = [] if qq_rows is None else qq_rows
    qquser = build_sqlite(
        tmp_path / 'QQUser',
        'CREATE TABLE qq_user_info(open_id TEXT, access_token_expire REAL, nickname TEXT, is_active INTEGER);',
        [('INSERT INTO qq_user_info VALUES (?,?,?,?)', row) for row in qq_rows])
    info = {'udid': 'synthetic-udid', 'bd_id': 'synthetic-bd-id',
            'old_buvid': 'synthetic-buvid', 'cur_buvid': 'synthetic-buvid', 'oaid': ''}
    if device_data is None:
        device_data = ('<map><string name="bd_info_cache">' + escape(json.dumps(info))
                       + '</string></map>')
    return {
        tt.COOKIE_DB.format(package=PKG): cookies,
        tt.WXUSER_DB.format(package=PKG): wxuser,
        tt.QQUSER_DB.format(package=PKG): qquser,
        tt.DEVICE_DATA.format(package=PKG): device_data.encode('utf-8'),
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
    return tt.read_tencent_token('synthetic-adb.exe', '127.0.0.1:65530', PKG, **options), adb, post


def test_reads_cookie_state_and_returns_uid_session_and_expiry(tmp_path):
    token, adb, post = read(tmp_path)
    assert isinstance(token, tt.DeviceToken)
    assert (token.uid, token.access_key, token.expires) == (UID, SESSION, NOW + 7_200_000)
    assert UID not in repr(token) and SESSION not in repr(token)
    assert UID not in str(token) and SESSION not in str(token)
    token.clear()
    assert token.uid == token.access_key == '' and token.expires == 0
    assert len(adb.pulled) == 4
    assert post.calls and all(call['url'] == tt.EXCHANGE_URL for call in post.calls)


def test_exchange_request_matches_calibrated_uo_fields_and_signature(tmp_path):
    token, adb, post = read(tmp_path)
    form = post.calls[0]['data']
    headers = post.calls[0]['headers']
    assert form['app_id'] == tt.APP_ID == '4058'
    assert form['cp_id'] == '1' and form['channel_id'] == '48'
    assert form['channel_user_id'] == OPENID
    assert form['channel_token'] == COOKIE_TOKEN
    assert form['tencent_type'] == 'weixin'
    assert form['channel_username'] == NICKNAME
    assert form['udid'] == 'synthetic-udid' and form['bd_id'] == 'synthetic-bd-id'
    assert form['sdk_version'] == '3.5.6' and form['channel_sdk_version'] == '1.9.0'
    assert form['auth_stats'] == '0' and form['age'] == '0'
    assert 'oaid' not in form and 'appkey' not in form
    assert headers['User-Agent'] == 'Mozilla/5.0 UO-SDK-Client'
    assert headers['X-Game-Trace-Id'] and headers['X-Game-Request-Id']
    unsigned = {key: value for key, value in form.items() if key != 'sign'}
    excluded = {'item_name', 'item_desc', 'feign_sign', 'token', 'sign', 'appkey'}
    content = ''.join(str(unsigned[key]) for key in sorted(unsigned)
                      if key.lower() not in excluded and str(unsigned[key]) != '')
    assert form['sign'] == hashlib.md5((content + tt.APP_KEY).encode('utf-8')).hexdigest()


def test_uses_only_read_only_adb_commands_and_removes_temporary_copies(tmp_path):
    token, adb, post = read(tmp_path)
    assert isinstance(token, tt.DeviceToken)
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
    assert isinstance(token, tt.DeviceToken)
    second = tmp_path / 'second'; second.mkdir()
    token, adb, post = read(second, adb_kwargs={'root_result': 1})
    assert token == tt.ROOT_UNAVAILABLE and not adb.pulled and not post.calls


def test_missing_or_unreadable_device_files_are_fixed_reasons(tmp_path):
    files = make_files(tmp_path)
    missing = tt.COOKIE_DB.format(package=PKG)
    result, adb, post = read(tmp_path, files=files, adb_kwargs={'missing': [missing]})
    assert result == tt.DATABASE_MISSING and not post.calls


@pytest.mark.parametrize('wx_rows', [[], [(OPENID, NOW / 1000 + 7200, NICKNAME, 1), ('other', NOW / 1000 + 7200, 'n', 1)]])
def test_empty_or_ambiguous_wechat_accounts_do_not_exchange(tmp_path, wx_rows):
    files = make_files(tmp_path, wx_rows=wx_rows)
    result, adb, post = read(tmp_path, files=files)
    assert result == (tt.DATABASE_MISSING if not wx_rows else tt.AMBIGUOUS)
    assert not post.calls


def test_missing_cookie_token_is_database_missing(tmp_path):
    files = make_files(tmp_path, cookie_rows=[('.bilibili.com', 'buvid3', 'only-visitor')])
    result, adb, post = read(tmp_path, files=files)
    assert result == tt.DATABASE_MISSING and not post.calls


@pytest.mark.parametrize('expiry', [NOW / 1000 - 1, NOW / 1000 + 59, 'not-a-timestamp', None, True])
def test_expired_or_invalid_expiry_never_exchanges(tmp_path, expiry):
    files = make_files(tmp_path, wx_rows=[(OPENID, expiry, NICKNAME, 1)])
    result, adb, post = read(tmp_path, files=files)
    assert result in (tt.EXPIRED, tt.SCHEMA_UNKNOWN)
    assert not post.calls


@pytest.mark.parametrize('device_data', [
    '<map></map>', '<map><string name="bd_info_cache">not-json</string></map>',
    '<map><string name="bd_info_cache">' + escape(json.dumps({'udid': 'u'})) + '</string></map>',
])
def test_invalid_device_info_is_schema_unknown(tmp_path, device_data):
    files = make_files(tmp_path, device_data=device_data)
    result, adb, post = read(tmp_path, files=files)
    assert result == tt.SCHEMA_UNKNOWN and not post.calls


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
    assert result == tt.EXCHANGE_FAILED
    assert len(post.calls) == 1


def test_stopped_and_timeout_map_to_fixed_reasons(tmp_path):
    files = make_files(tmp_path)
    stopped = [False]
    result, adb, post = read(tmp_path, files=files,
                             adb_kwargs={'stopped': stopped}, stopped=lambda: stopped[0])
    assert result == tt.STOPPED and not post.calls
    clock = [0.0]
    result, adb, post = read(tmp_path, files=files, clock=lambda: clock[0],
                             adb_kwargs={'clock': clock, 'step': 100.0}, budget=30.0)
    assert result == tt.TIMEOUT and not post.calls


def test_qq_login_uses_qq_open_id_and_tencent_type(tmp_path):
    files = make_files(tmp_path,
                       wx_rows=[(OPENID, 0, '', 0)],
                       qq_rows=[(QQ_OPENID, NOW / 1000 + 7200, QQ_NICKNAME, 1)])
    token, adb, post = read(tmp_path, files=files)
    assert isinstance(token, tt.DeviceToken)
    assert (token.uid, token.access_key, token.expires) == (UID, SESSION, NOW + 7_200_000)
    form = post.calls[0]['data']
    assert form['tencent_type'] == 'qq'
    assert form['channel_user_id'] == QQ_OPENID
    assert form['channel_token'] == COOKIE_TOKEN
    assert form['channel_username'] == QQ_NICKNAME


def test_qq_login_rejects_expired_active_qq_token(tmp_path):
    files = make_files(tmp_path,
                       wx_rows=[(OPENID, NOW / 1000 + 7200, NICKNAME, 0)],
                       qq_rows=[(QQ_OPENID, NOW / 1000 - 1, QQ_NICKNAME, 1)])
    result, adb, post = read(tmp_path, files=files)
    assert result == tt.EXPIRED and not post.calls


def test_both_active_platforms_are_ambiguous(tmp_path):
    files = make_files(tmp_path,
                       wx_rows=[(OPENID, NOW / 1000 + 7200, NICKNAME, 1)],
                       qq_rows=[(QQ_OPENID, NOW / 1000 + 7200, QQ_NICKNAME, 1)])
    result, adb, post = read(tmp_path, files=files)
    assert result == tt.AMBIGUOUS and not post.calls


def test_missing_account_db_is_optional_when_the_other_platform_is_active(tmp_path):
    files = make_files(tmp_path)
    missing = tt.QQUSER_DB.format(package=PKG)
    result, adb, post = read(tmp_path, files=files, adb_kwargs={'missing': [missing]})
    assert isinstance(result, tt.DeviceToken) and post.calls


def test_only_inactive_accounts_are_database_missing(tmp_path):
    files = make_files(tmp_path,
                       wx_rows=[(OPENID, NOW / 1000 + 7200, NICKNAME, 0)],
                       qq_rows=[(QQ_OPENID, NOW / 1000 + 7200, QQ_NICKNAME, 0)])
    result, adb, post = read(tmp_path, files=files)
    assert result == tt.DATABASE_MISSING and not post.calls


def test_missing_adb_path_is_reported_without_running(tmp_path):
    result = tt.read_tencent_token(str(tmp_path / 'missing-adb.exe'), 'serial', PKG,
                                   now_ms=NOW, clock=lambda: 0.0)
    assert result == tt.ADB_MISSING


def test_invalid_package_is_schema_unknown(tmp_path):
    result = tt.read_tencent_token('synthetic-adb.exe', 'serial', 'bad package!', now_ms=NOW)
    assert result == tt.SCHEMA_UNKNOWN
