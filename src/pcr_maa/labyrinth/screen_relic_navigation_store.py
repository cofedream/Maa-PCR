"""Journal one informational close for an already selected ordinary relic."""
from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4

from ..preset_execution import Journal
from .batch import BatchStopped
from .screen_reward_navigation_store import _digest, _frame, _unknown
from .screen_run_store import _read, _valid_id, _write


def relic_context(directory, server, device):
    row = _read(Path(directory) / 'current.json')
    if row is None or row['finished'] or not row['pending']:
        return None
    binding, state, pending = row['binding'], row['state'], row['pending']
    if (binding.get('server') != server or binding.get('device') != device
            or type(binding.get('account_id')) is not int or binding['account_id'] <= 0
            or state.get('run_id') != row['run_id'] or pending['action'].get('type') != 'select_relic'):
        return None
    from .screen_relic_reward_recovery import selected_relic

    if not selected_relic(state, pending):
        return None
    return deepcopy({key: row[key] for key in ('binding', 'run_id', 'revision', 'state', 'pending')})


def verified_relic_close(state, pending, first, award):
    from .screen_relic_reward_recovery import selected_relic

    selected = selected_relic(state, pending)
    if not selected:
        return None
    close = dict(selected, type='close_relic')
    for view in (first, award):
        if (not isinstance(view, dict) or view.get('scene') != 'relic_obtained'
                or view.get('handler') != 'encounters' or not _frame(view.get('frame'))
                or view.get('frame') != view.get('result_frame')
                or type(view.get('result_read_id')) is not int or view['result_read_id'] <= 0
                or view.get('relic_id') != selected['relic_id'] or view.get('relic_name') != selected['name']
                or type(view.get('quantity')) is not int or view['quantity'] != 1
                or type(view.get('remaining')) is not int or view['remaining'] != 1
                or view.get('inventory_added') is not True or view.get('added_relic_ids') != [selected['relic_id']]
                or view.get('candidate_actions') != [close]):
            return None
    return close if first['result_read_id'] != award['result_read_id'] else None


def _path(directory, context):
    binding = context.get('binding') if isinstance(context, dict) else None
    if not isinstance(binding, dict) or relic_context(directory, binding.get('server'), binding.get('device')) != context:
        raise _unknown()
    return Path(directory) / 'relic-navigation' / context['run_id'] / (context['pending']['id'] + '.json')


def _load(path, context):
    from .screen_relic_reward_recovery import map_matches_inventory

    try:
        with path.open(encoding='utf-8') as stream:
            record = json.load(stream)
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeError) as error:
        raise _unknown() from error
    pending = context['pending']
    if (not isinstance(record, dict) or record.get('version') != 1 or record.get('context_sha256') != _digest(context)
            or record.get('run_id') != context['run_id'] or record.get('revision') != context['revision']
            or record.get('operation_id') != pending['id'] or record.get('source_relic_id') != pending['action']['relic_id']
            or not _valid_id(record.get('navigation_id')) or not record.get('action')
            or record['action'] != verified_relic_close(context['state'], pending, record.get('first_read'), record.get('award'))
            or record.get('status') not in ('prepared', 'closed')
            or record['status'] == 'prepared' and 'after' in record
            or record['status'] == 'closed' and not map_matches_inventory(context['state'], pending, record.get('after'))):
        raise _unknown()
    return record


def read_relic_close(directory, context):
    return _load(_path(directory, context), context)


def prepare_relic_close(directory, context, award):
    with Journal(Path(directory) / 'write-lock').locked():
        path = _path(directory, context)
        if _load(path, context) is not None:
            raise BatchStopped('screen_reward_navigation_already_prepared')
        if not isinstance(award, dict):
            raise _unknown()
        second = deepcopy(award)
        first = second.pop('first_read', None)
        pending = context['pending']
        action = verified_relic_close(context['state'], pending, first, second)
        if action is None:
            raise _unknown()
        record = dict(version=1, status='prepared', context_sha256=_digest(context),
                      run_id=context['run_id'], revision=context['revision'], operation_id=pending['id'],
                      source_relic_id=action['relic_id'], navigation_id=uuid4().hex,
                      action=action, first_read=first, award=second)
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, record)
        return record


def mark_relic_closed(directory, context, map_view):
    from .screen_relic_reward_recovery import map_matches_inventory

    with Journal(Path(directory) / 'write-lock').locked():
        path = _path(directory, context)
        record = _load(path, context)
        if record is None or not map_matches_inventory(context['state'], context['pending'], map_view):
            raise _unknown()
        if record['status'] == 'closed':
            return record
        closed = dict(record, status='closed', after=deepcopy(map_view))
        _write(path, closed)
        return closed
