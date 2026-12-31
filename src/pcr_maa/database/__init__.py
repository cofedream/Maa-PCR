"""Shared game data access through pcr-data.

pcr-data owns the cache layout, database download/verification and all
masterdata queries.  This package only pins one verified snapshot for a run and
keeps a thin sync facade for the background update and unit facts.
"""
import asyncio
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
from tempfile import mkdtemp
import time
from types import MappingProxyType

from pcr_data import (
    DataError,
    DataService,
    DataSettings,
    database_path,
    list_cached_databases,
    read_unit_facts,
    verify_database,
)


DATABASE_SNAPSHOT = ContextVar('database_snapshot', default=None)
UPDATE_LOCK_FILE = '.maa-update.lock'
UPDATE_STAGE_PREFIX = '.maa-update-'
UPDATE_STAGE_OWNER = '.maa-stage-v1'
GAME_DATABASE_VERSION_FILE = '.maa-game-db-version'


class DatabaseWriteBusy(BlockingIOError):
    """Another project writer currently owns the shared database cache."""


@dataclass(frozen=True)
class DatabaseSnapshot:
    version: str = ''
    sha256: str = ''
    facts: object = None
    path: str = ''


def read_facts(db_path):
    """Turn pcr-data unit facts into the immutable per-character mapping."""
    facts = {}
    for row in read_unit_facts(db_path, base_form_only=True):
        fact = {}
        if row.damage_type in ('PHYSICAL', 'MAGIC'):
            fact['damageType'] = row.damage_type
        if row.search_area_width is not None:
            fact['position'] = row.search_area_width
        if fact:
            facts[str(row.character_id)] = MappingProxyType(fact)
    return MappingProxyType(facts)


def verified_database(data_dir=None, *, version=None):
    """Only the requested version, or the newest verified file for unpinned callers."""
    settings = DataSettings.load(data_dir, region='cn')
    if version is not None:
        if not isinstance(version, str) or not re.fullmatch(r'[1-9][0-9]{11}', version):
            return None
        candidates = [(int(version), database_path(settings.db_dir, int(version)))]
    else:
        candidates = reversed(list_cached_databases(settings.db_dir))
    for number, path in candidates:
        try:
            return verify_database(path, version=number)
        except DataError:
            continue
    return None


def _remembered_game_version(settings):
    """The server-required database version recorded by the last successful check."""
    try:
        raw = (settings.data_dir / GAME_DATABASE_VERSION_FILE).read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return None
    return int(raw) if re.fullmatch(r'[1-9][0-9]{11}', raw) else None


def _stage_identity(path, *, directory=False):
    info = path.lstat()
    regular = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not regular or not info.st_ino or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError('unrecognized staging entry')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _remove_stage_directory(folder, folders):
    """Allow Windows to finish a pending delete without touching new entries."""
    for attempt in range(3):
        try:
            folder.rmdir()
            return
        except OSError as exc:
            if attempt == 2 or getattr(exc, 'winerror', None) not in (5, 32, 145):
                raise
            time.sleep((.02, .05)[attempt])
            # Removing the known files changed the directory timestamp. Recheck
            # the original volume and file IDs, including the stage parent.
            for path in (folder.parent, folder):
                if path in folders and _stage_identity(path, directory=True)[:2] != folders[path][:2]:
                    raise
            if any(folder.iterdir()):
                raise


def _discard_stage(stage, stopped=lambda: False):
    """Recognize our download and validate the entire layout before unlinking anything."""
    owner = stage / UPDATE_STAGE_OWNER
    folders = {stage: _stage_identity(stage, directory=True)}
    files = {owner: _stage_identity(owner)}
    with owner.open('rb') as stream:
        marker = stream.read(256)
    match = re.fullmatch(rb'([^\n]+)\n([1-9][0-9]{11})\n([1-9][0-9]{0,19})\n', marker)
    if not match or match[1] != os.fsencode(stage.name):
        return
    version, pid = match[2].decode(), match[3].decode()
    # Only pcr-data's files for this version and writer are disposable.
    # pcr-data 0.7 also creates empty asset/ and ub/ caches during init.
    expected = {'db': f'{version}.db', 'manifest': f'{version}.compact.msgpack',
                'image': None, 'asset': None, 'ub': None}
    for entry in stage.iterdir():
        if entry == owner:
            continue
        if entry.name == GAME_DATABASE_VERSION_FILE:
            files[entry] = _stage_identity(entry)
            with entry.open('rb') as stream:
                if stream.read(14) != match[2] + b'\n':
                    return
            continue
        if entry.name not in expected:
            return
        folders[entry] = _stage_identity(entry, directory=True)
        name = expected[entry.name]
        disposable = {name, f'{name}.{pid}.tmp'} if name else set()
        if entry.name == 'db':
            # unhash_database opens the temporary download for writing; a hard
            # stop can leave its SQLite journal/WAL sidecars behind.
            temporary = f'{name}.{pid}.tmp'
            disposable.update(f'{temporary}-{suffix}' for suffix in ('journal', 'wal', 'shm'))
        for path in entry.iterdir():
            if path.name not in disposable:
                return
            files[path] = _stage_identity(path)
    if any(_stage_identity(p, directory=True) != key for p, key in folders.items()):
        return
    if any(_stage_identity(p) != key for p, key in files.items()) or stopped():
        return
    # Keep the marker until the download files and subdirectories are gone.
    for path in files:
        if path != owner:
            path.unlink()
    for folder in reversed(folders):
        if folder != stage:
            _remove_stage_directory(folder, folders)
    if (_stage_identity(stage, directory=True)[:2] != folders[stage][:2]
            or _stage_identity(owner) != files[owner] or set(stage.iterdir()) != {owner}):
        return
    owner.unlink()
    _remove_stage_directory(stage, folders)


@contextmanager
def _update_stage(settings):
    stage = Path(mkdtemp(dir=settings.data_dir, prefix=UPDATE_STAGE_PREFIX))
    try:
        yield DataSettings.load(stage, rainbow_path=settings.rainbow_path, region='cn')
    finally:
        # A busy Windows file must not mask a completed update or cancellation.
        # Before the version check the directory may still be empty and unmarked.
        with suppress(OSError):
            if (stage / UPDATE_STAGE_OWNER).exists():
                _discard_stage(stage)
            else:
                stage.rmdir()


def _discard_stale_staging(settings, stopped):
    """Remove abandoned updater staging after a successful locked check."""
    try:
        entries = list(settings.data_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.name.startswith(UPDATE_STAGE_PREFIX):
            continue
        if stopped():
            return
        try:
            _discard_stage(entry, stopped)
        except OSError:
            continue


def current_snapshot(data_dir=None):
    """Pin the server-required database, or a verified fallback for the first offline run."""
    try:
        settings = DataSettings.load(data_dir, region='cn')
        candidates = list_cached_databases(settings.db_dir)
        required = _remembered_game_version(settings)
    except (OSError, ValueError):
        return DatabaseSnapshot(facts=MappingProxyType({}))
    if required is not None:
        # Character initialization may already have fetched a newer manifest
        # database. Gameplay uses the recorded server-required version and
        # falls back only to verified databases no newer than that version.
        ordered = [(required, database_path(settings.db_dir, required))]
        ordered.extend((version, path) for version, path in reversed(candidates)
                       if version < required)
    else:
        # First run after upgrade, or auto-update disabled: no server version
        # has been recorded yet, so keep the previous newest-verified behavior.
        ordered = list(reversed(candidates))
    for version, path in ordered:
        try:
            info = verify_database(path, version=version)
            facts = read_facts(info.path)
        except DataError:
            continue
        return DatabaseSnapshot(str(info.version), info.sha256, facts, str(info.path))
    return DatabaseSnapshot(facts=MappingProxyType({}))


def _lock_update(stream):
    # The OS releases this nonblocking lock when the stream or process closes.
    stream.seek(0)
    if os.name == 'nt':
        import msvcrt
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def database_write_lock(data_dir=None, *, wait=0.0):
    """Serialize project writes to one logical shared pcr-data cache.

    Reads and pcr-data's own internal locks are unaffected. The caller holds
    this lock while preparing and publishing, so a second writer can either
    wait for the verified result or fail fast instead of downloading it again.
    """
    settings = DataSettings.load(data_dir, region='cn')
    with (settings.data_dir / UPDATE_LOCK_FILE).open('a+b') as stream:
        deadline = time.monotonic() + max(0.0, wait)
        while True:
            try:
                _lock_update(stream)
                break
            except (BlockingIOError, PermissionError):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise DatabaseWriteBusy('shared database cache is busy') from None
                time.sleep(min(.05, remaining))
        yield settings


async def _update(settings, cancelled, deadline):
    def checkpoint():
        if cancelled():
            raise asyncio.CancelledError
        if time.monotonic() >= deadline:
            raise TimeoutError

    # pcr-data commits inside ensure_database. Keep that write private until
    # cancellation, timeout and verification have all been checked.
    with _update_stage(settings) as staging:
        service = DataService(staging)
        candidate = None
        try:
            required = await service.latest_required_manifest_version()
            checkpoint()
            if not re.fullmatch(r'[1-9][0-9]{11}', str(required)):
                return dict(status='failed', reason='database_manifest_invalid')
            local = verified_database(settings.data_dir)
            if local is not None and local.version > required:
                # Character art may already have fetched a newer resource manifest.
                # Reject a genuine rollback, but keep both official versions usable.
                manifest = await service.latest_manifest_version()
                if not re.fullmatch(r'[1-9][0-9]{11}', str(manifest)):
                    return dict(status='failed', reason='database_manifest_invalid')
                if manifest < local.version:
                    return dict(status='failed', reason='database_version_rollback')
                local = verified_database(settings.data_dir, version=str(required))
            checkpoint()
            root = staging.data_dir
            with (root / UPDATE_STAGE_OWNER).open('x', encoding='ascii', newline='\n') as owner:
                owner.write(f'{root.name}\n{required}\n{os.getpid()}\n')
            if local is None or local.version != required:
                candidate = await service.ensure_database(version=required, load_manifest=False, verify=True)
        finally:
            await service.close()

        checkpoint()
        target = database_path(settings.db_dir, required)
        if candidate is not None:
            settings.db_dir.mkdir(parents=True, exist_ok=True)
            if target.is_file() and verified_database(settings.data_dir, version=str(required)):
                candidate = None

        # Close and flush can both outlive a stop request. Prepare both files
        # privately, then make one final decision before publishing either.
        pointer = staging.data_dir / GAME_DATABASE_VERSION_FILE
        with pointer.open('x', encoding='ascii', newline='\n') as stream:
            stream.write(f'{required}\n')
            stream.flush()
            os.fsync(stream.fileno())
        checkpoint()
        if candidate is not None:
            os.replace(candidate, target)
        os.replace(pointer, settings.data_dir / GAME_DATABASE_VERSION_FILE)
        return dict(status='updated' if candidate is not None else 'up_to_date', version=str(required))


def update_database_sync(data_dir=None, *, cancelled=lambda: False, timeout=120):
    """Ensure the server-required version without changing a running snapshot."""
    deadline = time.monotonic() + timeout

    async def run(settings):
        task = asyncio.create_task(_update(settings, cancelled, deadline))
        try:
            while not task.done():
                if cancelled():
                    raise asyncio.CancelledError
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                await asyncio.wait((task,), timeout=min(.1, remaining))
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    try:
        if cancelled():
            raise asyncio.CancelledError
        with database_write_lock(data_dir) as settings:
            result = asyncio.run(run(settings))
            if result.get('status') in ('updated', 'up_to_date'):
                _discard_stale_staging(settings, lambda: cancelled() or time.monotonic() >= deadline)
            return result
    except DatabaseWriteBusy:
        # msvcrt.locking reports EACCES on contention.
        return dict(status='failed', reason='database_update_busy')
    except asyncio.CancelledError:
        return dict(status='failed', reason='database_update_cancelled')
    except TimeoutError:
        return dict(status='failed', reason='database_update_timeout')
    except Exception:
        return dict(status='failed', reason='database_update_failed')
