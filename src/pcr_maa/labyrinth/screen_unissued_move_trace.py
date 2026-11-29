"""Recover an original map click that the SDK rejected before it sent any input."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

from .batch import BatchStopped
from .screen_archived_join import _content, _runs, _TASK
from .screen_map import _options
from .screen_move_resume import _digest


_MOVE = 'LabyScreenMapMoveOnce'
_MAP = 'LabyScreenMapRead'
_FAILURE = re.compile(r'识别失败原帧（LabyScreenMapMoveOnce, task=(\d+), reco=(\d+)）：image-[0-9a-f]{32}\.png')
_EVENT = re.compile(rb'\[msg=([^]]+)] \[details=(\{.*\})]\s*$')


def _source(store):
    pending = store.pending or {}
    action, seen = pending.get('action') or {}, pending.get('before') or {}
    graph = seen.get('map') or {}
    if (seen.get('scene') != 'map' or seen.get('handler') != 'map' or action.get('type') != 'move'
            or not _digest(seen.get('frame')) or seen['frame'] != graph.get('frame_sha256')
            or type(seen.get('map_read_id')) is not int or seen['map_read_id'] <= 0
            or not graph.get('nodes') or not graph.get('edges') or graph.get('complete') is not False):
        return None
    # A failed custom recognition has no target detail. Reproduce the original
    # local planner's stable first choice only when all reachable kinds are equal.
    choices = _options(graph)
    nodes = {n['id']: n for n in graph['nodes']}
    kinds = {nodes[i].get('kind') for i in choices}
    if (not choices or choices != seen.get('choices') or type(action.get('target')) is not int
            or choices[0] != action['target'] or kinds != {action.get('kind')}
            or any(nodes[i].get('active') is not True for i in choices)
            or seen.get('block_id') != nodes.get(graph.get('current'), {}).get('block_id')
            or any(seen.get(k) != graph.get(k) for k in ('gold','region','unit_count','relic_count'))):
        return None
    return pending, seen, graph


def _gui(directory, store, seen):
    manifest = json.loads(_content(directory/'manifest.json', 65536).decode('utf-8-sig'))
    if (manifest.get('run_id') != directory.name or manifest.get('schema') != 'pcr-player-log-v1'
            or manifest.get('function') != 'labyrinth' or manifest.get('source') != 'task'
            or manifest.get('outcome') not in ('adapter_failed', 'native_input_not_sent')):
        return None
    events = _content(directory/'events.log', 16*1024**2).decode('utf-8-sig')
    starts = re.findall(r'黎明界本局存档编号：([0-9a-f]{32})，开始时修订号：(\d+)。', events)
    ids = _FAILURE.findall(events)
    if (len(starts) != 1 or starts[0][0] != store.run_id or int(starts[0][1]) >= store.revision
            or len(ids) != 1 or '异常类型 NativeInputNotSent' not in events
            or '已核对游戏内玩家 ID 和本机原账' not in events):
        return None
    task,reco = map(int, ids[0])
    lines = _content(directory/'native.log', 16*1024**2).decode('utf-8-sig').splitlines()
    tasks = [m.groups() for line in lines if (m := _TASK.fullmatch(line))]
    if (len(tasks) < 2 or tasks[-1][1:] != (str(task),_MOVE,'False')
            or tasks[-2][1:] != (str(seen['map_read_id']),_MAP,'True')):
        return None
    return dict(task_id=task, recognition_id=reco, gui_run=directory.name,
                day=datetime.fromisoformat(manifest['updated_at']).astimezone().date().isoformat(),
                started_revision=int(starts[0][1]))


def _same_graph(row, before):
    if row.get('name') != _MAP:
        return False
    action = row.get('action_details') or {}
    rec = row.get('reco_details') or {}
    graph = (rec.get('detail') or {}).get('best', {}).get('detail') or {}
    if (action.get('action') != 'DoNothing' or action.get('success') is not True or rec.get('name') != _MAP
            or not graph or any(before.get(k) != graph.get(k) for k in
                                ('frame_sha256','region','current','edges','gold','unit_count','relic_count','actor_template'))):
        return False
    expected = [{k:v for k,v in node.items() if k != 'block_id'} for node in before['nodes']]
    return graph.get('nodes') == expected


def _sdk(path, gui, seen, graph):
    # Only a completed owner log can attest that no later native dispatch occurred.
    with path.open('rb') as stream:
        stream.seek(max(0, path.stat().st_size - 32768))
        tail = stream.read()
        if b'[Logger] Close log' not in tail or gui['day'].encode() not in tail:
            return None
    raw = _content(path, 32 * 1024**2)
    if seen['frame'].encode() not in raw:
        return None
    source_task, failed_task = seen['map_read_id'], gui['task_id']
    stages = []
    node_id = None
    terminal = None
    device = None
    for line in raw.splitlines():
        if b'!!!OnEventNotify!!!' not in line:
            continue
        match = _EVENT.search(line)
        if not match:
            if stages:
                return None
            continue
        event = match[1].decode('ascii')
        row = json.loads(match[2])
        task = row.get('task_id')
        if not stages:
            if event == 'Node.PipelineNode.Succeeded' and task == source_task and _same_graph(row, graph):
                stages.append('map')
            continue
        if event.startswith('Node.Action.') or event.startswith('Controller.Action.') and row.get('action') not in ('Screencap','screencap'):
            return None
        if event == 'Node.PipelineNode.Succeeded' and (row.get('action_details') or {}).get('action') not in (None, 'DoNothing'):
            return None
        if event == 'Tasker.Task.Succeeded' and task == source_task and row.get('entry') == _MAP:
            device = (row.get('uuid'),row.get('hash'))
            stages.append('source_done')
        elif event == 'Tasker.Task.Starting':
            if task == failed_task and row.get('entry') == _MOVE and device == (row.get('uuid'),row.get('hash')):
                stages.append('guard')
            elif stages and stages[-1] == 'failed' and row.get('entry') == 'MaaTaskerPostStop':
                terminal = task
                stages.append('stop')
            else:
                return None
        elif task == failed_task:
            if (event == 'Node.PipelineNode.Starting' and row.get('name') == _MOVE):
                node_id = row.get('node_id')
                stages.append('node')
            elif event.startswith('Node.Recognition.') and row.get('name') == _MOVE:
                if row.get('reco_id') != gui['recognition_id']:
                    return None
                if event == 'Node.Recognition.Starting':
                    stages.append('recognizing')
                elif event == 'Node.Recognition.Failed' and row.get('reco_details', {}).get('box') is None:
                    stages.append('rejected')
                else:
                    return None
            elif event == 'Node.PipelineNode.Failed' and row.get('name') == _MOVE and row.get('node_id') == node_id:
                stages.append('no_node')
            elif event == 'Tasker.Task.Failed' and row.get('entry') == _MOVE and device == (row.get('uuid'),row.get('hash')):
                stages.append('failed')
        elif event == 'Tasker.Task.Succeeded' and terminal is not None and task == terminal and row.get('entry') == 'MaaTaskerPostStop':
            stages.append('stopped')
    required = ['map','source_done','guard','node','recognizing','rejected','no_node','failed']
    if stages not in (required, [*required,'stop','stopped']) or type(node_id) is not int or node_id <= 0:
        return None
    return node_id, sha256(raw).hexdigest()


def read_unissued_move(app_root, store, binding, *, checkpoint):
    """Return the unique no-input receipt; the owner separately binds the live account and source tile."""
    if store.binding != binding:
        return None
    try:
        source = _source(store)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    if not source:
        return None
    pending, seen, graph = source
    local = Path(app_root) / '.runtime'
    found = []
    for player in _runs(local/'player-logs/labyrinth'):
        checkpoint()
        try:
            gui = _gui(player, store, seen)
        except (KeyError, ValueError, OSError, BatchStopped):
            continue
        if not gui:
            continue
        for owner in _runs(local/'labyrinth-work/runs'):
            checkpoint()
            path = owner/'native/maa/maafw.log'
            if not path.is_file() or not path.resolve().is_relative_to(owner.resolve()):
                continue
            try:
                result = _sdk(path, gui, seen, graph)
            except (AttributeError, KeyError, TypeError, ValueError, OSError, BatchStopped):
                continue
            if result:
                node_id, digest = result
                native = dict(source='native_task_events',entry=_MOVE,task_id=gui['task_id'],node_id=node_id,
                    recognition_id=gui['recognition_id'],started=True,finished=True,failed=True,
                    recognition_failed=True,action_started=False,complete=True,non_input_actions=[])
                action = pending['action']
                target = next(n for n in graph['nodes'] if n['id'] == action['target'])
                found.append(dict(gui, reason='native_input_not_sent', run_id=store.run_id, operation_id=pending['id'],
                    binding=binding, owner_run=owner.name, map_read_id=seen['map_read_id'], source_frame=seen['frame'],
                    target=action['target'],target_kind=action['kind'],target_evidence='original_intent_and_local_route',
                    region=seen['region'],source_block_id=seen['block_id'],
                    target_block_id=target.get('block_id'),entry=_MOVE,node_id=node_id,sdk_sha256=digest,native_evidence=native))
    return found[0] if len(found) == 1 else None
