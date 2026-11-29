"""Recover a legacy area's route column from the account-bound GUI's completed moves."""
from datetime import datetime
import json
from pathlib import Path
import re

from .batch import BatchStopped
from .screen_archived_join import _content, _runs, _TASK
from .screen_map_checkpoint import _anchor
from .screen_map_registration import _nodes, landed, landed_after_encounter, same_position
from .screen_move_resume import _digest


_READ = 'LabyScreenMapRead'
_MOVE = 'LabyScreenMapMoveOnce'
_SCENE = 'LabySceneObserved'
_ACT = 'LabySceneActionOnce'
_PAN = 'LabyScreenMapPanOnce'
# Entry screen, outcome screen and destination type in the move dialog.
_ENCOUNTERS = {'normal': ('normal_challenge', 'battle_victory', 2),
               'ex': ('ex_challenge', 'battle_victory', 3),
               'link': ('link_reward', 'joined', 4),
               'relic': ('relic_reward', 'item_reward', 6)}


def _signed_span(store):
    state = store.state
    transfer = state.get('area_transfer_receipt') or {}
    joined = state.get('joined_receipt') or {}
    region = state.get('region')
    graph = (state.get('move_target') or {}).get('map') or {}
    frames, reads = transfer.get('frames'), transfer.get('map_reads')
    if (not store.binding.get('account_id') or state.get('run_id') != store.run_id
            or any(r.get('run_id') != store.run_id for r in (transfer, joined))
            or not all(re.fullmatch('[0-9a-f]{32}', r.get('operation_id') or '') for r in (transfer, joined))
            or type(region) is not int or not 2 <= region <= 5
            or joined.get('region') != region or graph.get('region') != region
            or transfer.get('registration') != 'automatic_area_start'
            or transfer.get('to_region') != region or transfer.get('from_region') != region - 1
            or transfer.get('guild_id') != state.get('actual_guild_id')
            or not isinstance(frames, list) or len(frames) != 2 or not all(map(_digest, frames))
            or frames[0] == frames[1] or not isinstance(reads, list) or len(reads) != 2
            or not all(type(x) is int for x in (*reads, joined.get('map_read_id')))
            or not 0 < reads[0] < reads[1] < joined['map_read_id']
            or not _digest(graph.get('frame_sha256')) or not _digest(joined.get('map_frame'))
            or not _nodes(joined.get('map_anchor'))):
        return None
    return transfer, joined, graph


def _gui_interval(directory, store, start, end):
    try:
        manifest = json.loads(_content(directory / 'manifest.json', 65536))
        if (manifest.get('schema'), manifest.get('source'), manifest.get('function'),
                manifest.get('run_id')) != ('pcr-player-log-v1', 'task', 'labyrinth', directory.name):
            return None
        events = _content(directory / 'events.log', 16 * 1024**2).decode('utf-8-sig')
        starts = re.findall(r'黎明界本局存档编号：([0-9a-f]{32})，开始时修订号：(\d+)。', events)
        if (len(starts) != 1 or starts[0][0] != store.run_id or int(starts[0][1]) >= store.revision
                or not 0 <= events.find('开始免协议常规局，已核对游戏内玩家 ID 和本机原账。')
                < events.find('黎明界本局存档编号：')):
            return None
        tasks = {}
        for line in _content(directory / 'native.log', 16 * 1024**2).decode('utf-8-sig').splitlines():
            m = _TASK.fullmatch(line)
            if m and start <= int(m[2]) <= end and m[3] in (_READ, _MOVE, _SCENE, _ACT, _PAN):
                tid = int(m[2])
                if tid in tasks:
                    return None
                tasks[tid] = (m[3], m[4] == 'True', m[1])
        if any(tasks.get(t, ())[:2] != (_READ, True) for t in (start, end)):
            return None
        times = [datetime.fromisoformat(manifest[k]).astimezone().strftime('%Y-%m-%d %H:%M:%S')
                 for k in ('started_at', 'updated_at')]
        return tasks, times
    except (BatchStopped, KeyError, ValueError, OSError):
        return None


def _near_gui(stamp, gui_time):
    def seconds(t):
        h, m, s = map(int, t.split(':'))
        return h * 3600 + m * 60 + s
    return (seconds(gui_time) - seconds(stamp[-8:])) % 86400 <= 1


def _owner_rows(logs, tasks, times, checkpoint):
    """Match all successful GUI map/scene tasks, including failed move guards in between."""
    expected = {t for t, (_, success, _) in tasks.items() if success}
    misses = {t: [] for t, (name, success, _) in tasks.items() if name == _MOVE and not success}
    miss_ids = [f'"task_id":{t}'.encode() for t in misses]
    first_id, last_id = min(tasks), max(tasks)
    rows = {}
    for path in sorted(logs.glob('maafw*.log'), key=lambda p: (p.name == 'maafw.log', p.name)):
        if path.resolve().parent != logs.resolve() or not path.is_file():
            return None
        checkpoint()
        with path.open('rb') as stream:
            first = stream.read(20)[1:20]
            stream.seek(max(0, path.stat().st_size - 32768))
            tail = re.findall(rb'\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)', stream.read())
            if first > times[1].encode() or (tail and tail[-1] < times[0].encode()):
                continue
            stream.seek(0)
            for line in stream:
                if b'[msg=' not in line or b'[details=' not in line:
                    continue
                if b'LabyScreenMap' not in line and b'LabyScene' not in line and not any(tag in line for tag in miss_ids):
                    continue
                stamp = line[1:20].decode('ascii')
                if not times[0] <= stamp <= times[1]:
                    continue
                msg = line.split(b'[msg=', 1)[1].split(b']', 1)[0]
                row = json.loads(line.split(b'[details=', 1)[1].rstrip()[:-1])
                tid = row.get('task_id')
                if tid not in tasks:
                    if (type(tid) is int and first_id <= tid <= last_id
                            and msg == b'Node.PipelineNode.Succeeded' and row.get('name') in (_READ, _MOVE, _PAN)):
                        return None
                    continue
                name, ok, gui_time = tasks[tid]
                if tid in misses and msg.startswith((b'Tasker.Task.', b'Node.Action.', b'Node.Recognition.')):
                    if row.get('entry', row.get('name')) != name:
                        return None
                    misses[tid].append((msg, row.get('reco_id')))
                if msg != b'Node.PipelineNode.Succeeded' or row.get('name') != name:
                    continue
                if not ok or (rows and tid <= next(reversed(rows))) or not _near_gui(stamp, gui_time):
                    return None
                rows[tid] = row
    if rows.keys() != expected:
        return None
    for events in misses.values():
        # Recover only a paired, actionless rejection. Other failed attempts may have clicked.
        if (len(events) != 4 or events[0] != (b'Tasker.Task.Starting', None)
                or events[3] != (b'Tasker.Task.Failed', None)
                or events[1][0] != b'Node.Recognition.Starting' or type(events[1][1]) is not int
                or events[2] != (b'Node.Recognition.Failed', events[1][1])):
            return None
    return [rows[t] for t in sorted(rows)]


def _detail(row, name):
    rec = row['reco_details']
    pieces = rec['detail'] if isinstance(rec['detail'], list) else [rec]
    found = [p['detail']['best']['detail'] for p in pieces if p.get('name') == name]
    return found[0] if len(found) == 1 else {}


def _contains(box, point):
    return (isinstance(box, list) and len(box) == 4 and isinstance(point, list) and len(point) == 2
            and box[0] <= point[0] < box[0]+box[2] and box[1] <= point[1] < box[1]+box[3])


def _route(rows, span, run_id):
    transfer, joined, last = span
    start_reads, start_frames = transfer['map_reads'], transfer['frames']
    steps, reads = [], []
    graph = move = None
    for row in rows:
        name, tid, act = row['name'], row['task_id'], row['action_details']
        if act.get('name') != name or act.get('success') is not True or name == _PAN:
            return None
        point = act.get('detail', {}).get('point')
        if name == _MOVE:
            fresh = _detail(row, name)
            node = fresh.get('node') or {}
            if (move or not graph or act.get('action') != 'Click' or fresh.get('region') != last['region']
                    or node.get('kind') not in _ENCOUNTERS or node.get('active') is not True
                    or node not in graph['nodes'] or [graph['current'],node['id']] not in graph['edges']
                    or not _contains(node['box'],point) or not _contains(act.get('box'),point)):
                return None
            move = dict(map=graph, target=node['id'], kind=node['kind'], click=tid, point=point)
        elif name == _ACT and move:
            scene = _detail(row, 'LabySceneActionGuard')
            if scene.get('kind') == 'move_confirmation':
                info = scene['payload']
                if (move.get('confirm') or act.get('action') != 'Click'
                        or info.get('move_target_verified') is not True
                        or info.get('node_type') != _ENCOUNTERS[move['kind']][2]
                        or not _contains(info['anchors']['MOVE_CONFIRM']['box'], point)):
                    return None
                move['confirm'] = tid
        elif name == _SCENE and move and move.get('confirm'):
            kind = _detail(row, name).get('kind')
            enter, result, _ = _ENCOUNTERS[move['kind']]
            if kind == enter:
                move.setdefault('entry', tid)
            elif kind == result and 'entry' in move:
                move.setdefault('outcome', tid)
        elif name == _READ:
            fresh = _detail(row, name)
            frame = fresh.get('frame_sha256')
            if (act.get('action') != 'DoNothing' or not _digest(frame) or fresh.get('region') != last['region']
                    or not _nodes(fresh) or any(r['task'] == tid for r in reads)):
                return None
            if len(reads) < 2:
                index = len(reads)
                survey = fresh.get('survey') or {}
                if (tid != start_reads[index] or frame != start_frames[index]
                        or survey.get('start') != fresh['current'] or survey.get('frame_sha256') != frame):
                    return None
            if graph:
                previous = _nodes(graph)
                here = _nodes(fresh)[fresh['current']]
                target = move['target'] if move else graph['current']
                if abs(previous[target][1] - here[1]) > 26:
                    return None
                if move:
                    if ('outcome' not in move or not 260 <= previous[target][0]-previous[graph['current']][0] <= 450
                            or not (landed(graph, fresh, target) or landed_after_encounter(move, fresh))):
                        return None
                    steps.append(dict(kind=move['kind'], target=target, source_read=reads[-1]['task'],
                                      source_frame=graph['frame_sha256'], click=move['click'], point=move['point'],
                                      confirm=move['confirm'], entry=move['entry'], outcome=move['outcome'],
                                      arrival_read=tid, arrival_frame=frame))
                    move = None
                elif not same_position(graph, fresh):
                    return None
            reads.append(dict(task=tid, frame=frame))
            graph = fresh
    if (not steps or move or reads[-1]['task'] != joined['map_read_id']
            or reads[-1]['frame'] != joined['map_frame'] or steps[-1]['arrival_read'] != joined['map_read_id']
            or steps[-1]['source_frame'] != joined.get('origin_frame')
            or steps[-1]['target'] != joined.get('original_target') or _anchor(graph) != joined.get('map_anchor')
            or graph['current'] != joined.get('observed_current')):
        return None
    graph = dict(graph, route_column=dict(run_id=run_id, region=graph['region'], column=len(steps)+1,
                                         start_frame=start_frames[1], frame=graph['frame_sha256']))
    return dict(graph=graph, steps=steps, map_reads=reads)


def _same_source(native, stored):
    # Old versions may attach incorrect local block IDs to a correctly observed platform.
    fields = ('id', 'active', 'kind', 'box')
    def rows(graph):
        return [tuple(r.get(k) for k in fields) for r in graph['nodes']]
    return (all(native.get(k) == stored.get(k) for k in ('frame_sha256', 'region', 'current', 'edges', 'actor_template'))
            and rows(native) == rows(stored))


def _current_source(record, state):
    graph = record['graph']
    current = state['move_target']['map']
    if graph['frame_sha256'] == current['frame_sha256']:
        return record if _same_source(graph, current) else None
    # A newer build may already have settled the first move out of the archived
    # column. Its event receipt signs two map reads, the exact target and the
    # post-reward map anchor, even if the old build saved a wrong local block ID.
    event = state.get('event_reward_receipt') or {}
    battle = event.get('event_battle') or {}
    source = battle.get('source') or {}
    reads = event.get('map_reads')
    target = battle.get('target')
    move = dict(map=graph, target=target, kind='event')
    nodes, now = _nodes(graph), _nodes(current)
    if (event.get('run_id') != state['run_id'] or event.get('region') != graph['region']
            or event.get('guild_id') != state.get('actual_guild_id') or event.get('difficulty') != state.get('actual_difficulty')
            or not re.fullmatch('[0-9a-f]{32}', event.get('operation_id') or '')
            or not isinstance(reads, list) or len(reads) != 2 or any(type(i) is not int or i <= 0 for i in reads)
            or reads[0] >= reads[1] or event.get('map_read_id') != reads[1] or not _digest(event.get('map_frame'))
            or not event.get('landing') or not _digest(event.get('popup_frame')) or not _digest(event.get('joined_frame'))
            or battle.get('region') != graph['region'] or battle.get('origin_frame') != graph['frame_sha256']
            or not _digest(battle.get('encounter_frame')) or type(target) is not int or target not in nodes
            or nodes[target][2] != 'event' or [graph['current'], target] not in graph['edges']
            or not now or abs(nodes[target][1]-now[current['current']][1]) > 26
            or not (landed(graph,current,target) or landed_after_encounter(move,current))
            or any(current.get(k) != event.get(v) for k,v in
                   (('unit_count','unit_count'), ('relic_count','relic_count'), ('gold','gold_after')))
            or _anchor(current) != event.get('map_anchor')):
        return None
    if (source.get('operation_id') != event['operation_id'] or type(source.get('move_task')) is not int
            or source['move_task'] <= record['map_reads'][-1]['task']
            or source.get('gui_run') != record['gui_run'] or source.get('owner_run') != record['owner_run']):
        return None
    route = graph['route_column']
    step = dict(kind='event', target=target, source_read=record['map_reads'][-1]['task'],
                source_frame=graph['frame_sha256'], operation_id=event['operation_id'],
                arrival_read=reads[1], arrival_frame=event['map_frame'], click=source['move_task'])
    return dict(record, graph=dict(current, route_column=dict(route, column=route['column'] + 1,
                                                             frame=current['frame_sha256'])),
                steps=[*record['steps'], step])


def read_area_map_history(app_root, store, checkpoint=lambda: None):
    """Called after the GUI has verified the active account and opened its local store."""
    try:
        span = _signed_span(store)
    except (AttributeError, TypeError, ValueError):
        return None
    if span is None:
        return None
    transfer, joined, _ = span
    local = Path(app_root) / '.runtime'
    found = None
    for gui in _runs(local / 'player-logs/labyrinth'):
        checkpoint()
        interval = _gui_interval(gui, store, transfer['map_reads'][0], joined['map_read_id'])
        if interval is None:
            continue
        for owner in _runs(local / 'labyrinth-work/runs'):
            logs = owner / 'native/maa'
            if not logs.resolve().is_relative_to(owner.resolve()):
                continue
            try:
                rows = _owner_rows(logs, *interval, checkpoint)
                record = _route(rows, span, store.run_id) if rows else None
            except (AttributeError, KeyError, TypeError, ValueError, IndexError, OSError):
                continue
            if record:
                if found is not None:
                    return None
                found = dict(record, owner_run=owner.name, gui_run=gui.name)
    try:
        return _current_source(found, store.state) if found else None
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return None
