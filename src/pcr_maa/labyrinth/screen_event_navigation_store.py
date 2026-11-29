"""Preserve an event's recruitment and extra-coin notice before leaving to verify identity."""
from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4

from ..preset_execution import Journal
from .batch import BatchStopped
from .config import valid_guild_id
from .screen_joined_resume import _observed_acquisition, battle_join
from .screen_reward_navigation_store import _digest, _frame, _map
from .screen_run_store import _read, _valid_id, _write


def event_context(directory, server, device):
    row = _read(Path(directory) / 'current.json')
    if row is None or row['finished'] or not row['pending']:
        return None
    state, binding, pending = row['state'], row['binding'], row['pending']
    move = state.get('move_target') or {}
    encountered = move.get('encounter') or {}
    if (binding.get('server') != server or binding.get('device') != device
            or type(binding.get('account_id')) is not int or binding['account_id'] <= 0
            or state.get('run_id') != row['run_id'] or not valid_guild_id(state.get('actual_guild_id'))
            or state.get('target_guild_id') != state['actual_guild_id'] or state.get('external_run')
            or type(state.get('actual_difficulty')) is not int or not 1 <= state['actual_difficulty'] <= 5
            or type(state.get('entry_tickets')) is not int or state['entry_tickets'] <= 0
            or state.get('shop_balance_due') is not None
            or move.get('kind') != 'event' or encountered.get('kind') != 'event'
            or encountered.get('scene') != 'event' or not _frame(encountered.get('frame'))
            or pending['action'] not in pending['before'].get('candidate_actions', ())):
        return None
    if (state.get('last_action') or {}).get('type') == 'event_select':
        from .screen_event_recovery import direct_event_join

        if not direct_event_join(state, pending):
            return None
    elif not battle_join(state, pending) or not _observed_acquisition(state, pending):
        return None
    return deepcopy({k: row[k] for k in ('run_id', 'binding', 'revision', 'state', 'pending')})


def _unknown():
    return BatchStopped('screen_reward_navigation_unknown')


def _path(directory, context):
    binding = context.get('binding') if isinstance(context, dict) else None
    if not binding or event_context(directory, binding.get('server'), binding.get('device')) != context:
        raise _unknown()
    return Path(directory) / 'event-navigation' / context['run_id'] / (context['pending']['id'] + '.json')


def _checked_action(context, event, first, award):
    from .screen_event_battle import event_bonus_source, matches_bonus
    from .screen_event_choice import verified_gold_page

    if not all(isinstance(v, dict) for v in (event, first, award)):
        return None
    state = context['state']
    move = state['move_target']
    if move.get('event_battle') is not None and move['event_battle'] != event:
        return None
    progress = dict(state, move_target=dict(move, event_battle=event))
    source = event_bonus_source(progress)
    amount = event.get('amount')
    if not source or type(amount) is not int or amount <= 0:
        return None
    if (state.get('last_action') or {}).get('type') == 'event_select':
        from .screen_event_battle import verified_direct_join

        if source != state['last_action'] or not verified_direct_join(progress, context['pending']):
            return None
    action = dict(type='close_event_gold', amount=amount)
    for page in (first, award):
        if (page.get('handler') != 'encounters' or page.get('event_source') != source
                or not _frame(page.get('frame')) or not verified_gold_page(page) or page['amount'] != amount
                or not matches_bonus(progress, page)):
            return None
    if (first['result_read_id'] == award['result_read_id'] or first['gold'] != award['gold']
            or first['signature'] != award['signature']):
        return None
    return action


def _load(path, context):
    try:
        with path.open(encoding='utf-8') as stream:
            record = json.load(stream)
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeError) as error:
        raise _unknown() from error
    if (not isinstance(record, dict) or record.get('version') != 1 or record.get('context_sha256') != _digest(context)
            or record.get('run_id') != context['run_id'] or record.get('revision') != context['revision']
            or record.get('operation_id') != context['pending']['id'] or record.get('source_join_id') != record['operation_id']
            or not _valid_id(record.get('navigation_id')) or not record.get('action')
            or record['action'] != _checked_action(context, record.get('event_battle'), record.get('first_read'),
                                                  record.get('award'))
            or record.get('status') not in ('prepared', 'closed')
            or record['status'] == 'prepared' and 'after' in record
            or record['status'] == 'closed' and not _map(record.get('after'), context)):
        raise _unknown()
    return record


def read_event_close(directory, context):
    return _load(_path(directory, context), context)


def prepare_event_close(directory, context, award):
    with Journal(Path(directory) / 'write-lock').locked():
        path = _path(directory, context)
        if _load(path, context) is not None:
            raise BatchStopped('screen_reward_navigation_already_prepared')
        if not isinstance(award, dict):
            raise _unknown()
        page = deepcopy(award)
        first = page.pop('first_read', None)
        event = page.pop('event_battle', None)
        action = _checked_action(context, event, first, page)
        if action is None:
            raise _unknown()
        operation = context['pending']['id']
        record = dict(version=1, status='prepared', run_id=context['run_id'], revision=context['revision'],
                      operation_id=operation, source_join_id=operation, navigation_id=uuid4().hex,
                      context_sha256=_digest(context), event_battle=event, first_read=first, award=page,
                      action=action)
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, record)
        return record


def mark_event_closed(directory, context, map_view):
    with Journal(Path(directory) / 'write-lock').locked():
        path = _path(directory, context)
        record = _load(path, context)
        if record is None or not _map(map_view, context):
            raise _unknown()
        if record['status'] == 'closed':
            return record
        closed = dict(record, status='closed', after=deepcopy(map_view))
        _write(path, closed)
        return closed
