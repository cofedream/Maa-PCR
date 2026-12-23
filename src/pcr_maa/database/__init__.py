"""Shared game data access through pcr-data.

pcr-data owns the cache layout, database download/verification and all
masterdata queries.  This package only pins one verified snapshot for a run and
keeps a thin sync facade for the background update and unit facts.
"""
import asyncio
from contextvars import ContextVar
from dataclasses import dataclass
import time
from types import MappingProxyType

from pcr_data import (
    DataError,
    DataService,
    DataSettings,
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


def verified_database(data_dir=None):
    """Newest locally cached database that pcr-data accepts, or ``None``."""
    settings = DataSettings.load(data_dir)
    for version, path in reversed(list_cached_databases(settings.db_dir)):
        try:
            return verify_database(path, version=version)
        except DataError:
            continue
    return None


def current_snapshot(data_dir=None):
    """Pin the newest locally cached database and its pcr-data unit facts."""
    settings = DataSettings.load(data_dir)
    for version, path in reversed(list_cached_databases(settings.db_dir)):
        try:
            info = verify_database(path, version=version)
            facts = read_facts(info.path)
        except DataError:
            continue
        return DatabaseSnapshot(str(info.version), info.sha256, facts, str(info.path))
    return DatabaseSnapshot(facts=MappingProxyType({}))


def update_database_sync(data_dir=None, *, service=None, cancelled=lambda: False,
                         timeout=120):
    """Check the official version and update through pcr-data synchronously.

    Keeps the runtime status shape (``updated`` / ``up_to_date`` / ``failed``)
    and stable reason codes; the returned worker thread in the runtime only
    logs a short status line for the player.
    """
    deadline = time.monotonic() + timeout

    async def wait(operation):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return await asyncio.wait_for(operation, timeout=remaining)

    async def run():
        own = service is None
        try:
            active = service or DataService(DataSettings.load(data_dir))
        except Exception:
            return dict(status='failed', reason='database_update_failed')
        try:
            if cancelled():
                return dict(status='failed', reason='database_update_cancelled')
            info = await wait(active.check_database_update(required=True))
            if cancelled():
                return dict(status='failed', reason='database_update_cancelled')
            latest = int(info.latest_version)
            local = None if info.local_version is None else int(info.local_version)
            if len(str(latest)) != 12:
                return dict(status='failed', reason='database_manifest_invalid')
            if local is not None and latest < local:
                return dict(status='failed', reason='database_version_rollback')
            if not info.update_available or (local is not None and latest == local):
                return dict(status='up_to_date', version=str(latest))
            await wait(active.ensure_database(version=latest, force_update=False,
                                              load_manifest=False))
            if cancelled():
                return dict(status='failed', reason='database_update_cancelled')
            return dict(status='updated', version=str(latest))
        except TimeoutError:
            return dict(status='failed', reason='database_update_timeout')
        except DataError:
            return dict(status='failed', reason='database_update_failed')
        except Exception:
            return dict(status='failed', reason='database_update_failed')
        finally:
            if own:
                try:
                    await active.close()
                except Exception:
                    pass

    try:
        return asyncio.run(run())
    except Exception:
        return dict(status='failed', reason='database_update_failed')
