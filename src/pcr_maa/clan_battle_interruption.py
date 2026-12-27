"""Review a stalled first ordinary attack without granting permission to fight.

Only the live Owner may request the separate, zero-consumption review. A later
task needs new consent. The original start and unknown result stay on record.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re

from . import clan_battle_batch as batch
from .clan_battle_daily import _object
from .game_day import current_game_day

KIND = 'interrupted_regular_review'
SCOPE = 'clan_battle_first_regular_interruption'
UNKNOWN = 'daily_previous_result_unknown'
_HASH_KEYS = ('source_sha256', 'calibration_sha256', 'owner_core_sha256')


def _require(condition):
    if not condition:
        raise ValueError(UNKNOWN)


def _digest(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}', value) is not None


def _read(path, limit=256 * 1024):
    _require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= limit)
    return batch._json(path.read_bytes())


def _nodes(receipt, names):
    nodes = receipt['nodes']
    _require(receipt['native_ok'] is True and receipt['tasker_inited'] is True
        and type(receipt['task_id']) is int and receipt['task_id'] > 0
        and [n['name'] for n in nodes] == names
        and all(n['completed'] is True and n['action']['name'] == n['name']
            and n['action']['success'] is True for n in nodes))
    return nodes


def _detail(node):
    return node['recognition']['best']['detail']


def _start_proof(start, intent):
    names = ['CBStart', 'CBDailyStartConfirmation', 'CBDailyPauseOpening', 'CBOpeningRead']
    nodes = _nodes(start, names)
    team, dialog, opening = map(_detail, (nodes[0], nodes[1], nodes[3]))
    token, ready = intent['intent_id'], intent['ready']
    _require(team['page'] == 'formation' and team['formal'] is True and team['battle_kind'] == 'regular'
        and all(team[key] == ready[key] for key in ('period', 'boss', 'phase', 'round', 'instance_id', 'unit_ids', 'stars'))
        and team['support_unit_id'] is None and team['support_owner_viewer_id'] is None
        and team['opening_anchor']['start_token'] == token and dialog == dict(page='start_confirmation', intent_id=token)
        and opening['formal'] is True and opening['paused'] is True and opening['opening_owner_bound'] is True
        and opening['opening_action_kind'] == 'regular' and opening['opening_start_seconds'] == 90
        and opening['opening_start_token'] == opening['intent_id'] == token and opening['unit_ids'] == ready['unit_ids'])


def _prior_timeout(directory, intent, binding):
    """Locate exactly one stopped run by the confirmed plan AND native start token."""
    from .clan_battle_native import _result_timeout_tail

    directory = Path(directory)
    work = directory.parent
    _require(work.name == 'supported-daily-work' and re.fullmatch(r'run-[0-9a-f]{32}', directory.name))
    prepared = batch._timestamp(intent['ready']['evidence']['prepared_at'])
    runs = []
    for run in work.glob('run-*'):
        if run == directory or not run.is_dir() or not re.fullmatch(r'run-[0-9a-f]{32}', run.name):
            continue
        _require(not run.is_symlink() and run.resolve().parent == work.resolve())
        _require(not (run / ('result-' + intent['intent_id'] + '.json')).exists())
        report = run / 'report.json'
        if not report.is_file() or report.stat().st_mtime < prepared.timestamp():
            continue
        value = _read(report, 4 * 1024 * 1024)
        if value.get('selected_modules') != [batch.OPERATION]:
            continue
        result = value['steps'][0]['result']
        if result.get('batch_id') != binding['batch_id'] or not result.get('consumption_sent'):
            continue
        batch._bound(result, binding)
        _require(value['outcome'] == value['steps'][0]['status'] == result['outcome'] == 'stopped'
            and result['operation'] == batch.OPERATION and result['consumption_sent'] is True
            and result['unsettled_step'] == 'waiting_for_result' and result['attempts'] == []
            and result['regular_settled'] == result['carryover_settled'] == result['external_regular_observed'] == 0
            and result['cp'] == 900 and result['remaining_count'] == 3
            and result['error'] in ('guide_trial_page_timeout', 'clan_battle_daily_result_static',
                'clan_battle_daily_result_header_static'))
        runs.append((run, value))
    _require(len(runs) == 1)
    run, report = runs[0]
    starts = list(run.glob('*-CBStart.json'))
    _require(len(starts) == 1 and not any(run.glob('result-*.json')))
    start = _read(starts[0])
    _start_proof(start, intent)
    first = int(starts[0].name.split('-')[0]) + 1
    resume = run / f'{first:03d}-CBResumeOpening.json'
    resumed = _read(resume)
    _nodes(resumed, ['CBResumeOpening'])
    begin = resume.with_suffix('.png')
    _require(begin.is_file() and not begin.is_symlink())
    end_ns = (run / 'report.json').stat().st_mtime_ns
    begin_ns = begin.stat().st_mtime_ns
    _require(prepared.timestamp() <= starts[0].stat().st_mtime <= resume.stat().st_mtime <= begin.stat().st_mtime
        and 355 <= (end_ns - begin_ns) / 1e9 <= 420)
    files = sorted((int(f.name.split('-')[0]), f) for f in run.glob('[0-9]*-*.json')
        if int(f.name.split('-')[0]) > first)
    _require(32 <= len(files) <= 4096)
    digest = hashlib.sha256()
    for number, (seq, path) in enumerate(files, first + 1):
        _require(number == seq and path.name == f'{number:03d}-GTChoose.json')
        receipt = _read(path)
        hit = receipt['nodes'][-1]['name']
        _require(hit in ('CBSettingsConfirmed', 'GTUnknown'))
        _nodes(receipt, ['GTChoose', hit])
        digest.update(bytes.fromhex(batch._hash(receipt)))
    tail = _result_timeout_tail(run, first, files[-1][0], begin_ns, end_ns)
    _require(tail in ('static', 'header_static'))
    for _, path in files[-32:]:
        digest.update(hashlib.sha256(path.with_suffix('.png').read_bytes()).digest())
    return dict(run=run.name, start_hash=batch._hash(start), resume_hash=batch._hash(resumed),
        report_hash=batch._hash(report), wait_hash=digest.hexdigest(), tail=tail,
        ended_at=datetime.fromtimestamp(end_ns / 1e9, timezone.utc).isoformat())


def _readback(row, binding, intent):
    from .labyrinth.profile import profile_player_id
    stamp = batch._timestamp(row['observed_at'])
    batch._observation(row, binding, stamp)
    proof = row['reset_evidence']
    _require(row['reset_verified'] is True and row['cp'] == 900 and row['remaining_count'] == 3
        and row['used_unit'] == [] and row['carry_stock_indices'] == []
        and str(profile_player_id(proof['account'])) == binding['account_id'])
    history = dict(source='journal_and_live_counter', settled_regular_intents=[],
        external_regular_observed_slots=[], external_regular_unconfirmed=False, pending_result_intent=None)
    window = proof['observation_window']
    _require(proof['consumption_history'] == history and row['observed_at'] == window['ended_at']
        and 0 <= (stamp - batch._timestamp(window['started_at'])).total_seconds() <= 60)
    lobby = _detail(_nodes(row['cp_evidence'], ['GTChoose', 'CBPage_lobby'])[-1])
    empty = _detail(_nodes(proof['inventory'], ['CBPage_carry_empty'])[0])
    for detail, page in ((lobby, 'lobby'), (empty, 'carry_empty')):
        _require(detail['page'] == detail['evidence']['page'] == page
            and detail['evidence']['calibration_id'] == intent['ready']['evidence']['calibration_id']
            and _digest(detail['evidence']['frame_pixel_sha256']))
    _require(lobby['remaining_count'] == 3 and lobby['cp'] == 900 and lobby['carry_count'] == 0
        and lobby['period'] == binding['period'] and empty['carry_stock_indices'] == [])
    action = intent['action']
    target = {key: action[key] for key in ('phase', 'round', 'boss')}
    _require(dict(target, available=True) in lobby['bosses'] and any(b['available']
        and b['instance_id'] == action['instance_id'] and all(b[k] == v for k, v in target.items())
        for b in row['bosses']))
    return stamp


def _review_action(intent):
    return dict(intent['action'], using_unit=intent['ready']['unit_ids'], source_intent_id=intent['intent_id'],
        source_instance_id=None, support_unit=None, support_owner_viewer_id=None)


def _preview(intent, binding, stamp, fingerprint):
    return dict(kind=KIND, max_count=0, cp=900, remaining_count=3, observed_at=stamp,
        actions=[_review_action(intent)], **{k: binding[k] for k in ('server', 'account_id', 'period', 'game_day', 'batch_id')},
        **{k: fingerprint[k] for k in _HASH_KEYS})


def _first(intent, binding):
    auth = intent['ready']['evidence']['consumption_authorization']
    action = dict(_review_action(intent), source_intent_id=None)
    _require(intent['state'] == 'in_flight' and intent['operation'] == 'clan_battle_regular'
        and intent['action']['kind'] == 'regular' and intent['action']['start_seconds'] == 90
        and intent['ready']['support_unit'] is None and intent['ready']['support_owner_viewer_id'] is None
        and auth['ok'] is True and auth['kind'] == 'clan_consumption'
        and auth['reserved_intent_id'] == intent['intent_id'] and auth['daily_plan_hash'] == binding['daily_plan_hash']
        and auth['preview']['kind'] == 'regular' and auth['preview']['batch_id'] == binding['batch_id']
        and auth['preview']['remaining_count'] == 3 and auth['preview']['cp'] == 900
        and action in auth['preview']['actions'])
    batch._bound(intent, binding)
    _readback(intent['before'], binding, intent)
    return auth


def _validate(event, intent):
    from .alpha_owner import validate_clan_preview
    binding = {key: intent[key] for key in batch.BINDING_KEYS}
    old = _first(intent, binding)
    _object(event, batch.INTENT_KEYS | {'recovery_scope', 'recovery'}, UNKNOWN)
    _require(event['state'] == 'historical_unknown' and event['recovery_scope'] == SCOPE
        and all(event[k] == v for k, v in intent.items() if k != 'state'))
    record = event['recovery']
    _object(record, {'kind', 'input_sent', 'battle_result', 'observed_at', 'prior', 'before', 'after', 'approval'}, UNKNOWN)
    _require(record['kind'] == KIND and record['input_sent'] is True and record['battle_result'] == 'unknown')
    prior = record['prior']
    hashes = ('start_hash', 'resume_hash', 'report_hash', 'wait_hash')
    _object(prior, {'run', 'tail', 'ended_at', *hashes}, UNKNOWN)
    _require(all(_digest(prior[k]) for k in hashes) and re.fullmatch('run-[0-9a-f]{32}', prior['run'])
        and prior['tail'] in ('static', 'header_static'))
    before, after = record['before'], record['after']
    first, last = (_readback(ob, binding, intent) for ob in (before, after))
    stopped = batch._timestamp(prior['ended_at'])
    prepared = batch._timestamp(intent['ready']['evidence']['prepared_at'])
    _require(current_game_day(stopped) == binding['game_day'] and (stopped - prepared).total_seconds() >= 355
        and stopped < first < last and last == batch._timestamp(record['observed_at'])
        and before['cp_evidence']['task_id'] != after['cp_evidence']['task_id']
        and before['reset_evidence']['inventory']['task_id'] != after['reset_evidence']['inventory']['task_id'])
    approval = record['approval']
    _object(approval, {'ok', 'kind', 'request_id', 'root_task_id', 'controller_uuid', 'invocation_id',
        'daily_plan_hash', 'timeout_seconds', 'preview'}, UNKNOWN)
    preview = approval['preview']
    validate_clan_preview(preview)
    _require(approval['ok'] is True and approval['kind'] == 'clan_consumption' and approval['timeout_seconds'] == 120
        and approval['daily_plan_hash'] == binding['daily_plan_hash']
        and type(approval['root_task_id']) is int and approval['root_task_id'] > 0
        and type(approval['controller_uuid']) is str and approval['controller_uuid']
        and all(re.fullmatch('[0-9a-f]{32}', approval[k]) and approval[k] != old[k] for k in ('invocation_id', 'request_id'))
        and preview == _preview(intent, binding, before['observed_at'], preview))


def is_review(event, intent):
    try:
        _validate(event, intent)
        return True
    except Exception:
        return False


def review(port, journal, intent, binding):
    """Called only for the original first pending row, under the day lock."""
    from .clan_battle_daily_native import NativeClanDailyAdapter

    _require(type(port) is NativeClanDailyAdapter and callable(port.consumption_consent))
    try:
        _first(intent, binding)
        prior = _prior_timeout(port.directory, intent, binding)
    except Exception as exc:
        raise ValueError(UNKNOWN) from exc

    def read_fresh():
        port.checkpoint()
        _require(port.pending is None and not port.started and port.battle_start == 'not_sent')
        value = batch._observation(port.observe(deepcopy(binding)), binding, batch._now(port.now()))
        _require(port.account_binding_valid(port.plan) and port.stocks == [] and port.pending is None
            and not port.started and port.battle_start == 'not_sent'
            and _readback(value, binding, intent) > batch._timestamp(prior['ended_at']))
        return value

    port.bind_history(binding, {})
    before = read_fresh()
    identity = port.consumption_binding()
    preview = _preview(intent, binding, before['observed_at'], identity)
    approval = port.request_consumption_consent(binding['daily_plan_hash'], deepcopy(preview))
    _require(approval and approval.get('ok') is True and approval.get('preview') == preview
        and approval.get('daily_plan_hash') == binding['daily_plan_hash'] and identity == port.consumption_binding())
    after = read_fresh()
    event = dict(intent, state='historical_unknown', recovery_scope=SCOPE, recovery=dict(kind=KIND,
        input_sent=True, battle_result='unknown', observed_at=after['observed_at'], prior=prior,
        before=before, after=after, approval=deepcopy(approval)))
    _validate(event, intent)
    _require(_prior_timeout(port.directory, intent, binding) == prior and journal.events() == [intent]
        and identity == port.consumption_binding() and current_game_day(port.now()) == binding['game_day'])
    port.checkpoint()
    journal.append(event)
    _require(journal.events() == [intent, event])
