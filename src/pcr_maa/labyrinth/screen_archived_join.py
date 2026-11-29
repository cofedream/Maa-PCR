"""Recover a closed recruitment dialog from the original GUI's failure image."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

from .batch import BatchStopped
from .config import Settings
from .screen_joined_resume import battle_join, joined_map_receipt
from .screen_run import _advance


_ID = re.compile(r'[0-9a-f]{32}')
_IMAGE = re.compile(r'识别失败原帧（(LabyCharacters[0-9a-f]{32}Read), task=(\d+), reco=(\d+)）：(image-[0-9a-f]{32}\.png)')
_TASK = re.compile(r'^\[([0-9:]{8})\] task=(\d+) node=(\w+) success=(True|False)$')


def _unknown():
    return BatchStopped('screen_pending_readback_unknown')


def _runs(directory):
    if directory.is_dir():
        for path in directory.iterdir():
            if _ID.fullmatch(path.name) and path.resolve().parent == directory.resolve() and path.is_dir():
                yield path


def _content(path, limit):
    if path.resolve().parent != path.parent.resolve() or not path.is_file() or path.stat().st_size > limit:
        raise _unknown()
    return path.read_bytes()


def _failure(directory, store):
    manifest_bytes = _content(directory / 'manifest.json', 65536)
    manifest = json.loads(manifest_bytes.decode('utf-8-sig'))
    if (manifest.get('run_id') != directory.name or manifest.get('function') != 'labyrinth'
            or manifest.get('schema') != 'pcr-player-log-v1' or manifest.get('source') != 'task'
            or manifest.get('outcome') != 'game_session_readback_unknown'):
        return None
    events = _content(directory / 'events.log', 16 * 1024**2).decode('utf-8-sig')
    starts = re.findall(r'黎明界本局存档编号：([0-9a-f]{32})，开始时修订号：(\d+)。', events)
    images = list(_IMAGE.finditer(events))
    if (len(starts) != 1 or starts[0][0] != store.run_id or int(starts[0][1]) >= store.revision
            or not len(images) == 1 or events.count('识别失败原帧') != 1
            or not 0 <= events.find('开始免协议常规局，已核对游戏内玩家 ID 和本机原账。')
            < events.find('黎明界本局存档编号：') < images[0].start()):
        return None
    entry, failed, reco, image = images[0].groups()
    native = _content(directory / 'native.log', 16 * 1024**2).decode('utf-8-sig').splitlines()
    tasks = [match.groups() for line in native if (match := _TASK.fullmatch(line))]
    if len(tasks) < 4:
        return None
    read, close, observe, failure = tasks[-4:]
    if (read[2:] != (entry, 'True') or close[2:] != ('LabySceneActionOnce', 'True')
            or observe[2:] != ('LabySceneObserved', 'True') or failure[1:] != (failed, entry, 'False')
            or not int(read[1]) < int(close[1]) < int(observe[1]) < int(failed)):
        return None
    day = datetime.fromisoformat(manifest['updated_at']).astimezone().date().isoformat()
    return dict(gui_run=directory.name, started_revision=int(starts[0][1]), directory=directory,
                sha256_manifest=sha256(manifest_bytes).hexdigest(), entry=entry, image=image, day=day,
                close_time=close[0], close_task=int(close[1]), failure_time=failure[0],
                failure_task=int(failed), failure_recognition=int(reco))


def _native_guard(logs, failure, joined_frames):
    """Require the original click's OCR and joined-screen pixel hash in the SDK log."""
    close_seen = failure_seen = False
    for path in logs.glob('maafw*.log'):
        if not path.is_file() or path.resolve().parent != logs.resolve():
            continue
        with path.open('rb') as stream:
            # First/last timestamp bound the rotated file. Avoid reading past runs in full.
            start = stream.read(20)
            stream.seek(max(0, path.stat().st_size - 16384))
            suffix = stream.read()
            date = failure['day'].encode('ascii')
            if start[1:11] > date or (matches := re.findall(rb'\[(\d{4}-\d\d-\d\d) ', suffix)) and matches[-1] < date:
                continue
            stream.seek(0)
            for line in stream:
                if (b'!!!OnEventNotify!!!' not in line or not line.startswith(b'[' + date + b' ')
                        or b'[details=' not in line):
                    continue
                at = line[12:20].decode('ascii')
                if at == failure['close_time'] and b'[msg=Node.PipelineNode.Succeeded]' in line and b'"name":"LabySceneActionOnce"' in line:
                    row = json.loads(line.split(b'[details=', 1)[1].rstrip()[:-1])
                    if row.get('task_id') != failure['close_task'] or row.get('name') != 'LabySceneActionOnce':
                        continue
                    action = row.get('action_details') or {}
                    checks = (row.get('reco_details') or {}).get('detail') or []
                    if not isinstance(checks, list):
                        continue
                    best = {x['name']: (x.get('detail') or {}).get('best', {}) for x in checks if isinstance(x, dict) and 'name' in x}
                    guard = best.get('LabySceneActionGuard', {}).get('detail', {})
                    if (action.get('action') == 'Click' and action.get('success') is True
                            and best.get('LabySceneActionControl', {}).get('text') == '关闭'
                            and guard.get('kind') == 'joined' and guard.get('payload', {}).get('same_frame') is True
                            and guard['payload'].get('frame_pixel_sha256') in joined_frames):
                        close_seen = True
                if at == failure['failure_time'] and b'[msg=Tasker.Task.Failed]' in line and failure['entry'].encode() in line:
                    row = json.loads(line.split(b'[details=', 1)[1].rstrip()[:-1])
                    if row.get('task_id') == failure['failure_task'] and row.get('entry') == failure['entry']:
                        failure_seen = True
    return close_seen and failure_seen


def _observe_png(root, store, png, checkpoint):
    import cv2
    import numpy as np
    from .. import native
    from ..replay import SavedImages
    from .screen_port import ScreenGamePort

    image = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None or image.shape != (720, 1280, 3):
        raise _unknown()
    checkpoint()
    controller = SavedImages([[image]])
    tasker = native.bind(native.load_resource(root / 'assets/resource', cpu_only=True), controller)
    try:
        port = ScreenGamePort(tasker, Settings.parse(store.saved_settings), store.binding['server'], lambda: False)
        port.set_progress(dict(store.state, pending=store.pending, pending_action=store.pending['action']))
        seen = port.observe()
        if controller.clicks or controller.swipes or seen.get('frame') != sha256(image.tobytes()).hexdigest():
            raise _unknown()
        return seen
    finally:
        native.wait_job(tasker.post_stop(), seconds=10)


def prepare_archived_join(app_root, store, binding, *, checkpoint):
    """Prepare an uncommitted readback. The caller separately proves the real withdrawal."""
    if store.binding != binding or not store.reconcile_only or not battle_join(store.state, store.pending):
        raise _unknown()
    app_root = Path(app_root)
    local = app_root / '.runtime'
    saved, pending = store.state, store.pending
    hashes = {saved['last_after'].get('frame'), pending['before'].get('frame')}
    originals = []
    for directory in _runs(local / 'player-logs/labyrinth'):
        checkpoint()
        try:
            failure = _failure(directory, store)
        except (OSError, ValueError, KeyError, BatchStopped):
            continue
        if failure:
            originals.append(failure)
    found = []
    for failure in originals:
        for owner in _runs(local / 'labyrinth-work/runs'):
            checkpoint()
            logs = owner / 'native/maa'
            if logs.resolve().is_relative_to(owner.resolve()) and _native_guard(logs, failure, hashes):
                found.append((owner.name, failure))
    if len(found) != 1:
        raise _unknown()
    owner_id, source = found[0]
    png = _content(source['directory'] / source['image'], 16 * 1024**2)
    seen = _observe_png(app_root, store, png, checkpoint)
    receipt = joined_map_receipt(saved, pending, seen, store, binding)
    if not receipt:
        raise _unknown()
    receipt['archived_source'] = {k: v for k, v in source.items() if k != 'directory'}
    receipt['archived_source'].update(owner_run=owner_id, sha256_png=sha256(png).hexdigest())
    updated = _advance(saved, pending['action'], pending['before'], seen)
    updated.pop('move_target', None)
    updated.update(map_anchor=receipt['map_anchor'], joined_receipt=receipt)
    checkpoint()
    return updated, receipt
