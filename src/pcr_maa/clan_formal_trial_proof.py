"""Read reusable regular-battle measurements from the native daily ledger."""
from pathlib import Path
import re

from . import clan_battle_batch as batch
from . import clan_battle as simulation
from .preset_execution import Journal


def _receipt(path, limit=4 * 1024 * 1024):
    if not 0 < path.stat().st_size <= limit:
        raise ValueError('clan_trial_invalid_receipt_size')
    return batch._json(path.read_bytes())


def _native_detail(receipt, node_name, page, calibration_id):
    node = receipt['nodes'][-1]
    if (receipt['native_ok'] is not True or receipt['tasker_inited'] is not True
            or type(receipt['task_id']) is not int or receipt['task_id'] <= 0
            or node['name'] != node_name or node['completed'] is not True
            or node['action']['success'] is not True):
        raise ValueError('clan_trial_native_receipt_required')
    detail = node['recognition']['best']['detail']
    frame = detail['evidence']
    if (detail['page'] != page or frame['page'] != page or frame['calibration_id'] != calibration_id
            or not simulation.HEX.fullmatch(frame['frame_pixel_sha256'])):
        raise ValueError('clan_trial_native_frame_required')
    return detail


def _formal_trial(work, job, settled):
    from .labyrinth.profile import profile_player_id

    result, action, intent_id = settled['result'], settled['action'], settled['intent_id']
    ready = result['ready']['evidence']
    if (settled['operation'] != 'clan_battle_regular' or action['kind'] != 'regular'
            or ready['mode'] != 'formal' or result['return_verified'] is not True
            or str(profile_player_id(ready['account'])) != job['account_id']):
        return None

    calibration = ready['calibration_id']
    after = result['after']
    # Manually reconciled counts remain valid daily accounting but are not a native lobby readback.
    lobby = _native_detail(after['cp_evidence'], 'CBPage_lobby', 'lobby', calibration)
    target = _native_detail(ready['target'], 'CBPage_target', 'target', calibration)
    damage = _native_detail(result['result_evidence'], 'CBPage_result', 'result', calibration)
    formation = ready['formation']
    if (any(observed.get(key) != action[key] for observed in (target, formation, damage)
            for key in ('phase', 'boss', 'round', 'instance_id'))
            or any(observed['period'] != job['period'] or observed['formal'] is not True
                   for observed in (target, formation, damage))
            or formation.get('battle_kind') != 'regular' or formation.get('member_count') != 5
            or formation['unit_ids'] != result['ready']['unit_ids'] or formation['stars'] != result['ready']['stars']
            or formation['evidence']['calibration_id'] != calibration
            or not simulation.HEX.fullmatch(formation['evidence']['frame_pixel_sha256'])
            or target['alive'] is not True or type(target['health']) is not int or target['health'] <= 0
            or target['remaining_count'] != settled['before']['remaining_count']
            or damage['damage'] != result['damage'] or lobby['period'] != job['period']
            or lobby['remaining_count'] != after['remaining_count'] or lobby['cp'] != after['cp']):
        return None

    # The Owner writes this file at settlement before attempting to return. Check it against the
    # later settled ledger and native lobby observation, including when a later slot stopped.
    files = [p for p in work.glob('run-*/result-' + intent_id + '.json')
             if re.fullmatch(r'run-[a-f0-9]{32}', p.parent.name)
             and p.resolve().parent.parent == work.resolve()]
    if len(files) != 1:
        return None
    original = _receipt(files[0])
    if (original['intent_id'] != intent_id or any(original[k] != result[k]
            for k in ('damage', 'settings_evidence', 'result_evidence'))
            or original['start']['native_ok'] is not True or original['start']['tasker_inited'] is not True
            or not any(n['name'] == 'CBStart' and n['completed'] is True and n['action']['success'] is True
                       for n in original['start']['nodes'])
            or not original['start']['task_id'] < result['result_evidence']['task_id'] < after['cp_evidence']['task_id']):
        return None
    observed = result['settings_evidence']['observation']
    if (observed.get('source') != 'maa' or observed.get('same_frame') is not True
            or not simulation.HEX.fullmatch(observed['frame_pixel_sha256'])):
        return None
    maximum = target.get('health_max')
    if type(maximum) is not int or maximum < target['health']:
        maximum = None
    return dict(kind='formal', intent_id=intent_id, damage=result['damage'],
        target_hp_before=target['health'], target_hp_max=maximum, opening_speed=result['settings_evidence']['battle_speed'],
        round=action['round'], actual_phase=action['phase'],
        observed_at=batch._timestamp(after['observed_at']).timestamp(), return_verified=True)


def _day_trials(day, work):
    events = Journal(day).events()
    if not events:
        return
    frozen = _receipt(day / 'batch.json')
    originals = {}
    for event in events:
        digest = event['daily_plan_hash']
        if digest in originals:
            continue
        if not simulation.HEX.fullmatch(digest):
            raise ValueError('daily_confirmation_changed')
        version = frozen if frozen['request']['confirmed_for'] == digest else _receipt(day / ('batch-' + digest + '.json'))
        at = batch._timestamp(event['observed_at'])
        request = batch.validate_daily_request(version['request'], snapshot_at=at)
        if (request['confirmed_for'] != digest or version['binding'] != batch._binding(request, at)
                or version['binding']['game_day'] != day.name):
            raise ValueError('daily_frozen_batch_invalid')
        originals[digest] = request
    # Reuse the transaction validator for each intent, target/team, opening, consumption and pair.
    first = events[0]
    request = originals[first['daily_plan_hash']]
    batch._history(events, request, batch._binding(request, batch._timestamp(first['observed_at'])),
                   request_versions=originals)
    for event in events:
        if event.get('state') != 'settled' or event.get('operation') != 'clan_battle_regular':
            continue
        job = originals[event['daily_plan_hash']]['slot_plans'][str(event['action']['slot'])]
        try:
            trial = _formal_trial(work, job, event)
        except (KeyError, TypeError, IndexError, ValueError, OSError):
            continue
        if trial is not None:
            yield job, trial


def iter_formal_trials(runtime, account_id, period):
    """Yield (original plan, native measurement) for this account and CN season."""
    runtime = Path(runtime)
    identity = batch._hash(dict(server='cn-bilibili', account_id=account_id, period=period))
    account = runtime / 'clan-battle-daily-work' / 'ledger' / identity
    work = runtime / 'supported-daily-work'
    for day in sorted(account.glob('????-??-??')):
        if not day.is_dir() or day.resolve().parent != account.resolve():
            continue
        try:
            for job, trial in _day_trials(day, work):
                if (job['server'], job['account_id'], job['period']) == ('cn-bilibili', account_id, period):
                    yield job, trial
        except (KeyError, TypeError, IndexError, ValueError, RuntimeError, OSError):
            continue
