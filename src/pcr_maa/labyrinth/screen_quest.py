"""Resolve a visible single-enemy EX challenge against the run's verified CN master."""
from hashlib import file_digest, sha256
import os
from pathlib import Path
import re
import unicodedata

from pcr_data import DataError, read_labyrinth_ex_quest_enemies

from ..database import DATABASE_SNAPSHOT


def _name(text):
    return unicodedata.normalize('NFKC', text).strip() if isinstance(text, str) else ''


def _same_master(path, opened):
    # The query also sees any WAL rows, which the main file's digest excludes.
    # An empty WAL contains no such rows and appears merely because another
    # reader keeps a WAL-mode database open.
    try:
        if not os.path.samestat(opened, path.stat()):
            return False
        try:
            return path.with_suffix('.db-wal').stat().st_size == 0
        except FileNotFoundError:
            return True
    except OSError:
        return False


def _index(snapshot):
    """Build the EX index, or return None when a later observation may retry."""
    if (snapshot is None or not re.fullmatch(r'[0-9]{12}', snapshot.version or '')
            or not re.fullmatch(r'[0-9a-f]{64}', snapshot.sha256 or '')):
        return {}
    path_text = getattr(snapshot, 'path', '') or ''
    if not path_text:
        return {}
    path = Path(path_text)
    if path.name != snapshot.version + '.db':
        return {}
    try:
        # pcr-data opens by versioned path. Keep the hashed file open and
        # reject a replacement or an in-place edit before caching any rows.
        with path.open('rb') as stream:
            before = os.fstat(stream.fileno())
            if file_digest(stream, 'sha256').hexdigest() != snapshot.sha256 or not _same_master(path, before):
                return None
            rows = read_labyrinth_ex_quest_enemies(path, regions=range(1, 6))
            # A same-size SQLite write can leave timestamps unchanged on Windows.
            # Check the content again before caching the query result.
            stream.seek(0)
            if file_digest(stream, 'sha256').hexdigest() != snapshot.sha256:
                return None
            after = os.fstat(stream.fileno())
            if (not _same_master(path, before)
                    or before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns
                    or before.st_ctime_ns != after.st_ctime_ns):
                return None
    except (OSError, ValueError, DataError):
        return None
    result, multi = {}, set()
    for row in rows:
        if type(row.quest_id) is not int or not _name(row.enemy_name):
            return {}
        key = (row.region, _name(row.enemy_name))
        if row.single_enemy:
            result.setdefault(key, set()).add(row.quest_id)
        else:
            multi.add(key)
    # ex_layout identifies the single layout by absence of other formations'
    # info circles. A name also present in a multi-enemy fight cannot prove it.
    for key in multi:
        result.pop(key, None)
    return result


def _read_name(port, image, roi):
    from maa.pipeline import JOCR
    from .. import native
    from .scene import _primitive

    job = port.tasker.post_recognition('OCR', JOCR(roi=tuple(roi), expected=['.+'], threshold=.85), image)
    completed = native.wait_job(job)
    if not completed.succeeded:
        return ''
    nodes = getattr(completed.get(), 'nodes', ()) or ()
    if len(nodes) != 1 or not nodes[0].recognition:
        return ''
    name = _primitive(nodes[0].recognition, 'SingleName')
    return _name(name['text']) if name and name['score'] >= .85 else ''


def single_ex_guide(port, region, quest_id):
    """Match a confirmed single-enemy quest to its existing named guide."""
    from .encounters import EX
    index = getattr(port, '_single_ex_quests', {})
    for guide in EX:
        if guide.targets == 1 and any(index.get((region, name)) == {quest_id}
                                      for name in (guide.name, *guide.aliases)):
            return guide
    return None


def observe_quest_id(port, scene, region):
    """Pure observation. Missing catalog, ambiguous enemy or unreadable image returns None."""
    if (scene.kind != 'ex_challenge' or type(region) is not int or not 1 <= region <= 5
            or scene.payload.get('same_frame') is not True):
        return None
    if not hasattr(port, '_single_ex_quests'):
        try:
            index = _index(DATABASE_SNAPSHOT.get())
        except (OSError, ValueError, DataError):
            index = None
        if index is None:
            return None
        port._single_ex_quests = index
    if not port._single_ex_quests:
        return None
    image = port.tasker.controller.cached_image
    if image is None or image.shape != (720, 1280, 3):
        return None
    if sha256(image.tobytes()).hexdigest() != scene.payload.get('frame_pixel_sha256'):
        return None
    from .encounters import encounter_pipeline, ex_layout
    if ex_layout(image)[0] != 'single':
        return None
    # The established EX name box has no portraits or animated enemy bodies.
    roi = encounter_pipeline('ScreenQuest')['ScreenQuestSingleName']['roi']
    x, y, w, h = roi
    key = (region, sha256(image[y:y+h, x:x+w].tobytes()).digest())
    previous = getattr(port, '_single_ex_read', None)
    if previous is not None and previous[0] == key:
        return previous[1]
    name = _read_name(port, image, roi)
    candidates = port._single_ex_quests.get((region, name), ())
    result = next(iter(candidates)) if len(candidates) == 1 else None
    port._single_ex_read = (key, result)
    return result
