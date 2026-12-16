"""Exchange the emulator's YSDK WeChat/QQ login for a 应用宝 game token.

On the Tencent ``cn-tencent`` client the durable login state is the YSDK
WeChat or QQ session.  The SDK stores the token encrypted, while the real
``access_token`` is the ``access_token`` cookie for ``.qq.com`` maintained by
the same client.  The game exchanges ``open_id + access_token`` at UO's
``bind.session`` endpoint for the ``user_id`` / ``session_id`` pair that is
passed to Unity as ``uid`` / ``token`` and later used as the channel game
login credentials.  The request is the same for both login types except for
``tencent_type`` (``weixin`` / ``qq``).

This module reads only the files strictly needed for that exchange from a
rooted emulator, performs one HTTPS request to the fixed UO endpoint and
returns a ``DeviceToken``.  Every failure is a fixed reason code; cookie,
token, open_id and session values are never logged or formatted.
"""
import hashlib
import json
import math
import re
import sqlite3
import subprocess
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from time import monotonic

from ..device import adb_path_supported
from .device_token import (
    ADB_MISSING, AMBIGUOUS, DATABASE_MISSING, EXPIRED, PROBE_SECONDS,
    ROOT_UNAVAILABLE, SCHEMA_UNKNOWN, STOPPED, TIMEOUT, UNREADABLE,
    DeviceToken, _ProbeTimeout, _call, _ensure_root, _run, _stdout,
)

COOKIE_DB = '/data/data/{package}/app_webview/Default/Cookies'
WXUSER_DB = '/data/data/{package}/databases/WXUser'
QQUSER_DB = '/data/data/{package}/databases/QQUser'
DEVICE_DATA = '/data/data/{package}/shared_prefs/device_data.xml'

EXCHANGE_URL = 'https://l1-uosdk-api.biligame.net/api/client/bind.session'
EXCHANGE_FAILED = 'device_token_exchange_failed'
REASONS = frozenset((
    ADB_MISSING, ROOT_UNAVAILABLE, STOPPED, TIMEOUT, DATABASE_MISSING,
    SCHEMA_UNKNOWN, UNREADABLE, EXPIRED, AMBIGUOUS, EXCHANGE_FAILED,
))

EXPIRY_MARGIN_MS = 60_000

# Fixed identities read from the 应用宝 client 11.7.2 (versionCode 354)
# metadata/resources.  A client update may change them; the exchange then
# fails with the fixed reason code and password/uid+access_key login stays
# available as the explicit fallback.
APP_ID = '4058'
CP_ID = '1'
CHANNEL_ID = '48'
SDK_VERSION = '3.5.6'
CHANNEL_SDK_VERSION = '1.9.0'
APP_KEY = '9d3d0ccf7f1c4ec99e27b81cbf75a863'
USER_AGENT = 'Mozilla/5.0 UO-SDK-Client'

_PACKAGE = re.compile(r'[A-Za-z][A-Za-z0-9_.]{0,127}\Z')
_DIGITS = re.compile(r'[0-9]{1,32}\Z')
_EXCHANGE_EXCLUDED = frozenset(('item_name', 'item_desc', 'feign_sign', 'token', 'sign', 'appkey'))


class _Failure(Exception):
    """Internal fixed-reason failure; never carries credential text."""

    def __init__(self, code):
        self.code = code


def _open_readonly(path):
    try:
        connection = sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True)
    except sqlite3.Error:
        raise _Failure(UNREADABLE) from None
    try:
        check = connection.execute('PRAGMA integrity_check').fetchone()
    except sqlite3.Error:
        connection.close()
        raise _Failure(UNREADABLE) from None
    if check is None or check[0] != 'ok':
        connection.close()
        raise _Failure(UNREADABLE)
    return connection


def _read_cookie_token(local):
    connection = _open_readonly(local)
    try:
        if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cookies'").fetchone() is None:
            raise _Failure(SCHEMA_UNKNOWN)
        columns = {row[1] for row in connection.execute('PRAGMA table_info(cookies)')}
        if not {'host_key', 'name', 'value'} <= columns:
            raise _Failure(SCHEMA_UNKNOWN)
        rows = connection.execute(
            "SELECT value FROM cookies WHERE name='access_token' "
            "AND host_key IN ('.qq.com', 'qq.com')").fetchall()
        if not rows:
            raise _Failure(DATABASE_MISSING)
        if len(rows) != 1:
            raise _Failure(AMBIGUOUS)
        value = rows[0][0]
        if (type(value) is not str or not 0 < len(value) <= 4096
                or not value.isascii() or any(c in value for c in '\r\n\x00')):
            raise _Failure(SCHEMA_UNKNOWN)
        return value
    except sqlite3.Error:
        raise _Failure(UNREADABLE) from None
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


def _expiry_ms(value):
    if type(value) is bool:
        raise _Failure(SCHEMA_UNKNOWN)
    if type(value) is str:
        value = value.strip()
        if not value or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?\Z', value):
            raise _Failure(SCHEMA_UNKNOWN)
    if type(value) not in (int, float, str):
        raise _Failure(SCHEMA_UNKNOWN)
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise _Failure(SCHEMA_UNKNOWN) from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise _Failure(SCHEMA_UNKNOWN)
    return int(round(seconds * 1000))


def _read_accounts(local, table, platform):
    """Return ``(platform, open_id, expiry, nickname, is_active)`` rows."""
    connection = _open_readonly(local)
    try:
        if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is None:
            raise _Failure(SCHEMA_UNKNOWN)
        columns = {row[1] for row in connection.execute('PRAGMA table_info("' + table + '")')}
        if not {'open_id', 'access_token_expire', 'nickname', 'is_active'} <= columns:
            raise _Failure(SCHEMA_UNKNOWN)
        rows = connection.execute(
            'SELECT open_id, access_token_expire, nickname, is_active FROM "' + table + '"').fetchall()
        return [(platform, *row) for row in rows]
    except sqlite3.Error:
        raise _Failure(UNREADABLE) from None
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


def _read_device_data(local):
    try:
        root = ET.parse(local).getroot()
    except (ET.ParseError, OSError):
        raise _Failure(UNREADABLE) from None
    values = {}
    for element in root:
        name = element.get('name')
        if name:
            values[name] = element.text if element.tag == 'string' else element.get('value', '')
    raw = values.get('bd_info_cache')
    if type(raw) is not str or not raw:
        raise _Failure(SCHEMA_UNKNOWN)
    try:
        info = json.loads(raw)
    except (TypeError, ValueError):
        raise _Failure(SCHEMA_UNKNOWN) from None
    if type(info) is not dict:
        raise _Failure(SCHEMA_UNKNOWN)
    required = ('udid', 'bd_id', 'old_buvid', 'cur_buvid')
    for name in required:
        value = info.get(name)
        if type(value) is not str or not value or len(value) > 4096:
            raise _Failure(SCHEMA_UNKNOWN)
    oaid = info.get('oaid') or ''
    if type(oaid) is not str or len(oaid) > 4096:
        raise _Failure(SCHEMA_UNKNOWN)
    return raw, {name: info[name] for name in required}, oaid


def _build_form(open_id, token, nickname, raw_device_info, device, oaid, now_ms, platform):
    form = {
        'app_id': APP_ID,
        'cp_id': CP_ID,
        'channel_id': CHANNEL_ID,
        'udid': device['udid'],
        'channel_sdk_type': 'udid',
        'sdk_version': SDK_VERSION,
        'bd_info': raw_device_info,
        'bd_id': device['bd_id'],
        'oldBuvid': device['old_buvid'],
        'curBuvid': device['cur_buvid'],
        'channel_sdk_version': CHANNEL_SDK_VERSION,
        'timestamp': str(int(now_ms)),
        'auth_stats': '0',
        'channel_user_id': open_id,
        'channel_token': token,
        'tencent_type': platform,
        'age': '0',
    }
    if oaid:
        form['oaid'] = oaid
    if nickname:
        form['channel_username'] = nickname
    return form


def _sign(form):
    content = ''.join(str(form[key]) for key in sorted(form)
                      if key.lower() not in _EXCHANGE_EXCLUDED and str(form[key]) != '')
    return hashlib.md5((content + APP_KEY).encode('utf-8')).hexdigest()


def _post_exchange(form, *, post=None, timeout=15.0):
    headers = {
        'User-Agent': USER_AGENT,
        'X-Game-Trace-Id': uuid.uuid4().hex,
        'X-Game-Request-Id': str(uuid.uuid4()),
    }
    if post is None:
        import requests
        return requests.post(EXCHANGE_URL, data=form, headers=headers, timeout=timeout,
                             allow_redirects=False)
    return post(EXCHANGE_URL, data=form, headers=headers, timeout=timeout)


def _parse_exchange(response):
    status = getattr(response, 'status_code', None)
    if status != 200:
        raise _Failure(EXCHANGE_FAILED)
    text = getattr(response, 'text', '')
    if type(text) is not str or len(text) > 65_536:
        raise _Failure(EXCHANGE_FAILED)
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        raise _Failure(EXCHANGE_FAILED) from None
    if type(payload) is not dict:
        raise _Failure(EXCHANGE_FAILED)
    code = payload.get('code')
    if type(code) is bool or str(code) != '0':
        raise _Failure(EXCHANGE_FAILED)
    uid = payload.get('user_id')
    session = payload.get('session_id')
    if type(uid) is int:
        uid = str(uid)
    if (type(uid) is not str or _DIGITS.fullmatch(uid) is None or int(uid) <= 0
            or type(session) is not str or not 0 < len(session) <= 4096
            or not session.isascii() or any(c in session for c in '\r\n\x00')):
        raise _Failure(EXCHANGE_FAILED)
    return DeviceToken(uid, session, 0)


def read_tencent_token(adb_path, serial, package, *, stopped=lambda: False, runner=None,
                       post=None, now_ms=None, clock=monotonic, budget=PROBE_SECONDS):
    """Return a DeviceToken or one fixed reason code; never log credential values.

    ``runner`` is the same test seam as ``device_token.read_sdk_token`` and
    ``post`` is the HTTP test seam.  The token exchange is one request to the
    fixed UO endpoint; the returned ``expires`` is the active YSDK token expiry
    in milliseconds because the client derives the game session from it.
    """
    if stopped():
        return STOPPED
    if type(package) is not str or _PACKAGE.fullmatch(package) is None:
        return SCHEMA_UNKNOWN
    if runner is None and not adb_path_supported(adb_path):
        return ADB_MISSING
    run = ((lambda args, **kwargs: _run(adb_path, serial, args, **kwargs))
           if runner is None else runner)
    deadline = clock() + budget
    if now_ms is None:
        now_ms = int(time.time() * 1000)

    def probe(args, *, timeout):
        remaining = deadline - clock()
        if remaining <= 0:
            raise _ProbeTimeout
        try:
            result = run(args, timeout=min(timeout, remaining))
        except subprocess.TimeoutExpired:
            if remaining <= timeout:
                raise _ProbeTimeout from None
            raise
        if clock() >= deadline:
            raise _ProbeTimeout
        return result

    try:
        if not _ensure_root(probe, stopped):
            return STOPPED if stopped() else ROOT_UNAVAILABLE
        files = (
            (COOKIE_DB.format(package=package), 'Cookies', False),
            (WXUSER_DB.format(package=package), 'WXUser', True),
            (QQUSER_DB.format(package=package), 'QQUser', True),
            (DEVICE_DATA.format(package=package), 'device_data.xml', False),
        )
        with tempfile.TemporaryDirectory(prefix='pcr_maa_uo_token_') as directory:
            for remote, name, optional in files:
                if stopped():
                    return STOPPED
                local = str(Path(directory) / name)
                pulled = _call(probe, ['pull', remote, local], timeout=20)
                if stopped():
                    return STOPPED
                if pulled.returncode != 0:
                    exists = _call(probe, ['shell', 'ls', remote], timeout=10)
                    if exists.returncode == 1 and not _stdout(exists).strip():
                        if optional:
                            continue
                        return DATABASE_MISSING
                    return UNREADABLE
            try:
                token = _read_cookie_token(str(Path(directory) / 'Cookies'))
                rows = []
                for name, table, platform in (('WXUser', 'wx_user_info', 'weixin'),
                                              ('QQUser', 'qq_user_info', 'qq')):
                    local = Path(directory) / name
                    if local.exists():
                        rows.extend(_read_accounts(str(local), table, platform))
                active = [row for row in rows if row[4] == 1]
                if len(active) != 1:
                    return DATABASE_MISSING if not active else AMBIGUOUS
                platform, open_id, expires, nickname, _ = active[0]
                if (type(open_id) is not str or not 0 < len(open_id) <= 512
                        or not open_id.isascii() or any(c in open_id for c in '\r\n\x00')):
                    raise _Failure(SCHEMA_UNKNOWN)
                if type(nickname) is not str:
                    raise _Failure(SCHEMA_UNKNOWN)
                expires_ms = _expiry_ms(expires)
                if expires_ms <= now_ms + EXPIRY_MARGIN_MS:
                    raise _Failure(EXPIRED)
                raw_info, device, oaid = _read_device_data(str(Path(directory) / 'device_data.xml'))
            except _Failure as failure:
                return failure.code
        if stopped():
            return STOPPED
        form = _build_form(open_id, token, nickname, raw_info, device, oaid, now_ms, platform)
        form['sign'] = _sign(form)
        remaining = deadline - clock()
        if remaining <= 0:
            raise _ProbeTimeout
        try:
            response = _post_exchange(form, post=post, timeout=min(15.0, remaining))
        except Exception:
            return STOPPED if stopped() else EXCHANGE_FAILED
        if stopped():
            return STOPPED
        if clock() >= deadline:
            raise _ProbeTimeout
        result = _parse_exchange(response)
        result.expires = expires_ms
        return result
    except _ProbeTimeout:
        return STOPPED if stopped() else TIMEOUT
    except _Failure as failure:
        return failure.code
    except Exception:
        return STOPPED if stopped() else UNREADABLE
