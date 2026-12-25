"""Huawei channel (cn-huawei): read-only login-state inspection, fail-closed.

Status: statically analysed against the Huawei client 11.7.2 (versionCode 354)
and checked read-only after a real login on 2026-12-20; **deliberately unable
to return a token**.

The Huawei game data does not keep a UO-reusable login credential on disk.  Its
UO channel implementation ``HuaweiGameSdkImp`` signs in through HMS Core's
Account Kit and Game Service at runtime: ``HuaweiIdAuthManager.silentSignIn()``
followed by ``Games.getPlayersClient(activity, authHuaweiId).getCurrentPlayer()``.  The
HMS ``Player`` object supplies ``playerId``, ``playerSign``, ``signTs`` and the
level, which UO submits to ``bind.session`` as the channel user id / channel
token (with ``huawei_timestamp`` and ``level``).  UO never writes that
``playerSign`` or the returned ``sessionid`` to a file.  After the real login,
``shared_prefs/uo_sdk_config_data.xml`` held only game user id markers
(``SP_KEY_UID`` and ``user_account_uid``), login flags and device/tracking
settings; the actual PlayerPrefs file had only settings, UDID and viewer id
after its CodeStage ACTk wrapper was decoded.  The separate HMS Core package
does keep an encrypted Huawei-account cache (and the system accounts database
an encrypted authtoken), but those are account-domain ciphertexts, not UO
credentials; this reader never reads or decrypts them.  ``User.save`` /
``User.load`` / ``User.clear`` have no call sites in any dex.

Consequently this reader only performs a bounded, read-only inspection of that
one preference file and always returns a fixed reason code:

* no completed UO login on record (file or ``SP_KEY_UID`` absent/empty) ->
  ``device_token_database_missing``;
* ``SP_KEY_UID`` present (a UO login succeeded once, but only the game user id
  was persisted) -> ``device_token_channel_unsupported``.  The runtime-only HMS
  player sign and UO session are not locally present, so no exchange is attempted.

No network request is ever made; ``post`` and ``now_ms`` exist only for API
parity with the other channel readers.  ``_build_form`` / ``_sign`` record the
statically recovered UO request fields and signature rule for documentation and
offline verification; they are not called by ``read_huawei_token``.  Device ids,
uids, player signs and tokens are never logged or included in return values.
"""
import hashlib
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from time import monotonic

from ..device import adb_path_supported
from .common import (
    ADB_MISSING, ALL_REASONS, AMBIGUOUS, CHANNEL_UNSUPPORTED, DATABASE_MISSING,
    PROBE_SECONDS, ROOT_UNAVAILABLE, SCHEMA_UNKNOWN, STOPPED, TIMEOUT, UNREADABLE,
    _ProbeTimeout, _budgeted_probe, _call, _ensure_root, _run, _stdout, _valid_package,
)

# AbsGameSdk$1.onLoginSuccess -> SPUtils.put(context, "SP_KEY_UID", user.userID);
# SPUtils stores it in the "uo_sdk_config_data" SharedPreferences.
CONFIG_PREFS = '/data/data/{package}/shared_prefs/uo_sdk_config_data.xml'
UID_KEY = 'SP_KEY_UID'

# Kept for parity with the other readers and to record what the client uses.
# BSGameSdkProxyApi$8.doRequest appends /api/client/bind.session to the first
# reachable Constants.httpList entry.  This reader never performs the POST.
EXCHANGE_URL = 'https://l1-uosdk-api.biligame.net/api/client/bind.session'
REASONS = ALL_REASONS

# Fixed values from the Huawei client 11.7.2 (354) manifest metadata and
# resources, resolved with aapt2 dump resources:
#   BILIGAME_CHANNELID           -> string/channelid           = "25"
#   BILIGAME_APPID               -> string/appid             = "4058"
#   BILIGAME_CPID                -> string/cpid              = "1"
#   BILIGAME_APPKEY              -> string/appkey            = APP_KEY
#   BILIGAME_CHANNEL_SDK_VERSION -> string/channel_sdk_version = "12.6.8"
# BSGameSdkProxyApi.defaultQueryParams hardcodes sdk_version "3.5.6" and reads
# Constants.CHANNEL_SDK_TYPE ("0") from the UO SDK.
APP_ID = '4058'
CP_ID = '1'
CHANNEL_ID = '25'
SDK_VERSION = '3.5.6'
CHANNEL_SDK_VERSION = '12.6.8'
CHANNEL_SDK_TYPE = '0'
APP_KEY = '9d3d0ccf7f1c4ec99e27b81cbf75a863'
USER_AGENT = 'Mozilla/5.0 UO-SDK-Client'

# SignUtils.generateSign: keys are compared case-insensitively with these names
# and skipped; the final MD5 is MD5(concatenated_values + appkey).
_EXCHANGE_EXCLUDED = frozenset(('item_name', 'item_desc', 'feign_sign', 'token', 'sign', 'appkey'))
_DIGITS = re.compile(r'[0-9]{1,32}\Z')
_MAX_PREFS_BYTES = 65_536


class _Failure(Exception):
    """Internal fixed-reason failure; never carries credential text."""

    def __init__(self, code):
        self.code = code


def _valid_uid(value):
    return (type(value) is str and _DIGITS.fullmatch(value) is not None
            and int(value) > 0)


def _read_persisted_uid(local):
    """Return the UO userID recorded by AbsGameSdk$1, never a token.

    Only the exact SharedPreferences ``map`` shape is accepted.  The returned
    value is used as evidence that a UO login completed; it is never sent,
    logged or returned to the caller.
    """
    try:
        raw = Path(local).read_bytes()
    except OSError:
        raise _Failure(UNREADABLE) from None
    if len(raw) > _MAX_PREFS_BYTES:
        raise _Failure(SCHEMA_UNKNOWN)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise _Failure(UNREADABLE) from None
    if root.tag != 'map':
        raise _Failure(SCHEMA_UNKNOWN)
    entries = [element for element in root if element.get('name') == UID_KEY]
    if not entries:
        raise _Failure(DATABASE_MISSING)
    if len(entries) != 1:
        raise _Failure(AMBIGUOUS)
    element = entries[0]
    if element.tag != 'string':
        raise _Failure(SCHEMA_UNKNOWN)
    value = element.text or ''
    if value == '':
        raise _Failure(DATABASE_MISSING)
    if not _valid_uid(value):
        raise _Failure(SCHEMA_UNKNOWN)
    return value


def _build_form(player_id, player_sign, display_name, sign_ts, level, is_adult,
                raw_device_info, device, oaid, now_ms):
    """Build the statically verified Huawei UO ``bind.session`` form.

    This helper is for offline verification only.  ``read_huawei_token`` cannot
    obtain ``player_id`` / ``player_sign`` / ``sign_ts`` from local storage and
    never calls it.  The fields are those UO sends non-null for this channel:

    * ``BSGameSdkProxyApi.defaultQueryParams(context, DeviceUtil.getDeviceInfo())``
      supplies oaid, cp_id, app_id, channel_id, udid ("" when unset), channel_sdk_type,
      sdk_version, bd_info (only when non-empty), bd_id, oldBuvid, curBuvid,
      channel_sdk_version and the millisecond timestamp.
    * ``BSGameSdkProxyApi.getLoginParams`` adds auth_info_type/auth_info/auth_stats,
      channel_user_id/token/username, age, huawei_timestamp and level.  The other
      channel-specific UserParam fields are null on the Huawei path and are omitted.

    ``device`` carries the device ids read by the bilibili device SDK
    (``udid``, ``bd_id``, ``old_buvid``, ``cur_buvid``); ``raw_device_info`` is
    its ``bd_info`` JSON.  ``is_adult`` comes from
    ``PlayerExtraInfo.getIsAdult()`` and selects age 20 or 10.
    """
    form = {
        'oaid': '' if oaid is None else oaid,
        'cp_id': CP_ID,
        'app_id': APP_ID,
        'channel_id': CHANNEL_ID,
        'udid': device['udid'],
        'channel_sdk_type': CHANNEL_SDK_TYPE,
        'sdk_version': SDK_VERSION,
        'bd_id': device['bd_id'],
        'oldBuvid': device['old_buvid'],
        'curBuvid': device['cur_buvid'],
        'channel_sdk_version': CHANNEL_SDK_VERSION,
        'timestamp': str(int(now_ms)),
        'auth_info_type': '3',
        'auth_info': '20',
        'auth_stats': '0',
        'age': '20' if is_adult else '10',
    }
    # getLoginParams guards these fields with if-eqz before adding them.
    for key, value in (('channel_user_id', player_id), ('channel_token', player_sign),
                       ('channel_username', display_name), ('huawei_timestamp', sign_ts)):
        if value is not None:
            form[key] = value
    if level is not None:
        form['level'] = str(level)
    if raw_device_info:
        form['bd_info'] = raw_device_info
    return form


def _sign(form):
    """Return SignUtils.generateSign(form) for the UO appkey of this client."""
    parts = []
    for key in sorted(form):
        if key.lower() in _EXCHANGE_EXCLUDED:
            continue
        value = form[key]
        if value is None:
            continue
        text = value if type(value) is str else str(value)
        if text != '':
            parts.append(text)
    return hashlib.md5((''.join(parts) + APP_KEY).encode('utf-8')).hexdigest()


def read_huawei_token(adb_path, serial, package, *, stopped=lambda: False, runner=None,
                      post=None, now_ms=None, clock=monotonic, budget=PROBE_SECONDS):
    """Inspect local Huawei login state read-only; always return a fixed reason.

    The UO login credential is issued by HMS Core at runtime and is never
    persisted by the game, so this function never returns a ``DeviceToken``
    and never makes an HTTP request.  ``runner`` is the ADB test seam; ``post``
    and ``now_ms`` are accepted only for parity with the other channel readers
    and are ignored.

    Returned codes: ``device_token_stopped``, ``device_token_timeout``,
    ``device_token_adb_missing``, ``device_token_root_unavailable``,
    ``device_token_schema_unknown``, ``device_token_unreadable``,
    ``device_token_ambiguous``, ``device_token_database_missing`` (no completed
    UO login recorded) or ``device_token_channel_unsupported`` (the UO login
    marker ``SP_KEY_UID`` exists, but only that game user id was persisted and
    no reusable UO credential exists to exchange).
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
        remote = CONFIG_PREFS.format(package=package)
        with tempfile.TemporaryDirectory(prefix='pcr_maa_huawei_state_') as directory:
            if stopped():
                return STOPPED
            local = str(Path(directory) / 'uo_sdk_config_data.xml')
            pulled = _call(probe, ['pull', remote, local], timeout=20)
            if stopped():
                return STOPPED
            if pulled.returncode != 0:
                exists = _call(probe, ['shell', 'ls', remote], timeout=10)
                if stopped():
                    return STOPPED
                if exists.returncode == 1 and not _stdout(exists).strip():
                    raise _Failure(DATABASE_MISSING)
                raise _Failure(UNREADABLE)
            if stopped():
                return STOPPED
            try:
                _read_persisted_uid(local)
            except _Failure as failure:
                return failure.code
        if stopped():
            return STOPPED
        # A persisted game user id proves a past UO login.  It is not a
        # credential: neither playerSign nor sessionid is stored locally, so
        # fail closed instead of guessing or contacting UO.
        return CHANNEL_UNSUPPORTED
    except _ProbeTimeout:
        return STOPPED if stopped() else TIMEOUT
    except _Failure as failure:
        return failure.code
    except Exception:
        return STOPPED if stopped() else UNREADABLE
