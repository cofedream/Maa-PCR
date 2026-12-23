"""pcr-data cache snapshots, verification and update statuses."""
import asyncio
from types import SimpleNamespace

import pytest
from pcr_data import DatabaseError as PcrDatabaseError, verify_database

from pcr_maa.database import (
    current_snapshot,
    read_facts,
    update_database_sync,
    verified_database,
)

from helpers.master_builder import master


class FakeService:
    """pcr-data compatible service over a temporary data directory."""

    def __init__(self, data_dir, *, latest=202610141448, content=b''):
        self.data_dir = data_dir
        self.db_dir = data_dir / 'db'
        self.latest = latest
        self.content = content
        self.checks = []
        self.ensured = []
        self.closed = False
        self.check_error = None
        self.ensure_error = None
        self.check_hook = None

    def _local_version(self):
        if not self.db_dir.is_dir():
            return None
        versions = sorted((int(path.stem) for path in self.db_dir.glob('*.db')
                           if path.stem.isdigit() and len(path.stem) == 12), reverse=True)
        for version in versions:
            try:
                verify_database(self.db_dir / f'{version}.db', version=version)
            except PcrDatabaseError:
                continue
            return version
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
        if self.ensure_error is not None:
            raise self.ensure_error
        target_version = self.latest if version is None else int(version)
        self.db_dir.mkdir(parents=True, exist_ok=True)
        target = self.db_dir / f'{target_version}.db'
        target.write_bytes(self.content)
        return target

    async def close(self):
        self.closed = True


def installed(tmp_path, *, data_dir=None, version='202610141448', **kwargs):
    directory = tmp_path / 'pcr-data' if data_dir is None else data_dir
    (directory / 'db').mkdir(parents=True, exist_ok=True)
    master(directory / 'db' / f'{version}.db', **kwargs)
    return directory


def test_current_snapshot_reads_pcr_data_facts_and_remains_immutable(tmp_path):
    data_dir = installed(tmp_path)
    snapshot = current_snapshot(data_dir)
    assert snapshot.version == '202610141448'
    assert snapshot.path == str(data_dir / 'db' / '202610141448.db')
    assert len(snapshot.sha256) == 64
    assert dict(snapshot.facts['1001']) == dict(position=200, damageType='PHYSICAL')
    assert '100199' not in snapshot.facts
    with pytest.raises(TypeError):
        snapshot.facts['1001']['position'] = 10
    with pytest.raises(TypeError):
        snapshot.facts['9999'] = {}


def test_snapshot_falls_back_after_newest_database_is_damaged(tmp_path):
    data_dir = installed(tmp_path)
    master(data_dir / 'db' / '202610241448.db', position=400)
    newest = current_snapshot(data_dir)
    assert newest.version == '202610241448'
    (data_dir / 'db' / '202610241448.db').write_bytes(b'broken')
    fallback = current_snapshot(data_dir)
    assert fallback.version == '202610141448'
    assert fallback.facts['1001']['position'] == 200


def test_empty_or_missing_cache_has_no_snapshot_and_legacy_tree_is_ignored(tmp_path):
    root = tmp_path / 'product'
    legacy = root / 'data' / 'master-cn'
    legacy.mkdir(parents=True)
    master(legacy / ('master_cn.' + 'a' * 64 + '.db'))
    data_dir = tmp_path / 'pcr-data'
    snapshot = current_snapshot(data_dir)
    assert snapshot.version == '' and snapshot.sha256 == '' and snapshot.path == ''
    assert snapshot.facts == {}
    assert list(legacy.iterdir())


def test_verified_database_returns_info_only_for_a_verified_file(tmp_path):
    assert verified_database(tmp_path / 'empty') is None
    data_dir = installed(tmp_path)
    info = verified_database(data_dir)
    assert info is not None and str(info.version) == '202610141448'
    assert info.path == data_dir / 'db' / '202610141448.db'


def test_read_facts_rejects_unknown_database(tmp_path):
    with pytest.raises(PcrDatabaseError):
        read_facts(tmp_path / 'missing.db')


def test_update_install_then_up_to_date_through_pcr_data_service(tmp_path):
    data_dir = tmp_path / 'pcr-data'
    service = FakeService(data_dir, content=master(tmp_path / 'source.db'))
    assert update_database_sync(data_dir, service=service) == dict(
        status='updated', version='202610141448')
    assert service.checks == [True]
    assert service.ensured == [(202610141448, False, False, True)]
    assert current_snapshot(data_dir).version == '202610141448'
    assert update_database_sync(data_dir, service=service) == dict(
        status='up_to_date', version='202610141448')
    assert len(service.ensured) == 1


def test_update_rejects_rollback_invalid_version_and_errors(tmp_path):
    data_dir = tmp_path / 'pcr-data'
    content = master(tmp_path / 'source.db')
    service = FakeService(data_dir, content=content)
    assert update_database_sync(data_dir, service=service)['status'] == 'updated'
    service.latest = 202509141448
    assert update_database_sync(data_dir, service=service) == dict(
        status='failed', reason='database_version_rollback')
    service.latest = 123
    assert update_database_sync(data_dir, service=service) == dict(
        status='failed', reason='database_manifest_invalid')
    service.latest = 202610241448
    service.check_error = PcrDatabaseError('private network diagnostic')
    assert update_database_sync(data_dir, service=service) == dict(
        status='failed', reason='database_update_failed')
    service.check_error = None
    service.ensure_error = PcrDatabaseError('private response content')
    assert update_database_sync(data_dir, service=service) == dict(
        status='failed', reason='database_update_failed')
    assert current_snapshot(data_dir).version == '202610141448'


def test_update_honours_cancellation_and_timeout(tmp_path):
    data_dir = tmp_path / 'pcr-data'
    service = FakeService(data_dir, content=master(tmp_path / 'source.db'))
    assert update_database_sync(data_dir, service=service, cancelled=lambda: True) == dict(
        status='failed', reason='database_update_cancelled')
    assert service.checks == []

    async def slow():
        await asyncio.sleep(5)

    service.check_hook = slow
    assert update_database_sync(data_dir, service=service, timeout=.05) == dict(
        status='failed', reason='database_update_timeout')
    assert service.ensured == []


def test_live_optimizer_uses_facts_without_changing_ratings_or_base(tmp_path):
    from pcr_maa.character.snapshot import apply_unit_facts
    from pcr_maa.labyrinth.roles import load_optimizer, Context, Optimizer, Profile
    base = load_optimizer()
    data_dir = installed(tmp_path, position=50, attack=2)
    before = base.profiles['1001'].data.copy()
    snapshot = current_snapshot(data_dir)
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
    assert current_snapshot(data_dir).facts['1001']['position'] == 50
    assert base.profiles['1001'].data == before
