"""pcr-data cache updates, local verification and pinned facts snapshots."""
import asyncio
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from pcr_maa.character import facts as character_facts
from pcr_maa.database import common_cn as db

from helpers.master_builder import master


class _Settings:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)


class FakeService:
    """pcr-data compatible cache service over a temporary data directory."""

    def __init__(self, data_dir, *, latest='202610141448', content=b''):
        self.settings = _Settings(data_dir)
        self.db_dir = self.settings.data_dir / 'db'
        try:
            self.latest = int(latest)
        except (TypeError, ValueError):
            self.latest = latest
        self.content = content
        self.checks = []
        self.ensured = []
        self.closed = False
        self.check_error = None
        self.ensure_error = None
        self.check_hook = None
        self.ensure_hook = None
        self.local_override = None

    def _local_version(self):
        if self.local_override is not None:
            return self.local_override
        for version, path in db._cached_databases(self.db_dir):
            try:
                connection = db.verify_master(path)
                connection.close()
            except (OSError, ValueError):
                continue
            return int(version)
        return None

    async def check_database_update(self, *, required=False):
        self.checks.append(required)
        if self.check_hook is not None:
            await self.check_hook()
        if self.check_error is not None:
            raise self.check_error
        local = self._local_version()
        return SimpleNamespace(
            local_version=local, latest_version=self.latest,
            update_available=local is None or self.latest > local)

    async def ensure_database(self, version=None, *, force_update=False,
                              load_manifest=True, verify=True):
        self.ensured.append((version, force_update, load_manifest, verify))
        if self.ensure_hook is not None:
            await self.ensure_hook()
        if self.ensure_error is not None:
            raise self.ensure_error
        target_version = self.latest if version is None else int(version)
        self.db_dir.mkdir(parents=True, exist_ok=True)
        target = self.db_dir / f'{target_version}.db'
        target.write_bytes(self.content)
        return target

    async def close(self):
        self.closed = True


def installed(tmp_path, *, data_dir=None, latest='202610141448', **kwargs):
    directory = tmp_path / 'pcr-data' if data_dir is None else Path(data_dir)
    content = master(tmp_path / 'source.db', **kwargs)
    service = FakeService(directory, latest=latest, content=content)
    # The verified file is extracted into unit facts, the way an owned run does.
    cache = db.DatabaseCache(tmp_path / 'product', data_dir=directory, service=service,
                             validator=character_facts.validate_unit_facts)
    assert cache.update() == dict(status='updated', version='202610141448')
    return cache, service


def test_validated_database_install_and_no_repeat_download(tmp_path):
    cache, service = installed(tmp_path)
    snapshot = cache.snapshot()
    assert snapshot.version == '202610141448'
    assert snapshot.path == str(cache.directory / '202610141448.db')
    assert Path(snapshot.path).is_file()
    assert dict(snapshot.facts['1001']) == dict(position=200, damageType='PHYSICAL')
    assert '100199' not in snapshot.facts
    assert service.checks == [True]
    assert service.ensured == [(202610141448, False, False, True)]
    assert cache.update() == dict(status='up_to_date', version='202610141448')
    assert service.checks == [True, True]
    assert len(service.ensured) == 1


def test_update_uses_pcr_data_default_data_directory(tmp_path, monkeypatch):
    from pcr_data.settings import default_data_dir
    cache = db.DatabaseCache(tmp_path / 'product')
    assert cache.directory == Path(default_data_dir()).resolve() / 'db'
    monkeypatch.setenv('PCR_DATA_DIR', str(tmp_path / 'custom'))
    custom = db.DatabaseCache(tmp_path / 'product')
    assert custom.data_dir == (tmp_path / 'custom').resolve()
    assert custom.directory == (tmp_path / 'custom' / 'db').resolve()
    assert not (tmp_path / 'custom').exists()
    assert custom.snapshot().facts == {}


def test_old_installation_cache_is_ignored_without_moving_or_deleting(tmp_path, monkeypatch):
    root = tmp_path / 'product'
    legacy = root / 'data' / 'master-cn'
    legacy.mkdir(parents=True)
    content = master(tmp_path / 'legacy.db')
    (legacy / ('master_cn.' + 'a' * 64 + '.db')).write_bytes(content)
    (legacy / 'master_cn.metadata.json').write_text(
        json.dumps({'version': '202610141448', 'sha256': 'a' * 64}), encoding='utf-8')
    monkeypatch.setenv('PCR_DATA_DIR', str(tmp_path / 'pcr-data'))
    cache = db.DatabaseCache(root, validator=character_facts.validate_unit_facts)
    snapshot = cache.snapshot()
    assert snapshot.version == '' and snapshot.sha256 == '' and snapshot.path == ''
    assert snapshot.facts == {}
    assert (legacy / ('master_cn.' + 'a' * 64 + '.db')).is_file()
    assert (legacy / 'master_cn.metadata.json').is_file()


def test_facts_snapshot_and_nested_facts_are_immutable(tmp_path):
    cache, service = installed(tmp_path)
    snapshot = cache.snapshot()
    with pytest.raises(TypeError):
        snapshot.facts['1001']['position'] = 10
    with pytest.raises(TypeError):
        snapshot.facts['9999'] = {}
    service.latest = 202610241448
    service.content = master(tmp_path / 'newer.db', position=400)
    assert cache.update() == dict(status='updated', version='202610241448')
    assert snapshot.facts['1001']['position'] == 200
    newer = cache.snapshot()
    assert newer.version == '202610241448'
    assert newer.facts['1001']['position'] == 400
    assert len(list(cache.directory.glob('*.db'))) == 2


@pytest.mark.parametrize('failure', [
    'header', 'size', 'schema', 'validator', 'check_error', 'ensure_error'])
def test_failed_update_keeps_usable_previous_cache(tmp_path, failure):
    cache, service = installed(tmp_path)
    old = cache.snapshot()
    service.latest = 202610241448
    service.content = master(tmp_path / 'newer.db', position=400,
                             missing='skill_action' if failure == 'schema' else None)
    if failure == 'header':
        service.content = b'X' * len(service.content)
    elif failure == 'size':
        service.content = b'X'
    elif failure == 'validator':
        def validate(connection, path, *, cancelled):
            if path.name == '202610241448.db':
                raise sqlite3.OperationalError('private diagnostic: interrupted')
            return character_facts.validate_unit_facts(connection, path, cancelled=cancelled)
        cache.validator = validate
    elif failure == 'check_error':
        service.check_error = OSError('private network diagnostic must not escape')
    elif failure == 'ensure_error':
        service.ensure_error = RuntimeError('private response content')
    result = cache.update()
    assert result['status'] == 'failed'
    expected = {
        'header': 'database_header_invalid', 'size': 'database_size_invalid',
        'schema': 'database_schema_invalid', 'validator': 'database_integrity_invalid',
        'check_error': 'database_update_failed', 'ensure_error': 'database_update_failed',
    }[failure]
    assert result == dict(status='failed', reason=expected)
    assert 'private' not in json.dumps(result)
    assert cache.snapshot() == old


def test_snapshot_uses_previous_master_after_sqlite_read_failure(tmp_path):
    cache, service = installed(tmp_path)
    previous = cache.snapshot()
    service.latest = 202610241448
    service.content = master(tmp_path / 'newer.db', position=400)
    assert cache.update() == dict(status='updated', version='202610241448')
    current = cache.snapshot()
    assert current.facts['1001']['position'] == 400

    def validate(connection, path, *, cancelled):
        if path.name == '202610241448.db':
            raise sqlite3.OperationalError('interrupted')
        return character_facts.validate_unit_facts(connection, path, cancelled=cancelled)

    cache.validator = validate
    assert cache.snapshot() == previous


@pytest.mark.parametrize('failure', ['integrity_invalid', 'update_cancelled'])
def test_verify_master_closes_connection_on_rejection(tmp_path, monkeypatch, failure):
    path = tmp_path / 'source.db'
    master(path)
    connect = sqlite3.connect
    opened = []

    class Connection(sqlite3.Connection):
        def execute(self, statement, parameters=()):
            if statement == 'PRAGMA quick_check':
                # The real SQLite handle stays open while the verification outcome is forced.
                statement = 'SELECT ?'
                parameters = ('not ok' if failure == 'integrity_invalid' else 'ok',)
            return super().execute(statement, parameters)

    def connect_for_test(*args, **kwargs):
        connection = connect(*args, **kwargs, factory=Connection)
        opened.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, 'connect', connect_for_test)
    with pytest.raises(db.DatabaseError, match=f'database_{failure}'):
        db.verify_master(path, cancelled=lambda: failure == 'update_cancelled' and bool(opened))
    assert len(opened) == 1
    try:
        with pytest.raises(sqlite3.ProgrammingError, match='closed database'):
            opened[0].execute('SELECT 1')
    finally:
        opened[0].close()


@pytest.mark.parametrize('latest,expected', [
    ('../../outside', 'database_update_failed'),
    ('not-a-version', 'database_update_failed'),
    ('123', 'database_manifest_invalid'),
])
def test_invalid_latest_version_never_reaches_download(tmp_path, latest, expected):
    service = FakeService(tmp_path / 'pcr-data', latest=latest,
                          content=master(tmp_path / 'source.db'))
    service.local_override = None
    cache = db.DatabaseCache(data_dir=tmp_path / 'pcr-data', service=service)
    assert cache.update() == dict(status='failed', reason=expected)
    assert service.ensured == []
    assert cache.snapshot().facts == {}


def test_same_version_corrupt_cache_is_redownloaded(tmp_path):
    cache, service = installed(tmp_path)
    (cache.directory / '202610141448.db').write_bytes(b'broken')
    assert cache.snapshot().version == ''
    assert cache.update() == dict(status='updated', version='202610141448')
    assert len(service.ensured) == 2
    assert cache.snapshot().facts['1001']['position'] == 200


def test_old_version_cannot_roll_back_good_cache(tmp_path):
    cache, service = installed(tmp_path)
    service.latest = 202509141448
    service.content = master(tmp_path / 'older.db', position=10)
    assert cache.update() == dict(status='failed', reason='database_version_rollback')
    assert service.ensured == [(202610141448, False, False, True)]
    assert cache.snapshot().facts['1001']['position'] == 200


def test_cancelled_update_never_commits_or_emits_after_close(tmp_path):
    cache, service = installed(tmp_path)
    before = cache.snapshot()
    service.latest = 202610241448
    service.content = master(tmp_path / 'newer.db', position=400)

    async def cancel_during_check():
        cache._cancelled.set()

    service.check_hook = cancel_during_check
    assert cache.update() == dict(status='failed', reason='database_update_cancelled')
    assert len(service.ensured) == 1
    assert cache.snapshot() == before
    assert cache.close() is True
    emitted = []
    thread = cache.start_update(emitted.append)
    thread.join(3)
    assert not thread.is_alive()
    assert emitted == []


def test_update_times_out_without_committing(tmp_path, monkeypatch):
    cache, service = installed(tmp_path)
    before = cache.snapshot()
    service.latest = 202610241448
    service.content = master(tmp_path / 'newer.db', position=400)

    async def slow():
        await asyncio.sleep(5)

    service.check_hook = slow
    monkeypatch.setattr(db, 'UPDATE_TIMEOUT_SECONDS', .05)
    assert cache.update() == dict(status='failed', reason='database_update_timeout')
    assert cache.snapshot() == before


def test_concurrent_updater_has_one_file_owner(tmp_path, monkeypatch):
    cache, _ = installed(tmp_path)
    monkeypatch.setattr(db, 'CACHE_LOCK_WAIT_SECONDS', 0)
    with db._update_lock(cache.data_dir / db.UPDATE_LOCK):
        other_service = FakeService(cache.data_dir)
        other_service.check_error = AssertionError('must not fetch')
        other = db.DatabaseCache(tmp_path / 'product', data_dir=cache.data_dir,
                                 service=other_service)
        assert other.update() == dict(status='failed', reason='database_update_busy')
    assert cache.update() == dict(status='up_to_date', version='202610141448')


def test_live_optimizer_uses_facts_without_changing_ratings_or_base(tmp_path):
    from pcr_maa.character.snapshot import apply_unit_facts
    from pcr_maa.labyrinth.roles import load_optimizer, Context, Optimizer, Profile
    base = load_optimizer()
    cache, _ = installed(tmp_path, position=50, attack=2)
    before = base.profiles['1001'].data.copy()
    snapshot = cache.snapshot()
    profiles = apply_unit_facts(base.profiles, snapshot.facts, snapshot.version,
                                profile_factory=Profile)
    updated = Optimizer(profiles, dict(base.config))
    role = updated.profiles['1001']
    assert role.position == 50
    assert role.data['damageType'] == 'MAGIC'
    assert role.rating == base.profiles['1001'].rating
    assert role.data['functions'] == base.profiles['1001'].data['functions']
    assert role.data['databaseVersion'] == '202610141448'
    assert base.profiles['1001'].data == before
    # The changed position becomes the actual front inspected by the scorer.
    members = ('1001','1003','1002','1004','1005')
    expected = role.vanguard(Context(enemy='MAGIC'))
    assert updated.score(members, Context(enemy='MAGIC')).frontline == expected
    updated.profiles['1001'].data['personalScore'] = 99
    assert updated.profiles['1001'].rating == 99
    # Applying facts never mutates the snapshot or the shared catalog.
    assert cache.snapshot().facts['1001']['position'] == 50
    assert base.profiles['1001'].data == before


def test_background_update_is_one_owned_worker_and_emits_safe_status(tmp_path):
    content = master(tmp_path / 'source.db')
    service = FakeService(tmp_path / 'pcr-data', content=content)
    cache = db.DatabaseCache(tmp_path / 'product', data_dir=tmp_path / 'pcr-data',
                             service=service, validator=character_facts.validate_unit_facts)
    events = []
    thread = cache.start_update(events.append)
    assert cache.start_update(events.append) is thread
    thread.join(5)
    assert not thread.is_alive()
    assert events == [dict(kind='database', status='updated', version='202610141448')]
    assert cache.close() is True
    assert cache.snapshot().version == '202610141448'


def test_check_database_update_uses_required_manifest_version(tmp_path):
    cache, service = installed(tmp_path)
    service.latest = 202610241448
    service.content = master(tmp_path / 'newer.db', position=400)
    assert cache.update()['status'] == 'updated'
    assert service.checks == [True, True]


def test_default_data_directory_matches_pcr_data_settings():
    from pcr_data.settings import default_data_dir
    assert db._default_data_dir() == default_data_dir()


def test_owned_pcr_data_service_checks_cancellation_before_download(tmp_path):
    from pcr_data import AssetError, DataService
    cache = db.DatabaseCache(data_dir=tmp_path / 'pcr-data')
    service, own = cache._make_service()
    assert own is True and isinstance(service, DataService)
    cache._cancelled.set()

    async def run():
        try:
            with pytest.raises(AssetError, match='cancelled'):
                await service.assets.extract_database()
        finally:
            await service.close()

    asyncio.run(run())
