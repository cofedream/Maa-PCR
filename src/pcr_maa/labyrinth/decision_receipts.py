"""Run-local provenance for decisions made from ordinary Labyrinth screens."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .. import player_log


_KINDS = {
    'service': '黎明界', 'unit_choice': '角色', 'relic_choice': '遗物', 'ticket_choice': 'LINK 印记',
    'select_ticket': '招募', 'event': '事件', 'path': '路线', 'shop': '商店', 'team': '编队',
}
_STAGES = {
    'client_ready', 'missing_state', 'invalid_request', 'starting', 'unavailable', 'submitted',
    'rejected', 'noop', 'suggested', 'adopted', 'not_adopted',
}
_COMMON = {
    'enter_id': '本局标识', 'region': '区域', 'block_id': '所在格', 'difficulty': '难度',
    'gold': '金币', 'owned_unit_ids': '本局角色', 'owned_relic_ids': '本局遗物',
}
_ACTIONS = {
    'select': '选择', 'move': '移动', 'buy': '购买', 'refresh': '刷新', 'close': '关闭',
    'team': '编队', 'manual': '人工处理', 'noop': '无建议', 'select_unit': '选择角色',
    'select_relic': '选择遗物', 'select_ticket': '选择印记', 'event_select': '选择事件选项',
    'shop_buy_quote': '核对购买报价', 'start_battle': '使用推荐队伍', 'formation_toggle': '调整队伍',
    'formation_tab': '切换编队', 'formation_filter': '筛选角色', 'formation_scroll': '查找角色',
}
_PERMISSIONS = {
    'decision_payload_access_denied': '当前 Windows 用户无法读取决策器安装文件',
    'decision_work_directory_access_denied': '当前 Windows 用户无法读写本次决策器的运行目录',
    'decision_listener_access_denied': '无法在本机打开决策服务监听端口',
    'decision_execute_access_denied': 'Windows 拒绝启动决策器程序',
    'decision_job_access_denied': 'Windows 拒绝将决策器加入本次任务的进程组',
}
_CODES = {
    'decision_client_closed', 'decision_component_unavailable', 'decision_component_port_invalid',
    'decision_component_file_missing', 'HTTPException', 'RemoteDisconnected', 'ConnectionResetError',
    'ConnectionRefusedError', 'IncompleteRead', 'BadStatusLine', 'JSONDecodeError', 'UnicodeDecodeError',
    'decision_response_type_invalid', 'decision_response_too_large', 'decision_service_response_unavailable',
    'labyrinth_decision_component_not_installed', 'labyrinth_decision_component_file_set_changed',
    'labyrinth_decision_component_file_missing', 'labyrinth_decision_component_revision_mismatch',
    'labyrinth_decision_component_already_running', 'labyrinth_decision_component_launch_failed',
    'labyrinth_decision_component_start_timeout', 'missing request_id', 'unit_choice needs three candidates',
    'path needs a complete current-region map', 'ambiguous current-region map', 'current completed block missing',
    'incomplete map edges', 'invalid attempt outcome', 'invalid decision kind', 'incomplete ticket candidates',
    'unsupported decision kind', 'invalid shop follow-up', 'purchase is not an available reward',
    'purchase exceeds observed balance', 'stale decision response', 'selection is not visible',
    'event condition not satisfied', 'invalid ticket selection', 'selected block is not a reachable uncompleted neighbour',
    'invalid suggested party', 'unexpected decision action', 'FileNotFoundError', 'PermissionError',
    'OSError', 'TimeoutError', 'ValueError', 'RuntimeError',
}
_FIELDS = set(_COMMON) | set('''
    record observed response request_id choices choice_num unit_id relic_id ticket_id count boss_quest_ids
    future_ex_regions map column block_type next_block_ids cleared boss_unit_ids reset_count refresh_cost
    reset_limit items lineup_id reward_id reward_type price sold availability parties party party_count
    past_attempts past_attempt existing_parties unit_npc_flags is_npc quest_id select_count candidate_unit_ids
    event_id options choice_id condition_type condition_value next_block_id buy_lineup_ids unit_ids refresh_min_balance
'''.split())


def _reason_code(value):
    if not isinstance(value, str):
        return None
    # Component errors can include an absolute path after their code. OS errors
    # can contain arbitrary local text. Only publish known words and status codes.
    value = value.removeprefix('decision_component_unavailable: ').split(':', 1)[0].strip()
    if value in _CODES or value in _PERMISSIONS or re.fullmatch(r'decision_service_http_[1-5][0-9]{2}|WinError [0-9]{1,5}', value):
        return value
    prefix, _, field = value.partition(' ')
    if prefix in {'invalid', 'duplicate'} and field in _FIELDS:
        return value
    return 'unknown_reason'


def _message(kind, stage, row):
    name = _KINDS[kind]
    if stage == 'starting':
        return '正在启动本机黎明界决策器。'
    if stage == 'missing_state':
        labels = '、'.join(_COMMON[key] for key in row.get('missing', ()))
        return f'{name}沿用本地策略，尚未读全{labels or "画面信息"}。'
    if stage in {'unavailable', 'invalid_request', 'rejected'}:
        reason = row.get('reason', 'unknown_reason')
        if reason in _PERMISSIONS:
            return f'{name}沿用本地策略。{_PERMISSIONS[reason]}。'
        return f'{name}沿用本地策略，决策器未能提供有效建议（{reason}）。'
    if stage == 'noop':
        return f'决策器本次没有给出{name}建议，沿用本地策略。'
    if stage == 'adopted':
        selected = f'第 {row["choice_num"]} 项' if 'choice_num' in row else _ACTIONS.get(row.get('action'), name)
        return f'已采纳本机决策器的{name}建议，选择{selected}。'
    return None


class DecisionReceipts:
    def __init__(self, run_directory):
        self.path = Path(run_directory) / 'decision-receipts.ndjson' if run_directory is not None else None
        self._skipped = set()
        self._announced = set()

    def write(self, kind, stage, *, request_id=None, reason=None, choice_num=None, action=None, frame=None, missing=None):
        if kind is None and stage == 'client_ready':
            kind = 'service'
        if not isinstance(kind, str) or kind not in _KINDS or not isinstance(stage, str) or stage not in _STAGES:
            return
        row = dict(timestamp=datetime.now(timezone.utc).isoformat(timespec='milliseconds'), kind=kind, stage=stage)
        if isinstance(request_id, str) and re.fullmatch(r'[0-9a-fA-F]{32}', request_id):
            row['request_id'] = request_id.lower()
        if isinstance(frame, str) and re.fullmatch(r'[0-9a-fA-F]{64}', frame):
            row['frame'] = frame.lower()
        if type(choice_num) is int and 1 <= choice_num <= 9:
            row['choice_num'] = choice_num
        if isinstance(action, str) and action in _ACTIONS:
            row['action'] = action
        code = _reason_code(reason)
        if code:
            row['reason'] = code
        if isinstance(missing, (tuple, list, set, frozenset)):
            row['missing'] = [key for key in _COMMON if key in missing]
        if stage in {'missing_state', 'invalid_request', 'unavailable'}:
            key = (kind, stage, code, tuple(row.get('missing', ())))
            if key in self._skipped:
                return
            self._skipped.add(key)
        if self.path is not None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open('a', encoding='utf-8') as output:
                    output.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
            except OSError:
                pass
        key = ('service' if stage == 'starting' else kind, stage)
        if key not in self._announced:
            message = _message(kind, stage, row)
            if message:
                self._announced.add(key)
                player_log.text(message)
