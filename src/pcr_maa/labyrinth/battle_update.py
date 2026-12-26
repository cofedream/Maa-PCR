"""Offline model slots. Publish only a complete, checked slot with one atomic rename.

The Windows user owns the protected index. No account data and no mutable
paths or remote URLs are accepted from an update. The shipped R3 stays intact.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from .. import player_maintenance as paths
from ..sdk_session_store import _dpapi
from .battle_estimator import _JSON_DIGESTS

BASE_REVISION = '2fd05e149e3619721eaf29cc2920f5f55e08cb13'
UPDATES = Path('models/limingjie/updates')
RELEASE_NAME = re.compile(r'r([3-9]|[1-9][0-9]{1,3})_v3_[a-z0-9_]+')
_LIMIT = 8192


@dataclass(frozen=True)
class Pin:
    release: str
    revision: str
    manifest: str
    golden: str
    slot: str

    def __post_init__(self):
        if (not isinstance(self.release, str) or len(self.release) > 64
                or not RELEASE_NAME.fullmatch(self.release)
                or any(not isinstance(value, str) or not re.fullmatch('[0-9a-f]{%d}' % size, value)
                       for value, size in ((self.revision, 40), (self.manifest, 64),
                                           (self.golden, 64), (self.slot, 32)))):
            raise ValueError('invalid_model_pin')

    @property
    def digests(self):
        # Reuse the exact training vocabulary and feature schema, even on update.
        return {**_JSON_DIGESTS, 'manifest.json': self.manifest, 'golden_io.json': self.golden}

    def folder(self, root):
        folder = Path(root) / UPDATES / self.slot
        paths._plain_directory_chain(folder)
        return folder


def _decode(raw):
    record = paths._json(_dpapi(raw, decrypt=True))
    if (set(record) != {'base', 'models'} or record['base'] != BASE_REVISION
            or type(record['models']) is not list or not 1 <= len(record['models']) <= 2):
        raise ValueError('invalid_model_index')
    return tuple(Pin(**item) for item in record['models'])


def read_index(root):
    """None means unreadable, () means no update. Never use an unverified pin."""
    try:
        path = Path(root) / UPDATES / 'active.bin'
        for parent in reversed(UPDATES.parents):
            paths._plain(Path(root) / parent, directory=True)
        paths._plain(path.parent, directory=True)
        if paths._plain(path).st_size > _LIMIT:
            return None
        with path.open('rb') as stream:
            raw = stream.read(_LIMIT + 1)
        return _decode(raw) if len(raw) <= _LIMIT else None
    except FileNotFoundError:
        return ()
    except (OSError, TypeError, ValueError, RecursionError):
        return None


@contextmanager
def _writer(root):
    from ..database import _lock_update

    folder = root
    for part in UPDATES.parts:
        folder /= part
        folder.mkdir(exist_ok=True)
        paths._plain(folder, directory=True)
    lock = paths._path(root, (UPDATES / 'writer.lock').as_posix(), optional=True)
    with lock.open('a+b') as handle:
        try:
            _lock_update(handle)
        except OSError as exc:
            raise ValueError('model_update_conflict') from exc
        yield folder


def publish(root, expected, models):
    """Compare-and-swap. Until the last operation a crash leaves the old index intact."""
    with _writer(root) as folder:
        if expected is None or read_index(root) != expected:
            raise ValueError('model_update_conflict')
        path = folder / 'active.bin'
        if not models:
            # Keep a recoverable receipt when returning to the application bundle.
            path.rename(folder / ('inactive-' + uuid4().hex + '.bin'))
            return
        raw = _dpapi(json.dumps(dict(base=BASE_REVISION, models=[asdict(p) for p in models])).encode())
        target = folder / (uuid4().hex + '.tmp')
        with target.open('xb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            if len(raw) > _LIMIT or _decode(target.read_bytes()) != models:
                raise ValueError('model_update_failed')
            os.replace(target, path)
        finally:
            target.unlink(missing_ok=True)
