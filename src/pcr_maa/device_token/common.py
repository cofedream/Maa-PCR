"""Shared value type, reason codes and bounded ADB probes for device tokens."""
import re
import subprocess
import sys
from types import SimpleNamespace

PROBE_SECONDS = 30.0

ADB_MISSING = 'device_token_adb_missing'
ROOT_UNAVAILABLE = 'device_token_root_unavailable'
STOPPED = 'device_token_stopped'
TIMEOUT = 'device_token_timeout'
DATABASE_MISSING = 'device_token_database_missing'
SCHEMA_UNKNOWN = 'device_token_schema_unknown'
UNREADABLE = 'device_token_unreadable'
EXPIRED = 'device_token_expired'
AMBIGUOUS = 'device_token_ambiguous'
EXCHANGE_FAILED = 'device_token_exchange_failed'
CHANNEL_UNSUPPORTED = 'device_token_channel_unsupported'
XIAOMI_ONLINE_SESSION_REQUIRED = 'device_token_xiaomi_online_session_required'

BILIBILI_REASONS = frozenset((
    ADB_MISSING, ROOT_UNAVAILABLE, STOPPED, TIMEOUT, DATABASE_MISSING,
    SCHEMA_UNKNOWN, UNREADABLE, EXPIRED, AMBIGUOUS,
))
TENCENT_REASONS = BILIBILI_REASONS | frozenset((EXCHANGE_FAILED,))
ALL_REASONS = TENCENT_REASONS | frozenset((
    CHANNEL_UNSUPPORTED, XIAOMI_ONLINE_SESSION_REQUIRED,
))

_PACKAGE = re.compile(r'[A-Za-z][A-Za-z0-9_.]{0,127}\Z')


class DeviceToken:
    """One SDK login token; ``repr`` never contains credential material."""

    __slots__ = ('uid', 'access_key', 'expires')

    def __init__(self, uid, access_key, expires):
        self.uid = uid
        self.access_key = access_key
        self.expires = int(expires)

    def __repr__(self):
        return 'DeviceToken(<redacted>)'

    def clear(self):
        self.uid = self.access_key = ''
        self.expires = 0


class _ProbeTimeout(TimeoutError):
    """The shared preflight budget expired while reading the token."""


def _valid_package(package):
    return type(package) is str and _PACKAGE.fullmatch(package) is not None


def _run(adb_path, serial, args, *, timeout=10.0):
    command = [str(adb_path), '-s', str(serial), *args]
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
    return subprocess.run(command, capture_output=True, text=True, encoding='utf-8',
                          errors='replace', timeout=timeout, creationflags=flags)


def _call(run, args, **kwargs):
    try:
        return run(args, **kwargs)
    except _ProbeTimeout:
        raise
    except Exception:
        # None returncode is distinct from a completed adb failure: a timed-out
        # or missing adb must never be mistaken for "file does not exist".
        return SimpleNamespace(returncode=None, stdout='', stderr='')


def _stdout(result):
    value = getattr(result, 'stdout', '')
    return value if type(value) is str else ''


def _rooted(probe):
    result = _call(probe, ['shell', 'id'], timeout=10)
    return result.returncode == 0 and re.search(r'\buid=0\b', _stdout(result)) is not None


def _ensure_root(probe, stopped):
    if stopped():
        return False
    if _rooted(probe):
        return True
    if stopped():
        return False
    result = _call(probe, ['root'], timeout=20)
    if result.returncode != 0 or stopped():
        return False
    _call(probe, ['wait-for-device'], timeout=20)
    if stopped():
        return False
    return _rooted(probe)


def _budgeted_probe(run, deadline, clock):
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

    return probe
