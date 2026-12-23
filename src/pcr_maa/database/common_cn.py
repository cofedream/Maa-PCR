"""CN master database: pcr-data cache, local verification and pinned snapshots.

pcr-data owns the official CN master download, table-name restoration and cache
layout (``<data_dir>/db/{12-digit version}.db``; ``data_dir`` defaults to
``PCR_DATA_DIR`` or ``~/.pcr_data``).  This module keeps the runtime contract
the app depends on: bounded read-only verification, a pinned snapshot of unit
facts, stable update status/reason codes and a cancellable background updater.

Nothing here knows what a character, a quest or a score is.  A caller that needs
unit facts injects its extraction through ``validator``; the clan battle view and
the EX-quest reader only need the verified path, so they pass nothing.
"""
import asyncio
import contextlib
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from types import MappingProxyType


MAX_DATABASE_BYTES = 512 * 1024 * 1024
MIN_DATABASE_BYTES = 1_000_000

DATABASE_SNAPSHOT = ContextVar('labyrinth_database_snapshot', default=None)

# pcr-data stores databases under ``<data_dir>/db``.  The lock lives in the same
# shared data directory so separate installs cannot update the cache at once.
CACHE_DIRECTORY = 'db'
UPDATE_LOCK = '.maa-pcr-update.lock'
CACHE_LOCK_WAIT_SECONDS = 2.0
UPDATE_TIMEOUT_SECONDS = 120


class DatabaseError(ValueError):
    pass


def _version(value):
    if type(value) is not str or re.fullmatch(r'[0-9]{12}', value) is None:
        raise DatabaseError('database_manifest_invalid')
    return value


@dataclass(frozen=True)
class DatabaseSnapshot:
    version: str = ''
    sha256: str = ''
    facts: object = None
    path: str = ''


def _default_data_dir():
    """The pcr-data default cache directory without creating it."""
    try:
        from pcr_data.settings import default_data_dir
    except ImportError:
        override = os.environ.get('PCR_DATA_DIR')
        return Path(override).expanduser() if override else Path.home() / '.pcr_data'
    return Path(default_data_dir())


def _cached_databases(directory):
    """Locally cached pcr-data databases as ``(version, path)``, newest first."""
    try:
        entries = list(Path(directory).iterdir())
    except OSError:
        return []
    rows = []
    for path in entries:
        if path.is_file() and re.fullmatch(r'[0-9]{12}', path.stem):
            rows.append((path.stem, path))
    rows.sort(key=lambda item: item[0], reverse=True)
    return rows


def verify_master(path, *, cancelled=lambda: False):
    """Bounded read-only check that the file really is a usable CN master.

    Every cache consumer needs this, whether or not it extracts facts, so it
    stays here rather than inside a validator.  Returns an open read-only
    connection; the caller closes it.
    """
    path = Path(path)
    if cancelled():
        raise DatabaseError('database_update_cancelled')
    if not MIN_DATABASE_BYTES <= path.stat().st_size <= MAX_DATABASE_BYTES:
        raise DatabaseError('database_size_invalid')
    with path.open('rb') as stream:
        if stream.read(16) != b'SQLite format 3\0':
            raise DatabaseError('database_header_invalid')
    deadline = time.monotonic() + 10
    db = None
    try:
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        db.set_progress_handler(lambda: cancelled() or time.monotonic() >= deadline, 10000)
        if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise DatabaseError('database_integrity_invalid')
        if cancelled():
            raise DatabaseError('database_update_cancelled')
    except BaseException as error:
        if db is not None:
            db.close()
        if isinstance(error, sqlite3.DatabaseError):
            raise DatabaseError('database_integrity_invalid') from None
        raise
    return db


@contextlib.contextmanager
def _update_lock(path, *, timeout=0.0):
    """Take the byte lock, waiting up to ``timeout`` seconds while it is held."""
    stream = open(path, 'a+b')
    try:
        stream.seek(0, os.SEEK_END)
        if not stream.tell():
            stream.write(b'0'); stream.flush()
        deadline = time.monotonic() + timeout
        while True:
            stream.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise DatabaseError('database_update_busy') from None
                time.sleep(.02)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    finally:
        stream.close()


class DatabaseCache:
    """One verified CN master on disk: update it through pcr-data and pin it.

    ``data_dir`` defaults to pcr-data's cache directory (``PCR_DATA_DIR`` or
    ``~/.pcr_data``), shared with the character pack initializer.  ``root`` is
    accepted for call-site compatibility and no longer locates the cache.
    ``service`` lets tests inject a pcr-data compatible ``DataService``.
    ``validator`` turns a verified file into extracted facts; passing none
    leaves ``snapshot().facts`` empty.
    """
    def __init__(self, root=None, *, data_dir=None, service=None, validator=None):
        self.root = Path(root).resolve() if root is not None else None
        if data_dir is None and service is not None:
            data_dir = getattr(getattr(service, 'settings', None), 'data_dir', None)
        self.data_dir = (Path(data_dir).expanduser() if data_dir is not None else _default_data_dir()).resolve()
        self.directory = self.data_dir / CACHE_DIRECTORY
        self.validator = validator
        self._service = service
        self._cancelled = threading.Event()
        self._thread = None
        self._guard = threading.Lock()

    def _extract(self, path, *, cancelled=lambda: False):
        """Verify the file, then let the validator read whatever it needs.

        Verification runs even without a validator: a consumer that only wants
        the path must still reject a truncated or corrupt master.
        """
        db = verify_master(path, cancelled=cancelled)
        try:
            if self.validator is None:
                return MappingProxyType({})
            return self.validator(db, path, cancelled=cancelled)
        except sqlite3.DatabaseError:
            raise DatabaseError('database_integrity_invalid') from None
        finally:
            db.close()

    @staticmethod
    def _digest(path):
        with Path(path).open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest()

    def _load(self, version, path):
        if path.stat().st_size > MAX_DATABASE_BYTES:
            raise DatabaseError('database_size_invalid')
        digest = self._digest(path)
        facts = self._extract(path)
        return DatabaseSnapshot(version, digest, facts, str(path))

    def snapshot(self):
        """Pin the newest locally cached master whose bytes still verify."""
        for version, path in _cached_databases(self.directory):
            try:
                return self._load(version, path)
            except (OSError, ValueError):
                continue
        return DatabaseSnapshot(facts=MappingProxyType({}))

    def _check_update(self, deadline):
        if self._cancelled.is_set():
            raise DatabaseError('database_update_cancelled')
        if time.monotonic() >= deadline:
            raise DatabaseError('database_update_timeout')

    async def _await(self, operation, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise DatabaseError('database_update_timeout')
        try:
            return await asyncio.wait_for(operation, timeout=remaining)
        except asyncio.TimeoutError:
            raise DatabaseError('database_update_timeout') from None

    def _make_service(self):
        if self._service is not None:
            return self._service, False
        from pcr_data import AssetClient, AssetError, DataService, DataSettings
        settings = DataSettings.load(self.data_dir)
        cancelled = self._cancelled.is_set

        class _CancellableAssets(AssetClient):
            """Check cancellation before pcr-data commits downloaded bytes."""

            async def download(self, url):
                if cancelled():
                    raise AssetError('cancelled')
                content = await super().download(url)
                if cancelled():
                    raise AssetError('cancelled')
                return content

            async def extract_database(self):
                if cancelled():
                    raise AssetError('cancelled')
                data = await super().extract_database()
                if cancelled():
                    raise AssetError('cancelled')
                return data

        return DataService(settings, assets=_CancellableAssets(settings)), True

    def update(self):
        """Check the official version and update the master under the cache lock."""
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with _update_lock(self.data_dir / UPDATE_LOCK, timeout=CACHE_LOCK_WAIT_SECONDS):
                return self._update_locked()
        except DatabaseError as error:
            return dict(status='failed', reason=str(error))
        except Exception:
            return dict(status='failed', reason='database_update_failed')

    def _update_locked(self):
        deadline = time.monotonic() + UPDATE_TIMEOUT_SECONDS
        self._check_update(deadline)
        try:
            service, own = self._make_service()
        except Exception:
            raise DatabaseError('database_update_failed') from None
        try:
            return asyncio.run(self._update_async(service, deadline, own))
        except DatabaseError:
            raise
        except Exception:
            raise DatabaseError('database_update_failed') from None

    async def _update_async(self, service, deadline, own):
        try:
            self._check_update(deadline)
            info = await self._await(service.check_database_update(required=True), deadline)
            self._check_update(deadline)
            latest = int(info.latest_version)
            local = None if info.local_version is None else int(info.local_version)
            version = _version(str(latest))
            if local is not None and latest < local:
                raise DatabaseError('database_version_rollback')
            if not info.update_available or (local is not None and latest == local):
                return dict(status='up_to_date', version=version)
            path = await self._await(
                service.ensure_database(version=latest, force_update=False, load_manifest=False),
                deadline)
            self._check_update(deadline)
            self._extract(Path(path), cancelled=self._cancelled.is_set)
            self._check_update(deadline)
            return dict(status='updated', version=version)
        finally:
            if own:
                with contextlib.suppress(Exception):
                    await service.close()

    def start_update(self, emit=None):
        with self._guard:
            if self._thread is not None:
                return self._thread
            def run():
                result = self.update()
                if emit is not None and not self._cancelled.is_set():
                    with contextlib.suppress(Exception):
                        emit(dict(kind='database', **result))
            self._thread = threading.Thread(target=run, name='labyrinth-database-update', daemon=True)
            self._thread.start()
            return self._thread

    def close(self, timeout=.2):
        self._cancelled.set()
        if self._thread is not None:
            self._thread.join(timeout=max(0, min(timeout, 5)))
            return not self._thread.is_alive()
        return True
