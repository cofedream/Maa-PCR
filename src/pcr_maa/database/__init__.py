"""Shared game data access through pcr-data.

pcr-data owns the cache layout, database download/verification and all
masterdata queries.  This package only pins one verified snapshot for a run and
keeps a thin sync facade for the background update and unit facts.
"""
import asyncio
from contextvars import ContextVar
from dataclasses import dataclass
import os
import re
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


def current_snapshot(data_dir=None):
    """Pin the newest locally cached database and its pcr-data unit facts."""
    try:
        settings = DataSettings.load(data_dir)
        candidates = list_cached_databases(settings.db_dir)
    except (OSError, ValueError):
        return DatabaseSnapshot(facts=MappingProxyType({}))
    for version, path in reversed(candidates):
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
        settings = DataSettings.load(data_dir)
        with (settings.data_dir / '.maa-update.lock').open('a+b') as stream:
            try:
                _lock_update(stream)
            except (BlockingIOError, PermissionError):
                # msvcrt.locking reports EACCES on contention.
                return dict(status='failed', reason='database_update_busy')
            return asyncio.run(run(settings))
    except asyncio.CancelledError:
        return dict(status='failed', reason='database_update_cancelled')
    except TimeoutError:
        return dict(status='failed', reason='database_update_timeout')
    except Exception:
        return dict(status='failed', reason='database_update_failed')
