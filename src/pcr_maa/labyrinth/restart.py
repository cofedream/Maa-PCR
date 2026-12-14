"""Close an old run before a fresh start without ever replaying unknown operations."""
from datetime import datetime, timezone
import re

from .batch import Batch, BatchStopped
from .config import valid_guild_id
from ..preset_execution import Journal


_CLIENT_NAVIGATION = frozenset({
    'client_download_retry', 'client_data_download_confirm', 'client_return_title',
    'client_title_start', 'client_notice_close',
    'client_announcement_close',
    'client_open_adventure', 'client_open_labyrinth', 'client_open_main_menu', 'client_open_profile',
    'client_profile_back', 'client_menu_to_adventure', 'client_profile_return_title',
    'client_channel_prompt',
})
_CLIENT_AFTER_PROTOCOL = frozenset({'client_stop_after_protocol', 'client_start_after_protocol'})


def _intent_enter_id(intent):
    operation = intent['operation']
    keys = ('enter_id', 'protocol_enter_id')
    if (any(key in intent and (type(intent[key]) is not int or intent[key] < 0) for key in keys)
            or all(key in intent for key in keys) and intent[keys[0]] != intent[keys[1]]):
        return None
    if operation in _CLIENT_NAVIGATION | _CLIENT_AFTER_PROTOCOL:
        return intent.get('enter_id', intent.get('protocol_enter_id'))
    return intent.get('enter_id')


def _valid_intent(intent):
    if (type(intent) is not dict or intent.get('state') != 'in_flight'
            or type(intent.get('operation_id')) is not str
            or re.fullmatch('[0-9a-f]{32}', intent['operation_id']) is None
            or type(intent.get('operation')) is not str
            or re.fullmatch('[a-z][a-z0-9_]{0,95}', intent['operation']) is None):
        return False
    if intent['operation'] == 'enter':
        return (not any(key in intent for key in ('enter_id', 'protocol_enter_id'))
                and valid_guild_id(intent.get('guild_id'))
                and type(intent.get('difficulty')) is int and 1 <= intent['difficulty'] <= 5)
    enter = _intent_enter_id(intent)
    # Only client navigation can precede a run; consumption and post-creation
    # Stop/Start still require a positive run identity.
    return type(enter) is int and enter >= (0 if intent['operation'] in _CLIENT_NAVIGATION else 1)


def pending_intent(journal, binding, *, preflight=False):
    try:
        paired, last = journal.paired_tail('operation', 'operation_id', 'binding', stream=preflight)
    except (ValueError, OSError) as error:
        raise BatchStopped('restart_records_invalid') from error
    if not paired:
        raise BatchStopped('restart_records_invalid')
    pending = last if last and last['state'] == 'in_flight' else None
    if pending is not None:
        if not _valid_intent(pending):
            raise BatchStopped('blocked_in_flight')
        if pending.get('binding') != binding.payload():
            raise BatchStopped('restart_target_mismatch')
    return pending


def is_closed_run_history(event, intent):
    evidence = event.get('evidence')
    return (_valid_intent(intent) and event.get('state') == 'historical_unknown'
        and event.get('recovery_scope') == 'labyrinth_restart'
        and event.get('resolution') == ('protocol_idle_confirmed'
            if _intent_enter_id(intent) == 0 else 'protocol_run_closed')
        and event.get('original_result_unknown') is True and event.get('replay_forbidden') is True
        and all(event.get(key) == value for key, value in intent.items() if key != 'state')
        and type(intent.get('binding')) is dict
        and type(intent['binding'].get('account_id')) is int and intent['binding']['account_id'] > 0
        and type(intent['binding'].get('device_id')) is str and bool(intent['binding']['device_id'])
        and type(evidence) is dict and evidence.get('source') == 'authenticated_protocol_top'
        and evidence.get('binding') == intent['binding'] and evidence.get('verified') is True
        and type(evidence.get('enter_id')) is int and evidence['enter_id'] == 0
        and evidence.get('fresh_start') is True
        and type(evidence.get('frame')) is int and evidence['frame'] > 0)


def _top(port, binding):
    value = port.top()
    if (type(value) is not dict or value.get('verified') is not True
            or value.get('binding') != binding.payload()
            or type(value.get('frame')) is not int or value['frame'] <= 0
            or type(value.get('enter_id')) is not int or value['enter_id'] < 0
            or value.get('fresh_start') is not (value['enter_id'] == 0)):
        raise BatchStopped('restart_state_unknown')
    return value


def _archive(journal, pending, top):
    if pending is None:
        return
    event = dict(pending, state='historical_unknown', recovery_scope='labyrinth_restart',
        resolution='protocol_idle_confirmed' if _intent_enter_id(pending) == 0 else 'protocol_run_closed',
        original_result_unknown=True, replay_forbidden=True,
        resolved_at=datetime.now(timezone.utc).isoformat(),
        evidence=dict(top, source='authenticated_protocol_top'))
    if not is_closed_run_history(event, pending) or journal.last_event() != pending:
        raise BatchStopped('restart_records_invalid')
    journal.append(event)


def _park(journal):
    """Keep an unusable segment on disk as history instead of vetoing a start.

    The caller holds the journal lock. History is never read or deleted; this is
    not a reset of old unknowns, only the end of the segment that the discarded
    run used. The next fresh start records into a new segment.
    """
    try:
        if not journal.path.exists() or journal.path.stat().st_size == 0:
            return
        history = journal.directory / 'history'
        history.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
        journal.path.replace(history / f'{stamp}-transactions.jsonl')
        journal.reset_cache()
    except OSError as error:
        raise BatchStopped('restart_records_invalid') from error


def _usable_tail_or_park(journal, binding, operation=None):
    """The tail intent, or None after the segment is parked.

    A segment from another account/device, a damaged one, or an unexpected
    start-time record cannot decide whether the player may start. It is set
    aside; this start never waits on it.
    """
    try:
        pending = pending_intent(journal, binding)
    except (BatchStopped, ValueError, OSError):
        _park(journal)
        return None
    if operation is not None and pending is not None and pending['operation'] != operation:
        _park(journal)
        return None
    return pending


def _fresh_start(request, port, journal, recovery, binding, stop, progress):
    """keep_old_run is off: the authenticated server state alone decides.

    The ledger keeps history. Whatever an old segment recorded, the start the
    player requested retires the run the server reports and then opens a new
    one. A RETIRE whose response was lost is never sent again, and an unreadable
    server state still stops the start.
    """
    with journal.locked(), recovery.locked():
        retiring = _usable_tail_or_park(recovery, binding, 'restart_retire')
        pending = _usable_tail_or_park(journal, binding)
        top = _top(port, binding)
        if top['enter_id']:
            # A lost RETIRE response never authorizes another RETIRE of that run.
            if retiring is not None or (pending is not None and pending['operation'] == 'retire'
                                       and pending['enter_id'] == top['enter_id']):
                raise BatchStopped('restart_retire_unknown')
            progress(dict(stage='retiring'))
            batch = Batch(request.settings, port, recovery, binding, stopped=stop)
            enter = top['enter_id']
            try:
                batch.transaction('restart_retire', dict(enter_id=enter),
                                  lambda oid: port.retire(enter, oid))
            except Exception as error:
                if isinstance(error, BatchStopped) and error.args == ('stopped',):
                    raise
                raise BatchStopped('restart_retire_unknown') from error
            batch.checkpoint()
            top = _top(port, binding)
            if top['enter_id']:
                raise BatchStopped('restart_state_unknown')
        if stop():
            raise BatchStopped('stopped')
        try:
            _archive(recovery, retiring, top)
        except (BatchStopped, ValueError, OSError):
            _park(recovery)
        try:
            _archive(journal, pending, top)
        except (BatchStopped, ValueError, OSError):
            _park(journal)


def prepare_restart(request, port, journal, stop, progress):
    if stop():
        raise BatchStopped('stopped')
    binding = port.binding
    recovery = Journal(journal.directory / 'restart')
    if not request.keep_old_run:
        _fresh_start(request, port, journal, recovery, binding, stop, progress)
        return
    # The player asked to keep the old run: only then may old unknowns stop the
    # start, because discarding them is exactly what keep_old_run forbids.
    with journal.locked(), recovery.locked():
        pending = pending_intent(journal, binding)
        retiring = pending_intent(recovery, binding)
        if retiring is not None and retiring['operation'] != 'restart_retire':
            raise BatchStopped('restart_records_invalid')
        top = _top(port, binding)
        if top['enter_id']:
            if pending is not None or retiring is not None:
                raise BatchStopped('kept_run_unknown')
            return
        if stop():
            raise BatchStopped('stopped')
        _archive(recovery, retiring, top)
        _archive(journal, pending, top)
