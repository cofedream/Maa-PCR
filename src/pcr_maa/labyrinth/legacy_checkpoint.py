"""Read the retired screen-mode checkpoint. Never rewrite it or replay its actions."""
from hashlib import sha256
import json
import re

from .batch import BatchStopped
from .restart import _top


def store_directory(area, server, serial):
    return area / 'screen-runs' / server / sha256(serial.encode('utf-8')).hexdigest()


def _valid_id(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{32}', value) is not None


def _targets(settings):
    return {str(goal['guild_id']): goal['clears'] for goal in settings['goals']}


def _binding_valid(binding):
    return type(binding) is dict and all(isinstance(binding.get(key), str) and binding[key]
                                         for key in ('server', 'device'))


def _joined_operation(row):
    state = row['state']
    evidence = state.get('joined_receipt')
    if not isinstance(evidence, dict):
        return None
    ident = evidence.get('operation_id')
    history = row.get('joined_receipts')
    entry = history.get(ident) if _valid_id(ident) and isinstance(history, dict) else None
    if not isinstance(entry, dict) or entry.get('evidence') != evidence:
        return None
    original = entry.get('original')
    if (not isinstance(original, dict) or original.get('id') != ident
            or not isinstance(original.get('action'), dict) or original['action'].get('type') != 'close_joined'
            or state.get('last_action') != original['action'] or state.get('last_before') != original.get('before')):
        return None
    return ident


def _goal_changed(old, new):
    return any(old.get(k) != new.get(k) for k in ('goals', 'difficulty'))


def _exit_receipt_matches(row, receipt):
    if not isinstance(receipt, dict):
        return False
    frames = receipt.get('live_idle_frames')
    active, idle = receipt.get('active_tickets'), receipt.get('idle_tickets')
    return (not _in_flight(row)
            and receipt.get('resolution') == 'manual_retreat_without_reward'
            and receipt.get('run_id') == row['run_id'] and _valid_id(receipt.get('joined_operation_id'))
            and receipt['joined_operation_id'] == _joined_operation(row)
            and type(receipt.get('guild_id')) is int and receipt['guild_id'] == row['state'].get('actual_guild_id')
            and type(receipt.get('difficulty')) is int and receipt['difficulty'] == row['state'].get('actual_difficulty')
            and type(active) is int and type(idle) is int and 0 <= active < idle == active + 1 <= 99
            and isinstance(frames, list) and len(frames) == 2
            and all(type(v) is str and re.fullmatch('[0-9a-f]{64}', v) for v in frames))


def _read(path):
    try:
        with path.open(encoding='utf-8') as stream:
            row = json.load(stream)
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeError) as error:
        raise BatchStopped('screen_checkpoint_invalid') from error
    try:
        counts, pending = row['completed'], row['pending']
        targets = _targets(row['settings'])
        closed = row.get('terminal_status') == 'closed_without_clear'
        if closed:
            successor = row['next_batch']
            closed = (row['finished'] is True and _valid_id(successor['run_id']) and successor['run_id'] != row['run_id']
                      and _goal_changed(row['settings'], successor['settings'])
                      and _exit_receipt_matches(row, row['goal_switch_receipt']))
        valid = (type(row['version']) is int and row['version'] == 1 and _valid_id(row['run_id'])
                 and type(row['revision']) is int and row['revision'] >= 0
                 and _binding_valid(row['binding']) and type(row['state']) is dict
                 and type(row['finished']) is bool and type(counts) is dict
                 and counts.keys() == targets.keys()
                 and all(type(v) is int and 0 <= v <= targets[k] for k, v in counts.items())
                 and (row.get('terminal_status') is None or closed)
                 and (not row['finished'] or counts == targets or closed)
                 and (pending is None or (not row['finished'] and type(pending) is dict
                      and _valid_id(pending['id']) and type(pending['action']) is dict
                      and type(pending['before']) is dict)))
    except (AttributeError, KeyError, TypeError):
        valid = False
    if not valid:
        raise BatchStopped('screen_checkpoint_invalid')
    return row


def _in_flight(row):
    # Navigation/confirmation may take several screens after the initial click.
    return (row['pending'] is not None or row['state'].get('shop_balance_due') is not None
            or row['state'].get('move_target') is not None)


def pending_checkpoint(directory, server, device, account_id):
    """A manual resolution applies to this exact revision only, never to another player."""
    row = _read(directory / 'current.json')
    if not row or not _in_flight(row):
        return None
    if (row['binding'] != dict(server=server, device=device, account_id=account_id)
            or type(row['binding'].get('account_id')) is not int):
        raise BatchStopped('screen_checkpoint_binding_changed')
    digest = sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
    receipt = directory / ('idle-' + digest + '.json')
    if receipt.exists():
        try:
            if json.loads(receipt.read_bytes()) == dict(run_id=row['run_id'], revision=row['revision'],
                    source='authenticated_idle_twice', original_result_unknown=True, digest=digest):
                return None
        except (OSError, ValueError):
            pass
        raise BatchStopped('screen_checkpoint_invalid')
    return row, receipt, digest


def reconcile_idle(server, port, checkpoint):
    """Read-only login after the player has handled the old run in game."""
    binding = port.binding
    row, receipt, digest = checkpoint
    first = _top(port, binding)
    second = _top(port, binding)
    if (first['enter_id'] or second['enter_id'] or second['frame'] <= first['frame']
            or pending_checkpoint(receipt.parent, server, binding.device_id, binding.account_id) != checkpoint):
        raise BatchStopped('screen_pending_readback_unknown')
    with receipt.open('x', encoding='utf-8') as file:
        json.dump(dict(run_id=row['run_id'], revision=row['revision'], source='authenticated_idle_twice',
                       original_result_unknown=True, digest=digest), file)
