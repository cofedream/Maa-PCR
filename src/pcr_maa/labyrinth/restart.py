"""Close an old run before a fresh start without ever replaying old-session requests."""
from datetime import datetime, timezone
import re

from .batch import Batch, BatchStopped
from .config import valid_guild_id
from ..preset_execution import Journal


_CLIENT_NAVIGATION = frozenset({
    'client_download_retry', 'client_data_download_confirm', 'client_return_title',
    'client_title_start', 'client_stamp_skip', 'client_notice_close',
    'client_announcement_close',
    'client_open_adventure', 'client_open_labyrinth', 'client_open_main_menu', 'client_open_profile',
    'client_profile_back', 'client_menu_to_adventure', 'client_profile_return_title',
    'client_channel_prompt',
})
_CLIENT_AFTER_PROTOCOL = frozenset({'client_stop_after_protocol', 'client_start_after_protocol'})


class RestartTarget:
    """The server run selected by the first authenticated TOP of one Start.

    Automatic retries reuse the same object so a fresh login may reconcile that
    run, but a different non-zero run is left untouched for the player.
    """
    __slots__ = ('enter_id', 'retire_attempted')

    def __init__(self):
        self.enter_id = None
        self.retire_attempted = False

    def observe(self, top):
        enter_id = top['enter_id']
        if self.enter_id is None:
            self.enter_id = enter_id
        elif enter_id and enter_id != self.enter_id:
            raise BatchStopped('restart_state_changed')
        elif enter_id and self.retire_attempted:
            # A new login can verify idle TOP, but cannot prove the first
            # RETIRE was never sent. Keep both journals untouched.
            raise BatchStopped('restart_retire_unknown')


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


def _valid_binding(value):
    return (type(value) is dict
        and set(value) == {'account_id', 'device_id'}
        and type(value.get('account_id')) is int and value['account_id'] > 0
        and type(value.get('device_id')) is str and bool(value['device_id']))


def pending_intent(journal, binding, *, preflight=False, allow_account_rebind=False):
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
        stored = pending.get('binding')
        if stored != binding.payload():
            if not (allow_account_rebind and _valid_binding(stored)
                    and stored['account_id'] == binding.account_id):
                raise BatchStopped('restart_target_mismatch')
    return pending


def retry_ledger_reconcilable(journal, binding, *, reconcile_pending=False):
    """True when both ledgers are valid for a protocol-stage retry.

    With reconcile_pending a fresh start may retry while a same-account record
    is still in flight, because the next authenticated attempt resolves it
    against server TOP before starting a new operation.
    """
    recovery = Journal(journal.directory / 'restart')
    for candidate, operation in ((recovery, 'restart_retire'), (journal, None)):
        try:
            pending = pending_intent(candidate, binding, preflight=True,
                allow_account_rebind=reconcile_pending)
        except (BatchStopped, ValueError, OSError):
            return False
        if operation is not None and pending is not None and pending['operation'] != operation:
            return False
        if pending is not None and not reconcile_pending:
            return False
    return True


def is_closed_run_history(event, intent):
    evidence = event.get('evidence')
    return (_valid_intent(intent) and event.get('state') == 'historical_unknown'
        and event.get('recovery_scope') == 'labyrinth_restart'
        and event.get('resolution') == ('protocol_idle_confirmed'
            if _intent_enter_id(intent) == 0 else 'protocol_run_closed')
        and event.get('original_result_unknown') is True and event.get('replay_forbidden') is True
        and all(event.get(key) == value for key, value in intent.items() if key != 'state')
        and _valid_binding(intent.get('binding'))
        and type(evidence) is dict and evidence.get('source') == 'authenticated_protocol_top'
        and _valid_binding(evidence.get('binding'))
        and evidence['binding']['account_id'] == intent['binding']['account_id']
        and evidence.get('verified') is True
        and type(evidence.get('enter_id')) is int and evidence['enter_id'] == 0
        and evidence.get('fresh_start') is True
        and type(evidence.get('frame')) is int and evidence['frame'] > 0)


def is_superseded_history(event, intent):
    """An old-session intent proven obsolete by a fresh login and active TOP."""
    evidence = event.get('evidence')
    target = _intent_enter_id(intent)
    return (_valid_intent(intent) and event.get('state') == 'historical_unknown'
        and event.get('recovery_scope') == 'labyrinth_restart'
        and event.get('resolution') == 'session_reestablished'
        and event.get('original_result_unknown') is True and event.get('replay_forbidden') is True
        and all(event.get(key) == value for key, value in intent.items() if key != 'state')
        and _valid_binding(intent.get('binding'))
        and type(target) is int and target > 0
        and type(evidence) is dict and evidence.get('source') == 'authenticated_protocol_top'
        and _valid_binding(evidence.get('binding'))
        and evidence['binding']['account_id'] == intent['binding']['account_id']
        and evidence.get('verified') is True
        and type(evidence.get('enter_id')) is int and evidence['enter_id'] > 0
        and evidence.get('fresh_start') is False
        and type(evidence.get('frame')) is int and evidence['frame'] > 0
        and evidence.get('session_reestablished') is True)


def _top(port, binding):
    value = port.top()
    if (type(value) is not dict or value.get('verified') is not True
            or value.get('binding') != binding.payload()
            or type(value.get('frame')) is not int or value['frame'] <= 0
            or type(value.get('enter_id')) is not int or value['enter_id'] < 0
            or value.get('fresh_start') is not (value['enter_id'] == 0)):
        raise BatchStopped('restart_state_unknown')
    return value


def _archive(journal, pending, top, *, session_reestablished=False):
    if pending is None:
        return
    evidence = dict(top, source='authenticated_protocol_top')
    if session_reestablished:
        evidence['session_reestablished'] = True
    event = dict(pending, state='historical_unknown', recovery_scope='labyrinth_restart',
        resolution='protocol_idle_confirmed' if _intent_enter_id(pending) == 0 else 'protocol_run_closed',
        original_result_unknown=True, replay_forbidden=True,
        resolved_at=datetime.now(timezone.utc).isoformat(),
        evidence=evidence)
    if not is_closed_run_history(event, pending) or journal.last_event() != pending:
        raise BatchStopped('restart_records_invalid')
    journal.append(event)


def _supersede(journal, pending, top):
    if pending is None:
        return
    event = dict(pending, state='historical_unknown', recovery_scope='labyrinth_restart',
        resolution='session_reestablished',
        original_result_unknown=True, replay_forbidden=True,
        resolved_at=datetime.now(timezone.utc).isoformat(),
        evidence=dict(top, source='authenticated_protocol_top', session_reestablished=True))
    if not is_superseded_history(event, pending) or journal.last_event() != pending:
        raise BatchStopped('restart_records_invalid')
    journal.append(event)


def _usable_tail_or_stop(journal, binding, operation=None):
    """The tail intent; an unverifiable record stops the start untouched.

    A different account, a damaged record, or an unreadable ledger may still
    contain an unknown RETIRE. The same account on another device is allowed:
    the new login session owns the account and server TOP decides the state.
    """
    try:
        pending = pending_intent(journal, binding, allow_account_rebind=True)
    except BatchStopped:
        raise
    except (ValueError, OSError) as error:
        raise BatchStopped('restart_records_invalid') from error
    if operation is not None and pending is not None and pending['operation'] != operation:
        raise BatchStopped('restart_records_invalid')
    return pending


def _fresh_start(request, port, journal, recovery, binding, stop, progress, *, retry_target=None):
    """keep_old_run is off: the authenticated server state alone decides.

    A new player request may retire the current run. Automatic retries of
    that request can recheck the server, but cannot retire a run twice or
    discard a different run. Unverifiable state stops before any input.
    """
    with journal.locked(), recovery.locked():
        retiring = _usable_tail_or_stop(recovery, binding, 'restart_retire')
        pending = _usable_tail_or_stop(journal, binding)
        top = _top(port, binding)
        # Check the pinned run before archiving anything or sending RETIRE:
        # another active run must survive this Start for the player to confirm.
        if retry_target is not None:
            retry_target.observe(top)
        session_reestablished = False
        if top['enter_id']:
            # A fresh login has replaced the old session; archive its in-flight
            # RETIRE before sending a new one under this session.
            if retiring is not None or pending is not None:
                session_reestablished = True
            if retiring is not None:
                _supersede(recovery, retiring, top)
                retiring = None
            progress(dict(stage='retiring'))
            batch = Batch(request.settings, port, recovery, binding, stopped=stop)
            enter = top['enter_id']
            if retry_target is not None:
                retry_target.retire_attempted = True
            try:
                batch.transaction('restart_retire', dict(enter_id=enter),
                                  lambda oid: port.retire(enter, oid))
            except Exception as error:
                if isinstance(error, BatchStopped) and error.args == ('stopped',):
                    raise
                from .protocol import ProtocolFailure
                if (isinstance(error, ProtocolFailure)
                        and str(error) in ('network_failed', 'network_or_protocol_failed')):
                    raise
                raise BatchStopped('restart_retire_unknown') from error
            batch.checkpoint()
            top = _top(port, binding)
            if top['enter_id']:
                raise BatchStopped('restart_state_unknown')
        if stop():
            raise BatchStopped('stopped')
        try:
            _archive(recovery, retiring, top, session_reestablished=session_reestablished)
        except (ValueError, OSError) as error:
            raise BatchStopped('restart_records_invalid') from error
        try:
            _archive(journal, pending, top, session_reestablished=session_reestablished)
        except (ValueError, OSError) as error:
            raise BatchStopped('restart_records_invalid') from error


def prepare_restart(request, port, journal, stop, progress, *, retry_target=None):
    if stop():
        raise BatchStopped('stopped')
    binding = port.binding
    recovery = Journal(journal.directory / 'restart')
    if not request.keep_old_run:
        _fresh_start(request, port, journal, recovery, binding, stop, progress,
            retry_target=retry_target)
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
            remember = getattr(port, 'remember_interrupted_launch', None)
            if getattr(request, 'server', None) == 'cn-bilibili' and callable(remember):
                remember(journal, top, request.settings.payload())
            return
        if stop():
            raise BatchStopped('stopped')
        _archive(recovery, retiring, top)
        _archive(journal, pending, top)
