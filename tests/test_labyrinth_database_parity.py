"""pcr-data cache snapshots, verification and update statuses."""
import asyncio
from types import SimpleNamespace

import pytest
from pcr_data import AssetClient, DatabaseError as PcrDatabaseError

from pcr_maa.database import (
    GAME_DATABASE_VERSION_FILE,
    UPDATE_LOCK_FILE,
    current_snapshot,
    read_facts,
    update_database_sync,
    verified_database,
)

from helpers.master_builder import master


@pytest.fixture
def official(tmp_path, monkeypatch):
    """Fake only the network. The locked pcr-data wheel validates and writes real test databases."""
    state = SimpleNamespace(required=202610141448, manifest=202610141448,
                            content=master(tmp_path / 'source.db'), checks=[], downloads=[],
                            on_check=None, on_download=None)

    async def version(self, *, required=False):
        state.checks.append(required)
        if state.on_check:
            await state.on_check()
        return state.required if required else state.manifest

    async def load(self, ver=None):
        pass

    async def extract(self):
        state.downloads.append(self.ver)
        if state.on_download:
            await state.on_download()
        return state.content

    monkeypatch.setattr(AssetClient, 'latest_manifest_version', version)
    monkeypatch.setattr(AssetClient, 'ensure_loaded', load)
    monkeypatch.setattr(AssetClient, 'extract_database', extract)
    return state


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


def test_update_install_then_up_to_date_through_pcr_data_service(tmp_path, official):
    directory = tmp_path / 'pcr-data'
    assert update_database_sync(directory) == dict(status='updated', version='202610141448')
    assert official.checks == [True]
    assert current_snapshot(directory).version == '202610141448'
    assert update_database_sync(directory) == dict(status='up_to_date', version='202610141448')
    assert official.downloads == [official.required]


def test_required_version_can_lag_icon_manifest_and_gameplay_uses_required(tmp_path, official):
    official.manifest = 202610241448
    directory = installed(tmp_path, version=str(official.manifest), position=400)
    newer = current_snapshot(directory)
    assert newer.version == str(official.manifest)
    assert not (directory / GAME_DATABASE_VERSION_FILE).exists()
    assert update_database_sync(directory) == dict(status='updated', version=str(official.required))
    assert verified_database(directory, version=str(official.required)) is not None
    gameplay = current_snapshot(directory)
    assert gameplay.version == str(official.required)
    assert gameplay.facts['1001']['position'] == 200
    assert update_database_sync(directory) == dict(status='up_to_date', version=str(official.required))
    assert current_snapshot(directory) == gameplay
    assert official.downloads == [official.required]


def test_required_pointer_falls_back_only_to_older_verified_database(tmp_path, official):
    official.manifest = 202610241448
    directory = installed(tmp_path, version=str(official.manifest), position=400)
    assert update_database_sync(directory)['status'] == 'updated'
    required = directory / 'db' / f'{official.required}.db'
    required.write_bytes(b'broken')
    assert current_snapshot(directory).version == ''
    older = installed(tmp_path, data_dir=directory, version='202610051448', position=50)
    fallback = current_snapshot(older)
    assert fallback.version == '202610051448'
    assert fallback.facts['1001']['position'] == 50


def test_up_to_date_check_records_an_existing_required_version(tmp_path, official):
    official.manifest = 202610241448
    directory = installed(tmp_path, version='202610141448')
    installed(tmp_path, data_dir=directory, version=str(official.manifest), position=400)
    assert not (directory / GAME_DATABASE_VERSION_FILE).exists()
    assert update_database_sync(directory) == dict(
        status='up_to_date', version=str(official.required))
    assert official.downloads == []
    assert current_snapshot(directory).version == str(official.required)


def test_successful_checks_remove_abandoned_staging_not_the_lock(tmp_path, official):
    directory = installed(tmp_path, version=str(official.required))
    stale = directory / '.maa-update-abandoned'
    (stale / 'db').mkdir(parents=True)
    (stale / 'db' / 'partial.db').write_bytes(b'partial')
    official.required = 202610241448
    assert update_database_sync(directory)['status'] == 'updated'
    assert not stale.exists()
    assert (directory / UPDATE_LOCK_FILE).exists()

    stale = directory / '.maa-update-second'
    stale.mkdir()
    assert update_database_sync(directory) == dict(status='up_to_date', version=str(official.required))
    assert not stale.exists()


def test_update_rejects_real_rollback_invalid_version_and_errors(tmp_path, official):
    directory = installed(tmp_path)
    before = current_snapshot(directory)
    official.required = official.manifest = 202509141448
    assert update_database_sync(directory) == dict(status='failed', reason='database_version_rollback')
    official.required = 123
    assert update_database_sync(directory) == dict(status='failed', reason='database_manifest_invalid')
    assert not official.downloads

    async def fail():
        raise PcrDatabaseError('private network diagnostic')

    official.required = 202610241448
    official.on_check = fail
    assert update_database_sync(directory) == dict(status='failed', reason='database_update_failed')
    official.on_check = None
    official.on_download = fail
    assert update_database_sync(directory) == dict(status='failed', reason='database_update_failed')
    official.on_download = None
    official.content = b'broken'
    assert update_database_sync(directory) == dict(status='failed', reason='database_update_failed')
    assert current_snapshot(directory) == before
    assert not (directory / 'db' / '202610241448.db').exists()
    assert not (directory / GAME_DATABASE_VERSION_FILE).exists()


def test_update_honours_cancellation_and_timeout(tmp_path, official):
    directory = tmp_path / 'pcr-data'
    assert update_database_sync(directory, cancelled=lambda: True) == dict(
        status='failed', reason='database_update_cancelled')
    assert not official.checks

    async def slow():
        await asyncio.sleep(5)

    official.on_check = slow
    assert update_database_sync(directory, timeout=.05) == dict(status='failed', reason='database_update_timeout')
    assert not official.downloads


def test_download_timeout_and_stop_clean_up_before_return(tmp_path, official):
    directory = installed(tmp_path)
    official.required = 202610241448
    downloading = False
    closed = False

    async def stall():
        nonlocal downloading, closed
        downloading = True
        try:
            await asyncio.sleep(10)
        finally:
            closed = True

    official.on_download = stall
    for stop in (True, False):
        downloading = closed = False
        result = update_database_sync(directory, cancelled=lambda: stop and downloading, timeout=2)
        reason = 'database_update_cancelled' if stop else 'database_update_timeout'
        assert result == dict(status='failed', reason=reason)
        assert closed
        assert current_snapshot(directory).version == '202610141448'
        assert not list(directory.glob('.maa-update-*'))


def test_cancel_during_download_never_publishes_or_replaces_a_database(tmp_path, official):
    directory = installed(tmp_path)
    before = current_snapshot(directory)
    official.required = 202610241448
    target = directory / 'db' / '202610241448.db'
    target.write_bytes(b'broken')
    cancelled = False

    async def cancel():
        nonlocal cancelled
        cancelled = True

    official.on_download = cancel
    assert update_database_sync(directory, cancelled=lambda: cancelled) == dict(
        status='failed', reason='database_update_cancelled')
    assert target.read_bytes() == b'broken'
    assert current_snapshot(directory) == before
    assert not list(directory.glob('.maa-update-*'))
    official.on_download = None
    assert update_database_sync(directory)['status'] == 'updated'
    assert current_snapshot(directory).version == str(official.required)


def test_only_one_background_writer_per_shared_cache(tmp_path, official):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    directory = tmp_path / 'pcr-data'
    started, release = threading.Event(), threading.Event()

    async def hold():
        started.set()
        assert release.wait(10)

    official.on_download = hold
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(update_database_sync, directory)
        try:
            assert started.wait(10)
            official.on_download = None
            assert update_database_sync(directory) == dict(status='failed', reason='database_update_busy')
        finally:
            release.set()
        assert first.result(timeout=10)['status'] == 'updated'
    assert official.downloads == [official.required]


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
