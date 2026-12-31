"""Server-state restart recovery, one RETIRE per explicit Start, and keep-run policy."""
import io
from dataclasses import replace

import pytest

from pcr_maa.labyrinth.batch import Batch, BatchStopped, Binding
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.owned_runtime import OwnedRequest, StopSignal, parse_request, ConfigurationError
from pcr_maa.labyrinth.protocol import ProtocolFailure
from pcr_maa.labyrinth.restart import RestartTarget, prepare_restart
from pcr_maa.preset_execution import Journal


class Port:
    binding = Binding(123, 'synthetic-device')

    def __init__(self, enter=169, failure=None, stop=None):
        self.enter, self.failure, self.stop = enter, failure, stop
        self.calls, self.frame = [], 0

    def stamp(self, **fields):
        self.frame += 1
        return dict(verified=True, binding=self.binding.payload(), frame=self.frame, **fields)

    def top(self):
        self.calls.append(('top', self.enter))
        return self.stamp(enter_id=self.enter, fresh_start=self.enter == 0)

    def retire(self, enter, oid):
        self.calls.append(('retire', enter, oid))
        assert enter == self.enter
        if self.failure not in ('still_active', 'transient_still_active'):
            self.enter = 0
        if self.stop:
            self.stop.request()
        if self.failure in ('transient_still_active', 'transient_lost_after'):
            raise ProtocolFailure('network_failed')
        if self.failure:
            raise TimeoutError('synthetic lost response')
        return self.stamp(enter_id=enter, operation_id=oid, retired=True)


def request(keep=False):
    return OwnedRequest(Settings((Goal(1, 1),)), 123,
        dict(adb_path='synthetic-adb.exe', serial='synthetic-device'),
        'synthetic-user', 'synthetic-password', keep)


def pending(journal, operation='opening_invite', **changes):
    value = dict(state='in_flight', operation=operation, operation_id='a' * 32,
                 binding=Port.binding.payload(), enter_id=169, expected_roles=['1003'])
    if operation == 'enter':
        value.pop('enter_id')
        value.pop('expected_roles')
        value.update(guild_id=1, difficulty=1)
    value.update(changes)
    with journal.locked():
        journal.append(value)
    return value


@pytest.mark.parametrize('operation', ['enter', 'opening_invite', 'opening_select', 'battle_start',
                                      'purchase', 'node_move_confirm', 'client_open_labyrinth'])
def test_new_start_retires_old_run_and_archives_only_after_fresh_idle_top(tmp_path, operation):
    journal = Journal(tmp_path)
    original = pending(journal, operation)
    before = journal.path.read_bytes()
    port = Port()
    progress = []
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), progress.append)
    assert [call[0] for call in port.calls] == ['top', 'retire', 'top']
    assert progress == [dict(stage='retiring')]
    rows = journal.events()
    assert rows[0] == original and rows[-1]['state'] == 'historical_unknown'
    assert rows[-1]['original_result_unknown'] and rows[-1]['replay_forbidden']
    assert rows[-1]['evidence']['enter_id'] == 0 and rows[-1]['evidence']['verified']
    assert journal.path.read_bytes().startswith(before)
    recovery = Journal(tmp_path / 'restart').events()
    assert [r['state'] for r in recovery] == ['in_flight', 'settled']
    assert recovery[0]['operation'] == 'restart_retire'
    assert not any(call[0] in ('enter', 'purchase', 'opening_invite') for call in port.calls)


@pytest.mark.parametrize('keep', [False, True])
def test_manually_finished_old_run_unblocks_without_retire_or_fake_success(tmp_path, keep):
    journal = Journal(tmp_path)
    original = pending(journal)
    port = Port(enter=0)
    prepare_restart(request(keep), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert port.calls == [('top', 0)]
    assert journal.events()[0] == original
    assert journal.events()[-1]['state'] == 'historical_unknown'
    assert 'result' not in journal.events()[-1]


def test_recovery_does_not_overwrite_original_action_scope_or_timestamp(tmp_path):
    journal = Journal(tmp_path)
    original = pending(journal, scope='original_action_scope', at='original-time')
    prepare_restart(request(), Port(0), journal, StopSignal(io.StringIO()), lambda _: None)
    history = journal.events()[-1]
    assert history['scope'] == original['scope'] and history['at'] == original['at']
    assert history['recovery_scope'] == 'labyrinth_restart'


def test_keep_switch_leaves_active_run_and_unknown_history_intact(tmp_path):
    journal = Journal(tmp_path)
    pending(journal)
    before = journal.path.read_bytes()
    port = Port()
    with pytest.raises(BatchStopped, match='^kept_run_unknown$'):
        prepare_restart(request(True), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert port.calls == [('top', 169)] and journal.path.read_bytes() == before
    assert not Journal(tmp_path / 'restart').events()


def test_keep_switch_preserves_active_run_without_unknown_records(tmp_path):
    journal = Journal(tmp_path)
    port = Port()
    prepare_restart(request(True), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert port.calls == [('top', 169)] and not journal.events()


def test_default_new_start_discards_active_run_even_without_unknown_records(tmp_path):
    journal = Journal(tmp_path)
    port = Port()
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert [call[0] for call in port.calls] == ['top', 'retire', 'top']
    assert not journal.events()


def test_lost_retire_answer_is_never_resent_without_active_run_proof(tmp_path):
    journal = Journal(tmp_path)
    pending(journal)
    before = journal.path.read_bytes()
    port = Port(failure='lost_after')
    with pytest.raises(BatchStopped, match='^restart_retire_unknown$'):
        prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert journal.path.read_bytes() == before
    recovery = Journal(tmp_path / 'restart')
    assert recovery.events()[-1]['state'] == 'in_flight'
    port.failure = None
    # The fresh TOP reports no active run: the lost answer is archived, not resent.
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert sum(call[0] == 'retire' for call in port.calls) == 1
    assert recovery.events()[-1]['state'] == 'historical_unknown'
    assert recovery.events()[-1]['resolution'] == 'protocol_run_closed'
    assert journal.events()[-1]['state'] == 'historical_unknown'


def test_unknown_startup_retire_still_active_is_reconciled_by_new_session(tmp_path):
    journal = Journal(tmp_path)
    original = pending(journal)
    port = Port(failure='still_active')
    with pytest.raises(BatchStopped, match='^restart_retire_unknown$'):
        prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert [call[0] for call in port.calls] == ['top', 'retire']
    recovery = Journal(tmp_path / 'restart')
    assert [row['state'] for row in recovery.events()] == ['in_flight']
    port.failure = None
    # A fresh login replaced the old session; TOP proves the run is still
    # active, so the old intent is archived and one new RETIRE is sent.
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert [call[0] for call in port.calls] == ['top', 'retire', 'top', 'retire', 'top']
    assert sum(call[0] == 'retire' for call in port.calls) == 2
    rows = recovery.events()
    assert [row['state'] for row in rows] == [
        'in_flight', 'historical_unknown', 'in_flight', 'settled']
    superseded = rows[1]
    assert superseded['resolution'] == 'session_reestablished'
    assert superseded['original_result_unknown'] and superseded['replay_forbidden']
    assert superseded['evidence']['enter_id'] == 169
    assert superseded['evidence']['session_reestablished'] is True
    assert journal.events()[0] == original
    history = journal.events()[-1]
    assert history['state'] == 'historical_unknown'
    assert history['resolution'] == 'protocol_run_closed'
    assert history['evidence']['enter_id'] == 0
    assert history['evidence']['session_reestablished'] is True
    assert 'result' not in history
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert sum(call[0] == 'retire' for call in port.calls) == 2


def test_previous_normal_retire_unknown_with_same_active_run_is_reconciled(tmp_path):
    journal = Journal(tmp_path)
    original = pending(journal, 'retire')
    port = Port()
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert [call[0] for call in port.calls] == ['top', 'retire', 'top']
    assert sum(call[0] == 'retire' for call in port.calls) == 1
    assert journal.events()[0] == original
    history = journal.events()[-1]
    assert history['state'] == 'historical_unknown'
    assert history['resolution'] == 'protocol_run_closed'
    assert history['original_result_unknown'] is True
    assert history['replay_forbidden'] is True
    assert history['evidence']['enter_id'] == 0
    assert history['evidence']['session_reestablished'] is True
    before = journal.path.read_bytes()
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert sum(call[0] == 'retire' for call in port.calls) == 1
    assert journal.path.read_bytes() == before


def test_unknown_startup_retire_retires_current_run_under_new_session(tmp_path):
    journal = Journal(tmp_path)
    original = pending(journal)
    recovery = Journal(tmp_path / 'restart')
    stale = pending(recovery, 'restart_retire')
    port = Port(enter=170)
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert [call[0] for call in port.calls] == ['top', 'retire', 'top']
    assert sum(call[0] == 'retire' for call in port.calls) == 1
    rows = recovery.events()
    assert rows[0] == stale
    assert rows[1]['state'] == 'historical_unknown'
    assert rows[1]['resolution'] == 'session_reestablished'
    assert rows[1]['evidence']['enter_id'] == 170
    assert [row['state'] for row in rows[2:]] == ['in_flight', 'settled']
    assert journal.events()[0] == original
    assert journal.events()[-1]['state'] == 'historical_unknown'


@pytest.mark.parametrize('unknown', ['pending_retire', 'recovery_retire'])
def test_keep_old_run_never_forces_a_second_retire(tmp_path, unknown):
    journal = Journal(tmp_path)
    pending(journal, 'retire' if unknown == 'pending_retire' else 'opening_invite')
    if unknown == 'recovery_retire':
        pending(Journal(tmp_path / 'restart'), 'restart_retire')
    before = journal.path.read_bytes()
    port = Port()
    with pytest.raises(BatchStopped, match='^kept_run_unknown$'):
        prepare_restart(request(True), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert port.calls == [('top', 169)] and journal.path.read_bytes() == before


def test_stop_during_retire_settles_its_ack_then_next_start_only_queries(tmp_path):
    journal = Journal(tmp_path)
    pending(journal)
    before = journal.path.read_bytes()
    stop = StopSignal(io.StringIO())
    calls = []
    stop.on_stop(lambda: calls.append('cancel'))
    port = Port(stop=stop)
    with pytest.raises(BatchStopped, match='^stopped$'):
        prepare_restart(request(), port, journal, stop, lambda _: None)
    assert calls == ['cancel'] and journal.path.read_bytes() == before
    assert Journal(tmp_path / 'restart').events()[-1]['state'] == 'settled'
    port.stop = None
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert sum(call[0] == 'retire' for call in port.calls) == 1
    assert journal.events()[-1]['state'] == 'historical_unknown'


@pytest.mark.parametrize('recovered_clears', [False, True])
def test_keep_old_run_does_not_fall_back_to_retire_when_opening_cannot_be_reused(tmp_path, recovered_clears):
    port = Port()
    port.observe_existing_opening = lambda *args, **kwargs: None
    batch = Batch(request().settings, port, Journal(tmp_path), port.binding, keep_old_run=True)
    batch._first_acquire_done = recovered_clears
    with batch.journal.locked(), pytest.raises(BatchStopped, match='^kept_existing_run$'):
        batch.acquire(1)
    assert port.calls == [('top', 169)] and not batch.journal.events()


@pytest.mark.parametrize('recovered_clears', [False, True])
def test_new_activity_between_restart_check_and_batch_start_is_not_discarded_again(tmp_path, recovered_clears):
    port = Port(enter=170)
    batch = Batch(request().settings, port, Journal(tmp_path), port.binding, require_fresh_start=True)
    batch._first_acquire_done = recovered_clears
    with batch.journal.locked(), pytest.raises(BatchStopped, match='^restart_state_changed$'):
        batch.acquire(1)
    assert port.calls == [('top', 170)] and not batch.journal.events()


def test_keep_old_run_overrides_reroll_when_existing_opening_does_not_match(tmp_path):
    port = Port()
    def observe(guild, difficulty, oid, **kwargs):
        return port.stamp(enter_id=169, guild_id=guild, difficulty=difficulty, operation_id=oid)
    port.observe_existing_opening = observe
    batch = Batch(replace(request().settings, reroll=True), port, Journal(tmp_path),
                  port.binding, keep_old_run=True)
    batch.route_for = lambda *args, **kwargs: None
    with batch.journal.locked(), pytest.raises(BatchStopped, match='^kept_existing_run$'):
        batch.acquire(1)
    assert port.calls == [('top', 169)]
    assert [row['operation'] for row in batch.journal.events()] == ['existing_opening'] * 2


@pytest.mark.parametrize('wrong', ['binding', 'bool_enter', 'negative_enter', 'frame', 'fresh_start', 'verified'])
def test_unqualified_top_never_archives_or_retires(tmp_path, wrong):
    journal = Journal(tmp_path)
    pending(journal)
    before = journal.path.read_bytes()
    port = Port()
    top = port.top()
    changes = dict(binding=dict(account_id=124, device_id='synthetic-device'), bool_enter=True,
                   negative_enter=-1, frame=0, fresh_start=True, verified=False)
    top['enter_id' if wrong in ('bool_enter', 'negative_enter') else wrong] = changes[wrong]
    port.top = lambda: top
    with pytest.raises(BatchStopped, match='^restart_state_unknown$'):
        prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert journal.path.read_bytes() == before and len(port.calls) == 1


@pytest.mark.parametrize('keep', [False, True])
def test_other_account_blocks_start_and_preserves_original_ledger(tmp_path, keep):
    binding = dict(account_id=124, device_id='synthetic-device')
    journal = Journal(tmp_path)
    pending(journal, binding=binding)
    before = journal.path.read_bytes()
    port = Port()
    with pytest.raises(BatchStopped, match='^restart_target_mismatch$'):
        prepare_restart(request(keep), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert not port.calls and journal.path.read_bytes() == before
    assert not list((journal.directory / 'history').glob('*-transactions.jsonl'))


@pytest.mark.parametrize('keep', [False, True])
def test_device_change_blocks_keep_old_but_fresh_start_reconciles_same_account(tmp_path, keep):
    old_binding = Binding(123, 'old-device')
    journal = Journal(tmp_path)
    pending(journal, binding=old_binding.payload())
    before = journal.path.read_bytes()
    port = Port()
    if keep:
        with pytest.raises(BatchStopped, match='^restart_target_mismatch$'):
            prepare_restart(request(True), port, journal, StopSignal(io.StringIO()), lambda _: None)
        assert not port.calls and journal.path.read_bytes() == before
        return
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert [call[0] for call in port.calls] == ['top', 'retire', 'top']
    rows = journal.events()
    assert rows[0]['binding'] == old_binding.payload()
    assert rows[-1]['state'] == 'historical_unknown'
    assert rows[-1]['binding'] == old_binding.payload()
    assert rows[-1]['evidence']['binding'] == port.binding.payload()
    assert rows[-1]['evidence']['session_reestablished'] is True


@pytest.mark.parametrize('unknown', ['normal_retire', 'startup_retire'])
def test_device_change_reconciles_same_active_run_under_new_session(tmp_path, unknown):
    old_binding = Binding(123, 'old-device')
    new_binding = Binding(123, 'new-device')
    journal = Journal(tmp_path)
    recovery = Journal(tmp_path / 'restart')
    if unknown == 'normal_retire':
        original = pending(journal, 'retire', binding=old_binding.payload())
    else:
        original = pending(journal, 'opening_invite', binding=old_binding.payload())
        pending(recovery, 'restart_retire', binding=old_binding.payload())
    port = Port()
    port.binding = new_binding
    prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert [call[0] for call in port.calls] == ['top', 'retire', 'top']
    assert sum(call[0] == 'retire' for call in port.calls) == 1
    assert journal.events()[0] == original
    history = journal.events()[-1]
    assert history['state'] == 'historical_unknown'
    assert history['binding'] == old_binding.payload()
    assert history['evidence']['binding'] == new_binding.payload()
    assert history['evidence']['session_reestablished'] is True
    if unknown == 'startup_retire':
        rows = recovery.events()
        assert [row['state'] for row in rows] == [
            'in_flight', 'historical_unknown', 'in_flight', 'settled']
        assert rows[1]['resolution'] == 'session_reestablished'
        assert rows[1]['binding'] == old_binding.payload()
        assert rows[1]['evidence']['binding'] == new_binding.payload()
    else:
        assert [row['state'] for row in recovery.events()] == ['in_flight', 'settled']


@pytest.mark.parametrize('mutation', ['active', 'source', 'frame', 'binding', 'intent', 'result_known', 'replay'])
def test_closed_run_history_requires_idle_proof_and_unchanged_original(tmp_path, mutation):
    journal = Journal(tmp_path)
    pending(journal)
    prepare_restart(request(), Port(0), journal, StopSignal(io.StringIO()), lambda _: None)
    rows = journal.events()
    event = rows[-1]
    if mutation == 'active': event['evidence']['enter_id'] = 169
    if mutation == 'source': event['evidence']['source'] = 'settings'
    if mutation == 'frame': event['evidence']['frame'] = 0
    if mutation == 'binding': event['evidence']['binding']['account_id'] = 124
    if mutation == 'intent': event['enter_id'] = 170
    if mutation == 'result_known': event['original_result_unknown'] = False
    if mutation == 'replay': event['replay_forbidden'] = False
    import json
    journal.path.write_text('\n'.join(json.dumps(row) for row in rows) + '\n', encoding='utf-8')
    with pytest.raises(ValueError, match='Journal sequence invalid'):
        journal.events()


@pytest.mark.parametrize('mutation', ['account', 'source', 'frame', 'target', 'session',
                                      'result_known', 'replay', 'binding'])
def test_superseded_history_requires_same_account_active_top_and_session_flag(
        tmp_path, mutation):
    journal = Journal(tmp_path)
    recovery = Journal(tmp_path / 'restart')
    pending(recovery, 'restart_retire')
    prepare_restart(request(), Port(enter=169), journal, StopSignal(io.StringIO()),
        lambda _: None)
    rows = recovery.events()
    assert rows[1]['resolution'] == 'session_reestablished'
    event = rows[1]
    if mutation == 'account': event['evidence']['binding']['account_id'] = 124
    if mutation == 'source': event['evidence']['source'] = 'settings'
    if mutation == 'frame': event['evidence']['frame'] = 0
    if mutation == 'target': event['evidence']['enter_id'] = 0
    if mutation == 'session': event['evidence']['session_reestablished'] = False
    if mutation == 'result_known': event['original_result_unknown'] = False
    if mutation == 'replay': event['replay_forbidden'] = False
    if mutation == 'binding': event['evidence']['binding']['device_id'] = ''
    import json
    recovery.path.write_text('\n'.join(json.dumps(row) for row in rows) + '\n',
        encoding='utf-8')
    with pytest.raises(ValueError, match='Journal sequence invalid'):
        recovery.events()


@pytest.mark.parametrize('keep', [None, False, True, 0, 1, 'true'])
def test_owned_request_policy_defaults_off_and_accepts_only_boolean(tmp_path, keep):
    adb = tmp_path / 'adb.exe'
    adb.write_bytes(b'synthetic; never execute')
    value = dict(version=1, settings=request().settings.payload(), account_id=123,
        connection=dict(adb_path=str(adb), serial='127.0.0.1:65530'),
        credentials=dict(username='synthetic-user', password='synthetic-password'))
    if keep is not None: value['keep_old_run'] = keep
    if keep is None or type(keep) is bool:
        parsed = parse_request(value)
        assert parsed.keep_old_run is False
        assert parsed.settings.payload() == request().settings.payload()
    else:
        with pytest.raises(ConfigurationError): parse_request(value)


def test_stop_before_recovery_does_not_query_or_send(tmp_path):
    port = Port()
    stop = StopSignal(io.StringIO())
    stop.request()
    with pytest.raises(BatchStopped, match='^stopped$'):
        prepare_restart(request(), port, Journal(tmp_path), stop, lambda _: None)
    assert not port.calls


@pytest.mark.parametrize('keep', [False, True])
@pytest.mark.parametrize('damaged', ['journal', 'recovery'])
def test_malformed_history_stops_and_preserves_original_records(tmp_path, keep, damaged):
    journal = Journal(tmp_path)
    target = journal if damaged == 'journal' else Journal(tmp_path / 'restart')
    target.directory.mkdir(parents=True, exist_ok=True)
    target.path.write_bytes(b'{partial-original-record')
    port = Port()
    with pytest.raises(BatchStopped, match='^restart_records_invalid$'):
        prepare_restart(request(keep), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert target.path.read_bytes() == b'{partial-original-record' and not port.calls
    assert not list((target.directory / 'history').glob('*-transactions.jsonl'))


def test_unexpected_recovery_operation_stops_and_preserves_original_records(tmp_path):
    journal = Journal(tmp_path)
    recovery = Journal(tmp_path / 'restart')
    pending(recovery, 'purchase')
    before = recovery.path.read_bytes()
    port = Port()
    with pytest.raises(BatchStopped, match='^restart_records_invalid$'):
        prepare_restart(request(), port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert recovery.path.read_bytes() == before and not port.calls


@pytest.mark.parametrize('changed', [False, True])
def test_owner_reuses_locked_history_after_restart_and_rechecks_changes(tmp_path, monkeypatch, changed):
    from pathlib import Path
    from test_labyrinth_owned_startup import runtime
    from pcr_maa.labyrinth.acquisition import ProtocolAcquisitionPort

    owner, _, _ = runtime(tmp_path, monkeypatch)
    del owner._prepare_restart, owner._run_batch
    journal = Journal(tmp_path / '.runtime/labyrinth-work/ledger')
    original = pending(journal, binding=Binding(123, '127.0.0.1:65530').payload())
    reads = []
    read_bytes = Path.read_bytes

    def count(path):
        if path == journal.path:
            reads.append(path)
        return read_bytes(path)

    def stop_before_enter(batch, guild_id):
        assert batch.journal.last_event()['state'] == 'historical_unknown'
        raise BatchStopped('stopped')

    def handoff(binding, main):
        # Only the main lock spans the handoff. The separate RETIRE lock is free.
        with Journal(main.directory / 'restart').locked(), pytest.raises(OSError), journal.locked():
            pytest.fail('competing owner took the main lock')
        if changed:
            with main.path.open('ab') as stream:
                stream.write(b'{"state":"in_flight"}\n')
        return run_batch(binding, main)

    run_batch = owner._run_batch
    owner._run_batch = handoff
    monkeypatch.setattr(Path, 'read_bytes', count)
    monkeypatch.setattr(ProtocolAcquisitionPort, 'top', lambda port: port.stamp(enter_id=0, fresh_start=True))
    monkeypatch.setattr(Batch, 'acquire', stop_before_enter)
    assert owner.run()['outcome'] == ('adapter_failed' if changed else 'stopped')
    assert reads == [journal.path]
    with journal.locked():
        rows = journal.events()
    assert rows[0] == original and rows[1]['state'] == 'historical_unknown'
    assert len(rows) == (3 if changed else 2)


@pytest.mark.parametrize('keep', [False, True])
def test_real_owned_start_reaches_restart_check_instead_of_early_unknown_block(tmp_path, monkeypatch, keep):
    from test_labyrinth_owned_startup import runtime
    from pcr_maa.labyrinth import acquisition
    from pcr_maa.labyrinth.owned_runtime import OwnedRuntime
    owned, events, calls = runtime(tmp_path, monkeypatch)
    owned.request.keep_old_run = keep
    journal = Journal(tmp_path / '.runtime/labyrinth-work/ledger')
    original = pending(journal, binding=Binding(123, '127.0.0.1:65530').payload())
    ports = []
    class RuntimePort(Port):
        def __init__(self, client, game, binding, **kwargs):
            super().__init__()
            self.client, self.binding = client, binding
            ports.append(self)
        def close(self): self.client.close()
    monkeypatch.setattr(acquisition, 'ProtocolAcquisitionPort', RuntimePort)
    owned._prepare_restart = lambda journal: OwnedRuntime._prepare_restart(owned, journal)
    result = owned.run()
    assert result['outcome'] == ('kept_run_unknown' if keep else 'stopped')
    assert calls.index('authenticate') > calls.index('client')
    assert journal.events()[0] == original
    if keep:
        assert journal.events()[-1]['state'] == 'in_flight'
        assert 'batch' not in calls and ports[0].calls == [('top', 169)]
    else:
        assert journal.events()[-1]['state'] == 'historical_unknown'
        assert calls.index('batch') > calls.index('authenticate')
        assert [call[0] for call in ports[0].calls] == ['top', 'retire', 'top']
    assert owned.request.username == owned.request.password == ''


@pytest.mark.parametrize('unknown', ['normal_retire', 'startup_retire'])
@pytest.mark.parametrize('second,expected', [
    (170, 'restart_state_changed'), (0, 'stopped'),
])
def test_lost_retire_stops_on_changed_or_idle_after_relogin(
        tmp_path, monkeypatch, unknown, second, expected):
    from test_labyrinth_owned_startup import runtime
    from pcr_maa.labyrinth import acquisition
    from pcr_maa.labyrinth.owned_runtime import OwnedRuntime
    from pcr_maa.labyrinth.protocol import ProtocolFailure
    owned, events, calls = runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(OwnedRuntime, '_RETRY_WAIT_SECONDS', 0)
    journal = Journal(tmp_path / '.runtime/labyrinth-work/ledger')
    journal.directory.mkdir(parents=True, exist_ok=True)
    binding = Binding(123, '127.0.0.1:65530')
    original = pending(journal, 'retire' if unknown == 'normal_retire' else 'opening_invite',
        binding=binding.payload())
    targets = iter((169, second))
    ports = []

    class RuntimePort(Port):
        def __init__(self, client, game, binding, **kwargs):
            super().__init__(enter=next(targets))
            self.client, self.binding = client, binding
            ports.append(self)
        def retire(self, enter, oid):
            self.calls.append(('retire', enter, oid))
            raise ProtocolFailure('network_failed')
        def close(self): self.client.close()

    monkeypatch.setattr(acquisition, 'ProtocolAcquisitionPort', RuntimePort)
    owned._prepare_restart = lambda journal: OwnedRuntime._prepare_restart(owned, journal)
    assert owned.run() == dict(outcome=expected, batch_complete=False)
    assert len(ports) == 2 and calls.count('authenticate') == 2
    assert [value['stage'] for value in events].count('retrying') == 1
    assert [call[:2] for port in ports for call in port.calls] == [
        ('top', 169), ('retire', 169), ('top', second)]
    rows = Journal(journal.directory / 'restart').events()
    assert rows[0]['operation_id'] == ports[0].calls[1][2]
    assert journal.events()[0] == original
    if expected == 'restart_state_changed':
        assert 'batch' not in calls
        assert journal.events() == [original]
        assert [row['state'] for row in rows] == ['in_flight']
    else:
        assert calls.count('batch') == 1
        assert journal.events()[-1]['state'] == 'historical_unknown'
        assert [row['state'] for row in rows] == ['in_flight', 'historical_unknown']
        assert rows[1]['original_result_unknown'] and rows[1]['replay_forbidden']


@pytest.mark.parametrize('unknown', ['normal_retire', 'startup_retire'])
@pytest.mark.parametrize('failure', ['network_failed', 'network_or_protocol_failed'])
@pytest.mark.parametrize('configured_limit', [2, 3, 100])
def test_lost_retire_never_posts_again_on_automatic_retry(
        tmp_path, monkeypatch, unknown, failure, configured_limit):
    from test_labyrinth_owned_startup import runtime
    from pcr_maa.labyrinth import acquisition
    from pcr_maa.labyrinth.owned_runtime import OwnedRuntime
    owned, events, calls = runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(OwnedRuntime, '_RETRY_WAIT_SECONDS', 0)
    owned.request.settings = replace(owned.request.settings, max_attempts=configured_limit)
    journal = Journal(tmp_path / '.runtime/labyrinth-work/ledger')
    journal.directory.mkdir(parents=True, exist_ok=True)
    binding = Binding(123, '127.0.0.1:65530')
    original = pending(journal, 'retire' if unknown == 'normal_retire' else 'opening_invite',
        binding=binding.payload())
    ports = []
    retire_attempts = []

    class RuntimePort(Port):
        def __init__(self, client, game, binding, **kwargs):
            super().__init__(enter=169)
            self.client, self.binding = client, binding
            ports.append(self)
        def retire(self, enter, oid):
            self.calls.append(('retire', enter, oid))
            retire_attempts.append(oid)
            raise ProtocolFailure(failure)
        def close(self): self.client.close()

    monkeypatch.setattr(acquisition, 'ProtocolAcquisitionPort', RuntimePort)
    owned._prepare_restart = lambda journal: OwnedRuntime._prepare_restart(owned, journal)
    assert owned.run() == dict(outcome='restart_state_changed', batch_complete=False)
    assert len(ports) == calls.count('authenticate') == 2
    assert [value['stage'] for value in events].count('retrying') == 1
    assert [call[:2] for port in ports for call in port.calls] == [('top', 169), ('retire', 169), ('top', 169)]
    rows = Journal(journal.directory / 'restart').events()
    assert len(rows) == len(retire_attempts) == 1 and rows[0]['state'] == 'in_flight'
    assert rows[0]['operation_id'] == retire_attempts[0]
    assert 'batch' not in calls and journal.events() == [original]


def test_lost_top_after_retire_ack_stops_on_conflict(tmp_path):
    class LostTop(Port):
        def top(self):
            if self.enter == 0:
                raise ProtocolFailure('network_failed')
            return super().top()

    target = RestartTarget()
    journal = Journal(tmp_path)
    recovery = Journal(tmp_path / 'restart')
    first = LostTop()
    with pytest.raises(ProtocolFailure, match='^network_failed$'):
        prepare_restart(request(), first, journal, StopSignal(io.StringIO()),
            lambda _: None, retry_target=target)
    assert [call[:2] for call in first.calls] == [('top', 169), ('retire', 169)]
    assert recovery.events()[-1]['state'] == 'settled'
    acknowledged = recovery.events()
    retry = Port(enter=169)
    with pytest.raises(BatchStopped, match='restart_state_changed'):
        prepare_restart(request(), retry, journal, StopSignal(io.StringIO()),
            lambda _: None, retry_target=target)
    assert retry.calls == [('top', 169)] and recovery.events() == acknowledged


def test_lost_top_after_ack_reconciles_only_once(tmp_path, monkeypatch):
    from test_labyrinth_owned_startup import runtime
    from pcr_maa.labyrinth import acquisition
    from pcr_maa.labyrinth.owned_runtime import OwnedRuntime
    owned, events, calls = runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(OwnedRuntime, '_RETRY_WAIT_SECONDS', 0)
    journal = Journal(tmp_path / '.runtime/labyrinth-work/ledger')
    journal.directory.mkdir(parents=True, exist_ok=True)
    binding = Binding(123, '127.0.0.1:65530')
    original = pending(journal, 'opening_invite', binding=binding.payload())
    ports = []

    class RuntimePort(Port):
        def __init__(self, client, game, binding, **kwargs):
            super().__init__(enter=169)
            self.client, self.binding = client, binding
            ports.append(self)
        def top(self):
            if len(ports) == 1 and self.enter == 0:
                raise ProtocolFailure('network_failed')
            return super().top()
        def retire(self, enter, oid):
            self.calls.append(('retire', enter, oid))
            self.enter = 0
            return self.stamp(enter_id=enter, operation_id=oid, retired=True)
        def close(self): self.client.close()

    monkeypatch.setattr(acquisition, 'ProtocolAcquisitionPort', RuntimePort)
    owned._prepare_restart = lambda journal: OwnedRuntime._prepare_restart(owned, journal)
    assert owned.run() == dict(outcome='restart_state_changed', batch_complete=False)
    assert len(ports) == 2 and calls.count('authenticate') == 2
    assert 'batch' not in calls
    assert [value['stage'] for value in events].count('retrying') == 1
    assert [call[:2] for port in ports for call in port.calls] == [
        ('top', 169), ('retire', 169), ('top', 169)]
    rows = Journal(journal.directory / 'restart').events()
    assert [row['state'] for row in rows] == ['in_flight', 'settled']
    assert journal.events() == [original]


def test_player_new_start_may_retire_a_run_preserved_by_retry_stop(tmp_path):
    journal = Journal(tmp_path)
    recovery = Journal(tmp_path / 'restart')
    original = pending(journal, 'opening_invite', enter_id=169)
    target = RestartTarget()
    first = Port(failure='transient_lost_after')
    with pytest.raises(ProtocolFailure, match='^network_failed$'):
        prepare_restart(request(), first, journal, StopSignal(io.StringIO()),
            lambda _: None, retry_target=target)
    assert target.enter_id == 169
    assert [call[0] for call in first.calls] == ['top', 'retire']
    assert recovery.events()[-1]['state'] == 'in_flight'
    # A new login inside the same Start sees another active run and must stop
    # without changing either ledger or retiring it.
    retry = Port(enter=170)
    before = (journal.path.read_bytes(), recovery.path.read_bytes())
    with pytest.raises(BatchStopped, match='^restart_state_changed$'):
        prepare_restart(request(), retry, journal, StopSignal(io.StringIO()),
            lambda _: None, retry_target=target)
    assert retry.calls == [('top', 170)]
    assert (journal.path.read_bytes(), recovery.path.read_bytes()) == before
    # The player clicks Start again: this is a new Start with no pinned run,
    # so it may retire the server's current run 170 after checking TOP.
    manual = Port(enter=170)
    prepare_restart(request(), manual, journal, StopSignal(io.StringIO()), lambda _: None)
    assert [call[0] for call in manual.calls] == ['top', 'retire', 'top']
    assert [call[1] for call in manual.calls if call[0] == 'retire'] == [170]
    assert journal.events()[0] == original
    assert journal.events()[-1]['state'] == 'historical_unknown'
    assert [row['state'] for row in recovery.events()] == [
        'in_flight', 'historical_unknown', 'in_flight', 'settled']


def test_retry_target_does_not_adopt_a_new_run_after_an_idle_first_top(tmp_path):
    journal = Journal(tmp_path)
    target = RestartTarget()
    prepare_restart(request(), Port(enter=0), journal, StopSignal(io.StringIO()),
        lambda _: None, retry_target=target)
    assert target.enter_id == 0
    retry = Port(enter=170)
    with pytest.raises(BatchStopped, match='^restart_state_changed$'):
        prepare_restart(request(), retry, journal, StopSignal(io.StringIO()),
            lambda _: None, retry_target=target)
    assert retry.calls == [('top', 170)]
    assert not journal.events()
    assert not Journal(tmp_path / 'restart').events()


@pytest.mark.parametrize('unknown', ['normal_retire', 'startup_retire'])
def test_owned_start_device_change_reconciles_same_account_ledger(
        tmp_path, monkeypatch, unknown):
    from test_labyrinth_owned_startup import runtime
    from pcr_maa.labyrinth import acquisition
    from pcr_maa.labyrinth.owned_runtime import OwnedRuntime
    owned, events, calls = runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(OwnedRuntime, '_RETRY_WAIT_SECONDS', 0)
    journal = Journal(tmp_path / '.runtime/labyrinth-work/ledger')
    journal.directory.mkdir(parents=True, exist_ok=True)
    old_binding = Binding(123, '127.0.0.1:65530')
    new_binding = Binding(123, '127.0.0.1:65531')
    owned.request.connection['serial'] = '127.0.0.1:65531'
    recovery = Journal(journal.directory / 'restart')
    if unknown == 'normal_retire':
        original = pending(journal, 'retire', binding=old_binding.payload())
    else:
        original = pending(journal, 'opening_invite', binding=old_binding.payload())
        pending(recovery, 'restart_retire', binding=old_binding.payload())
    ports = []

    class RuntimePort(Port):
        def __init__(self, client, game, binding, **kwargs):
            super().__init__()
            self.client, self.binding = client, binding
            ports.append(self)
        def close(self): self.client.close()

    monkeypatch.setattr(acquisition, 'ProtocolAcquisitionPort', RuntimePort)
    owned._prepare_restart = lambda journal: OwnedRuntime._prepare_restart(owned, journal)
    assert owned.run() == dict(outcome='stopped', batch_complete=False)
    assert len(ports) == 1 and calls.count('authenticate') == 1
    assert calls.count('batch') == 1
    assert [value['stage'] for value in events].count('retrying') == 0
    assert [call[0] for call in ports[0].calls] == ['top', 'retire', 'top']
    assert journal.events()[0] == original
    history = journal.events()[-1]
    assert history['state'] == 'historical_unknown'
    assert history['binding'] == old_binding.payload()
    assert history['evidence']['binding'] == new_binding.payload()
    assert history['evidence']['session_reestablished'] is True
    if unknown == 'startup_retire':
        rows = recovery.events()
        assert [row['state'] for row in rows] == [
            'in_flight', 'historical_unknown', 'in_flight', 'settled']
        assert rows[1]['resolution'] == 'session_reestablished'
        assert rows[1]['binding'] == old_binding.payload()
        assert rows[1]['evidence']['binding'] == new_binding.payload()
    else:
        assert [row['state'] for row in recovery.events()] == ['in_flight', 'settled']


def test_startup_reconciliation_requires_credited_ticket_even_if_idle():
    target = RestartTarget()
    active = dict(enter_id=123, passports=18)
    target.observe(active)
    target.retiring(active)
    for balance in (None, 18, 20):
        with pytest.raises(BatchStopped, match='passport_unverified'):
            target.observe(dict(enter_id=0, passports=balance))
    target.observe(dict(enter_id=0, passports=19))
