"""Read a signed-in MuMu client's local login state and exchange it at UO.

Status: **statically implemented, not tested against a real MuMu client.**
The channel is deliberately not enabled in ``channels.json`` or dispatched by
``read_device_token`` until a real signed-in-device exchange and game login
have been verified.  Call ``read_mumu_token`` directly for a real trial.

The MuMu SDK stores accounts in ``databases/mumu_sdk.db``.  The active
``MUMU_SDK_1.sdk_info`` is an AES-CBC/PKCS5Padding encrypted Java-serialized
``t1`` object.  Its key is derived from the Android ID visible to the target
application (not necessarily the shell's ``settings`` value), and its
``gameUid`` / ``gameToken`` fields are passed to UO ``bind.session`` as
``channel_user_id`` / ``channel_token``.  UO's returned ``user_id`` and
``session_id`` are the game channel credentials.

Every failure is a fixed reason code; device IDs, tokens, account data and
decryption errors are never included in returned values or exceptions.
"""
import hashlib
import json
import re
import sqlite3
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from time import monotonic

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

from ..device import adb_path_supported
from .common import (
    ADB_MISSING, AMBIGUOUS, DATABASE_MISSING, DeviceToken, EXCHANGE_FAILED,
    PROBE_SECONDS, ROOT_UNAVAILABLE, SCHEMA_UNKNOWN, STOPPED, TENCENT_REASONS,
    TIMEOUT, UNREADABLE, _ProbeTimeout, _budgeted_probe, _call, _ensure_root,
    _run, _stdout, _valid_package,
)

DATABASE = '/data/data/{package}/databases/mumu_sdk.db'
DEVICE_DATA = '/data/data/{package}/shared_prefs/device_data.xml'
DATABASE_SIDECARS = ('-wal', '-shm', '-journal')

EXCHANGE_URL = 'https://l1-uosdk-api.biligame.net/api/client/bind.session'
REASONS = TENCENT_REASONS

# Fixed UO identities from the MuMu client 11.7.2 (versionCode 354) manifest
# and resources.  The client's Constants.httpList also contains
# https://uosdk.biligame.com first; this reader uses the l1 endpoint already
# used by the other channel readers.  A client update may change the values.
APP_ID = '4058'
CP_ID = '1'
CHANNEL_ID = '65'
SDK_VERSION = '3.5.6'
CHANNEL_SDK_VERSION = '1.9.0'
CHANNEL_SDK_TYPE = '0'
APP_KEY = '9d3d0ccf7f1c4ec99e27b81cbf75a863'
USER_AGENT = 'Mozilla/5.0 UO-SDK-Client'

# The active SDK record is com.mumu.services.external.hex.t1.  Its field names
# are the obfuscated names actually written by the client.  The descriptor
# below is the exact field order in ObjectOutputStream: primitive fields
# followed by object fields sorted by field name.
T1_CLASS = 'com.mumu.services.external.hex.t1'
T1_SUID = 2138614225190320778
T1_FIELDS = (
    ('I', 'a', None),
    ('Z', 'h', None),
    ('Z', 'i', None),
    ('Z', 'j', None),
    ('Z', 'k', None),
    ('Z', 'l', None),
    ('Z', 'm', None),
    ('Z', 'n', None),
    ('L', 'b', 'Ljava/lang/String;'),
    ('L', 'c', 'Ljava/lang/String;'),
    ('L', 'd', 'Ljava/lang/String;'),
    ('L', 'e', 'Ljava/lang/String;'),
    ('L', 'f', 'Ljava/lang/String;'),
    ('L', 'g', 'Ljava/lang/String;'),
    ('L', 'o', 'Ljava/lang/String;'),
)
T1_BOOL_FIELDS = ('h', 'i', 'j', 'k', 'l', 'm', 'n')
T1_STRING_FIELDS = ('b', 'c', 'd', 'e', 'f', 'g', 'o')

_MAX_ACCOUNT_FILE = 65_536
_MAX_DESCRIPTOR_TEXT = 1_024
_MAX_FIELD_BYTES = 16_384
_MAX_JSON = 65_536
_ZERO_IV = b'\x00' * 16
_EXCHANGE_EXCLUDED = frozenset(('item_name', 'item_desc', 'feign_sign', 'token', 'sign', 'appkey'))
_DIGITS = re.compile(r'[0-9]{1,32}\Z')


class _Failure(Exception):
    """Internal fixed-reason failure; never carries credential or crypto text."""

    def __init__(self, code):
        self.code = code


def _modified_utf8(raw):
    """Decode Java DataInput's modified UTF-8 (used for String values)."""
    units = []
    index = 0
    while index < len(raw):
        first = raw[index]
        if 0x01 <= first <= 0x7f:
            units.append(first)
            index += 1
        elif first & 0xe0 == 0xc0:
            if index + 1 >= len(raw) or raw[index + 1] & 0xc0 != 0x80:
                raise _Failure(SCHEMA_UNKNOWN)
            units.append(((first & 0x1f) << 6) | (raw[index + 1] & 0x3f))
            index += 2
        elif first & 0xf0 == 0xe0:
            if (index + 2 >= len(raw) or raw[index + 1] & 0xc0 != 0x80
                    or raw[index + 2] & 0xc0 != 0x80):
                raise _Failure(SCHEMA_UNKNOWN)
            units.append(((first & 0x0f) << 12) | ((raw[index + 1] & 0x3f) << 6)
                         | (raw[index + 2] & 0x3f))
            index += 3
        else:
            # Modified UTF-8 never uses four-byte sequences or a literal NUL.
            raise _Failure(SCHEMA_UNKNOWN)
    chars = []
    index = 0
    while index < len(units):
        unit = units[index]
        if 0xd800 <= unit <= 0xdbff:
            if index + 1 >= len(units) or not 0xdc00 <= units[index + 1] <= 0xdfff:
                raise _Failure(SCHEMA_UNKNOWN)
            chars.append(chr(0x10000 + ((unit - 0xd800) << 10) + (units[index + 1] - 0xdc00)))
            index += 2
        elif 0xdc00 <= unit <= 0xdfff:
            raise _Failure(SCHEMA_UNKNOWN)
        else:
            chars.append(chr(unit))
            index += 1
    return ''.join(chars)


class _Wire:
    """Minimal bounded reader for the fixed Java serialization stream."""

    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, count):
        if type(count) is not int or count < 0 or self.pos + count > len(self.data):
            raise _Failure(SCHEMA_UNKNOWN)
        value = self.data[self.pos:self.pos + count]
        self.pos += count
        return value

    def u1(self):
        return self.take(1)[0]

    def u2(self):
        return int.from_bytes(self.take(2), 'big')

    def u4(self):
        return int.from_bytes(self.take(4), 'big')

    def u8(self):
        return int.from_bytes(self.take(8), 'big')

    def text(self, limit):
        raw = self.take(self.u2())
        if len(raw) > limit:
            raise _Failure(SCHEMA_UNKNOWN)
        return _modified_utf8(raw)


def _read_serial_string(wire):
    tag = wire.u1()
    if tag == 0x70:
        return None
    if tag == 0x74:
        length = wire.u2()
    elif tag == 0x7c:
        length = wire.u8()
    else:
        raise _Failure(SCHEMA_UNKNOWN)
    if length > _MAX_FIELD_BYTES:
        raise _Failure(SCHEMA_UNKNOWN)
    return _modified_utf8(wire.take(length))


def _read_t1(data):
    """Parse only the exact serialized ``t1`` shape emitted by MuMu SDK."""
    wire = _Wire(data)
    if wire.take(4) != b'\xac\xed\x00\x05' or wire.u1() != 0x73 or wire.u1() != 0x72:
        raise _Failure(SCHEMA_UNKNOWN)
    if wire.text(_MAX_DESCRIPTOR_TEXT) != T1_CLASS or wire.u8() != T1_SUID:
        raise _Failure(SCHEMA_UNKNOWN)
    if wire.u1() != 0x02 or wire.u2() != len(T1_FIELDS):
        raise _Failure(SCHEMA_UNKNOWN)

    next_handle = 0x7e0001
    type_handle = None
    for typecode, name, type_name in T1_FIELDS:
        if chr(wire.u1()) != typecode or wire.text(_MAX_DESCRIPTOR_TEXT) != name:
            raise _Failure(SCHEMA_UNKNOWN)
        if typecode != 'L':
            continue
        tag = wire.u1()
        if tag == 0x74:
            if wire.text(_MAX_DESCRIPTOR_TEXT) != type_name:
                raise _Failure(SCHEMA_UNKNOWN)
            type_handle = next_handle
            next_handle += 1
        elif tag == 0x71:
            if type_handle is None or wire.u4() != type_handle:
                raise _Failure(SCHEMA_UNKNOWN)
        else:
            raise _Failure(SCHEMA_UNKNOWN)

    if wire.u1() != 0x78 or wire.u1() != 0x70:
        raise _Failure(SCHEMA_UNKNOWN)

    account_uid = int.from_bytes(wire.take(4), 'big', signed=True)
    booleans = {}
    for name in T1_BOOL_FIELDS:
        value = wire.u1()
        if value not in (0, 1):
            raise _Failure(SCHEMA_UNKNOWN)
        booleans[name] = bool(value)
    strings = {name: _read_serial_string(wire) for name in T1_STRING_FIELDS}
    if wire.pos != len(data):
        raise _Failure(SCHEMA_UNKNOWN)

    return {
        'uid': account_uid,
        'username': strings['c'],
        'game_uid': strings['f'],
        'user_token': strings['b'],
        'game_token': strings['d'],
        'platform_token': strings['e'],
        'mobile': strings['g'],
        'matrix_token': strings['o'],
        'prior_login': booleans['h'],
        'login': booleans['i'],
        'bind_mobile': booleans['j'],
        'set_password': booleans['k'],
        'registered': booleans['l'],
        'last_password_login': booleans['m'],
        'bind_wechat': booleans['n'],
    }


def _valid_android_id(value):
    return (type(value) is str and 15 <= len(value) <= 128
            and value != '9774d56d682e549c'
            and all(0x21 <= ord(char) <= 0x7e for char in value))


def _derive_key(android_id):
    """Derive the MuMu SDK AES key from the target app's scoped Android ID."""
    key = bytearray(hashlib.md5(('ANDROID_ID_4_LOGIN:' + android_id).encode('utf-8')).digest())
    state = 0x7f
    for index, value in enumerate(key):
        state = (state ^ ((value * 60863847) & 0xff)) & 0xff
        key[index] = state
    return bytes(key)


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
    if type(raw) is not str or not raw or len(raw) > _MAX_JSON:
        raise _Failure(SCHEMA_UNKNOWN)
    try:
        info = json.loads(raw)
    except (TypeError, ValueError):
        raise _Failure(SCHEMA_UNKNOWN) from None
    if type(info) is not dict:
        raise _Failure(SCHEMA_UNKNOWN)
    device = {}
    for name in ('bd_id', 'old_buvid', 'cur_buvid'):
        value = info.get(name)
        if type(value) is not str or not value or len(value) > 4096:
            raise _Failure(SCHEMA_UNKNOWN)
        device[name] = value
    android_id = info.get('android_id')
    if not _valid_android_id(android_id):
        # The original SDK falls back to Build.SERIAL for an invalid ID.  That
        # fallback is not available through this read-only path; fail closed.
        raise _Failure(SCHEMA_UNKNOWN)
    oaid = info.get('oaid')
    if oaid is None:
        oaid = ''
    if type(oaid) is not str or len(oaid) > 4096:
        raise _Failure(SCHEMA_UNKNOWN)
    return raw, device, android_id, oaid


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


def _valid_ascii(value, maximum):
    return (type(value) is str and 0 < len(value) <= maximum and value.isascii()
            and all(0x21 <= ord(char) <= 0x7e for char in value))


def _validate_account(account):
    if type(account['uid']) is not int or account['uid'] <= 0:
        raise _Failure(SCHEMA_UNKNOWN)
    if account['prior_login'] is not True:
        raise _Failure(SCHEMA_UNKNOWN)
    if account['login'] is not True or not _valid_ascii(account['user_token'], 4096):
        raise _Failure(DATABASE_MISSING)
    if (not _valid_ascii(account['game_uid'], 128)
            or not _valid_ascii(account['game_token'], 4096)):
        raise _Failure(SCHEMA_UNKNOWN)
    username = account['username']
    if (username is not None and (type(username) is not str or len(username) > 512
                                  or any(char in username for char in '\r\n\x00'))):
        raise _Failure(SCHEMA_UNKNOWN)
    return account


def _decrypt_account(blob, key):
    if type(blob) is not bytes or not blob or len(blob) > _MAX_ACCOUNT_FILE \
            or len(blob) % AES.block_size:
        raise _Failure(SCHEMA_UNKNOWN)
    try:
        plain = unpad(AES.new(key, AES.MODE_CBC, iv=_ZERO_IV).decrypt(blob), AES.block_size)
    except ValueError:
        raise _Failure(SCHEMA_UNKNOWN) from None
    return _validate_account(_read_t1(plain))


def _read_account(local, key):
    connection = _open_readonly(local)
    try:
        if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='MUMU_SDK_1'").fetchone() is None:
            raise _Failure(SCHEMA_UNKNOWN)
        columns = {row[1] for row in connection.execute('PRAGMA table_info(MUMU_SDK_1)')}
        if not {'sdk_flag', 'sdk_info'} <= columns:
            raise _Failure(SCHEMA_UNKNOWN)
        rows = connection.execute(
            'SELECT sdk_flag, sdk_info FROM MUMU_SDK_1 WHERE sdk_flag = 1').fetchall()
    except sqlite3.Error:
        raise _Failure(UNREADABLE) from None
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass
    if not rows:
        raise _Failure(DATABASE_MISSING)
    if len(rows) != 1:
        raise _Failure(AMBIGUOUS)
    flag, blob = rows[0]
    if type(flag) is not int or flag != 1:
        raise _Failure(SCHEMA_UNKNOWN)
    return _decrypt_account(blob, key)


def _build_form(account, raw_device_info, device, oaid, now_ms):
    form = {
        'oaid': oaid,
        'cp_id': CP_ID,
        'app_id': APP_ID,
        'channel_id': CHANNEL_ID,
        'udid': '',
        'channel_sdk_type': CHANNEL_SDK_TYPE,
        'sdk_version': SDK_VERSION,
        'bd_info': raw_device_info,
        'bd_id': device['bd_id'],
        'oldBuvid': device['old_buvid'],
        'curBuvid': device['cur_buvid'],
        'channel_sdk_version': CHANNEL_SDK_VERSION,
        'timestamp': str(int(now_ms)),
        'auth_info_type': '',
        'auth_info': '',
        'auth_stats': '0',
        'channel_user_id': account['game_uid'],
        'channel_token': account['game_token'],
        'age': '0',
    }
    if account['username'] is not None:
        form['channel_username'] = account['username']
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
            or not session.isascii() or any(char in session for char in '\r\n\x00')):
        raise _Failure(EXCHANGE_FAILED)
    # MuMu's t1 has no readable expiry field; 0 records "unknown".
    return DeviceToken(uid, session, 0)


def _pull(probe, remote, local, *, optional):
    pulled = _call(probe, ['pull', remote, local], timeout=20)
    if pulled.returncode == 0:
        return True
    exists = _call(probe, ['shell', 'ls', remote], timeout=10)
    if exists.returncode == 1 and not _stdout(exists).strip():
        if optional:
            return False
        raise _Failure(DATABASE_MISSING)
    raise _Failure(UNREADABLE)


def read_mumu_token(adb_path, serial, package, *, stopped=lambda: False, runner=None,
                    post=None, now_ms=None, clock=monotonic, budget=PROBE_SECONDS):
    """Return a DeviceToken or a fixed reason code; **not yet device-tested**.

    ``runner`` is the ADB test seam and ``post`` the HTTP test seam.  The only
    network request is the fixed UO ``bind.session`` POST.  The caller must
    keep this feature behind its unverified-channel guard until a real MuMu
    account has passed both the exchange and the game protocol login.
    """
    if stopped():
        return STOPPED
    if not _valid_package(package):
        return SCHEMA_UNKNOWN
    if runner is None and not adb_path_supported(adb_path):
        return ADB_MISSING
    run = ((lambda args, **kwargs: _run(adb_path, serial, args, **kwargs))
           if runner is None else runner)
    deadline = clock() + budget
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    probe = _budgeted_probe(run, deadline, clock)

    try:
        if not _ensure_root(probe, stopped):
            return STOPPED if stopped() else ROOT_UNAVAILABLE
        remote_db = DATABASE.format(package=package)
        remote_device = DEVICE_DATA.format(package=package)
        with tempfile.TemporaryDirectory(prefix='pcr_maa_mumu_token_') as directory:
            local_db = str(Path(directory) / 'mumu_sdk.db')
            if not _pull(probe, remote_db, local_db, optional=False):
                raise _Failure(DATABASE_MISSING)
            for suffix in DATABASE_SIDECARS:
                if stopped():
                    return STOPPED
                _pull(probe, remote_db + suffix, local_db + suffix, optional=True)
            local_device = str(Path(directory) / 'device_data.xml')
            if not _pull(probe, remote_device, local_device, optional=False):
                raise _Failure(DATABASE_MISSING)
            if stopped():
                return STOPPED
            try:
                raw_info, device, android_id, oaid = _read_device_data(local_device)
                key = _derive_key(android_id)
                account = _read_account(local_db, key)
            except _Failure as failure:
                return failure.code
        if stopped():
            return STOPPED
        form = _build_form(account, raw_info, device, oaid, now_ms)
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
        return _parse_exchange(response)
    except _ProbeTimeout:
        return STOPPED if stopped() else TIMEOUT
    except _Failure as failure:
        return failure.code
    except Exception:
        return STOPPED if stopped() else UNREADABLE
