"""Read actual game trials for the clan recommendation screen, without a game connection."""
from datetime import datetime, timezone
from pathlib import Path
import json
import re

from .clan_battle import OPERATION, _settings, _target, _team, load_snapshot, validate_plan
from .clan_trial_identity import trial_identity
from .clan_trial_target_health import verified_simulation_health


def _json(path, limit):
    if not 0 < path.stat().st_size <= limit:
        raise ValueError('clan_trial_file_size_invalid')
    with path.open('rb') as stream:
        return json.load(stream)


def _runtime_locations(repository):
    root = (Path(repository) / '.runtime').resolve()
    yield root
    seen = {root}
    # A candidate can share the ordinary installation's journal via its existing junction.
    for name in ('clan-battle-simulation-work', 'clan-battle-daily-work'):
        shared = (root / name).resolve()
        if shared.name == name and shared.parent.name == '.runtime' and shared.parent not in seen:
            seen.add(shared.parent)
            yield shared.parent


def _old_plans(runtime):
    plans = {}
    for path in (runtime / 'alpha-agent/settings').glob('*.json'):
        if (not re.fullmatch('[a-f0-9]{32}', path.stem)
                or path.resolve().parent != (runtime / 'alpha-agent/settings').resolve()):
            continue
        try:
            plan = _json(path, 4 << 20).get(OPERATION)
            if isinstance(plan, dict):
                plans[plan['confirmed_for']] = plan
        except (OSError, KeyError, TypeError, ValueError):
            continue
    return plans


def _journal_pairs(path, account, period):
    pairs = {}
    conflicts = set()
    intent = None
    try:
        source = path.open('rb')
    except OSError:
        return pairs
    with source:
        for raw in source:
            try:
                event = json.loads(raw)
            except (ValueError, UnicodeError):
                intent = None
                continue
            if not isinstance(event, dict):
                intent = None
                continue
            if event.get('state') == 'in_flight':
                intent = event
                continue
            if intent is None:
                continue
            start, intent = intent, None
            result = event
            if (start.get('account_id') != account or not isinstance(start.get('target'), dict)
                    or start['target'].get('period') != period or start.get('operation') != OPERATION
                    or result.get('state') != 'settled' or result.get('outcome') != 'simulated'
                    or any(result.get(key) != value for key, value in start.items() if key != 'state')
                    or not re.fullmatch('[a-f0-9]{32}', str(start.get('intent_id')))):
                continue
            key = start['intent_id']
            if key in pairs or key in conflicts:
                conflicts.add(key)
                pairs.pop(key, None)
            else:
                pairs[key] = (start, result)
    return pairs


def _completed_node(receipt, name):
    if (receipt.get('native_ok') is not True or receipt.get('tasker_inited') is not True
            or type(receipt.get('task_id')) is not int or receipt['task_id'] <= 0):
        raise ValueError('clan_trial_native_task_unverified')
    nodes = [n for n in receipt['nodes'] if n['name'] == name
             and n.get('completed') is True and n['action'].get('success') is True]
    if len(nodes) != 1:
        raise ValueError('clan_trial_native_node_unverified')
    return nodes[0]


def _node(receipt, name):
    return _completed_node(receipt, name)['recognition']['best']['detail']


def _simulation_trial(report, intent, settled, plan):
    from .labyrinth.profile import profile_player_id

    result = report['result']
    returned = report['return_evidence']
    if (not all(report.get(k) is True for k in ('simulation_started', 'consumption_sent', 'damage_verified',
            'settings_verified', 'settlement_verified', 'return_verified')) or report.get('error')
            or report.get('outcome') != 'simulated' or report.get('operation') != OPERATION
            or any(report.get(key) != plan[key] for key in ('account_id', 'period', 'phase', 'boss'))
            or settled.get('result_evidence') != result or settled.get('settings_verified') is not True
            or settled.get('damage_verified') is not True or settled.get('simulation') is not True
            or not _team(intent['team_evidence'], plan, None) or not _team(result, plan, None)
            or result.get('result_verified') is not True or result.get('settings_verified') is not True
            or not _settings(result, plan) or not _target(returned, plan)
            or returned.get('return_verified') is not True or returned.get('page') != 'target'):
        return None
    damage = report['damage']
    if type(damage) is not int or not 0 <= damage <= 10**15 or damage != settled['damage'] or damage != result['damage']:
        return None
    native = result['native_evidence']
    return_native = returned['native_evidence']
    selected = intent['team_evidence']['native_evidence']
    ready = native['ready']
    if (str(profile_player_id(ready['account'])) != plan['account_id']
            or str(profile_player_id(selected['account'])) != plan['account_id']
            or ready.get('calibration_id') != selected.get('calibration_id')
            or native['result'] != result['result_evidence']
            or return_native['before'] != result['result_evidence']):
        return None
    start = _node(native['start'], 'CBStart')
    hit = _node(result['result_evidence'], 'CBPage_result')
    # The native port reads the formation again immediately before CBStart. OCR boxes can move.
    for formation in (selected['formation'], ready['formation'], start):
        if (formation.get('page') != 'formation' or formation.get('member_count') != 5
                or any(formation[k] != result[k] for k in ('unit_ids', 'stars', 'support_unit_id', 'boss', 'phase', 'period'))):
            return None
    action = return_native['action']
    _completed_node(action, 'CBAction_return_to_target')
    target = return_native['target']
    if 'target' in target:  # Normal return can pass through lobby and reselect the original boss.
        target = target['target']
    back = _node(target, 'CBPage_target')
    if (start.get('page') != 'formation' or hit.get('page') != 'result' or hit.get('damage') != damage
            or not native['start']['task_id'] < result['result_evidence']['task_id'] < action['task_id'] < target['task_id']
            or back.get('page') != 'target' or any(
                step.get(k) != returned.get(k) for step in (start, hit, back)
                for k in ('period', 'phase', 'boss', 'simulation'))):
        return None
    settings = result['settings_evidence']
    if (settings['observation'].get('source') != 'maa' or settings['observation'].get('same_frame') is not True
            or not re.fullmatch('[a-f0-9]{64}', str(settings['observation'].get('frame_pixel_sha256')))):
        return None
    hp, max_hp = verified_simulation_health(report, intent, plan)
    return dict(kind='simulation', intent_id=intent['intent_id'], damage=damage, target_hp_before=hp, target_hp_max=max_hp,
                opening_speed=settings['battle_speed'], actual_phase=hit['phase'], observed_at=intent['at'])


def _simulation_trials(runtime, account, period):
    pairs = _journal_pairs(runtime / 'clan-battle-simulation-work/ledger/transactions.jsonl', account, period)
    if not pairs:
        return
    old = None
    for path in (runtime / 'supported-daily-work').glob('run-*/report.json'):
        actual = path.resolve()
        if (not re.fullmatch('run-[a-f0-9]{32}', path.parent.name) or actual.name != 'report.json'
                or actual.parent.name != path.parent.name or actual.parent.parent != (runtime / 'supported-daily-work').resolve()):
            continue
        try:
            doc = _json(path, 32 << 20)
            if (doc.get('outcome') != 'complete' or doc.get('selected_modules') != [OPERATION]
                    or doc.get('supported_chain_complete') is not True or len(doc['steps']) != 1):
                continue
            step = doc['steps'][0]
            if step.get('name') != OPERATION or step.get('status') != 'complete':
                continue
            report = step['result']
            pair = pairs.get(report.get('intent_id'))
            if pair is None:
                continue
            intent, settled = pair
            if 'trial_plan' in doc:
                plan = doc['trial_plan']
            else:
                if old is None:
                    old = _old_plans(runtime)
                plan = old[intent['confirmed_for']]
            if plan['confirmed_for'] != intent['confirmed_for']:
                continue
            trial = _simulation_trial(report, intent, settled, plan)
            if trial is not None:
                yield plan, trial
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError, RuntimeError):
            continue  # Incomplete, changed or old unverifiable material cannot qualify a team.


def read_trials(repository, plans, battle_speed=2):
    from .clan_formal_trial_proof import iter_formal_trials

    required = {}
    wanted = set()
    groups = set()
    for key, candidate in plans.items():
        try:
            plan = validate_plan(candidate)
            snapshot = load_snapshot(plan)
            phases = ('B', 'C') if plan['phase'] == 'BC' else (plan['phase'],)
            required[key] = [trial_identity(plan, snapshot, battle_speed=battle_speed, actual_phase=phase)
                             for phase in phases]
            wanted.update(required[key])
            groups.add((plan['account_id'], plan['period']))
        except (KeyError, OSError, TypeError, ValueError):
            continue  # One unavailable or changed source must never qualify (or hide its peers).
    matches = {}
    for runtime in _runtime_locations(repository):
        for account, period in groups:
            for reader in (_simulation_trials, iter_formal_trials):
                for historic, trial in reader(runtime, account, period):
                    try:
                        when = datetime.fromtimestamp(trial['observed_at'], timezone.utc)
                        validate_plan(historic, snapshot_at=when)
                        signature = trial_identity(historic, load_snapshot(historic, now=when),
                            battle_speed=trial['opening_speed'], actual_phase=trial['actual_phase'])
                    except (KeyError, OSError, TypeError, ValueError, OverflowError):
                        continue
                    if signature not in wanted:
                        continue
                    damage, kind = trial['damage'], trial['kind']
                    hp, max_hp = trial.get('target_hp_before'), trial.get('target_hp_max')
                    capped_by_remaining_hp = (type(hp) is int and type(max_hp) is int and 0 < hp < max_hp and hp == damage)
                    previous = matches.get(signature)
                    if previous is None or (damage, kind == 'formal') > (previous['damage'], previous['kind'] == 'formal'):
                        matches[signature] = dict(kind=kind, intent_id=trial['intent_id'], damage=damage,
                                                  hp_limit=hp if capped_by_remaining_hp else None)
    # A BC job can target either difficulty. Both must meet the floor unless the plan fixes a phase.
    return {key: min((matches[s] for s in signatures), key=lambda row: row['damage'])
            for key, signatures in required.items() if all(s in matches for s in signatures)}
