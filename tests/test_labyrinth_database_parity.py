"""pcr-data cache snapshots, verification and update statuses."""
import asyncio
import os
import shutil
import time
from types import SimpleNamespace

import pytest
from pcr_data import AssetClient, DatabaseError as PcrDatabaseError

from pcr_maa.database import (
    GAME_DATABASE_VERSION_FILE,
    UPDATE_LOCK_FILE,
    UPDATE_STAGE_OWNER,
    current_snapshot,
    database_write_lock,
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


def test_shared_cn_cache_ignores_region_environment(tmp_path, monkeypatch):
    data_dir = installed(tmp_path)
    monkeypatch.setenv('PCR_DATA_REGION', 'tw')
    assert str(verified_database(data_dir).version) == '202610141448'
    assert current_snapshot(data_dir).version == '202610141448'
    with database_write_lock(data_dir) as settings:
        assert settings.region == 'cn'
        assert settings.db_dir == data_dir / 'db'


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


def test_successful_checks_preserve_unowned_directories_and_the_lock(tmp_path, official):
    directory = installed(tmp_path, version=str(official.required))
    backup = directory / '.maa-update-backup' / 'db' / '202610141448.db'
    backup.parent.mkdir(parents=True)
    backup.write_bytes(b'personal backup')
    unknown = directory / '.maa-update-abcdefgh'
    unknown.mkdir()
    official.required = 202610241448
    assert update_database_sync(directory)['status'] == 'updated'
    assert backup.read_bytes() == b'personal backup' and unknown.is_dir()
    assert update_database_sync(directory)['status'] == 'up_to_date'
    assert backup.read_bytes() == b'personal backup' and unknown.is_dir()
    assert (directory / UPDATE_LOCK_FILE).exists()


@pytest.mark.parametrize('extra', [
    'none', 'file', 'link', 'renamed', 'wrong-version', 'pointer', 'wrong-pointer',
    'journal', 'wal', 'shm', 'foreign-journal', 'asset-file', 'ub-file',
])
def test_reclaim_only_recognized_interrupted_downloads(tmp_path, official, extra):
    directory = tmp_path / 'pcr-data'
    # Recreate the on-disk state of a process interrupted during download.
    saved = tmp_path / 'saved'

    async def capture():
        stage, = directory.glob('.maa-update-*')
        shutil.copytree(stage, saved / stage.name)

    official.on_download = capture
    assert update_database_sync(directory)['status'] == 'updated'
    copy, = saved.iterdir()
    stale = copy.rename(directory / (copy.name if extra != 'renamed' else '.maa-update-abcdefgh'))
    partial = stale / 'db' / f'{official.required}.db.{os.getpid()}.tmp'
    partial.write_bytes(b'partial')
    sidecar = None
    if extra == 'file':
        (stale / 'manifest' / 'notes.txt').write_text('keep')
    elif extra in ('asset-file', 'ub-file'):
        (stale / extra.split('-')[0] / 'notes.txt').write_text('keep')
    elif extra == 'link':
        (tmp_path / 'linked').hardlink_to(partial)
    elif extra == 'wrong-version':
        (stale / 'db' / '202609051448.db').write_bytes(b'other')
    elif extra in ('pointer', 'wrong-pointer'):
        version = official.required if extra == 'pointer' else 202609051448
        (stale / GAME_DATABASE_VERSION_FILE).write_bytes(f'{version}\n'.encode())
    elif extra in ('journal', 'wal', 'shm'):
        sidecar = stale / 'db' / f'{official.required}.db.{os.getpid()}.tmp-{extra}'
        sidecar.write_bytes(b'sqlite sidecar')
    elif extra == 'foreign-journal':
        sidecar = stale / 'db' / f'{official.required}.db.{os.getpid() + 100000}.tmp-journal'
        sidecar.write_bytes(b'foreign sqlite sidecar')
    assert update_database_sync(directory)['status'] == 'up_to_date'
    if extra in ('none', 'pointer', 'journal', 'wal', 'shm'):
        assert not stale.exists()
    else:
        assert partial.read_bytes() == b'partial'
        if extra == 'file':
            assert (stale / 'manifest' / 'notes.txt').read_text() == 'keep'
        if extra in ('asset-file', 'ub-file'):
            assert (stale / extra.split('-')[0] / 'notes.txt').read_text() == 'keep'
        if sidecar is not None:
            assert sidecar.read_bytes() == b'foreign sqlite sidecar'


@pytest.mark.parametrize('download', [False, True])
@pytest.mark.parametrize('reason', ['cancelled', 'timeout'])
def test_stop_while_closing_service_preserves_version_and_cache(tmp_path, official, monkeypatch, download, reason):
    directory = installed(tmp_path)
    pointer = directory / GAME_DATABASE_VERSION_FILE
    pointer.write_bytes(b'202610051448\n')
    if download:
        official.required = 202610241448
    stopped = False
    close = AssetClient.close
    # Only advance the updater's clock, not asyncio's event loop clock.
    monkeypatch.setattr('pcr_maa.database.time', SimpleNamespace(monotonic=lambda: 121 if stopped else 0))

    async def stop_on_close(self):
        nonlocal stopped
        await close(self)
        stopped = True

    monkeypatch.setattr(AssetClient, 'close', stop_on_close)
    assert update_database_sync(directory, cancelled=lambda: stopped and reason == 'cancelled') == dict(
        status='failed', reason='database_update_' + reason)
    assert stopped and pointer.read_bytes() == b'202610051448\n'
    assert not (directory / 'db' / '202610241448.db').exists()
    assert not list(directory.glob('.maa-update-*'))


@pytest.mark.parametrize('download', [False, True])
def test_stop_during_pointer_flush_cannot_publish(tmp_path, official, monkeypatch, download):
    directory = installed(tmp_path)
    if download:
        official.required = 202610241448
    pointer = directory / GAME_DATABASE_VERSION_FILE
    pointer.write_bytes(b'202610051448\n')
    stopped = False
    flush = os.fsync

    def stop_on_flush(fd):
        nonlocal stopped
        flush(fd)
        if any(directory.glob('.maa-update-*/' + GAME_DATABASE_VERSION_FILE)):
            stopped = True

    monkeypatch.setattr(os, 'fsync', stop_on_flush)
    assert update_database_sync(directory, cancelled=lambda: stopped) == dict(
        status='failed', reason='database_update_cancelled')
    assert pointer.read_bytes() == b'202610051448\n'
    assert not (directory / 'db' / '202610241448.db').exists()
    assert not list(directory.glob('.maa-update-*'))
    assert not list(directory.glob('*.tmp'))


@pytest.mark.parametrize('failure,expected', [
    ('short_lock', 2), ('still_busy', 3), ('replaced', 1), ('new_file', 1), ('other_error', 1),
])
def test_cancelled_download_removes_only_the_original_empty_stage(
        tmp_path, official, monkeypatch, failure, expected):
    directory = installed(tmp_path)
    official.required = 202610241448
    pointer = directory / GAME_DATABASE_VERSION_FILE
    pointer.write_bytes(b'202610051448\n')
    original = type(directory).rmdir
    attempts = []
    cancelled = False
    flush = os.fsync

    def stop_on_flush(fd):
        nonlocal cancelled
        flush(fd)
        if any(directory.glob('.maa-update-*/' + GAME_DATABASE_VERSION_FILE)):
            cancelled = True

    def busy_db(folder):
        if folder.name == 'db' and folder.parent.name.startswith('.maa-update-'):
            attempts.append(folder)
            if len(attempts) == 1 or failure == 'still_busy':
                # Windows can briefly expose this temporary name after unlink.
                # Inject our simulated lock only once the directory is empty.
                entries = list(folder.iterdir())
                for delay in (.01, .02, .05):
                    if os.name != 'nt' or [p.name for p in entries] != [f'{official.required}.DB.tmp']:
                        break
                    time.sleep(delay)
                    entries = list(folder.iterdir())
                assert not entries
                if failure == 'replaced':
                    folder.rename(tmp_path / 'previous-db')
                    folder.mkdir()
                if failure == 'new_file':
                    (folder / 'notes.txt').write_text('keep')
                error = OSError('simulated Windows rmdir failure')
                error.winerror = 87 if failure == 'other_error' else 145
                raise error
        original(folder)

    monkeypatch.setattr(os, 'fsync', stop_on_flush)
    monkeypatch.setattr(type(directory), 'rmdir', busy_db)
    assert update_database_sync(directory, cancelled=lambda: cancelled) == dict(
        status='failed', reason='database_update_cancelled')
    assert pointer.read_bytes() == b'202610051448\n'
    assert not (directory / 'db' / '202610241448.db').exists()
    assert len(attempts) == expected
    if failure == 'short_lock':
        assert not list(directory.glob('.maa-update-*'))
    else:
        folder = attempts[0]
        assert folder.is_dir() and (folder.parent / UPDATE_STAGE_OWNER).is_file()
        if failure == 'new_file':
            assert (folder / 'notes.txt').read_text() == 'keep'


@pytest.mark.skipif(os.name != 'nt', reason='Windows open handles prevent deletion')
@pytest.mark.parametrize('stop', [False, True])
def test_busy_stage_preserves_outcome_until_next_check(tmp_path, official, stop):
    directory = tmp_path / 'pcr-data'
    handles = []

    async def hold_marker():
        stage, = directory.glob('.maa-update-*')
        handles.append((stage / UPDATE_STAGE_OWNER).open('rb'))

    official.on_download = hold_marker
    try:
        result = update_database_sync(directory, cancelled=lambda: stop and bool(handles))
        assert handles
        if stop:
            assert result == dict(status='failed', reason='database_update_cancelled')
            assert not (directory / GAME_DATABASE_VERSION_FILE).exists()
            assert current_snapshot(directory).version == ''
        else:
            assert result == dict(status='updated', version=str(official.required))
            assert current_snapshot(directory).version == str(official.required)
        assert list(directory.glob('.maa-update-*'))
    finally:
        for handle in handles:
            handle.close()
    official.on_download = None
    assert update_database_sync(directory)['status'] == ('updated' if stop else 'up_to_date')
    assert not list(directory.glob('.maa-update-*'))


def test_locked_pointer_is_repaired_without_downloading_again(tmp_path, official, monkeypatch):
    directory = installed(tmp_path)
    pointer = directory / GAME_DATABASE_VERSION_FILE
    pointer.write_bytes(b'202610141448\n')
    before = current_snapshot(directory)
    official.required = 202610241448
    replace = os.replace

    def locked(source, target):
        if target == pointer:
            raise PermissionError
        return replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'replace', locked)
        assert update_database_sync(directory) == dict(status='failed', reason='database_update_failed')
    assert current_snapshot(directory) == before
    assert update_database_sync(directory) == dict(status='up_to_date', version=str(official.required))
    assert current_snapshot(directory).version == str(official.required)
    assert official.downloads == [official.required]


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
