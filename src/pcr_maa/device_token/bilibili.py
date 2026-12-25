"""Read the installed Bilibili client's SDK login token from the emulator.

The client keeps the SDK login result (``uid``, plaintext ``access_key`` and
its expiry) in the SQLite database ``/data/data/<package>/databases/users.db``.
Reading it needs device root.  This reader only reads a private temporary
copy, never modifies the device file, never starts the client and never sends
input.  Every failure is a fixed reason code; the values themselves leave
only through ``DeviceToken`` and are never logged or formatted.
"""
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from time import monotonic, time

from ..device import adb_path_supported
from .common import (
    ADB_MISSING, AMBIGUOUS, BILIBILI_REASONS, DATABASE_MISSING, DeviceToken,
    EXPIRED, PROBE_SECONDS, ROOT_UNAVAILABLE, SCHEMA_UNKNOWN, STOPPED,
    TIMEOUT, UNREADABLE, _ProbeTimeout, _budgeted_probe, _call, _ensure_root,
    _run, _stdout, _valid_package,
)

TOKEN_DB = '/data/data/{package}/databases/users.db'
EXPIRY_MARGIN_MS = 60_000
REASONS = BILIBILI_REASONS

_DIGITS = re.compile(r'[0-9]{1,20}\Z')


def _validate(uid, access_key, expires):
    """Return a DeviceToken for well-formed values, otherwise None."""
    if type(uid) is int:
        uid = str(uid)
    if type(uid) is not str or _DIGITS.fullmatch(uid) is None or int(uid) <= 0:
        return None
    if (type(access_key) is not str or not 0 < len(access_key) <= 4096
            or not access_key.isascii() or any(c in access_key for c in '\r\n\x00')):
        return None
    if type(expires) is int:
        value = expires
    elif type(expires) is str and _DIGITS.fullmatch(expires) is not None:
        value = int(expires)
    else:
        return None
    if value <= 0:
        return None
    return DeviceToken(uid, access_key, value)


def _read_copy(local, now_ms):
    """Read uid/access_key/expires (and login_time for multiple rows) only."""
    connection = None
    try:
        connection = sqlite3.connect(Path(local).as_uri() + '?mode=ro', uri=True)
        check = connection.execute('PRAGMA integrity_check').fetchone()
        if check is None or check[0] != 'ok':
            return UNREADABLE
        if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone() is None:
            return SCHEMA_UNKNOWN
        columns = {row[1] for row in connection.execute('PRAGMA table_info(users)')}
        if not {'uid', 'access_key', 'expires'} <= columns:
            return SCHEMA_UNKNOWN
        count = connection.execute('SELECT count(*) FROM users').fetchone()[0]
        if count == 0:
            return DATABASE_MISSING
        if count == 1:
            uid, access_key, expires = connection.execute(
                'SELECT uid, access_key, expires FROM users').fetchone()
        else:
            # Multiple signed-in accounts: only the most recent login_time wins,
            # and only when it is unique.  Never probe rows one by one.
            if 'login_time' not in columns:
                return AMBIGUOUS
            rows = connection.execute(
                'SELECT uid, access_key, expires, login_time FROM users').fetchall()
            times = []
            for _, _, _, login_time in rows:
                if type(login_time) is int:
                    login_time = str(login_time)
                if type(login_time) is not str or _DIGITS.fullmatch(login_time) is None:
                    return AMBIGUOUS
                times.append(int(login_time))
            latest = max(times)
            if times.count(latest) != 1:
                return AMBIGUOUS
            uid, access_key, expires, _ = rows[times.index(latest)]
        token = _validate(uid, access_key, expires)
        if token is None:
            return SCHEMA_UNKNOWN
        if token.expires <= now_ms + EXPIRY_MARGIN_MS:
            token.clear()
            return EXPIRED
        return token
    except (sqlite3.Error, OSError, ValueError):
        return UNREADABLE
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass


def read_sdk_token(adb_path, serial, package, *, stopped=lambda: False, runner=None,
                   now_ms=None, clock=monotonic, budget=PROBE_SECONDS):
    """Return a DeviceToken or one fixed reason code; never log the values.

    ``runner`` is the test seam (same contract as ``animation_setting``):
    ``runner(args, timeout=float)`` where args excludes the adb path and serial.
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
        now_ms = int(time() * 1000)
    probe = _budgeted_probe(run, deadline, clock)

    try:
        if not _ensure_root(probe, stopped):
            return STOPPED if stopped() else ROOT_UNAVAILABLE
        path = TOKEN_DB.format(package=package)
        for attempt in range(2):
            if stopped():
                return STOPPED
            with tempfile.TemporaryDirectory(prefix='pcr_maa_token_') as directory:
                local = os.path.join(directory, 'users.db')
                pulled = _call(probe, ['pull', path, local], timeout=20)
                if stopped():
                    return STOPPED
                if pulled.returncode != 0:
                    exists = _call(probe, ['shell', 'ls', path], timeout=10)
                    if exists.returncode == 1 and not _stdout(exists).strip():
                        return DATABASE_MISSING
                    return UNREADABLE
                result = _read_copy(local, now_ms)
            if isinstance(result, DeviceToken):
                return result
            if result != UNREADABLE or attempt:
                return result
        return UNREADABLE
    except _ProbeTimeout:
        return STOPPED if stopped() else TIMEOUT
