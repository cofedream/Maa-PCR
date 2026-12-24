"""Read back a player-operated, no-reward retreat before switching batch goals."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

from .batch import BatchStopped


_ENTRY, _MAP, _QUOTE, _IDLE, _ACTIONS = 'active', 'map', 'confirm', 'idle', 'actions'
_FILES = (_ENTRY, _MAP, _QUOTE, _IDLE, _ACTIONS)


def _unknown():
    return BatchStopped('screen_manual_retreat_unverified')


def _content(path, limit):
    if path.resolve().parent != path.parent.resolve() or not path.is_file() or path.stat().st_size > limit:
        raise _unknown()
    return path.read_bytes()


def _bundle(app_root, store):
    if not isinstance(store.run_id, str) or not re.fullmatch('[0-9a-f]{32}', store.run_id):
        raise _unknown()
    path = Path(app_root)/'.runtime'/'labyrinth-work'/'retreat-evidence'/store.run_id
    manifest = json.loads(_content(path/'manifest.json', 65536).decode('utf-8'))
    operation = (store.pending or store.state.get('joined_receipt') or {})
    operation_id = operation.get('id') or operation.get('operation_id')
    binding = json.dumps(store.binding, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    if (type(manifest) is not dict or type(manifest.get('version')) is not int or manifest['version'] != 1
            or manifest.get('run_id') != store.run_id or not operation_id
            or manifest.get('joined_operation_id') != operation_id
            or manifest.get('binding_sha256') != sha256(binding.encode('utf-8')).hexdigest()):
        raise _unknown()
    names = manifest.get('roles')
    preview = manifest.get('preview_size')
    if (not isinstance(names, dict) or set(names) != set(_FILES)
            or any(type(name) is not str or not re.fullmatch(r'[\w.-]+', name)
                   or name.startswith('.') or not name.lower().endswith('.jsonl' if role == _ACTIONS else '.png')
                   for role, name in names.items())
            or len({name.lower() for name in names.values()}) != len(_FILES)
            or not isinstance(manifest.get('sha256'), dict) or set(manifest['sha256']) != set(names.values())
            or not isinstance(preview, list) or len(preview) != 2
            or not all(type(n) is int and n > 0 for n in preview) or preview[0]*9 != preview[1]*16):
        raise _unknown()
    # Use the same verified bytes for image decoding, action history and audit.
    content = {role: _content(path/name, 16 * 1024**2) for role, name in names.items()}
    if any(sha256(raw).hexdigest() != manifest['sha256'][names[role]] for role, raw in content.items()):
        raise _unknown()
    return manifest, content


def goal_switch_evidence_ready(app_root, store):
    """Check presence, hashes and batch binding only; this does not close a run."""
    try:
        _bundle(app_root, store)
    except (OSError, ValueError, UnicodeError, BatchStopped):
        return False
    return True


def _clicks(raw, manifest):
    rows = [json.loads(line) for line in raw.decode('utf-8').splitlines() if line.strip()]
    if any(not isinstance(row, dict) for row in rows):
        raise _unknown()
    names = tuple(manifest['roles'][role] for role in (_ENTRY, _MAP, _QUOTE))
    selected = [(i, row) for i, row in enumerate(rows) if row.get('before') in names]
    if ([row['before'] for _, row in selected] != list(names)
            or selected[-1][0] - selected[0][0] != 2):
        raise _unknown()
    times = []
    width, height = manifest['preview_size']
    for _, row in selected:
        point = row.get('preview_xy')
        if (row.get('action') != 'tap' or not isinstance(point, list) or len(point) != 2
                or any(type(i) is not int for i in point) or not (0 <= point[0] < width and 0 <= point[1] < height)):
            raise _unknown()
        timestamp = datetime.fromisoformat(row['at'])
        if timestamp.utcoffset() is None or times and timestamp <= times[-1]:
            raise _unknown()
        times.append(timestamp)
    if times[0].date() != times[-1].date() or (times[-1] - times[0]).total_seconds() > 180:
        raise _unknown()
    return [row for _, row in selected]


def _actual_click_in(click, box, preview):
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return False
    x = click['preview_xy'][0] * 1280 / preview[0]
    y = click['preview_xy'][1] * 720 / preview[1]
    left, top, width, height = box
    return left <= x < left + width and top <= y < top + height


def _card(seen, active):
    return (seen.get('handler') == 'entry' and seen.get('scene') == 'labyrinth_home'
            and seen.get('run_active') is active and type(seen.get('ticket_count')) is int
            and 0 <= seen['ticket_count'] == seen.get('tickets') <= 99
            and isinstance(seen.get('frame'), str) and re.fullmatch('[0-9a-f]{64}', seen['frame']))


def _read_live_idle(port, checkpoint):
    from . import screen_entry
    from .screen_account import _wait

    checkpoint()
    first = port.observe()
    if first.get('scene') == 'adventure':
        screen_entry.dispatch(port, {'type': 'open_labyrinth'}, first)
        _wait(port, 'LabyHomeObserved')
        first = port.observe()
    if _card(first, True):
        raise BatchStopped('screen_other_goal_active')
    if not _card(first, False):
        raise _unknown()
    checkpoint()
    second = port.observe()
    if not _card(second, False) or second['tickets'] != first['tickets']:
        raise _unknown()
    return first, second


def _read_history(app_root, live, state, content, checkpoint):
    import cv2
    import numpy as np
    from .. import native
    from ..replay import SavedImages
    from .screen_port import ScreenGamePort
    from .screen_withdraw_quote import read_withdraw_button, read_withdraw_quote

    images = {}
    for name in (_ENTRY, _MAP, _QUOTE, _IDLE):
        image = cv2.imdecode(np.frombuffer(content[name], dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.shape != (720, 1280, 3):
            raise _unknown()
        images[name] = image
    controller = SavedImages([[image] for image in images.values()])
    resource = native.load_resource(Path(app_root)/'assets'/'resource', cpu_only=True)
    tasker = native.bind(resource, controller)
    seen = {}
    try:
        reader = ScreenGamePort(tasker, live.settings, live.server, live.stop)
        reader.master_directory = getattr(live, 'master_directory', None)
        reader.set_progress(state)
        for index, (name, image) in enumerate(images.items()):
            checkpoint()
            controller.stage, controller.frame = index, 0
            if name == _QUOTE:
                observation = read_withdraw_quote(tasker, image)
            elif name == _MAP:
                observation = read_withdraw_button(tasker, image)
            else:
                observation = reader.observe()
            if not observation or observation.get('frame') != sha256(image.tobytes()).hexdigest():
                raise _unknown()
            seen[name] = observation
        if controller.clicks or controller.swipes:
            raise _unknown()
    finally:
        if not native.stop_tasker(tasker).get('idle'):
            raise BatchStopped('screen_replay_release_failed')
    return seen


def _receipt(store, state, joined, manifest, clicks, views, idle_reads):
    active, departure, quote, idle = (views[name] for name in (_ENTRY, _MAP, _QUOTE, _IDLE))
    start, end = quote.get('tickets_before'), quote.get('tickets_after')
    if recorded := joined.get('archived_source'):
        first_click = datetime.fromisoformat(clicks[0]['at']).astimezone()
        if (recorded.get('day') != first_click.date().isoformat()
                or not isinstance(recorded.get('failure_time'), str)
                or recorded['failure_time'] > first_click.strftime('%H:%M:%S')):
            raise _unknown()
    if (not _card(active, True) or not _card(idle, False)
            or any(not _card(read, False) for read in idle_reads)
            or not all(type(v) is int for v in (start, end)) or not (0 <= start < end <= 99)
            or start != active['tickets'] or end != start + 1 or end != idle['tickets']
            or any(read['tickets'] != end for read in idle_reads)
            or (state.get('departure_receipt') or {}).get('home_tickets') != start
            or joined.get('operation_id') != manifest['joined_operation_id']
            or joined.get('run_id') != store.run_id or state.get('clear_seen') or state.get('final_boss_victory')
            or not _actual_click_in(clicks[-2], departure.get('withdraw_box'), manifest['preview_size'])
            or not _actual_click_in(clicks[-1], quote.get('confirm_box'), manifest['preview_size'])):
        raise _unknown()
    return dict(run_id=store.run_id, joined_operation_id=joined['operation_id'],
                resolution='manual_retreat_without_reward', guild_id=state['actual_guild_id'],
                difficulty=state['actual_difficulty'], active_tickets=start, idle_tickets=end,
                entry_frame=active['frame'], map_frame=departure['frame'], quote_frame=quote['frame'],
                idle_frame=idle['frame'], live_idle_frames=[read['frame'] for read in idle_reads],
                clicked_at=clicks[-1]['at'], source_sha256=manifest['sha256'])


def switch_after_manual_exit(port, store, binding, *, app_root, checkpoint):
    """Called only after fresh UID verification. No game input other than opening its home page."""
    if binding != store.binding or not (store.reconcile_only or store.goal_switch):
        raise _unknown()
    try:
        manifest, content = _bundle(app_root, store)
        clicks = _clicks(content[_ACTIONS], manifest)
    except (OSError, KeyError, ValueError, TypeError) as error:
        raise _unknown() from error
    idle = _read_live_idle(port, checkpoint)
    pending = store.pending
    if pending:
        from .screen_archived_join import prepare_archived_join
        state, joined = prepare_archived_join(app_root, store, binding, checkpoint=checkpoint)
    else:
        state = store.state
        joined = state.get('joined_receipt') or {}
    views = _read_history(app_root, port, state, content, checkpoint)
    receipt = _receipt(store, state, joined, manifest, clicks, views, idle)
    checkpoint()
    if pending:
        store.settle(state, joined_receipt=joined)
    store.archive_goal_switch(receipt)
    return receipt
