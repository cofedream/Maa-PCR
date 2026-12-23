"""Shared game data access through pcr-data.

pcr-data owns the cache layout, database download/verification and all
masterdata queries.  This package only pins one verified snapshot for a run and
keeps a thin sync facade for the background update and unit facts.
"""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import os
import re
import shutil
from tempfile import TemporaryDirectory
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
    settings = DataSettings.load(data_dir)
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


def _remember_game_version(settings, version):
    """Atomically record which verified database the game server currently requires."""
    text = str(version)
    if not re.fullmatch(r'[1-9][0-9]{11}', text):
        raise ValueError('invalid required database version')
    target = settings.data_dir / GAME_DATABASE_VERSION_FILE
    temporary = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
    try:
        with temporary.open('w', encoding='ascii', newline='\n') as stream:
            stream.write(text + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _discard_stale_staging(settings):
    """Remove abandoned updater staging after a successful locked check."""
    try:
        entries = list(settings.data_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.name.startswith(UPDATE_STAGE_PREFIX):
            continue
        try:
            if entry.is_symlink() or getattr(entry, 'is_junction', lambda: False)():
                continue
            if entry.is_dir():
                shutil.rmtree(entry)
        except OSError:
            continue


def current_snapshot(data_dir=None):
    """Pin the server-required database, or a verified fallback for the first offline run."""
    try:
        settings = DataSettings.load(data_dir)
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
    settings = DataSettings.load(data_dir)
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
    with TemporaryDirectory(dir=settings.data_dir, prefix='.maa-update-') as stage:
        staging = DataSettings.load(stage, rainbow_path=settings.rainbow_path)
        service = DataService(staging)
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
            if local is not None and local.version == required:
                return dict(status='up_to_date', version=str(required))
            candidate = await service.ensure_database(version=required, load_manifest=False, verify=True)
        finally:
            await service.close()

        checkpoint()
        settings.db_dir.mkdir(parents=True, exist_ok=True)
        target = database_path(settings.db_dir, required)
        # The character initializer may have completed the same version meanwhile.
        if target.is_file() and verified_database(settings.data_dir, version=str(required)):
            return dict(status='up_to_date', version=str(required))
        checkpoint()
        os.replace(candidate, target)
        return dict(status='updated', version=str(required))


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
                _remember_game_version(settings, result.get('version'))
                _discard_stale_staging(settings)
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
