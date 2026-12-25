"""Read the Xiaomi (MiGameSDK / MiLink) local login cache; fail closed before UO.

Status: **statically analysed only; deliberately fail-closed; not enabled.**

The Xiaomi ``com.bilibili.priconne.mi`` client embeds MiGameSDK
(``com.xiaomi.gamecenter.sdk.*``).  Its durable local login snapshot is the
MiLink account file ``files/milink_<AccountType.ordinal>`` inside the app's
private data directory.  ``MilinkAccount.b(AccountType)`` decrypts it with
``AESEncryption.b(bytes, ProDefine.p.getBytes())``: **AES/ECB/PKCS5Padding**
under the fixed 16-byte ASCII key ``waligamesdktoken``.  The plaintext is a
UTF-8 JSON object written by ``MilinkAccount.a()`` (``retCode``, ``uuid``,
``serviceToken``, ``securityKey``, ``passToken``, ``nickname``,
``headimgurl``, ``sex`` and some flags).

That snapshot is **not** the game credential.  UO (``MiGameSdkImpl``) receives
a runtime ``MiAccountInfo`` and posts ``channel_user_id = getUid()`` /
``channel_token = getSessionId()`` to its ``bind.session`` endpoint; the
returned ``user_id`` / ``session_id`` are the game credentials.  ``getSessionId``
is the ``openSession`` value of Xiaomi's online game-account login
(``MessageFactory.a -> ReqLoginAppAccount -> GameLastLoginInfo.session``): the
login page feeds it to ``ViewLoginLayout.a(J, String, int, long)`` which builds
``new MiAccountInfo(uid, openSession, null)``.  ``openSession`` is issued by
Xiaomi's servers from the cached ``serviceToken`` and is never written to the
MiLink file, and UO never persists the final ``User`` either (``User.save`` /
``load`` / ``clear`` have no callers in any dex).

This module therefore implements only what the APK bytecode fully determines:
a bounded, read-only ADB pull of the MiLink account candidates, AES-ECB
decryption and strict JSON validation.  ``read_xiaomi_account`` returns the
decoded snapshot for diagnostics/future work; ``read_xiaomi_token`` validates
the same snapshot and then returns the fixed reason
``device_token_xiaomi_online_session_required`` without any network request.
No path in this module builds a UO form, signs it or returns a ``DeviceToken``;
that exchange needs a locally available Xiaomi-issued session, which has not
been observed or verified on a real device.

Every failure is a fixed reason code; account values, tokens, device
identifiers and decryption errors are never included in returned values or
exceptions.
"""
import json
import tempfile
from pathlib import Path
from time import monotonic

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

from ..device import adb_path_supported
from .common import (
    ADB_MISSING, AMBIGUOUS, DATABASE_MISSING, PROBE_SECONDS, ROOT_UNAVAILABLE,
    SCHEMA_UNKNOWN, STOPPED, TENCENT_REASONS, TIMEOUT, UNREADABLE, _ProbeTimeout,
    XIAOMI_ONLINE_SESSION_REQUIRED, _budgeted_probe, _call, _ensure_root, _run,
    _stdout, _valid_package,
)

#: One MiLink account snapshot per ``AccountType.ordinal`` in Context.getFilesDir().
ACCOUNT_FILE = '/data/data/{package}/files/milink_{ordinal}'

#: ``ProDefine.p`` in the Xiaomi SDK: the fixed AES-128 key for the MiLink file.
ACCOUNT_KEY = b'waligamesdktoken'

#: ``com.xiaomi.gamecenter.sdk.utils.AccountType`` declaration order (ordinals).
ACCOUNT_TYPES = (
    'NOACCOUNT', 'XIAOMIClOUD', 'MITALK', 'LOCAL', 'MI', 'WX', 'QQ', 'WB', 'CANCEL',
)

#: Real login snapshots: XIAOMIClOUD(1) .. WB(7); NOACCOUNT(0)/CANCEL(8) are not accounts.
CANDIDATE_ORDINALS = tuple(range(1, 8))

#: Fixed reason returned by ``read_xiaomi_token`` after a valid local snapshot:
#: the UO ``channel_token`` (Xiaomi ``openSession``) is only issued online and is
#: not persisted in the MiLink file, so this reader never fabricates one.
ONLINE_SESSION_REQUIRED = XIAOMI_ONLINE_SESSION_REQUIRED
REASONS = TENCENT_REASONS | frozenset((ONLINE_SESSION_REQUIRED,))

# The keys MilinkAccount.a(String, AccountType) reads with JSONObject.opt*.
# Extra keys written by MilinkAccount.a() (loginStatus, hasInnerAvatar,
# hasInnerNickname, hasInnerSex, isSetGuide) are ignored by that parser and
# therefore tolerated here as well.
_INT_FIELDS = ('retCode', 'uuid', 'sex')
_STRING_FIELDS = ('serviceToken', 'securityKey', 'passToken', 'nickname', 'headimgurl')

_MAX_ACCOUNT_FILE = 131_072
_MAX_TOKEN = 8_192
_MAX_NICKNAME = 1_024
_MAX_URL = 8_192
_MAX_KEYS = 128


class _Failure(Exception):
    """Internal fixed-reason failure; never carries credential or crypto text."""

    def __init__(self, code):
        self.code = code


class XiaomiAccount:
    """Decoded MiLink login snapshot; ``repr`` never contains credential material.

    ``uuid`` is the numeric MiLink/account id (``optInt("uuid")`` widened to a
    long by the SDK) and ``service_token`` is the cached ``serviceToken`` used
    by the SDK for its online re-login.  Neither is a UO ``channel_token``.
    """

    __slots__ = (
        'account_type', 'ordinal', 'ret_code', 'uuid', 'service_token',
        'security_key', 'pass_token', 'nickname', 'headimgurl', 'sex',
        'has_avatar', 'has_nickname',
    )

    def __init__(self, ordinal, account_type, ret_code, uuid, service_token,
                 security_key, pass_token, nickname, headimgurl, sex,
                 has_avatar, has_nickname):
        self.ordinal = ordinal
        self.account_type = account_type
        self.ret_code = ret_code
        self.uuid = uuid
        self.service_token = service_token
        self.security_key = security_key
        self.pass_token = pass_token
        self.nickname = nickname
        self.headimgurl = headimgurl
        self.sex = sex
        self.has_avatar = has_avatar
        self.has_nickname = has_nickname

    def __repr__(self):
        return 'XiaomiAccount(<redacted>)'

    def clear(self):
        self.account_type = ''
        self.ordinal = 0
        self.ret_code = 0
        self.uuid = 0
        self.service_token = ''
        self.security_key = ''
        self.pass_token = ''
        self.nickname = ''
        self.headimgurl = ''
        self.sex = 0
        self.has_avatar = False
        self.has_nickname = False


def _printable_ascii(value, *, allow_empty, maximum):
    """Opaque SDK tokens: printable ASCII, no whitespace or control bytes."""
    if type(value) is not str or len(value) > maximum:
        return False
    if not value:
        return allow_empty
    return value.isascii() and all(0x21 <= ord(char) <= 0x7e for char in value)


def _free_text(value, *, allow_empty, maximum):
    if type(value) is not str or len(value) > maximum:
        return False
    if not value:
        return allow_empty
    return all(char not in '\x00\r\n' for char in value)


def _parse_account(data, ordinal):
    """Map the exact JSON object read by MilinkAccount.a(String, AccountType)."""
    if type(data) is not dict or len(data) > _MAX_KEYS:
        raise _Failure(SCHEMA_UNKNOWN)
    if ordinal not in CANDIDATE_ORDINALS:
        raise _Failure(SCHEMA_UNKNOWN)
    for name in _INT_FIELDS:
        value = data.get(name)
        if type(value) is not int or abs(value) > 0x7fffffff:
            # org.json optInt parses a JSON number into a Java int.
            raise _Failure(SCHEMA_UNKNOWN)
    for name in _STRING_FIELDS:
        if type(data.get(name)) is not str:
            raise _Failure(SCHEMA_UNKNOWN)

    ret_code = data['retCode']
    uuid = data['uuid']
    service_token = data['serviceToken']
    security_key = data['securityKey']
    pass_token = data['passToken']
    nickname = data['nickname']
    headimgurl = data['headimgurl']
    sex = data['sex']

    if uuid <= 0:
        raise _Failure(SCHEMA_UNKNOWN)
    if not _printable_ascii(service_token, allow_empty=False, maximum=_MAX_TOKEN):
        raise _Failure(SCHEMA_UNKNOWN)
    if not _printable_ascii(security_key, allow_empty=True, maximum=_MAX_TOKEN):
        raise _Failure(SCHEMA_UNKNOWN)
    if not _printable_ascii(pass_token, allow_empty=True, maximum=_MAX_TOKEN):
        raise _Failure(SCHEMA_UNKNOWN)
    if not _free_text(nickname, allow_empty=True, maximum=_MAX_NICKNAME):
        raise _Failure(SCHEMA_UNKNOWN)
    if not _free_text(headimgurl, allow_empty=True, maximum=_MAX_URL):
        raise _Failure(SCHEMA_UNKNOWN)

    # MilinkAccount.a(String, AccountType) derives these two flags from the
    # parsed strings (hasInnerAvatar = headimgurl non-empty, hasInnerNickname =
    # nickname non-empty); the other flags are not read by that parser.
    return XiaomiAccount(
        ordinal=ordinal,
        account_type=ACCOUNT_TYPES[ordinal],
        ret_code=ret_code,
        uuid=uuid,
        service_token=service_token,
        security_key=security_key,
        pass_token=pass_token,
        nickname=nickname,
        headimgurl=headimgurl,
        sex=sex,
        has_avatar=headimgurl != '',
        has_nickname=nickname != '',
    )


def _decrypt_account(blob, ordinal):
    """Decrypt one ``files/milink_<ordinal>`` blob and return a XiaomiAccount."""
    if (type(blob) is not bytes or not blob or len(blob) > _MAX_ACCOUNT_FILE
            or len(blob) % AES.block_size):
        raise _Failure(SCHEMA_UNKNOWN)
    try:
        plain = unpad(AES.new(ACCOUNT_KEY, AES.MODE_ECB).decrypt(blob), AES.block_size)
    except ValueError:
        raise _Failure(SCHEMA_UNKNOWN) from None
    try:
        text = plain.decode('utf-8')
        data = json.loads(text)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise _Failure(SCHEMA_UNKNOWN) from None
    return _parse_account(data, ordinal)


def _read_candidates(probe, package, stopped):
    """Pull and decode every existing MiLink snapshot inside a private temp dir."""
    accounts = []
    broken = False
    with tempfile.TemporaryDirectory(prefix='pcr_maa_xiaomi_token_') as directory:
        for ordinal in CANDIDATE_ORDINALS:
            if stopped():
                return STOPPED
            remote = ACCOUNT_FILE.format(package=package, ordinal=ordinal)
            local = Path(directory) / ('milink_%d' % ordinal)
            pulled = _call(probe, ['pull', remote, str(local)], timeout=20)
            if stopped():
                return STOPPED
            if pulled.returncode != 0:
                exists = _call(probe, ['shell', 'ls', remote], timeout=10)
                if stopped():
                    return STOPPED
                if exists.returncode == 1 and not _stdout(exists).strip():
                    # adb reports the optional account file as missing.
                    continue
                # Present but not pullable, or the existence probe itself
                # failed: never mistake this for "no account".
                return UNREADABLE
            try:
                blob = local.read_bytes()
                accounts.append(_decrypt_account(blob, ordinal))
            except OSError:
                return UNREADABLE
            except _Failure:
                broken = True
    if broken:
        # An existing snapshot did not match the statically verified format;
        # it may be the active account type, so fail closed instead of picking
        # another file.
        return SCHEMA_UNKNOWN
    if len(accounts) > 1:
        return AMBIGUOUS
    if not accounts:
        return DATABASE_MISSING
    return accounts[0]


def read_xiaomi_account(adb_path, serial, package, *, stopped=lambda: False, runner=None,
                        clock=monotonic, budget=PROBE_SECONDS):
    """Return the decoded local MiLink snapshot or one fixed reason code.

    ``runner`` is the same ADB test seam as the other readers.  Only the
    MiLink account candidates are pulled, into a private temporary directory
    that is always removed.  The device is never modified, the client is never
    started and no network request is made.  The returned ``XiaomiAccount`` is
    a local SDK snapshot, **not** a game ``DeviceToken``.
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
    probe = _budgeted_probe(run, deadline, clock)

    try:
        if not _ensure_root(probe, stopped):
            return STOPPED if stopped() else ROOT_UNAVAILABLE
        result = _read_candidates(probe, package, stopped)
        if stopped():
            return STOPPED
        return result
    except _ProbeTimeout:
        return STOPPED if stopped() else TIMEOUT
    except _Failure as failure:
        return failure.code
    except Exception:
        return STOPPED if stopped() else UNREADABLE


def read_xiaomi_token(adb_path, serial, package, *, stopped=lambda: False, runner=None,
                      clock=monotonic, budget=PROBE_SECONDS):
    """Return a ``DeviceToken`` or one fixed reason code; **never exchanges today**.

    For this client version the only locally readable Xiaomi login state is the
    MiLink snapshot, which does not contain the UO ``channel_token`` (Xiaomi
    ``openSession``) and cannot yield the final ``user_id``/``session_id``
    offline.  A valid, unique local snapshot is therefore reported as
    ``device_token_xiaomi_online_session_required``; missing, ambiguous,
    unreadable or malformed state is reported with the usual fixed codes.
    No UO request is built or sent and no ``DeviceToken`` is fabricated.
    """
    result = read_xiaomi_account(adb_path, serial, package, stopped=stopped,
                                 runner=runner, clock=clock, budget=budget)
    if isinstance(result, XiaomiAccount):
        result.clear()
        if stopped():
            return STOPPED
        return ONLINE_SESSION_REQUIRED
    return result
