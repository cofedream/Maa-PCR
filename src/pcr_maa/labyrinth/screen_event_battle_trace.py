"""Read back a pre-receipt arena event from its original GUI and Maa task logs."""
from datetime import datetime
from pathlib import Path
import json
import re

from .batch import BatchStopped
from .event_observation import catalogue, pixel_rect
from .screen_archived_join import _content, _runs, _TASK
from .screen_event_battle import _binding
from .screen_event_gold import arena_offer, attach_arena_ocr
from .screen_move_resume import _digest


def _seconds(value):
    hour, minute, second = map(int, value.split(':'))
    return (hour * 60 + minute) * 60 + second


def _gui_tasks(directory, store):
    doc = json.loads(_content(directory / 'manifest.json', 65536).decode('utf-8-sig'))
    if (doc.get('schema') != 'pcr-player-log-v1' or doc.get('source') != 'task'
            or doc.get('function') != 'labyrinth' or doc.get('run_id') != directory.name
            or doc.get('outcome') != 'screen_pending_readback_unknown'):
        return None
    events = _content(directory / 'events.log', 16 * 1024**2).decode('utf-8-sig')
    starts = re.findall(r'黎明界本局存档编号：([0-9a-f]{32})，开始时修订号：(\d+)。', events)
    if (len(starts) != 1 or starts[0][0] != store.run_id or int(starts[0][1]) >= store.revision
            or not 0 <= events.find('开始免协议常规局，已核对游戏内玩家 ID 和本机原账。') < events.find('黎明界本局存档编号：')):
        return None
    tasks = {}
    for line in _content(directory / 'native.log', 16 * 1024**2).decode('utf-8-sig').splitlines():
        hit = _TASK.fullmatch(line)
        if hit and hit[4] == 'True':
            tasks[int(hit[2])] = (hit[1], hit[3])
    if not any(name == 'LabyEventSelectOnce' for _, name in tasks.values()):
        return None
    times = [datetime.fromisoformat(doc[k]).astimezone().strftime('%Y-%m-%d %H:%M:%S')
             for k in ('started_at', 'updated_at')]
    return times, tasks


def _nodes(logs, times, tasks, checkpoint):
    for path in sorted(logs.glob('maafw*.log'), key=lambda x: (x.name == 'maafw.log', x.name)):
        if path.resolve().parent != logs.resolve() or not path.is_file():
            continue
        checkpoint()
        with path.open('rb') as stream:
            first = stream.read(20)[1:20]
            stream.seek(max(0, path.stat().st_size - 32768))
            tail = re.findall(rb'\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)', stream.read())
            if first > times[1].encode() or tail and tail[-1] < times[0].encode():
                continue
            stream.seek(0)
            for line in stream:
                if b'[msg=Node.PipelineNode.Succeeded]' not in line or b'[details=' not in line:
                    continue
                stamp = line[1:20].decode('ascii', errors='replace')
                if not times[0] <= stamp <= times[1]:
                    continue
                row = json.loads(line.split(b'[details=', 1)[1].rstrip()[:-1])
                task = tasks.get(row.get('task_id'))
                # The GUI appends its summary immediately after the native event.
                # At a second boundary the two clocks can differ by one second.
                if task and task[1] == row.get('name') and (_seconds(task[0]) - _seconds(stamp[-8:])) % 86400 <= 1:
                    yield row


def _read(row, name):
    rec = row.get('reco_details') or {}
    pieces = rec.get('detail') if isinstance(rec.get('detail'), list) else [rec]
    found = [piece.get('detail', {}).get('best', {}).get('detail', {}) for piece in pieces
             if piece.get('name') == name]
    return found[0] if len(found) == 1 else {}


def _frame(scene):
    view = scene.get('payload') or {}
    frame = view.get('frame_pixel_sha256')
    return frame if view.get('same_frame') is True and _digest(frame) else None


def _choice(row, expected, *, direct=False):
    guard = _read(row, 'LabyEventSelectGuard')
    if (guard.get('event_id') != expected or guard.get('trusted') is not True
            or guard.get('same_frame') is not True):
        return None
    controls = [dict(c) for c in guard.get('choices', ())]
    point = row['action_details'].get('detail', {}).get('point')
    if not isinstance(point, list) or len(point) != 2 or len(controls) != 2:
        return None
    buttons = []
    for c in controls:
        x, y, w, h = c['box']
        if x <= point[0] < x + w and y <= point[1] < y + h:
            buttons.append(c)
    if len(buttons) != 1:
        return None
    layout = next((v for v in catalogue()['layouts'] if v.get('optionCount') == len(controls)
                   and v.get('calibrationRequired') is False), None)
    if layout is None:
        return None
    frame = guard.get('frame_pixel_sha256')
    if direct:
        from .screen_event_gold import attach_event_offer_ocr, direct_event_offer
        annotate, quote = attach_event_offer_ocr, direct_event_offer
    else:
        annotate, quote = attach_arena_ocr, arena_offer
    annotate(controls, guard.get('words', []), pixel_rect(layout['titleRoi']),
             [pixel_rect(r) for r in layout['optionTextRois']], frame, lambda _: [])
    chosen = buttons[0]
    action = dict(type='event_select', event_id=expected, choice_id=chosen['choice_id'])
    result = quote(dict(scene='event', event_id=expected, controls=controls, frame=frame,
                        candidate_actions=[action]), action)
    if result and not direct:
        result['offer_description'] = chosen['arena_ocr']['description']
    return result


def _joined_roles(reading, units):
    roles = [str(u // 100) for u in units]
    portraits = reading.get('portraits') or []
    return (reading.get('page') == 'joined' and reading.get('roles_joined') == roles
            and [p.get('character_id') for p in portraits if p.get('trusted') is True] == roles)


def _attempt(rows, move, units, challenge_kind, direct=None):
    event_id = None
    evidence = None
    team_frame = None
    target_node = None
    origin_gold = None
    selected_page_seen = False
    trace = {}
    for row in rows:
        name = row['name']
        action = row.get('action_details') or {}
        clicked = action.get('action') == 'Click' and action.get('success') is True
        if name == 'LabyScreenMapRead' and not event_id:
            origin = _read(row, name)
            if origin.get('frame_sha256') == move['origin_frame'] and origin.get('region') == move['region']:
                target_node = next((n for n in origin.get('nodes', ()) if n.get('id') == move['target']
                    and n.get('kind') == 'event' and n.get('active') is True
                    and [origin.get('current'), n['id']] in origin.get('edges', ())), None)
                if direct and type(origin.get('gold')) is int and origin['gold'] == direct.get('origin_gold'):
                    origin_gold = origin['gold']
        if name == 'LabyScreenMapMoveOnce' and clicked and target_node:
            target = _read(row, name)
            if target.get('node') != target_node or target.get('region') != move['region'] or 'move_task' in trace:
                return None
            trace['move_task'] = row['task_id']
        if name == 'LabySceneObserved':
            scene = _read(row, name)
            frame = _frame(scene)
            if 'move_task' in trace and scene.get('kind') == 'event' and frame == move['encounter_frame']:
                if event_id is not None:
                    return None
                observed = scene['payload'].get('event') or {}
                if observed.get('trusted') is True and observed.get('frame_pixel_sha256') == frame:
                    event_id = observed.get('event_id')
            if direct and scene.get('kind') == 'event' and frame == direct['before_frame']:
                offered = scene['payload'].get('event') or {}
                selected_page_seen = offered.get('trusted') is True and offered.get('event_id') == event_id
            if evidence and 'challenge_frame' in evidence and scene.get('kind') == 'team' and frame:
                team_frame = frame
            continue
        if direct and evidence and re.fullmatch(r'LabyCharacters[0-9a-f]{32}Read', name):
            if _joined_roles(_read(row, name), units):
                trace['join_task'] = row['task_id']
        if event_id is None or not clicked:
            continue
        if name == 'LabyEventSelectOnce':
            if evidence:
                return None
            evidence = _choice(row, event_id, direct=direct is not None)
            if not evidence:
                return None
            if direct:
                if (not selected_page_seen or evidence['event_id'] != direct['event_id']
                        or evidence['choice_id'] != direct['choice_id']):
                    return None
            elif evidence['challenge_kind'] != challenge_kind:
                return None
            trace['select_task'] = row['task_id']
        elif direct:
            # Between choosing these imprints and reading the joined portraits,
            # no battle, shop, map move or intermediate reward was dispatched.
            if not re.fullmatch(r'LabyCharacters[0-9a-f]{32}OpeningJoinedCloseOnce', name):
                return None
            close = _read(row, name.removesuffix('CloseOnce') + 'Identity')
            if not evidence or not trace.get('join_task') or not _joined_roles(close, units):
                return None
            trace.update(close_task=row['task_id'], joined_frame_source='committed_join_read')
            result = dict(evidence, **move, source=trace, event_kind='direct_recruit',
                          unit_ids=list(units), joined_frame=direct['joined_frame'])
            if origin_gold is not None:
                result.update(gold_before_bonus=origin_gold, gold_before_bonus_frame=move['origin_frame'])
            return result
        elif evidence and name == 'LabySceneActionOnce':
            scene = _read(row, 'LabySceneActionGuard')
            frame = _frame(scene)
            if scene.get('kind') == challenge_kind and frame and 'challenge_frame' not in evidence:
                evidence['challenge_frame'] = frame
                trace['challenge_task'] = row['task_id']
            elif scene.get('kind') == 'battle_victory' and frame and 'start_frame' in evidence:
                evidence.setdefault('win_frame', frame)
        elif evidence and re.fullmatch(r'LabyCharacters[0-9a-f]{32}StartOnce', name):
            start = _read(row, name)
            if (not team_frame or 'start_frame' in evidence or start.get('page') != 'battle'
                    or start.get('stable') is not True or start.get('count') != 5
                    or len(set(start.get('selected', ()))) != 5):
                return None
            evidence['start_frame'] = team_frame
            trace['start_task'] = row['task_id']
        elif evidence and re.fullmatch(r'LabyCharacters[0-9a-f]{32}OpeningJoinedCloseOnce', name):
            close = _read(row, name.removesuffix('CloseOnce') + 'Identity')
            if not evidence.get('win_frame') or not _joined_roles(close, units):
                return None
            trace['close_task'] = row['task_id']
            return dict(evidence, **move, source=trace)
        elif name in ('LabyScreenMapMoveOnce', 'LabyEventSelectOnce'):
            return None
    return None


def read_event_battle(app_root, store, binding, *, checkpoint):
    """Find a unique event-to-recruitment chain for an old pending close, without writing any ledger."""
    if store.binding != binding:
        return None
    saved, pending = store.state, store.pending or {}
    move = _binding(saved.get('move_target') or {})
    action, before = pending.get('action') or {}, pending.get('before') or {}
    units = action.get('unit_ids')
    last = saved.get('last_action') or {}
    offered = saved.get('last_before') or {}
    joined = saved.get('last_after') or {}
    if (not move or action.get('type') != 'close_joined' or not isinstance(units, list) or not units
            or any(type(u) is not int or u <= 0 for u in units) or len(set(units)) != len(units)
            or before.get('added_unit_ids') != units or joined.get('added_unit_ids') != units):
        return None
    direct = None
    if last.get('type') == 'event_select':
        if (offered.get('scene') != 'event' or offered.get('handler') != 'encounters'
                or last not in offered.get('candidate_actions', ()) or last.get('event_id') != offered.get('event_id')
                or not _digest(offered.get('frame')) or not _digest(joined.get('frame')) or not _digest(before.get('frame'))
                or any(v.get('scene') != 'joined' or v.get('handler') != 'encounters'
                       or action not in v.get('candidate_actions', ()) for v in (joined, before))
                or saved.get('battle_started') or saved.get('shop_balance_due')):
            return None
        direct = dict(event_id=last['event_id'], choice_id=last.get('choice_id'), before_frame=offered['frame'],
                      joined_frame=joined['frame'], origin_gold=saved['move_target']['map'].get('gold'))
    elif (len(units) != 1 or last.get('unit_id') != units[0]
            or not saved.get('battle_started') or saved.get('challenge_region') != move['region']):
        return None
    local = Path(app_root) / '.runtime'
    found = []
    for gui in _runs(local / 'player-logs/labyrinth'):
        checkpoint()
        try:
            attempt = _gui_tasks(gui, store)
        except (KeyError, ValueError, OSError, BatchStopped):
            continue
        if attempt:
            for owner in _runs(local / 'labyrinth-work/runs'):
                logs = owner / 'native/maa'
                if not logs.resolve().is_relative_to(owner.resolve()):
                    continue
                try:
                    record = _attempt(_nodes(logs, *attempt, checkpoint), move, units, saved.get('challenge_kind'), direct)
                except (KeyError, TypeError, ValueError, OSError):
                    continue
                if record:
                    record['source'].update(owner_run=owner.name, gui_run=gui.name, operation_id=pending['id'])
                    found.append(record)
    return found[0] if len(found) == 1 else None
