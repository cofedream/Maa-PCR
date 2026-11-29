"""Record a one-time informational popup close before the live UID can be read."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from ..preset_execution import Journal
from .batch import BatchStopped
from .config import valid_guild_id
from .screen_run_store import _read, _valid_id, _write


def _frame(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def pending_ticket_context(directory, server, serial):
    row = _read(Path(directory) / 'current.json')
    if row is None or row['finished'] or not row['pending']:
        return None
    saved, binding, pending = row['state'], row['binding'], row['pending']
    before, action = pending['before'], pending['action']
    selected = dict(action, type='select_ticket')
    prior, obtained = saved.get('last_before') or {}, saved.get('last_after') or {}
    if (binding.get('server') != server or binding.get('device') != serial
            or type(binding.get('account_id')) is not int or binding['account_id'] <= 0
            or saved.get('run_id') != row['run_id'] or not valid_guild_id(saved.get('actual_guild_id'))
            or saved['actual_guild_id'] != saved.get('target_guild_id') or saved.get('external_run')
            or type(saved.get('actual_difficulty')) is not int or not 1 <= saved['actual_difficulty'] <= 5
            or type(saved.get('entry_tickets')) is not int or saved['entry_tickets'] <= 0
            or saved.get('shop_balance_due') is not None or action.get('type') != 'close_ticket'
            or type(action.get('count')) is not int or not 1 <= action['count'] <= 3
            or type(action.get('remaining')) is not int or action['remaining'] != 1
            or type(action.get('ticket_id')) is not int or action['ticket_id'] <= 0 or not action.get('element')
            or saved.get('last_action') != selected or not isinstance(prior, dict) or not isinstance(obtained, dict)
            or prior.get('scene') != 'ticket_choice' or selected not in (prior.get('candidate_actions') or [])):
        return None
    for page in (before, obtained):
        if (page.get('scene') != 'link_obtained' or page.get('handler') != 'encounters' or not _frame(page.get('frame'))
                or page.get('element') != action['element'] or page.get('quantity') != action['count']
                or page.get('ticket_id') != action['ticket_id'] or page.get('candidate_actions') != [action]):
            return None
    return deepcopy({k: row[k] for k in ('run_id', 'binding', 'revision', 'state', 'pending')})


def _unknown():
    return BatchStopped('screen_reward_navigation_unknown')


def _current_path(directory, context):
    binding = context.get('binding') if isinstance(context, dict) else None
    if (not isinstance(binding, dict) or
            pending_ticket_context(directory, binding.get('server'), binding.get('device')) != context):
        raise _unknown()
    return Path(directory) / 'reward-navigation' / context['run_id'] / (context['pending']['id'] + '.json')


def _digest(context):
    data = json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return sha256(data.encode('utf-8')).hexdigest()


def _close_action(joined, context):
    if not isinstance(joined, dict) or joined.get('scene') != 'joined' or joined.get('handler') != 'encounters':
        return None
    ids = joined.get('added_unit_ids')
    ticket = context['pending']['action']
    if (not _frame(joined.get('frame')) or not isinstance(ids, list) or len(ids) != ticket['count']
            or any(type(i) is not int or i <= 0 for i in ids) or len(set(ids)) != len(ids)):
        return None
    grant = joined.get('link_grant') or {}
    if (not isinstance(grant, dict) or grant.get('source_frame') != context['pending']['before']['frame']
            or grant.get('unit_ids') != ids or any(grant.get(k) != ticket[k] for k in ('ticket_id', 'element', 'count', 'remaining'))):
        return None
    action = dict(type='close_joined', unit_ids=ids)
    return action if joined.get('candidate_actions') == [action] else None


def _map(after, context):
    if not isinstance(after, dict) or after.get('scene') != 'map' or after.get('handler') != 'map':
        return False
    graph = after.get('map')
    return (isinstance(graph, dict) and _frame(after.get('frame')) and graph.get('frame_sha256') == after['frame']
            and type(after.get('map_read_id')) is int and after['map_read_id'] > 0
            and type(after.get('region')) is int and after['region'] == context['state'].get('region') == graph.get('region')
            and type(graph.get('current')) is int and isinstance(graph.get('nodes'), list)
            and isinstance(graph.get('edges'), list)
            and any(isinstance(n, dict) and n.get('id') == graph['current'] for n in graph['nodes']))


def _load(path, context):
    try:
        with path.open(encoding='utf-8') as stream:
            row = json.load(stream)
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeError) as error:
        raise _unknown() from error
    if (not isinstance(row, dict) or row.get('version') != 1 or row.get('context_sha256') != _digest(context)
            or row.get('run_id') != context['run_id'] or row.get('revision') != context['revision']
            or row.get('operation_id') != context['pending']['id'] or row.get('source_ticket_id') != row['operation_id']
            or not _valid_id(row.get('navigation_id')) or not row.get('action')
            or row['action'] != _close_action(row.get('joined'), context) or row.get('status') not in ('prepared', 'closed')
            or (row['status'] == 'closed' and not _map(row.get('after'), context))
            or (row['status'] == 'prepared' and 'after' in row)):
        raise _unknown()
    return row


def read_reward_close(directory, context):
    return _load(_current_path(directory, context), context)


def prepare_reward_close(directory, context, joined):
    with Journal(Path(directory) / 'write-lock').locked():
        path = _current_path(directory, context)
        if _load(path, context) is not None:
            raise BatchStopped('screen_reward_navigation_already_prepared')
        action = _close_action(joined, context)
        if action is None:
            raise _unknown()
        operation = context['pending']['id']
        row = dict(version=1, status='prepared', run_id=context['run_id'], revision=context['revision'],
                   operation_id=operation, source_ticket_id=operation, navigation_id=uuid4().hex,
                   context_sha256=_digest(context), joined=deepcopy(joined), action=deepcopy(action))
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, row)
        return row


def mark_reward_closed(directory, context, observed_after):
    with Journal(Path(directory) / 'write-lock').locked():
        path = _current_path(directory, context)
        row = _load(path, context)
        if row is None or not _map(observed_after, context):
            raise _unknown()
        if row['status'] == 'closed':
            return row
        closed = dict(row, status='closed', after=deepcopy(observed_after))
        _write(path, closed)
        return closed
