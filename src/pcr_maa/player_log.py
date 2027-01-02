"""Display-only events and bounded player pictures; never an execution receipt."""
from datetime import datetime, timezone
from collections import deque
import hashlib
import json
from pathlib import Path
import re
import threading
import queue
import time
from typing import NamedTuple
from uuid import uuid4

PREFIX = 'pcr-player-log:'
QUOTA = 16 * 1024 * 1024
_state = None
_lock = threading.RLock()
_output_lock = threading.Lock()
_private_page = re.compile(r'login|captcha|password|authenticat|profile|playe?r?identity|title', re.I)
_business_scenes = frozenset({
    'map', 'shop', 'shop_confirmation', 'shop_complete', 'shop_exit_confirmation',
    'team', 'battle', 'normal_challenge', 'ex_challenge', 'boss_challenge', 'move_confirmation',
    'battle_victory', 'battle_defeat', 'boss_summary', 'score_result', 'final_clear', 'chest',
    'joined', 'item_reward', 'role_reward', 'free_role_reward', 'link_reward', 'relic_reward', 'event',
})


_scene_wait_nodes = frozenset({
    'LabySceneObserved', 'LabySceneActionOnce', 'LabySceneTransitionPollSpacing',
    'LabySceneObservationPollSpacing',
})
# Shared with the feedback picker. Even if an image event is lost, unclassified
# pictures must stay unchecked when the GUI discovers them on disk.
_review_prefix = '0badf00d'
_picture_name = re.compile(r'image-[0-9a-f]{32}\.png')


class _SceneFrame(NamedTuple):
    kind: str
    image: object
    task: int
    rid: int
    at_ms: int
    owner_run: str
    digest: str


def configure(root, run_id, function, emit=None):
    global _state
    if not re.fullmatch(r'[0-9a-f]{32}', run_id) or function not in ('daily', 'clan', 'labyrinth', 'axis'):
        raise ValueError('invalid_player_log_identity')
    close()
    root = Path(root).resolve()
    state = dict(root=root, run_id=run_id, function=function, emit=emit, node=None, pending=queue.Queue(maxsize=128))
    def pump():
        while True:
            try: row = state['pending'].get(timeout=.1)
            except queue.Empty:
                if state.get('closed'): return
                continue
            try:
                if row is None: return
                if state['emit'] is not None:
                    state['emit'](dict(kind='player_log', **row))
                else:
                    import sys
                    write_protocol(sys.stdout, PREFIX + json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
            except Exception:
                pass
            finally:
                state['pending'].task_done()
    _state = state
    threading.Thread(target=pump, daemon=True, name='player-log-output').start()


def write_protocol(output, line):
    with _output_lock:
        output.write(line)
        output.flush()


def flush(timeout=.5):
    state = _state
    end = time.monotonic() + timeout
    while state is not None and state['pending'].unfinished_tasks and time.monotonic() < end:
        time.sleep(.005)


def close():
    global _state
    state = _state
    if state is None: return
    flush()
    state['closed'] = True
    _state = None
    try: state['pending'].put_nowait(None)
    except queue.Full: pass


def _emit(event, **values):
    state = _state
    if state is None:
        return
    row = dict(run_id=state['run_id'], function=state['function'], event=event, **values)
    try:
        state['pending'].put_nowait(row)
    except queue.Full:
        if event != 'native':
            try:
                state['pending'].get_nowait(); state['pending'].task_done()
                state['pending'].put_nowait(row)
            except (queue.Empty, queue.Full): pass


def text(message):
    try:
        with _lock:
            _emit('text', text=str(message)[:1200])
    except Exception:
        pass


def notice(message, level='warn'):
    """One-shot player-facing notification; the GUI shows it as a popup/toast."""
    if level not in ('info', 'warn', 'error'):
        level = 'warn'
    try:
        with _lock:
            _emit('notice', text=str(message)[:1200], level=level)
    except Exception:
        pass


def begin_transition(operation, operation_id, page, expected_pages, **details):
    with _lock:
        if _state is None or _state['function'] != 'labyrinth':
            return
        _state['history'] = dict(start=time.perf_counter(), misses=deque(maxlen=3), reads=deque(maxlen=8))
        _state['transition'] = dict(operation=operation, operation_id=operation_id,
                                    source_page=page, expected_pages='/'.join(sorted(expected_pages)),
                                    stage='dispatch', **details)
        for key in ('operation_picture', 'failure_picture', 'diagnostic', 'scene_frames', 'saved_scene_tasks'):
            _state.pop(key, None)
        previous = _state.get('business_picture')
        if previous and previous[2] == details.get('source_task') and previous[4] == page:
            _state['operation_picture'] = previous[1:4]


def transition_details(operation=None, **details):
    with _lock:
        current = _state.get('transition') if _state is not None else None
        if current is not None and (operation is None or operation == current['operation']):
            current.update({key: value for key, value in details.items() if value is not None})


def transition_confirmed(receipt):
    if isinstance(receipt, dict):
        transition_details(stage='page_readback', input_state='confirmed', input_task=receipt.get('task_id'))


def transition_error(error):
    from .native import NativeInputNotSent
    with _lock:
        current = _state.get('transition') if _state is not None else None
        if current is None:
            return
        dispatch = current['stage'] == 'dispatch'
    history = (error, error.__cause__, getattr(error.__cause__, '__cause__', None))
    details = {}
    for event in (item for item in history if item is not None):
        receipt = getattr(event, 'receipt', None) or {}
        if dispatch and isinstance(event, NativeInputNotSent):
            details['input_state'] = 'not_sent'
            if receipt.get('task_id') is not None:
                details['input_task'] = receipt['task_id']
        pending = getattr(event, 'native_task', None)
        if pending:
            entry, task_id = pending
            details.update(timeout_node=entry, timeout_task=task_id)
            if (dispatch and _is_transition_input(current, entry)
                    and getattr(event, 'native_action_started', False)):
                details.update(input_state='sending_unknown', input_task=task_id)
            stop = getattr(event, 'native_stop', None) or {}
            if 'idle' in stop:
                details['native_idle'] = stop['idle'] is True
    reason = str(error)
    if re.fullmatch(r'[a-z][a-z0-9_]{0,127}', reason):
        details['reason'] = reason
    transition_details(**details)


def end_transition():
    with _lock:
        if _state is not None and _state.pop('transition', None) is not None:
            for key in ('operation_picture', 'failure_picture', 'diagnostic', 'history'):
                _state.pop(key, None)


def wait_failure(**details):
    with _lock:
        if _state is not None and _state['function'] == 'labyrinth':
            if details.get('reason') == 'stopped':
                _state.pop('scene_frames', None)
            target = _state.get('transition')
            if target is None:
                target = _state['diagnostic'] = {}
            target.update({key: value for key, value in details.items() if value is not None})


def begin_scene_wait():
    """Bound references to one wait. Never sample the controller or login flows."""
    with _lock:
        if _state is not None and _state['function'] == 'labyrinth':
            clear_wait_failure()
            if not _state.get('history'):
                _state['scene_frames'] = deque(maxlen=3)


def clear_wait_failure():
    with _lock:
        if _state is not None:
            _state.pop('diagnostic', None)
            _state.pop('scene_frames', None)
            _state.pop('saved_scene_tasks', None)


def _is_transition_input(transition, entry):
    return ((transition['operation'] == 'team_toggle' and entry.endswith('ToggleOnce'))
            or (transition['operation'] == 'character_filter' and entry.endswith('FilterOnce'))
            or (transition['operation'] == 'settlement_next' and entry == 'LabySceneActionOnce'))


def role_ids(values):
    """Only game character identifiers, never names or OCR text."""
    if isinstance(values, (tuple, list, set, frozenset)) and len(values) <= 128:
        if all(isinstance(v, str) and re.fullmatch(r'[0-9]{4,6}', v) for v in values):
            return sorted(values) if isinstance(values, (set, frozenset)) else list(values)
    return None


def _remember_read(state, entry, task, success, frames, elapsed):
    history = state.get('history')
    current = state.get('transition')
    if not history or not current or current.get('input_state') != 'confirmed':
        return
    character = current['operation'] in ('team_toggle', 'character_filter')
    if character:
        if not re.fullmatch(r'LabyCharacters[0-9a-f]*(Read|FilterStable)', entry):
            return
    elif entry != 'LabySceneObserved':
        return
    row = dict(task_id=task, ok=success, at_ms=time.time_ns() // 1_000_000,
               kind='freeze' if entry.endswith('FilterStable') else 'read')
    if elapsed is not None:
        row['native_ms'] = elapsed
    history['reads'].append(row)
    if not success:
        current['failed_reads'] = current.get('failed_reads', 0) + 1
    # Already detached by FailureDiagnostics. Never capture or cross task boundaries.
    for detail, frame in reversed(frames):
        if (detail.get('task_id') != task or detail.get('entry') != entry
                or detail.get('node') != entry or detail.get('hit') is not success):
            continue
        rid = detail.get('reco_id')
        if (type(rid) is not int or rid <= 0 or frame is None or not frame.size
                or frame.nbytes > 4 * 1024 * 1024):
            return
        previous = state.get('business_picture')
        if not character and success and not (previous and previous[2] == task):
            return
        row['reco_id'] = rid
        item = (frame, task, rid, row['at_ms'])
        history.setdefault('first', item)
        history['last'] = item
        if not success:
            history['misses'].append(item)
        return


def character_sample(task_id, sample):
    """Merge callback scalars on the owner thread for this completed read."""
    with _lock:
        if not _state or not (history := _state.get('history')) or not history['reads']:
            return
        row = history['reads'][-1]
        if not task_id or row['task_id'] != task_id or not isinstance(sample, dict):
            return
        row.update(sample)
        current = _state['transition']
        if row.get('stable') is True:
            if current.get('target_filter') and row.get('filter') != current['target_filter']:
                row['issue'] = 'filter_mismatch'
            elif current.get('team') and row.get('tab') != current['team']:
                row['issue'] = 'team_mismatch'
            elif 'expected_selected' in current and row.get('selected') != current['expected_selected']:
                row.setdefault('issue', 'selection_mismatch')
        if row.get('issue'):
            current.update(last_issue=row['issue'], issue_task=task_id)


def _save_history(state, diagnostic, saved_task):
    history = state.get('history')
    if not history:
        return
    diagnostic['reads'] = list(history['reads'])
    diagnostic['operation_ms'] = round((time.perf_counter() - history['start']) * 1000)
    seen = {saved_task}
    # Prior misses must never be presented as the frame of a later timeout.
    items = [('prior_miss', '先前识别失败原帧', item) for item in reversed(history['misses'])]
    items += [('after', '操作后首次可用原帧', history.get('first')),
              ('last', '操作后最后可用原帧', history.get('last'))]
    for role, caption, item in items:
        if not item or item[1] in seen:
            continue
        frame, task, rid, when = item
        seen.add(task)
        _save_picture(state, frame, 'stopped', f'{caption}（任务 {task}）', '历史原帧不可用',
                      role=role, task_id=task, reco_id=rid, at_ms=when,
                      operation_id=diagnostic['operation_id'])


def _record_task(state, task, node, elapsed, result):
    if (type(task) is not int or task <= 0 or elapsed is None or _private_page.search(node)
            or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,127}', node)):
        return
    if 'recent' not in state:
        state['recent'] = deque(maxlen=5)
    state['recent'].append(dict(task_id=task, node=node, native_ms=elapsed, result=result))


def native_timeout(entry, task, elapsed):
    # A stalled dispatch has no completed receipt. Do not manufacture one.
    with _lock:
        if _state is None:
            return
        if entry not in _scene_wait_nodes:
            _state.pop('scene_frames', None)
        if _private_page.search(entry):
            return
        _record_task(_state, task, entry, elapsed, 'timeout')
        if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,127}', entry):
            _emit('native', text=f'task={task} node={entry} timeout=True native_ms={elapsed}')


def _scene_action_missed(receipt, entry, rows, proof):
    # observe runs before native.py classifies the input. A completed guard
    # rejection keeps the wait alive but invalidates every earlier frame.
    task = receipt.get('task_id')
    return (entry == 'LabySceneActionOnce' and not proof.get('stop_action')
            and receipt.get('native_ok') is False and receipt.get('tasker_inited') is True
            and receipt.get('pre_input_validation_failed') is not True
            and proof.get('source') == 'native_task_events' and proof.get('entry') == entry
            and type(task) is int and task > 0 and type(proof.get('task_id')) is int and proof['task_id'] == task
            and proof.get('complete') is True and proof.get('started') is True
            and proof.get('finished') is True and proof.get('recognition_failed') is True
            and proof.get('action_started') is False
            and all(r.get('name') == entry and not r.get('action') for r in rows))


def observe(receipt, entry, recognition_frames=(), elapsed_ms=None):
    try:
        with _lock:
            if _state is None:
                return
            rows = receipt.get('nodes', [])
            matched = rows[-1].get('name') if rows else None
            node = matched or entry
            success = receipt.get('native_ok') is True
            task_id = receipt.get('task_id')
            _state['node'] = None
            _state.pop('failure_picture', None)
            after_popup = entry == 'LabyGameSessionAfterTitleObserved' and 'startup_picture' in _state
            if success or not after_popup:
                _state.pop('startup_picture', None)
            proof = receipt.get('native_evidence') or {}
            stopped = proof.get('stop_action')
            if 'scene_frames' in _state:
                if _scene_action_missed(receipt, entry, rows, proof):
                    # Never attach later unknowns without a new scene anchor.
                    _state['scene_frames'].clear()
                elif (stopped or not success or entry not in _scene_wait_nodes
                      or not rows or any(r.get('name') != entry for r in rows)):
                    _state.pop('scene_frames', None)
            if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,127}', node or '') is None:
                return
            transition = _state.get('transition')
            if transition and transition['stage'] == 'dispatch' and _is_transition_input(transition, entry):
                if type(task_id) is int and task_id > 0:
                    transition['input_task'] = task_id
                    transition['input_at_ms'] = time.time_ns() // 1_000_000
                action = next((r.get('action') for r in reversed(rows) if r.get('name') == entry), None) or {}
                if ((receipt.get('native_evidence') or {}).get('action_started') is True
                        or isinstance(action.get('raw'), dict) and action.get('success') is True):
                    transition['input_state'] = 'sending_unknown'
                raw = action.get('raw') or {}
                point = raw.get('point') if isinstance(raw, dict) else None
                if (isinstance(point, (list, tuple)) and len(point) == 2
                        and all(type(v) is int and 0 <= v <= 32767 for v in point)):
                    transition['click_point'] = list(point)
                if success and action.get('success') is True:
                    for row, original in reversed(recognition_frames):
                        if (row.get('task_id') == task_id and row.get('entry') == entry
                                and row.get('node') == entry and row.get('hit') is True
                                and type(row.get('reco_id')) is int and row['reco_id'] > 0 and original is not None):
                            _state['operation_picture'] = (original, task_id, row['reco_id'])
                            break
            if success and matched:
                _state['node'] = node
                if _state['function'] == 'labyrinth' and node == 'LabySceneObserved':
                    scene = _read_scene(receipt) if entry == node else None
                    kind = scene.kind if scene else None
                    verified = ('scene_frames' not in _state
                                or _remember_scene_frame(_state, scene, recognition_frames))
                    if kind not in _business_scenes or not verified or stopped:
                        _state['node'] = None
                    else:
                        _remember_business_picture(_state, receipt, entry, recognition_frames, kind)
                if node in ('LabyClientNoticeCloseOnce', 'LabyClientAnnouncementCloseOnce',
                             'LabyClientStampSkipOnce'):
                    # These recognitions prove the popup before the click changes the screen.
                    _state['startup_picture'] = (node, None)
                    for row, frame in reversed(recognition_frames):
                        if (row.get('task_id') == task_id and row.get('node') == node
                                and row.get('hit') is True and frame is not None):
                            _state['startup_picture'] = (node, frame)
                            break
            elif (not success and _state['function'] == 'labyrinth' and type(task_id) is int and task_id > 0
                  and (after_popup or not _private_page.search(entry) and not _private_page.search(node))):
                # Only the last recognition in this task can identify the failure frame.
                latest = next(((row, frame) for row, frame in reversed(recognition_frames)
                               if row.get('task_id') == task_id and row.get('entry') == entry), None)
                caption = f'识别失败原帧（{entry}, task={task_id}'
                frame = None
                reco_id = None
                unavailable = 'no_recognition_id'
                if latest:
                    row, original = latest
                    unavailable = row.get('image_reason')
                    if (row.get('node') == entry and row.get('hit') is False
                            and type(row.get('reco_id')) is int and row['reco_id'] > 0):
                        reco_id = row['reco_id']
                        caption += f", reco={reco_id}"
                        frame = original
                _state['failure_picture'] = (caption + '）', frame, task_id, reco_id, unavailable,
                                             True if entry in _scene_wait_nodes else None)
            if type(task_id) is int and task_id > 0 and not _private_page.search(entry):
                _record_task(_state, task_id, node, elapsed_ms, 'ok' if success else 'miss')
                _remember_read(_state, entry, task_id, success, recognition_frames, elapsed_ms)
            if stopped == 'HomeDisconnect6002Stop':
                _emit('text', text='检测到游戏断线（6002），日常任务已停止。请确认游戏账号并重新登录。')
            stop_note = f' stop={stopped}' if isinstance(stopped, str) and re.fullmatch(
                r'[A-Za-z][A-Za-z0-9_]{0,127}', stopped) else ''
            if elapsed_ms is not None:
                stop_note += f' native_ms={elapsed_ms}'
            _emit('native', text=f"task={task_id} node={node} "
                f"success={success}{stop_note}{_action_output(rows)}")
    except Exception:
        pass


def _read_scene(receipt):
    from .labyrinth.batch import BatchStopped
    from .labyrinth.scene import scene_readback
    try:
        return scene_readback(receipt)
    except BatchStopped:
        return None


def _verified_scene_frame(scene, frames):
    """Join the completed task to its last native recognition, never a previous cache entry."""
    from .frame_recognition import frame_pixel_sha256
    if not frames:
        return None
    row, frame = frames[-1]
    if not isinstance(row, dict):
        return None
    task = scene.native['task_id']
    node = scene.native['nodes'][0]
    proof = scene.native.get('native_evidence') or {}
    if (proof.get('source') != 'native_task_events' or proof.get('complete') is not True
            or proof.get('started') is not True or proof.get('finished') is not True
            or proof.get('failed') is not False or proof.get('recognition_failed') is not False
            or proof.get('action_started') is not False or proof.get('entry') != node['name']
            or type(proof.get('task_id')) is not int or proof['task_id'] != task):
        return None
    # Maa supplies the recognition ID on the diagnostics row. The normal
    # receipt has only the raw recognition result, so require both to agree.
    rid = row.get('reco_id')
    owner_run = row.get('run_id')
    if (type(row.get('task_id')) is not int or row['task_id'] != task
            or row.get('entry') != node['name'] or row.get('node') != node['name']
            or type(rid) is not int or rid <= 0 or type(node.get('reco_id', rid)) is not int
            or node.get('reco_id', rid) != rid or row.get('algorithm') != 'Custom'
            or row.get('owner') != 'labyrinth' or type(owner_run) is not str or not owner_run
            or row.get('hit') is not True or row.get('recognition') != node['recognition']
            or row.get('image_status') != 'pending' or row.get('image_reason') is not None):
        return None
    digest = scene.payload.get('frame_pixel_sha256')
    if (scene.payload.get('source') != 'maa' or scene.payload.get('same_frame') is not True
            or getattr(frame, 'dtype', None) != 'uint8' or frame.shape not in ((720, 1280, 3), (720, 1280, 4))
            or type(digest) is not str or frame_pixel_sha256(frame) != digest):
        return None
    return _SceneFrame(scene.kind, frame, task, rid, time.time_ns() // 1_000_000, owner_run, digest)


def _remember_scene_frame(state, scene, frames):
    recent = state['scene_frames']
    kind = scene.kind if scene else None
    if kind == 'connecting':
        # Connection overlays interrupt continuity. A fresh confirmed scene
        # can start another sequence without waiting for the next operation.
        recent.clear()
        return False
    if kind not in _business_scenes and kind not in ('character_animation', 'event_animation', 'unknown'):
        state.pop('scene_frames', None)
        return False
    if kind == 'unknown' and not recent:
        return False
    item = _verified_scene_frame(scene, frames)
    if not item or (recent and (item.owner_run != recent[-1].owner_run or item.task <= recent[-1].task
                                or any(entry.rid == item.rid for entry in recent))):
        recent.clear()
        return False
    if kind != 'unknown':
        # A new known page supersedes intermediate unknowns.
        while recent and recent[-1].kind == 'unknown':
            recent.pop()
    elif len(recent) == 3 and recent[1].kind == 'unknown':
        del recent[1]  # Retain the last known scene and two latest unknowns.
    recent.append(item)
    return True


def _save_scene_frames(state, outcome, diagnostic):
    from .frame_recognition import frame_pixel_sha256
    recent = state.pop('scene_frames', ())
    saved = state.pop('saved_scene_tasks', ())
    if not recent:
        return
    timeout = diagnostic.get('timeout_task')
    terminal = (diagnostic.get('last_page') == 'unknown' and type(diagnostic.get('last_task')) is int
                and diagnostic['last_task'] == recent[-1].task and recent[-1].kind == 'unknown'
                and (timeout is None or type(timeout) is int and timeout > recent[-1].task))
    anchored = False
    for item in recent:
        if frame_pixel_sha256(item.image) != item.digest:
            break
        unknown = item.kind == 'unknown'
        if not unknown:
            anchored = True
        if item.task in saved or (unknown and not (terminal and anchored)):
            continue
        caption = f'黎明界等待期间参考画面（{item.kind}，task={item.task}，reco={item.rid}，时间戳 {item.at_ms}）'
        _save_picture(state, item.image, outcome, caption, '未取得观察原帧', role='reference',
                      task_id=item.task, reco_id=item.rid, at_ms=item.at_ms,
                      requires_review=True if unknown else None)


def _remember_business_picture(state, receipt, entry, recognition_frames, kind):
    task_id = receipt.get('task_id')
    latest = next(((row, frame) for row, frame in reversed(recognition_frames)
                   if row.get('task_id') == task_id and row.get('entry') == entry
                   and row.get('node') == entry), None)
    if latest is None:
        return
    row, frame = latest
    reco_id = row.get('reco_id')
    if row.get('hit') is not True or type(reco_id) is not int or reco_id <= 0 or frame is None or not frame.size:
        return
    # The recognition diagnostic owns a detached copy; keep just one frame.
    timestamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
    caption = f'黎明界前序业务画面（{kind}，{entry}，task={task_id}，reco={reco_id}，记录于 {timestamp}）'
    state['business_picture'] = (caption, frame, task_id, reco_id, kind)


def _action_output(rows):
    """Keep the command's own words: a failed action often ACKs anyway."""
    try:
        action = rows[-1].get('action') if rows else None
        raw = action.get('raw') if type(action) is dict else None
        output = raw.get('output') if type(raw) is dict else None
        if type(output) is not str or not output:
            return ''
        return ' output=' + re.sub(r'\s+', ' ', output)[:300]
    except Exception:
        return ''


def reward_readback_failed(kind, task_id, page_verified, frame):
    """Report the end of the current pre-claim read before its callback is blocked."""
    with _lock:
        state = _state
        if state is None or state['function'] != 'daily':
            return
        state['reward_readback_reported'] = True
        page = '每日任务' if kind == 'missions' else '礼物'
        detail = dict(stage='page_readback', stage_label='核对' + page + '领取状态',
                      operation='daily_reward_state', reason='reward_claim_state_unknown',
                      input_state='not_sent')
        if type(task_id) is int and task_id > 0:
            detail['last_task'] = task_id
        if page_verified:
            detail['last_page'] = kind
        saved = page_verified and 'last_task' in detail and _save_picture(
            state, frame, 'stopped', f'{page}读回结束后的控制器缓存（task={task_id}）',
            '控制器截图缓存为空', role='reference', task_id=task_id)
        if not saved:
            detail['missing_failure'] = ('未取得本次读回的缓存画面或任务编号'
                                         if page_verified else '未确认奖励页，未导出未知画面')
        if state.get('recent'):
            detail['recent'] = list(state['recent'])
        _emit('diagnostic', **detail)


class ClientStartupFrames:
    """Read the owner's cache only between completed startup observations.

    Splash screens can contain account information. Retain only coarse colour
    blocks, never the original screen or a recognition/identity receipt.
    """
    def __init__(self, started, seconds):
        self.started = started
        self.interval = seconds / 6
        self.slot = 0
        self.frames = []
        self.state = _state if _state and _state['function'] == 'labyrinth' else None

    def sample(self, tasker, task_id, now):
        if self.state is None or self.state is not _state:
            return
        elapsed = now - self.started
        slot = min(5, int(elapsed / self.interval))
        if slot <= self.slot:
            return
        self.slot = slot
        try:
            import cv2
            frame = tasker.controller.cached_image
            at_ms = time.time_ns() // 1_000_000
            if (frame is None or frame.ndim != 3 or frame.shape[2] not in (3, 4)
                    or frame.dtype != 'uint8' or min(frame.shape[:2]) < 180):
                return
            small = cv2.resize(frame[:, :, :3], (32, 18), interpolation=cv2.INTER_AREA)
            self.frames.append((elapsed, task_id, at_ms, small))
        except Exception:
            pass  # Diagnostics must not decide whether the client is ready.

    def finish(self, ready, now):
        if self.state is None or self.state is not _state:
            return
        with _lock:
            if ready and now - self.started < 30:
                return
            if not ready:
                self.state['startup_wait_failed'] = True
            status = '已识别到目标页面' if ready else '未确认目标页面'
            text(f'协议开局后等待客户端 {now-self.started:.1f} 秒，{status}。取得 {len(self.frames)} 张脱敏缓存参考图。')
            for elapsed, task_id, at_ms, small in self.frames:
                _save_picture(self.state, small.repeat(10, axis=0).repeat(10, axis=1),
                              'ready' if ready else 'stopped',
                              f'启动等待约 {elapsed:.1f} 秒时的缓存参考图（已像素化）',
                              '无启动画面', role='reference', task_id=task_id, at_ms=at_ms)


def capture(tasker, outcome, *, timings=None):
    """Use existing run evidence; never request a new screenshot during teardown."""
    try:
        with _lock:
            state = _state
            if state is None:
                return
            diagnostic = state.get('transition') or state.get('diagnostic')
            scene_wait = (outcome != 'complete' and diagnostic and diagnostic.get('stage') == 'page_readback'
                          and not state.get('history') and not state.get('startup_wait_failed'))
            if not scene_wait:
                state.pop('scene_frames', None)
                state.pop('saved_scene_tasks', None)
            if state.get('reward_readback_reported'):
                return
            popup = state.get('startup_picture')
            failure = state.get('failure_picture')
            previous = state.get('business_picture') if outcome != 'complete' else None
            if outcome != 'complete':
                extra = {}
                if state.get('recent'):
                    extra['recent'] = list(state['recent'])
                if timings:
                    for key in ('screenshot', 'recognition', 'ocr'):
                        stat = timings.get(key)
                        if stat and stat.get('count'):
                            extra[key + '_total_ms'] = round(stat['total_ms'])
                            extra[key + '_count'] = stat['count']
                if not diagnostic and extra:
                    _emit('diagnostic', **extra)
            if state.get('startup_wait_failed'):
                # A timeout can leave a previous task's cache or a private
                # login page. Only the sampled, pixelated references are safe.
                if diagnostic and outcome != 'complete':
                    _emit('diagnostic', **dict(diagnostic, **extra))
                return
            if diagnostic and outcome != 'complete':
                diagnostic = dict(diagnostic, **extra)
                saved = False
                missing_failure = '未取得本次故障的识别原帧'
                if failure and not (diagnostic.get('timeout_task') and diagnostic['timeout_task'] != failure[2]):
                    caption, frame, task_id, reco_id, unavailable, review = failure
                    diagnostic['failure_task'] = task_id
                    last = state.get('history', {}).get('last')
                    failure_time = last[3] if last and last[1] == task_id else None
                    if unavailable == 'native_image_evicted_or_unavailable':
                        missing_failure = '失败识别的原帧已被缓存淘汰，或原生组件未保留原帧'
                    elif unavailable in ('no_recognition_id', 'native_detail_unavailable'):
                        missing_failure = '缺少失败识别的编号或原生明细'
                    saved = _save_picture(state, frame, outcome, caption, missing_failure,
                                          role='failure', task_id=task_id, reco_id=reco_id, at_ms=failure_time,
                                          operation_id=diagnostic.get('operation_id'), requires_review=review)
                if (not saved and not diagnostic.get('timeout_task') and previous
                        and diagnostic.get('last_task') == previous[2]
                        and diagnostic.get('last_page') == previous[4]
                        and previous[2] != diagnostic.get('source_task')):
                    _, frame, task_id, reco_id, _ = previous
                    saved = _save_picture(state, frame, outcome, f'停止时最后观察原帧（task={task_id}，reco={reco_id}）',
                                          missing_failure, role='failure', task_id=task_id, reco_id=reco_id,
                                          operation_id=diagnostic.get('operation_id'))
                if not saved:
                    diagnostic['missing_failure'] = ('原生任务超时，未取得该任务结束时的识别原帧'
                                                     if diagnostic.get('timeout_task') else missing_failure)
                before = state.get('operation_picture')
                if before:
                    frame, task_id, reco_id = before
                    before_saved = _save_picture(state, frame, outcome, f'操作前原帧（task={task_id}，reco={reco_id}）',
                                                 '未取得同一次操作前的原帧', role='before', task_id=task_id,
                                                 reco_id=reco_id, operation_id=diagnostic.get('operation_id'),
                                                 at_ms=diagnostic.get('input_at_ms'))
                else:
                    before_saved = False
                if diagnostic.get('operation') and not before_saved:
                    diagnostic['missing_before'] = '未取得同一次操作前的识别原帧'
                if not saved and not before_saved and previous and not state.get('scene_frames'):
                    caption, frame, task_id, reco_id, _ = previous
                    _save_picture(state, frame, outcome, caption, '前序业务画面不可用',
                                  role='reference', task_id=task_id, reco_id=reco_id)
                if scene_wait:
                    _save_scene_frames(state, outcome, diagnostic)
                _save_history(state, diagnostic, diagnostic.get('failure_task') if saved else None)
                _emit('diagnostic', **diagnostic)
                return
            saved = False
            if popup:
                source, frame = popup
                saved = _save_picture(state, frame, outcome, f'弹窗关闭前（{source}）', '未取得弹窗识别原帧', role='before')
            if failure and outcome != 'complete':
                caption, frame, task_id, reco_id, _, review = failure
                saved = _save_picture(state, frame, outcome, caption, '未取得本次识别的失败原帧',
                                      role='failure', task_id=task_id, reco_id=reco_id, requires_review=review) or saved
            if popup or failure:
                if not saved and previous:
                    caption, frame, *_ = previous
                    _save_picture(state, frame, outcome, caption, '前序业务画面不可用', role='reference')
                return
            node = state.get('node')
            frame = None
            reason = ('本次黎明界运行没有可分享的业务画面' if state['function'] == 'labyrinth'
                      else '没有可分享的业务画面')
            if node and not _private_page.search(node):
                try:
                    frame = tasker.controller.cached_image
                    reason = '控制器截图缓存为空'
                except Exception:
                    reason = '无法读取控制器截图缓存'
            if previous and (frame is None or not frame.size):
                caption, frame, *_ = previous
                _save_picture(state, frame, outcome, caption, '前序业务画面不可用', role='reference')
                return
            caption = ''
            if state['function'] == 'labyrinth' and frame is not None and frame.size:
                timestamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
                caption = f'收尾读取的控制器缓存画面（供对照，最后节点 {node}，读取于 {timestamp}）'
            _save_picture(state, frame, outcome, caption, reason)
    except Exception:
        text('截图未保存：缓存画面或诊断目录暂不可用。')


def _save_picture(state, frame, outcome, caption, reason, *, role='reference', **identity):
    try:
        if frame is None or not frame.size:
            _emit('text', text=f'{caption}截图未保存：{reason}。')
            return
        if frame.ndim != 3 or frame.shape[2] not in (3, 4) or frame.dtype != 'uint8':
            _emit('text', text=f'截图未保存：不支持的缓存画面格式 {frame.shape} {frame.dtype}。')
            return
        import cv2
        ok, encoded = cv2.imencode('.png', frame)
        if not ok:
            _emit('text', text='截图未保存：PNG 编码失败。')
            return
        data = encoded.tobytes()
        if len(data) > 8 * 1024 * 1024:
            _emit('text', text='截图未保存：单张 PNG 超过诊断缓存允许的大小。')
            return
        area = state['root'] / '.runtime/player-logs' / state['function']
        directory = area / state['run_id']
        directory.mkdir(parents=True, exist_ok=True)
        if directory.resolve() != directory or any(p.is_symlink() for p in (area, directory, area.parent)):
            return
        pictures = sorted((p for p in area.glob('*/image-*.png')
                           if re.fullmatch(r'[0-9a-f]{32}', p.parent.name) and _picture_name.fullmatch(p.name)
                           and p.resolve() == p and p.is_file()), key=lambda p: p.stat().st_mtime)
        owned = lambda: sum(p.stat().st_size for d in area.iterdir()
            if d.is_dir() and re.fullmatch(r'[0-9a-f]{32}', d.name) and d.resolve() == d
            for p in d.iterdir() if p.is_file() and p.resolve() == p
            and (p.name in ('events.log', 'native.log', 'manifest.json')
                 or _picture_name.fullmatch(p.name)))
        for old in pictures:
            if owned() + len(data) <= QUOTA:
                break
            if old in state.get('protected_pictures', ()):
                continue
            old.unlink()
        if owned() + len(data) > QUOTA:
            _emit('text', text='截图未保存：用户日志缓存已达到 16 MiB。')
            return
        token = uuid4().hex
        if identity.get('requires_review') is True:
            token = _review_prefix + token[len(_review_prefix):]
        path = directory / ('image-' + token + '.png')
        temporary = path.with_suffix('.png.tmp')
        with temporary.open('xb') as output:
            output.write(data)
        temporary.replace(path)
        if state.get('scene_frames') and identity.get('task_id'):
            state.setdefault('saved_scene_tasks', set()).add(identity['task_id'])
        if role in ('failure', 'before', 'prior_miss'):
            state.setdefault('protected_pictures', set()).add(path)
        if caption:
            _emit('text', text=f'{caption}：{path.name}')
        _emit('image', name=path.name, sha256=hashlib.sha256(data).hexdigest(), outcome=outcome,
              role=role, **{key: value for key, value in identity.items() if value is not None})
        return True
    except Exception:
        text('截图未保存：缓存画面或诊断目录暂不可用。')


_AXIS_HUD_FIELDS = ('page', 'clock', 'auto')
_AXIS_HUD_CODES = frozenset({
    'axis_runner_tick_page_unknown', 'axis_runner_tick_clock_unknown',
    'axis_runner_tick_auto_unknown', 'axis_runner_tick_clock_auto_unknown',
})
_AXIS_HUD_PAGES = frozenset({'battle', 'unknown', 'result'})
_HEX_SHA256 = re.compile(r'[0-9a-f]{64}\Z')
_AXIS_HUD_CAPTIONS = {
    'axis_runner_tick_page_unknown': '未确认战斗 HUD 页面',
    'axis_runner_tick_clock_unknown': '剩余秒数读不到',
    'axis_runner_tick_auto_unknown': 'AUTO 状态读不到',
    'axis_runner_tick_clock_auto_unknown': '剩余秒数和 AUTO 状态读不到',
}


def _axis_counter(value, low=0, high=2 ** 53 - 1):
    return value if type(value) is int and low <= value <= high else None


def _axis_missing(value):
    if not isinstance(value, (list, tuple)):
        return []
    return [field for field in _AXIS_HUD_FIELDS if field in value]


def _axis_tick_fields(value):
    """Small, sanitized subset of one AXBattleTick detail for the feedback ZIP."""
    if not isinstance(value, dict):
        return {}
    clean = {}
    if value.get('page') in _AXIS_HUD_PAGES:
        clean['page'] = value['page']
    for key in ('paused', 'result', 'clock_fresh', 'gauges_trusted'):
        if type(value.get(key)) is bool:
            clean[key] = value[key]
    remaining = _axis_counter(value.get('remaining_seconds'), 0, 999)
    if remaining is not None:
        clean['remaining_seconds'] = remaining
    if type(value.get('auto')) is bool:
        clean['auto'] = value['auto']
    digest = value.get('frame_pixel_sha256')
    if isinstance(digest, str) and _HEX_SHA256.fullmatch(digest):
        clean['frame_pixel_sha256'] = digest
    return clean


def axis_hud_failure(*, code, missing, consecutive_failures, failure_limit, tick_count,
                     tick=None, attempts=(), frame=None, task_id=None, step=None,
                     step_total=None, target_seconds=None):
    """Publish one bounded HUD-failure record and its original tick frame.

    Display-only evidence for the feedback ZIP: never a business receipt and
    never allowed to change execution.  Only the four specific HUD error codes
    are accepted, and every field is bounded or checked before it is emitted.
    The failing frame is stored through the ordinary player-log image path so
    the existing feedback picker can preview and attach it as a failure frame.
    """
    try:
        state = _state
        if state is None or state['function'] != 'axis' or code not in _AXIS_HUD_CODES:
            return False
        clean_missing = _axis_missing(missing)
        failures = _axis_counter(consecutive_failures, 1, 1000)
        limit = _axis_counter(failure_limit, 0, 1000)
        ticks = _axis_counter(tick_count, 0, 10 ** 9)
        if not clean_missing or failures is None or limit is None or ticks is None:
            return False
        evidence = dict(failure_kind='hud_unreadable', code=code, missing=clean_missing,
            consecutive_failures=failures, failure_limit=limit, tick_count=ticks)
        clean_task = _axis_counter(task_id, 1)
        if clean_task is not None:
            evidence['task_id'] = clean_task
        clean_step = _axis_counter(step, 1, 10000)
        if clean_step is not None:
            evidence['step'] = clean_step
        clean_total = _axis_counter(step_total, 1, 10000)
        if clean_total is not None:
            evidence['step_total'] = clean_total
        target = _axis_counter(target_seconds, 0, 999)
        if target is not None:
            evidence['target_seconds'] = target
        evidence.update(_axis_tick_fields(tick))
        rows = []
        if isinstance(attempts, (list, tuple)):
            for item in list(attempts)[-8:]:
                if not isinstance(item, dict):
                    continue
                row = _axis_tick_fields(item)
                for key in ('tick_count', 'task_id'):
                    number = _axis_counter(item.get(key), 0 if key == 'tick_count' else 1)
                    if number is not None:
                        row[key] = number
                row_missing = _axis_missing(item.get('missing'))
                if row_missing:
                    row['missing'] = row_missing
                if row:
                    rows.append(row)
        if rows:
            evidence['attempts'] = rows
        at_ms = max(0, int(time.time() * 1000))
        evidence['at_ms'] = at_ms
        with _lock:
            _emit('axis_failure', **evidence)
            caption = ('打轴器 HUD 失败原帧（' + _AXIS_HUD_CAPTIONS.get(code, 'HUD 读取不明')
                + '；连续 ' + str(failures) + ' 次，tick ' + str(ticks) + '）')
            _save_picture(state, frame, 'failed', caption, '未取得失败 tick 的原帧',
                          role='failure', at_ms=at_ms, task_id=evidence.get('task_id'))
        return True
    except Exception:
        return False
