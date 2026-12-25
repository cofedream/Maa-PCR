"""Read the OPPO channel's signed-in game ticket and exchange it at UO.

The OPPO ``cn-oppo`` client uses HeyTap GCSDK plus Bilibili UO SDK.  GCSDK
keeps the current account's ``ticket`` (the UO channel token), ``recentAltId``
(the UO channel user id / ``oppo_ssoid``) and nickname in the encrypted Java
preferences file ``app_plugins/.Og.meta.crypt``.  This module reads a private
temporary copy, decrypts the account JSON in memory, and performs the single
signed HTTPS ``bind.session`` request that returns the game channel
``user_id`` / ``session_id`` pair.

Only the files required for that exchange are read; every failure is a fixed
reason code and token values are never logged or formatted.  The ticket is
an opaque cached credential with no local expiry field, so the returned
``DeviceToken.expires`` is 0 (unknown); a rejected exchange asks the player
to sign in again in the game.
"""
import base64
import binascii
import hashlib
import json
import re
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from time import monotonic

from Crypto.Cipher import AES

from ..device import adb_path_supported
from .common import (
    ADB_MISSING, AMBIGUOUS, DATABASE_MISSING, DeviceToken, EXCHANGE_FAILED,
    PROBE_SECONDS, ROOT_UNAVAILABLE, SCHEMA_UNKNOWN, STOPPED, TENCENT_REASONS, TIMEOUT,
    UNREADABLE, _ProbeTimeout, _budgeted_probe, _call, _ensure_root, _run,
    _stdout, _valid_package,
)

ACCOUNT_PREFS = '/data/data/{package}/app_plugins/.Og.meta.crypt'
DEVICE_DATA = '/data/data/{package}/shared_prefs/device_data.xml'
NEARME_PREFS = '/data/data/{package}/shared_prefs/com.nearme.gamecenter.open.xml'

EXCHANGE_URL = 'https://l1-uosdk-api.biligame.net/api/client/bind.session'
REASONS = TENCENT_REASONS

# Fixed GCSDK CryptUtil material read from the OPPO client 11.7.2 (354).
AES_KEY = b'rt16j45t/WEtA/6T'
HASHMAP_SUID = bytes.fromhex('0507dac1c31660d1')

# Fixed UO identities read from the OPPO client 11.7.2 (354) manifest/resources.
APP_ID = '4058'
CP_ID = '1'
CHANNEL_ID = '17'
SDK_VERSION = '3.5.6'
CHANNEL_SDK_VERSION = '2.0.0.1'
CHANNEL_SDK_TYPE = '0'
APP_KEY = '9d3d0ccf7f1c4ec99e27b81cbf75a863'
USER_AGENT = 'Mozilla/5.0 UO-SDK-Client'

_DIGITS = re.compile(r'[0-9]{1,32}\Z')
_EXCHANGE_EXCLUDED = frozenset(('item_name', 'item_desc', 'feign_sign', 'token', 'sign', 'appkey'))
_TRIM = bytes(range(0x21))


class _Failure(Exception):
    """Internal fixed-reason failure; never carries credential text."""

    def __init__(self, code):
        self.code = code


class _Wire:
    """Minimal reader for the Java-serialized HashMap<String,String> GCSDK writes."""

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

    def utf(self):
        raw = self.take(self.u2())
        try:
            return raw.decode('ascii')
        except UnicodeDecodeError:
            raise _Failure(SCHEMA_UNKNOWN) from None

    def string(self):
        tag = self.u1()
        if tag == 0x74:
            length = self.u2()
        elif tag == 0x7c:
            length = self.u8()
        else:
            raise _Failure(SCHEMA_UNKNOWN)
        raw = self.take(length)
        try:
            return raw.decode('ascii')
        except UnicodeDecodeError:
            raise _Failure(SCHEMA_UNKNOWN) from None


def _read_account_map(data):
    """Return the HashMap entries, accepting only the GCSDK HashMap shape."""
    wire = _Wire(data)
    if wire.take(4) != b'\xac\xed\x00\x05':
        raise _Failure(SCHEMA_UNKNOWN)
    if wire.u1() != 0x73 or wire.u1() != 0x72:
        raise _Failure(SCHEMA_UNKNOWN)
    if wire.utf() != 'java.util.HashMap':
        raise _Failure(SCHEMA_UNKNOWN)
    if wire.take(8) != HASHMAP_SUID:
        raise _Failure(SCHEMA_UNKNOWN)
    flags = wire.u1()
    fields = []
    for _ in range(wire.u2()):
        typecode = wire.u1()
        name = wire.utf()
        if typecode in b'L[':
            wire.string()
        fields.append((typecode, name))
    if flags != 0x03 or fields != [(ord('F'), 'loadFactor'), (ord('I'), 'threshold')]:
        raise _Failure(SCHEMA_UNKNOWN)
    if wire.u1() != 0x78 or wire.u1() != 0x70:
        raise _Failure(SCHEMA_UNKNOWN)
    wire.take(4)  # float loadFactor
    wire.take(4)  # int threshold
    block = bytearray()
    while len(block) < 8:
        tag = wire.u1()
        if tag == 0x77:
            block.extend(wire.take(wire.u1()))
        elif tag == 0x7a:
            block.extend(wire.take(wire.u4()))
        else:
            raise _Failure(SCHEMA_UNKNOWN)
    if len(block) != 8:
        raise _Failure(SCHEMA_UNKNOWN)
    size = int.from_bytes(block[4:8], 'big')
    if not 0 <= size <= 1024:
        raise _Failure(SCHEMA_UNKNOWN)
    entries = []
    for _ in range(size):
        entries.append((wire.string(), wire.string()))
    if wire.u1() != 0x78 or wire.pos != len(data):
        raise _Failure(SCHEMA_UNKNOWN)
    return entries


def _decrypt_account(value):
    """Decrypt one GCSDK AccountInfo value and return its decoded JSON object."""
    if type(value) is not str or not 0 < len(value) <= 131072:
        raise _Failure(SCHEMA_UNKNOWN)
    try:
        ciphertext = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise _Failure(SCHEMA_UNKNOWN) from None
    if not ciphertext or len(ciphertext) % 16:
        raise _Failure(SCHEMA_UNKNOWN)
    try:
        raw = AES.new(AES_KEY, AES.MODE_CBC, iv=AES_KEY).decrypt(ciphertext)
        text = raw.strip(_TRIM).decode('utf-8')
        account = json.loads(text)
    except (ValueError, UnicodeDecodeError):
        raise _Failure(SCHEMA_UNKNOWN) from None
    if type(account) is not dict:
        raise _Failure(SCHEMA_UNKNOWN)
    return account


def _read_account(local):
    try:
        data = Path(local).read_bytes()
    except OSError:
        raise _Failure(UNREADABLE) from None
    entries = _read_account_map(data)
    if not entries:
        raise _Failure(DATABASE_MISSING)
    active = []
    for _, value in entries:
        account = _decrypt_account(value)
        if type(account.get('lastLoginUser')) is not bool:
            raise _Failure(SCHEMA_UNKNOWN)
        if account['lastLoginUser']:
            active.append(account)
    if len(active) != 1:
        raise _Failure(DATABASE_MISSING if not active else AMBIGUOUS)
    account = active[0]
    ticket = account.get('ticket')
    altid = account.get('recentAltId')
    username = account.get('username')
    if (type(ticket) is not str or not 0 < len(ticket) <= 4096 or not ticket.isascii()
            or any(ord(char) < 0x21 or ord(char) > 0x7e for char in ticket)):
        raise _Failure(SCHEMA_UNKNOWN)
    if (type(altid) is not str or not 0 < len(altid) <= 128 or not altid.isascii()
            or any(ord(char) < 0x21 or ord(char) > 0x7e for char in altid)):
        raise _Failure(SCHEMA_UNKNOWN)
    if (type(username) is not str or len(username) > 512
            or any(char in username for char in '\r\n\x00')):
        raise _Failure(SCHEMA_UNKNOWN)
    return ticket, altid, username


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


def _read_age(local):
    try:
        root = ET.parse(local).getroot()
    except (ET.ParseError, OSError):
        raise _Failure(UNREADABLE) from None
    for element in root:
        if element.get('name') != 'SP_KEY_ANTI_AGE':
            continue
        raw = element.text if element.tag == 'string' else element.get('value', '')
        raw = (raw or '').strip()
        if not raw:
            return '0'
        if re.fullmatch(r'[0-9]{1,3}\Z', raw) is None or int(raw) > 150:
            raise _Failure(SCHEMA_UNKNOWN)
        return str(int(raw))
    return '0'


def _build_form(ticket, altid, username, raw_device_info, device, oaid, age, now_ms):
    form = {
        'app_id': APP_ID,
        'cp_id': CP_ID,
        'channel_id': CHANNEL_ID,
        'udid': device['udid'],
        'channel_sdk_type': CHANNEL_SDK_TYPE,
        'sdk_version': SDK_VERSION,
        'bd_info': raw_device_info,
        'bd_id': device['bd_id'],
        'oldBuvid': device['old_buvid'],
        'curBuvid': device['cur_buvid'],
        'channel_sdk_version': CHANNEL_SDK_VERSION,
        'timestamp': str(int(now_ms)),
        'auth_stats': '0',
        'channel_user_id': altid,
        'channel_token': ticket,
        'age': age,
        'oppo_ssoid': altid,
    }
    if oaid:
        form['oaid'] = oaid
    if username:
        form['channel_username'] = username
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
    # OPPO's ticket has no readable expiry; 0 records "unknown" (not used for checks).
    return DeviceToken(uid, session, 0)


def read_oppo_token(adb_path, serial, package, *, stopped=lambda: False, runner=None,
                    post=None, now_ms=None, clock=monotonic, budget=PROBE_SECONDS):
    """Return a DeviceToken or one fixed reason code; never log credential values.

    ``runner`` is the adb test seam and ``post`` the HTTP test seam.  The only
    network request is the fixed UO ``bind.session`` POST.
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
        files = (
            (ACCOUNT_PREFS.format(package=package), 'account_meta.crypt', False),
            (DEVICE_DATA.format(package=package), 'device_data.xml', False),
            (NEARME_PREFS.format(package=package), 'nearme_prefs.xml', False),
        )
        with tempfile.TemporaryDirectory(prefix='pcr_maa_oppo_token_') as directory:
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
                ticket, altid, username = _read_account(str(Path(directory) / 'account_meta.crypt'))
                raw_info, device, oaid = _read_device_data(str(Path(directory) / 'device_data.xml'))
                age = _read_age(str(Path(directory) / 'nearme_prefs.xml'))
            except _Failure as failure:
                return failure.code
        if stopped():
            return STOPPED
        form = _build_form(ticket, altid, username, raw_info, device, oaid, age, now_ms)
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
