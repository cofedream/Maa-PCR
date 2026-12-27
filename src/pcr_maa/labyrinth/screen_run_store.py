"""Durable progress for a GUI-owned, screen-only Labyrinth batch.

The caller owns the device lease. Persist the intent before dispatch, and call
settle only after the screen port has verified the specific action's effects.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import re
from time import sleep
from uuid import uuid4

from ..preset_execution import Journal
from .batch import BatchStopped
from .records import _same_settings


def _valid_id(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{32}', value) is not None


def _targets(settings):
    return {str(goal['guild_id']): goal['clears'] for goal in settings['goals']}


def _binding_valid(binding):
    return type(binding) is dict and all(isinstance(binding.get(key), str) and binding[key]
                                         for key in ('server', 'device'))


def _reward_roster_matches(saved, updated, proof, *, already_applied):
    from .screen_link_recovery import joined_roster_fields

    def same_members(rows, expected):
        return (isinstance(rows, list) and len(rows) == len(expected)
                and all(type(i) is int and i > 0 for i in rows) and set(rows) == set(expected))

    units = proof.get('unit_ids')
    if not isinstance(units, list) or not units or any(type(i) is not int or i <= 0 for i in units):
        return False
    origin = (saved.get('move_target') or {}).get('map') or {}
    before_count, after_count = origin.get('unit_count'), proof.get('unit_count')
    full = saved.get('owned_unit_ids')
    if 'unit_count_before_source' in proof:
        if (proof['unit_count_before_source'] != 'confirmed_roster' or before_count is not None
                or already_applied or not isinstance(full, list)):
            return False
        before_count = len(full)
    legacy = 'unit_count_before' not in proof and isinstance(full, list)
    if legacy:
        # Early full-roster receipts omitted the counts. The admitted member
        # list is still available on both sides of that transaction.
        if before_count is None:
            if any(type(i) is not int or i <= 0 for i in full):
                return False
            before_count = len(full) - (len(set(full).intersection(units)) if already_applied else 0)
        if after_count is None and isinstance(proof.get('owned_unit_ids'), list):
            after_count = len(proof['owned_unit_ids'])
    elif (type(before_count) is not int or type(proof.get('unit_count_before')) is not int
          or proof['unit_count_before'] != before_count):
        return False
    fields = joined_roster_fields(saved, before_count, units, after_count, already_applied=already_applied)
    if fields is None:
        return False
    known = fields['known_unit_ids']
    if (not legacy or 'known_unit_ids' in proof) and not same_members(proof.get('known_unit_ids'), known):
        return False
    if full is None:
        # A partial origin needs both a persisted source count and a map
        # readback. The count in a proposed receipt alone cannot verify an award.
        page = updated.get('last_after') or {}
        if (page.get('scene') != 'map' or page.get('handler') != 'map'
                or page.get('frame') != proof.get('map_frame') or type(page.get('unit_count')) is not int
                or page['unit_count'] != after_count or page.get('gold') != proof.get('gold_after')
                or updated.get('gold') != proof.get('gold_after')):
            return False
    if 'owned_unit_ids' in fields:
        return all(same_members(row.get('owned_unit_ids'), fields['owned_unit_ids']) for row in (updated, proof))
    return (proof.get('owned_unit_ids') is None and 'owned_unit_ids' not in updated
            and same_members(updated.get('known_unit_ids'), known))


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


def _legacy_screen_limits_only(saved, selected):
    # A screen batch never rerolls. Old snapshots retained the inactive
    # attempt count; the current GUI writes one initial attempt and no timer.
    if (type(saved) is not dict or type(selected) is not dict
            or 'max_seconds' not in saved or 'max_seconds' in selected
            or saved.get('reroll') is not False or selected.get('reroll') is not False
            or type(saved.get('route')) is not dict or saved['route'].get('mode') not in ('value', 'template')):
        return False
    before, after = saved.get('max_attempts'), selected.get('max_attempts')
    if type(before) is not int or not 1 <= before <= 5000 or type(after) is not int or after not in (before, 1):
        return False
    expected = dict(selected, max_attempts=before)
    if not _same_settings(saved, expected):
        return False
    # In particular a numeric 1 must not match a true purchase permission.
    expected['max_seconds'] = saved['max_seconds']
    return json.dumps(saved, sort_keys=True) == json.dumps(expected, sort_keys=True)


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


def _write(path, row):
    # A permission conflict can occur while a GUI reader closes the old file.
    temporary = path.with_name(f'.{path.name}.{uuid4().hex}.tmp')
    try:
        with temporary.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(row, stream, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(6):
            try:
                temporary.replace(path)
                return
            except PermissionError as error:
                if getattr(error, 'winerror', None) not in (5, 32) or attempt == 5:
                    raise
                sleep(.1)
    finally:
        temporary.unlink(missing_ok=True)


def _checkpoint_for(directory, binding):
    row = _read(Path(directory) / 'current.json')
    if row is None:
        return None
    if binding is not None:
        saved = row['binding']
        if (saved['server'], saved['device']) != (binding['server'], binding['device']):
            return None
    return row


def existing_screen_context(directory, server, device):
    """Read an existing bound run without opening a batch or issuing input."""
    row = _checkpoint_for(directory, dict(server=server, device=device))
    if (not row or row['finished'] or row['state'].get('run_id') != row['run_id']
            or type(row['binding'].get('account_id')) is not int or row['binding']['account_id'] <= 0):
        return None
    return {key: row[key] for key in ('binding', 'settings', 'run_id', 'revision', 'state', 'pending')}


def screen_pending(directory, binding=None):
    """Return the unsatisfied dispatch intent without creating a checkpoint."""
    row = _checkpoint_for(directory, binding)
    return row['pending'] if row is not None else None


def _in_flight(row):
    # Navigation/confirmation may take several screens after the initial click.
    return (row['pending'] is not None or row['state'].get('shop_balance_due') is not None
            or row['state'].get('move_target') is not None)


def screen_in_flight(directory, binding=None):
    """Whether another execution mode must wait for a readback from this run."""
    row = _checkpoint_for(directory, binding)
    return row is not None and _in_flight(row)


class ScreenRunStore:
    def __init__(self, directory, binding, settings, *, reconcile_joined_only=False):
        self.directory = Path(directory)
        self.path = self.directory / 'current.json'
        self._lock = Journal(self.directory / 'write-lock')
        if not _binding_valid(binding):
            raise BatchStopped('screen_checkpoint_binding_invalid')
        self._binding = deepcopy(binding)
        self._reconcile_only = False
        self._goal_switch = False
        self._issued_intent = None
        # Normalize tuples and object keys just as when reading the next time.
        self._settings = json.loads(json.dumps(settings, allow_nan=False))
        with self._lock.locked():
            self._row = _read(self.path)
            if self._row is None:
                self._row = self._new_batch()
                _write(self.path, self._row)
            elif self._row.get('terminal_status') == 'closed_without_clear':
                if self._row['binding'] != binding or type(binding.get('account_id')) is not int:
                    raise BatchStopped('screen_checkpoint_binding_changed')
                self._complete_switch()
            if not self.finished:
                old_binding = self._row['binding']
                if old_binding != binding or type(old_binding.get('account_id')) is not type(binding.get('account_id')):
                    raise BatchStopped('screen_checkpoint_binding_changed')
                old_settings = self._row['settings']
                if old_settings != self._settings and not _legacy_screen_limits_only(old_settings, self._settings):
                    pending = self._row['pending']
                    if (reconcile_joined_only and type(binding.get('account_id')) is int and binding['account_id'] > 0
                            and pending is not None and pending['action'].get('type') == 'close_joined'):
                        self._reconcile_only = True
                    elif (pending is None and self._row['state'].get('actual_guild_id')
                          and _goal_changed(old_settings, self._settings)):
                        if (reconcile_joined_only and type(binding.get('account_id')) is int and binding['account_id'] > 0
                                and not _in_flight(self._row) and _joined_operation(self._row)):
                            self._goal_switch = True
                        else:
                            raise BatchStopped('screen_other_goal_active')
                    else:
                        raise BatchStopped('screen_checkpoint_binding_changed')

    def _new_batch(self, *, settings=None, run_id=None):
        settings = self._settings if settings is None else settings
        return dict(version=1, run_id=run_id or uuid4().hex, revision=0, binding=self._binding,
                    settings=settings, completed=dict.fromkeys(_targets(settings), 0),
                    state={}, pending=None, finished=False)

    @property
    def state(self):
        return deepcopy(self._row['state'])

    @property
    def pending(self):
        return deepcopy(self._row['pending'])

    @property
    def completed(self):
        return dict(self._row['completed'])

    @property
    def run_id(self):
        return self._row['run_id']

    @property
    def binding(self):
        return deepcopy(self._row['binding'])

    @property
    def saved_settings(self):
        return deepcopy(self._row['settings'])

    @property
    def selected_settings(self):
        return deepcopy(self._settings)

    @property
    def goal_switch(self):
        return self._goal_switch

    @property
    def reconcile_only(self):
        return self._reconcile_only

    def move_source_recovery(self, operation_id):
        """Return the exact audited move recovery from this batch, if present."""
        if (not _valid_id(operation_id) or self._row['binding'] != self._binding
                or type(self._row['binding'].get('account_id')) is not type(self._binding.get('account_id'))):
            return None
        history = self._row.get('move_source_recoveries')
        entry = history.get(operation_id) if isinstance(history, dict) else None
        if not isinstance(entry, dict):
            return None
        original, evidence = entry.get('original'), entry.get('evidence')
        if (not isinstance(original, dict) or original.get('id') != operation_id
                or not isinstance(original.get('action'), dict) or original['action'].get('type') != 'move'
                or not isinstance(original.get('before'), dict) or not isinstance(evidence, dict)
                or evidence.get('operation_id') != operation_id or evidence.get('resolution') != 'move_source_reobserved'):
            return None
        return deepcopy(entry)

    @property
    def revision(self):
        return self._row['revision']

    @property
    def finished(self):
        return self._row['finished']

    def _check_revision(self):
        if _read(self.path) != self._row:
            raise BatchStopped('screen_checkpoint_changed')

    def _commit(self, *, joined_readback=False, **changes):
        if self.goal_switch or (self.reconcile_only and not joined_readback):
            raise BatchStopped('screen_checkpoint_binding_changed')
        with self._lock.locked():
            self._check_revision()
            if self.finished:
                raise BatchStopped('screen_batch_finished')
            updated = dict(self._row, revision=self._row['revision'] + 1,
                           **json.loads(json.dumps(changes, allow_nan=False)))
            _write(self.path, updated)
            self._row = updated

    def update(self, observation):
        if self._row['pending'] is not None:
            raise BatchStopped('screen_pending_unresolved')
        if type(observation) is not dict or not observation:
            raise BatchStopped('screen_observation_missing')
        self._commit(state=observation)

    def begin(self, action, before):
        if self._row['pending'] is not None:
            raise BatchStopped('screen_pending_unresolved')
        if type(action) is not dict or not action or type(before) is not dict or not before:
            raise BatchStopped('screen_intent_invalid')
        operation_id = uuid4().hex
        self._commit(pending=dict(id=operation_id, action=action, before=before))
        self._issued_intent = operation_id
        return operation_id

    def _matching_guard_intent(self, action_receipt):
        pending = self._row['pending']
        if (not pending or pending['id'] != self._issued_intent or self.reconcile_only or self.goal_switch
                or not isinstance(action_receipt, dict) or action_receipt.get('operation_id') != pending['id']
                or action_receipt.get('run_id') != self.run_id or action_receipt.get('binding') != self._binding
                or type(action_receipt['binding'].get('account_id')) is not int
                or self._row['binding'] != self._binding or type(self._binding.get('account_id')) is not int
                or self._binding['account_id'] <= 0):
            return None
        return pending

    def _record_guard_miss(self, pending, action_receipt):
        receipts = dict(self._row.get('guard_miss_receipts', {}))
        receipts[pending['id']] = dict(original=pending, evidence=action_receipt)
        self._commit(pending=None, guard_miss_receipts=receipts)
        return True

    def settle_guard_miss(self, action_receipt):
        """Clear only this dispatch's click intent after a proven native recognition miss."""
        from ..native import NativeInputNotSent, require_native_input

        pending = self._matching_guard_intent(action_receipt)
        if pending is None:
            return False
        action, before = pending['action'], pending['before']
        if (action.get('type') == 'move' and before.get('scene') == 'map' and before.get('handler') == 'map'
                and type(action.get('target')) is int and action['target'] in (before.get('choices') or [])):
            entry = 'LabyScreenMapMoveOnce'
        elif (action.get('type') == 'enter_challenge' and action.get('challenge_kind') == 'normal_challenge'
              and before.get('scene') == 'normal_challenge' and before.get('handler') == 'battle'
              and before.get('can_challenge') is True):
            entry = 'LabySceneActionOnce'
        elif (action.get('type') == 'retry_battle' and before.get('scene') == 'battle_defeat'
              and before.get('handler') == 'battle' and before.get('ordinary_retry_verified') is True
              and before.get('revival_result') is not True):
            entry = 'LabySceneActionOnce'
        else:
            return False
        raw = action_receipt.get('native')
        if not isinstance(raw, dict) or raw.get('input_execution') != 'not_sent':
            return False
        proof = raw.get('paired_native_evidence') or raw.get('native_evidence')
        if (not isinstance(proof, dict) or proof.get('entry') != entry
                or type(raw.get('task_id')) is not int or raw['task_id'] <= 0
                or type(proof.get('task_id')) is not int or not isinstance(raw.get('nodes'), list)
                or not isinstance(proof.get('non_input_actions'), list)
                or any(not isinstance(name, str) for name in proof['non_input_actions'])
                or not all(isinstance(n, dict) and (n.get('action') is None or isinstance(n['action'], dict))
                           for n in raw['nodes'])):
            return False
        # Reapply the native paired-event proof, including the check for any
        # node action that the events did not establish as non-input.
        try:
            require_native_input(dict(raw, native_evidence=proof), (entry,))
        except NativeInputNotSent:
            pass
        except RuntimeError:
            return False
        else:
            return False
        return self._record_guard_miss(pending, action_receipt)

    def settle_formation_preflight_rejection(self, action_receipt):
        """Retire this live intent only for a coherent read that barred input."""
        from .screen_formation import role_missing_before_input

        pending = self._matching_guard_intent(action_receipt)
        if (pending is None or action_receipt.get('reason') != 'formation_role_not_visible_before_input'
                or not role_missing_before_input(pending['action'], pending['before'], action_receipt.get('preflight'))):
            return False
        return self._record_guard_miss(pending, action_receipt)

    def stopped_move_recovery_ready(self):
        """Check a stopped move's admission against the original local journal."""
        from .screen_move_resume import stopped_move_admission

        admission = stopped_move_admission(self.state, self.pending)
        if admission is None:
            return False
        _, joined_operation = admission
        return joined_operation is None or _joined_operation(self._row) == joined_operation

    def settle_unissued_move(self, evidence):
        """Persist a cold-start rejection corroborated by the original SDK log and current game."""
        from .screen_move_resume import unissued_move_receipt

        pending = self._row['pending']
        if (not pending or self.reconcile_only or self.goal_switch or self.finished or not isinstance(evidence, dict)
                or evidence.get('operation_id') != pending['id'] or evidence.get('run_id') != self.run_id
                or evidence.get('resolution') not in ('native_guard_not_sent_source_reobserved',
                                                      'operator_stop_before_input_source_reobserved')):
            raise BatchStopped('screen_pending_unresolved')
        if (evidence['resolution'] == 'operator_stop_before_input_source_reobserved'
                and not self.stopped_move_recovery_ready()):
            raise BatchStopped('screen_pending_unresolved')
        maps = evidence.get('maps')
        if (not isinstance(maps, list) or len(maps) != 2
                or unissued_move_receipt(self.state, pending, evidence.get('home'), *maps, saved_binding=self.binding,
                                         current_binding=self._binding, native_trace=evidence.get('native_trace')) != evidence):
            raise BatchStopped('screen_pending_unresolved')
        receipts = dict(self._row.get('guard_miss_receipts', {}))
        receipts[pending['id']] = dict(original=pending, evidence=evidence)
        self._commit(pending=None, guard_miss_receipts=receipts)

    def settle(self, observation, *, completed_guild=None, departure_receipt=None, joined_receipt=None):
        pending = self._row['pending']
        if pending is None:
            raise BatchStopped('screen_no_pending_operation')
        if type(observation) is not dict or not observation:
            raise BatchStopped('screen_observation_missing')
        if self.reconcile_only and joined_receipt is None:
            raise BatchStopped('screen_checkpoint_binding_changed')
        if joined_receipt is not None and (
                pending['action'].get('type') != 'close_joined' or not isinstance(joined_receipt, dict)
                or joined_receipt.get('operation_id') != pending['id'] or completed_guild is not None
                or departure_receipt is not None):
            raise BatchStopped('screen_pending_unresolved')
        completed = self.completed
        if completed_guild is not None:
            guild = str(completed_guild)
            if guild not in completed:
                raise BatchStopped('screen_unknown_guild')
            if completed[guild] >= _targets(self._settings)[guild]:
                raise BatchStopped('screen_goal_already_complete')
            completed[guild] += 1
        changes = {}
        if departure_receipt is not None:
            if (pending['action'].get('type') != 'confirm_departure'
                    or departure_receipt.get('operation_id') != pending['id']):
                raise BatchStopped('screen_pending_unresolved')
            receipts = dict(self._row.get('paid_departures', {}))
            receipts[pending['id']] = dict(original=pending, evidence=departure_receipt)
            changes['paid_departures'] = receipts
        if joined_receipt is not None:
            receipts = dict(self._row.get('joined_receipts', {}))
            receipts[pending['id']] = dict(original=pending, evidence=joined_receipt)
            changes['joined_receipts'] = receipts
        self._commit(state=observation, completed=completed, pending=None,
                     joined_readback=joined_receipt is not None, **changes)
        if (self.reconcile_only and joined_receipt is not None and _joined_operation(self._row)
                and not _in_flight(self._row) and _goal_changed(self._row['settings'], self._settings)):
            self._goal_switch, self._reconcile_only = True, False

    def settle_reopened_guild(self, state, home, guild, resolution):
        pending = self.pending
        if (pending is None or pending['action'].get('type') != 'browse_guild'
                or resolution not in ('observed_progress', 'menu_reopened')):
            raise BatchStopped('screen_pending_unresolved')
        receipts = dict(self._row.get('guild_browse_receipts', {}))
        receipts[pending['id']] = dict(original=pending, home=home, list=guild, resolution=resolution)
        self._commit(state=state, guild_browse_receipts=receipts, pending=None)

    def settle_reopened_difficulty(self, state, home, first, second):
        pending = self.pending
        if (pending is None or pending['action'].get('type') != 'open_difficulty'
                or not isinstance(state, dict) or not state
                or not isinstance(home, dict) or home.get('scene') != 'labyrinth_home'
                or home.get('run_active') is not False or not home.get('frame')
                or type(home.get('ticket_count')) is not int or home['ticket_count'] != self._row['state'].get('entry_tickets')
                or any(not isinstance(page, dict) or page.get('scene') != 'guild' or not page.get('frame')
                       or type(page.get('guild_read_id')) is not int or page['guild_read_id'] <= 0 for page in (first, second))
                or first['guild_read_id'] == second['guild_read_id']):
            raise BatchStopped('screen_pending_unresolved')
        receipts = dict(self._row.get('difficulty_menu_receipts', {}))
        receipts[pending['id']] = dict(original=pending, home=home, first=first, second=second,
                                       resolution='menu_reopened')
        self._commit(state=state, difficulty_menu_receipts=receipts, pending=None)

    def settle_move_source(self, state, evidence):
        pending = self.pending
        if (pending is None or pending['action'].get('type') != 'move'
                or evidence.get('operation_id') != pending['id']):
            raise BatchStopped('screen_pending_unresolved')
        receipts = dict(self._row.get('move_source_recoveries', {}))
        receipts[pending['id']] = dict(original=pending, evidence=evidence)
        self._commit(state=state, move_source_recoveries=receipts, pending=None)

    def settle_link_reward(self, state, ticket_receipt, popup_receipt):
        from .screen_reward_navigation_store import _frame, pending_ticket_context, read_reward_close

        if (self.reconcile_only or self.goal_switch or self.finished or self._row['binding'] != self._binding
                or self._row['state'].get('shop_balance_due') is not None
                or not isinstance(state, dict) or not state or not isinstance(ticket_receipt, dict)
                or not isinstance(popup_receipt, dict)):
            raise BatchStopped('screen_pending_unresolved')
        context = pending_ticket_context(self.directory, self._binding['server'], self._binding['device'])
        if (not context or context['binding'] != self._binding or context['run_id'] != self.run_id
                or context['revision'] != self.revision or context['pending'] != self.pending):
            raise BatchStopped('screen_pending_unresolved')
        popup = read_reward_close(self.directory, context)
        pending = context['pending']
        reads = ticket_receipt.get('map_reads')
        if (not popup or popup['status'] != 'closed' or any(popup_receipt.get(k) != v for k, v in popup.items())
                or ticket_receipt.get('operation_id') != pending['id'] or ticket_receipt.get('run_id') != self.run_id
                or ticket_receipt.get('guild_id') != context['state']['actual_guild_id']
                or ticket_receipt.get('difficulty') != context['state']['actual_difficulty']
                or ticket_receipt.get('ticket_id') != pending['action']['ticket_id']
                or ticket_receipt.get('unit_ids') != popup['joined']['added_unit_ids']
                or ticket_receipt.get('joined_frame') != popup['joined']['frame']
                or not _reward_roster_matches(context['state'], state, ticket_receipt, already_applied=False)
                or type(ticket_receipt.get('home_tickets')) is not int or ticket_receipt['home_tickets'] < 0
                or type(ticket_receipt.get('gold_after')) is not int or ticket_receipt['gold_after'] < 0
                or type(ticket_receipt.get('relic_count')) is not int or ticket_receipt['relic_count'] < 0
                or not isinstance(reads, list) or len(reads) != 2 or any(type(i) is not int or i <= 0 for i in reads)
                or reads[0] == reads[1]
                or not _frame(ticket_receipt.get('home_frame')) or not _frame(ticket_receipt.get('map_frame'))
                or ticket_receipt['home_frame'] != popup_receipt.get('verified_home_frame')
                or ticket_receipt['map_frame'] != popup_receipt.get('verified_map_frame')):
            raise BatchStopped('screen_pending_unresolved')
        receipts = dict(self._row.get('link_reward_receipts', {}))
        receipts[pending['id']] = dict(original=pending, ticket=ticket_receipt, popup=popup_receipt)
        self._commit(state=state, link_reward_receipts=receipts, pending=None)

    def settle_event_reward(self, state, joined_receipt, popup_receipt):
        from .screen_event_navigation_store import event_context, read_event_close
        from .screen_reward_navigation_store import _frame

        if (self.reconcile_only or self.goal_switch or self.finished or self._row['binding'] != self._binding
                or self._row['state'].get('shop_balance_due') is not None or not self.pending
                or not all(isinstance(row, dict) and row for row in (state, joined_receipt, popup_receipt))):
            raise BatchStopped('screen_pending_unresolved')
        context = event_context(self.directory, self._binding['server'], self._binding['device'])
        pending = self._row['pending']
        if (not context or context['binding'] != self._binding or context['run_id'] != self.run_id
                or context['revision'] != self.revision or context['pending'] != pending
                or pending['action'].get('type') != 'close_joined'):
            raise BatchStopped('screen_pending_unresolved')
        popup = read_event_close(self.directory, context)
        if (not popup or popup.get('status') != 'closed' or popup.get('run_id') != self.run_id
                or popup.get('source_join_id') != pending['id'] or popup.get('operation_id') != pending['id']
                or any(popup_receipt.get(k) != v for k, v in popup.items())):
            raise BatchStopped('screen_pending_unresolved')
        proof = joined_receipt
        saved = context['state']
        units = proof.get('unit_ids')
        if (units != pending['action'].get('unit_ids') or units != pending['before'].get('added_unit_ids')
                or type(proof.get('unit_count')) is not int
                or not _reward_roster_matches(saved, state, proof, already_applied=True)):
            raise BatchStopped('screen_pending_unresolved')
        award, balance, prior = proof.get('amount'), proof.get('gold_after'), proof.get('gold_before')
        if (type(award) is not int or award <= 0 or popup['action'] != {'type': 'close_event_gold', 'amount': award}
                or type(balance) is not int or balance < award or state.get('gold') != balance
                or (prior is not None and (type(prior) is not int or prior < 0 or prior + award != balance))):
            raise BatchStopped('screen_pending_unresolved')
        reads = proof.get('map_reads')
        if (proof.get('run_id') != self.run_id or proof.get('operation_id') != pending['id']
                or proof.get('guild_id') != saved.get('actual_guild_id') or proof.get('difficulty') != saved.get('actual_difficulty')
                or proof.get('joined_frame') != pending['before'].get('frame') or proof.get('popup_frame') != popup['award'].get('frame')
                or not _frame(proof.get('home_frame')) or popup_receipt.get('verified_home_frame') != proof['home_frame']
                or type(proof.get('home_tickets')) is not int or proof['home_tickets'] < 0
                or type(proof.get('relic_count')) is not int or proof['relic_count'] < 0
                or not _frame(proof.get('map_frame')) or popup_receipt.get('verified_map_frame') != proof['map_frame']
                or not isinstance(reads, list) or len(reads) != 2 or any(type(i) is not int or i <= 0 for i in reads)
                or reads[0] == reads[1] or proof.get('map_read_id') != reads[-1]
                or not proof.get('landing') or proof.get('event_battle') != popup['event_battle']
                or not proof.get('map_anchor') or state.get('map_anchor') != proof['map_anchor']
                or state.get('move_target') is not None or state.get('event_reward_receipt') != proof):
            raise BatchStopped('screen_pending_unresolved')
        receipts = dict(self._row.get('event_reward_receipts', {}))
        receipts[pending['id']] = dict(original=pending, joined=proof, popup=popup_receipt)
        self._commit(state=state, event_reward_receipts=receipts, pending=None)

    def settle_relic_reward(self, sidecar, home, previous, seen, current_binding):
        """Account for one selected relic once its closed award and landing have been verified."""
        from .screen_relic_navigation_store import relic_context, read_relic_close
        from .screen_relic_reward_recovery import build_relic_reward

        pending = self.pending
        if (self.finished or self.reconcile_only or self.goal_switch or not pending
                or pending['action'].get('type') != 'select_relic'
                or not isinstance(current_binding, dict) or type(current_binding.get('account_id')) is not int
                or current_binding['account_id'] <= 0 or current_binding != self._binding
                or self._binding != self.binding or self.state.get('shop_balance_due') is not None):
            raise BatchStopped('screen_pending_unresolved')
        context = relic_context(self.directory, current_binding['server'], current_binding['device'])
        if (not context or context.get('binding') != current_binding or context.get('run_id') != self.run_id
                or context.get('revision') != self.revision or context.get('pending') != pending
                or context.get('state') != self.state):
            raise BatchStopped('screen_pending_unresolved')
        recorded = read_relic_close(self.directory, context)
        if (not recorded or recorded != sidecar or recorded.get('status') != 'closed'
                or recorded.get('run_id') != self.run_id or recorded.get('revision') != self.revision
                or recorded.get('operation_id') != pending['id']
                or recorded.get('source_relic_id') != pending['action'].get('relic_id')):
            raise BatchStopped('screen_pending_unresolved')
        # The closed sidecar is immutable. _commit compares the original main
        # row again under the writer lock, including its operation and revision.
        result = build_relic_reward(self.state, pending, recorded, home, previous, seen, same_binding=True)
        if result is None:
            raise BatchStopped('screen_pending_unresolved')
        updated, proof = result
        receipts = dict(self._row.get('relic_reward_receipts', {}))
        if pending['id'] in receipts:
            raise BatchStopped('screen_pending_unresolved')
        receipts[pending['id']] = dict(original=pending, selected=proof, popup=recorded,
            verification=dict(binding=current_binding, home=home, maps=[previous, seen]))
        self._commit(state=updated, relic_reward_receipts=receipts, pending=None)
        return proof

    def retire_inventory_scan(self, proof):
        from .screen_inventory_resume import inventory_scan_receipt

        pending = self.pending
        if (not pending or self.reconcile_only or self.goal_switch or self.finished
                or not isinstance(proof, dict) or proof.get('run_id') != self.run_id
                or pending['id'] != proof.get('operation_id') or not isinstance(proof.get('maps'), list)
                or len(proof['maps']) != 2 or proof.get('binding') != self._binding):
            raise BatchStopped('screen_pending_unresolved')
        verified = inventory_scan_receipt(self.state, pending, proof.get('home'), *proof['maps'],
                                         saved_binding=self.binding, current_binding=self._binding)
        if verified is None or verified != proof:
            raise BatchStopped('screen_pending_unresolved')
        updated = self.state
        known = updated.get('known_unit_ids', [])
        if not isinstance(known, list) or any(type(i) is not int or i <= 0 for i in known):
            raise BatchStopped('screen_pending_unresolved')
        seed = verified['seed']
        confirmed = sorted(set(known).union(seed['seen_ids']))
        if len(confirmed) > seed['unit_count']:
            raise BatchStopped('screen_pending_unresolved')
        updated.update(known_unit_ids=confirmed, inventory_role_seed=seed)
        updated.pop('resume_map_inventory', None)
        receipts = dict(self._row.get('inventory_scan_receipts', {}))
        receipts[pending['id']] = dict(original=pending, evidence=verified)
        self._commit(state=updated, pending=None, inventory_scan_receipts=receipts)

    def _complete_switch(self):
        # current.json first records the verified exit and the intended successor.
        # Under the writer lock, a restart can complete either remaining write.
        terminal = self._row
        archive = self.directory / 'finished'
        archive.mkdir(exist_ok=True)
        path = archive / f"{terminal['run_id']}.json"
        previous = _read(path)
        if previous is None:
            _write(path, terminal)
        elif previous != terminal:
            raise BatchStopped('screen_checkpoint_changed')
        successor = self._new_batch(**terminal['next_batch'])
        _write(self.path, successor)
        self._row = successor
        self._goal_switch, self._reconcile_only = False, False

    def archive_goal_switch(self, receipt):
        with self._lock.locked():
            self._check_revision()
            if self._row.get('terminal_status') == 'closed_without_clear':
                if receipt != self._row['goal_switch_receipt']:
                    raise BatchStopped('screen_checkpoint_changed')
            elif self.goal_switch and _exit_receipt_matches(self._row, receipt):
                terminal = dict(self._row, finished=True, revision=self.revision + 1,
                                terminal_status='closed_without_clear', goal_switch_receipt=deepcopy(receipt),
                                next_batch=dict(run_id=uuid4().hex, settings=self.selected_settings))
                _write(self.path, terminal)
                self._row = terminal
            else:
                # A previous call may have installed the successor just before
                # its caller stopped. Resolve that exact receipt without writes.
                if isinstance(receipt, dict) and _valid_id(receipt.get('run_id')):
                    previous = _read(self.directory / 'finished' / f"{receipt['run_id']}.json")
                    if (previous and previous.get('terminal_status') == 'closed_without_clear'
                            and previous['binding'] == self._binding and previous['next_batch']['run_id'] == self.run_id
                            and previous['goal_switch_receipt'] == receipt):
                        return self.run_id
                raise BatchStopped('screen_other_goal_active')
            self._complete_switch()
        return self.run_id

    def finish(self):
        if _in_flight(self._row):
            raise BatchStopped('screen_pending_unresolved')
        if not self.finished:
            if self.completed != _targets(self._settings):
                raise BatchStopped('screen_goals_incomplete')
            self._commit(finished=True)

    def start_next(self):
        if not self.finished:
            raise BatchStopped('screen_batch_still_active')
        if _in_flight(self._row):
            raise BatchStopped('screen_pending_unresolved')
        with self._lock.locked():
            self._check_revision()
            if self._row.get('terminal_status') == 'closed_without_clear':
                self._complete_switch()
                return
            archive = self.directory / 'finished'
            archive.mkdir(exist_ok=True)
            path = archive / f'{self.run_id}.json'
            previous = _read(path)
            if previous is None:
                _write(path, self._row)
            elif previous != self._row:
                raise BatchStopped('screen_checkpoint_changed')
            updated = self._new_batch()
            _write(self.path, updated)
            self._row = updated
