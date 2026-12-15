"""Offline checks for the rooted-ADB SDK token reader. No live device is used."""
import sqlite3
from pathlib import Path
from uuid import uuid4
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import device_token as dt

PKG = 'com.bilibili.priconne'
NOW = 1_800_000_000_000
UID = '987654321'
ACCESS = 'synthetic-access-key-not-a-real-value'
COLUMNS = [('uid', 'TEXT PRIMARY KEY'), ('access_key', 'TEXT'), ('expires', 'TEXT'),
           ('renewal_expires', 'TEXT'), ('login_time', 'TEXT'), ('uname', 'TEXT'),
           ('username', 'TEXT'), ('face', 'TEXT'), ('info', 'TEXT')]


def row(**values):
    base = dict(uid=UID, access_key=ACCESS, expires=str(NOW + 10_000_000), login_time='1800000000000')
    base.update(values)
    return base


def build_db(path, rows=None, *, columns=None, table='users'):
    columns = COLUMNS if columns is None else columns
    con = sqlite3.connect(path)
    try:
        if table:
            con.execute(f'CREATE TABLE {table} (' + ', '.join(f'{name} {decl}' for name, decl in columns) + ')')
            for item in (rows if rows is not None else [row()]):
                keys = list(item)
                if not keys:
                    continue
                con.execute(f'INSERT INTO {table} (' + ','.join(keys) + ') VALUES ('
                            + ','.join('?' * len(keys)) + ')', [item[key] for key in keys])
            con.commit()
    finally:
        con.close()
    return Path(path).read_bytes()


class Adb:
    """Fake adb: serves the fixture database and records every call."""

    def __init__(self, data, *, root_command_result=0, missing=False, corrupt_first=False,
                 clock=None, step=0.0, stopped=None):
        self.data = data
        self.root_command_result = root_command_result
        self.missing = missing
        self.corrupt_first = corrupt_first
        self.clock = clock
        self.step = step
        self.stopped = stopped
        self.is_root = False
        self.calls = []
        self.pull_count = 0
        self.pulled_to = None

    def __call__(self, args, *, timeout):
        self.calls.append(list(args))
        if self.clock is not None:
            self.clock[0] += self.step
        if args[:2] == ['shell', 'id']:
            return NS(returncode=0, stdout='uid=0(root)' if self.is_root else 'uid=2000(shell)', stderr='')
        if args == ['root']:
            if self.root_command_result == 0:
                self.is_root = True
            return NS(returncode=self.root_command_result, stdout='restarting adbd', stderr='')
        if args == ['wait-for-device']:
            return NS(returncode=0, stdout='', stderr='')
        if args and args[0] == 'pull':
            self.pull_count += 1
            if self.stopped is not None:
                self.stopped[0] = True
            if self.missing:
                return NS(returncode=1, stdout="adb: error: failed to stat remote object", stderr='')
            local = args[2]
            self.pulled_to = local
            data = b'this is not a sqlite database' if self.corrupt_first and self.pull_count == 1 else self.data
            Path(local).write_bytes(data)
            return NS(returncode=0, stdout='1 file pulled', stderr='')
        if args[:2] == ['shell', 'ls']:
            if self.missing:
                return NS(returncode=1, stdout='', stderr='No such file or directory')
            return NS(returncode=0, stdout=args[2], stderr='')
        raise AssertionError('unexpected adb call: %r' % (args,))


def read(tmp_path, data=None, *, adb_kwargs=None, **kwargs):
    if data is None:
        data = build_db(tmp_path / f'fixture-{uuid4().hex}.db')
    adb = Adb(data, **(adb_kwargs or {}))
    options = dict(runner=adb, now_ms=NOW, clock=lambda: 0.0)
    options.update(kwargs)
    return dt.read_sdk_token('synthetic-adb.exe', '127.0.0.1:65530', PKG, **options), adb


def test_read_sdk_token_returns_uid_access_key_and_expiry(tmp_path):
    token, adb = read(tmp_path)
    assert isinstance(token, dt.DeviceToken)
    assert (token.uid, token.access_key, token.expires) == (UID, ACCESS, NOW + 10_000_000)
    assert UID not in repr(token) and ACCESS not in repr(token)
    assert UID not in str(token) and ACCESS not in str(token)
    token.clear()
    assert token.uid == token.access_key == '' and token.expires == 0
    assert adb.pull_count == 1


def test_read_sdk_token_requests_root_only_when_needed(tmp_path):
    token, adb = read(tmp_path)
    assert isinstance(token, dt.DeviceToken)
    assert adb.calls[0] == ['shell', 'id'] and adb.calls[1] == ['root']
    assert ['wait-for-device'] in adb.calls
    token, adb = read(tmp_path, adb_kwargs={'root_command_result': 1})
    assert token == dt.ROOT_UNAVAILABLE and adb.pull_count == 0
    # No pull or existence probe follows when root cannot be obtained.
    assert all(call[0] != 'pull' for call in adb.calls)


def test_read_sdk_token_uses_only_read_only_adb_commands(tmp_path):
    token, adb = read(tmp_path)
    assert isinstance(token, dt.DeviceToken)
    allowed = [['shell', 'id'], ['root'], ['wait-for-device']]
    for call in adb.calls:
        if call in allowed:
            continue
        if call[0] == 'pull':
            assert call[1] == f'/data/data/{PKG}/databases/users.db'
            assert ACCESS not in ' '.join(call)
            continue
        if call[:2] == ['shell', 'ls']:
            assert call[2] == f'/data/data/{PKG}/databases/users.db'
            continue
        pytest.fail('unexpected adb call: %r' % (call,))
    joined = ' '.join(' '.join(call) for call in adb.calls)
    for forbidden in ('push', 'rm ', 'mv ', 'cp ', 'chmod', 'am ', 'force-stop', 'input', 'tap', 'swipe', 'start'):
        assert forbidden not in joined
    assert ACCESS not in joined and UID not in joined


def test_read_sdk_token_removes_its_temporary_copy(tmp_path):
    token, adb = read(tmp_path)
    assert isinstance(token, dt.DeviceToken)
    assert adb.pulled_to is not None
    assert not Path(adb.pulled_to).exists()
    assert not Path(adb.pulled_to).parent.exists()


def test_invalid_adb_path_returns_missing_without_running_a_device(tmp_path):
    result = dt.read_sdk_token(str(tmp_path / 'missing-adb.exe'), '127.0.0.1:65530', PKG)
    assert result == dt.ADB_MISSING


def test_missing_database_asks_the_player_to_sign_in(tmp_path):
    result, adb = read(tmp_path, adb_kwargs={'missing': True})
    assert result == dt.DATABASE_MISSING
    assert ['shell', 'ls', f'/data/data/{PKG}/databases/users.db'] in adb.calls


def test_invalid_package_never_touches_adb(tmp_path):
    adb = Adb(b'')
    for package in ('../com.bilibili.priconne', '', None, 'com.bilibili.priconne; rm -rf /'):
        assert dt.read_sdk_token('synthetic-adb.exe', 'serial', package, runner=adb, now_ms=NOW) == dt.SCHEMA_UNKNOWN
    assert adb.calls == []


@pytest.mark.parametrize('offset', [-1, 0, 60_000, 59_999])
def test_expired_or_near_expiry_token_is_rejected(tmp_path, offset):
    data = build_db(tmp_path / 'expired.db', [row(expires=str(NOW + offset))])
    result, _ = read(tmp_path, data)
    assert result == dt.EXPIRED


def test_token_just_beyond_the_expiry_margin_is_accepted(tmp_path):
    data = build_db(tmp_path / 'valid.db', [row(expires=str(NOW + 60_001))])
    result, _ = read(tmp_path, data)
    assert isinstance(result, dt.DeviceToken) and result.expires == NOW + 60_001


def test_integer_uid_and_expiry_columns_are_accepted(tmp_path):
    data = build_db(tmp_path / 'ints.db', [row(uid=int(UID), expires=NOW + 10_000_000)])
    result, _ = read(tmp_path, data)
    assert isinstance(result, dt.DeviceToken)
    assert (result.uid, result.access_key, result.expires) == (UID, ACCESS, NOW + 10_000_000)


def test_multiple_accounts_pick_the_most_recent_login_time(tmp_path):
    rows = [row(uid='111', access_key='old-token', login_time='1800000000001'),
            row(uid='222', access_key='new-token', login_time='1800000000002')]
    result, _ = read(tmp_path, build_db(tmp_path / 'multi.db', rows))
    assert isinstance(result, dt.DeviceToken)
    assert (result.uid, result.access_key) == ('222', 'new-token')


def test_tied_login_time_is_ambiguous_and_never_probed(tmp_path):
    rows = [row(uid='111', access_key='first-token', login_time='1800000000001'),
            row(uid='222', access_key='second-token', login_time='1800000000001')]
    result, adb = read(tmp_path, build_db(tmp_path / 'multi.db', rows))
    assert result == dt.AMBIGUOUS
    assert adb.pull_count == 1


def test_multiple_accounts_without_usable_login_time_are_ambiguous(tmp_path):
    rows = [dict(uid='111', access_key='first-token', expires=str(NOW + 10_000_000)),
            dict(uid='222', access_key='second-token', expires=str(NOW + 10_000_000))]
    result, _ = read(tmp_path, build_db(tmp_path / 'multi.db', rows, columns=[
        ('uid', 'TEXT PRIMARY KEY'), ('access_key', 'TEXT'), ('expires', 'TEXT')]))
    assert result == dt.AMBIGUOUS
    rows = [row(uid='111', access_key='first-token', login_time='yesterday'),
            row(uid='222', access_key='second-token', login_time='1800000000002')]
    result, _ = read(tmp_path, build_db(tmp_path / 'multi2.db', rows))
    assert result == dt.AMBIGUOUS


def test_no_account_row_is_treated_as_not_signed_in(tmp_path):
    data = build_db(tmp_path / 'empty.db', [])
    result, _ = read(tmp_path, data)
    assert result == dt.DATABASE_MISSING


@pytest.mark.parametrize(('columns', 'values'), [
    ([('uid', 'TEXT'), ('access_key', 'TEXT')], {'uid': UID, 'access_key': ACCESS}),
    ([('uid', 'TEXT'), ('expires', 'TEXT')], {'uid': UID, 'expires': str(NOW + 10_000_000)}),
    ([('access_key', 'TEXT'), ('expires', 'TEXT')], {'access_key': ACCESS, 'expires': str(NOW + 10_000_000)}),
])
def test_schema_drift_without_required_columns_is_unknown(tmp_path, columns, values):
    data = build_db(tmp_path / 'drift.db', [values], columns=columns)
    result, _ = read(tmp_path, data)
    assert result == dt.SCHEMA_UNKNOWN


def test_missing_users_table_is_unknown(tmp_path):
    path = tmp_path / 'no-table.db'
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE something_else (id INTEGER)')
    con.commit()
    con.close()
    result, _ = read(tmp_path, path.read_bytes())
    assert result == dt.SCHEMA_UNKNOWN


@pytest.mark.parametrize('values', [
    row(uid='not-a-number'), row(uid='0'), row(access_key=''), row(access_key='line\nbreak'),
    row(access_key='non-ascii-\u4e2d'), row(expires='tomorrow'), row(expires='0'), row(expires=None),
])
def test_malformed_values_are_unknown_and_never_returned(tmp_path, values):
    result, _ = read(tmp_path, build_db(tmp_path / 'bad.db', [values]))
    assert result == dt.SCHEMA_UNKNOWN


def test_corrupt_copy_is_retried_once_then_reported_unreadable(tmp_path):
    data = build_db(tmp_path / 'good.db')

    class AlwaysCorrupt(Adb):
        def __call__(self, args, *, timeout):
            if args and args[0] == 'pull':
                self.calls.append(list(args))
                self.pull_count += 1
                self.pulled_to = args[2]
                Path(args[2]).write_bytes(b'not a sqlite database')
                return NS(returncode=0, stdout='', stderr='')
            return super().__call__(args, timeout=timeout)

    adb = AlwaysCorrupt(data)
    result = dt.read_sdk_token('synthetic-adb.exe', 'serial', PKG, runner=adb, now_ms=NOW, clock=lambda: 0.0)
    assert result == dt.UNREADABLE and adb.pull_count == 2

    # A single corrupt read is retried once; the second pull returns the good copy.
    class OnceCorrupt(Adb):
        def __call__(self, args, *, timeout):
            if args and args[0] == 'pull' and self.pull_count == 0:
                self.calls.append(list(args))
                self.pull_count += 1
                self.pulled_to = args[2]
                Path(args[2]).write_bytes(b'not a sqlite database')
                return NS(returncode=0, stdout='', stderr='')
            return super().__call__(args, timeout=timeout)

    adb = OnceCorrupt(data)
    result = dt.read_sdk_token('synthetic-adb.exe', 'serial', PKG, runner=adb, now_ms=NOW, clock=lambda: 0.0)
    assert isinstance(result, dt.DeviceToken) and adb.pull_count == 2


def test_reader_respects_the_shared_budget(tmp_path):
    clock = [0.0]
    data = build_db(tmp_path / 'good.db')
    result, adb = read(tmp_path, data, adb_kwargs={'clock': clock, 'step': 31.0},
                       clock=lambda: clock[0])
    assert result == dt.TIMEOUT
    assert adb.pull_count == 0


def test_stop_before_start_and_during_pull(tmp_path):
    adb = Adb(b'')
    assert dt.read_sdk_token('synthetic-adb.exe', 'serial', PKG, runner=adb,
                             stopped=lambda: True, now_ms=NOW) == dt.STOPPED
    assert adb.calls == []
    flag = [False]
    data = build_db(tmp_path / 'good.db')
    adb = Adb(data, stopped=flag)
    result = dt.read_sdk_token('synthetic-adb.exe', 'serial', PKG, runner=adb,
                               stopped=lambda: flag[0], now_ms=NOW, clock=lambda: 0.0)
    assert result == dt.STOPPED
    assert not Path(adb.pulled_to).exists()
