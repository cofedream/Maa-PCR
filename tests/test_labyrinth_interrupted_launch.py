"""An acknowledged launch with no client page inputs can be rechecked, not replayed."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth.acquisition import ProtocolAcquisitionPort
from pcr_maa.labyrinth.batch import Batch, BatchStopped, Binding
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.launch_command import launch_command
from pcr_maa.labyrinth.records import RunRecord
from pcr_maa.labyrinth.restart import prepare_restart
from pcr_maa.labyrinth.servers import get_server
from pcr_maa.labyrinth.snapshots import OpeningSnapshot
from pcr_maa.preset_execution import Journal
from test_labyrinth import map_nodes


BINDING = Binding(123, 'synthetic')
SERVER = get_server('cn-bilibili')
PLAN = Settings((Goal(1, 1),), difficulty=1)
TOP = dict(enter_id=175, guild_id=1, difficulty=1)
COMPONENT = SERVER.package + '/.MainActivity'


def prior(folder, change=None):
    journal = Journal(folder)
    record = RunRecord(folder, 'f'*32, BINDING)
    counts = {1:0}
    record.append('started', settings=PLAN.payload())
    frames = [dict(file='owned_runtime.py', function='_bind_launched_client', line=33)]
    record.append('adapter_error', error_type='BatchStopped', frames=[] if change=='stack' else frames)
    record.append('finished', outcome='stopped' if change=='outcome' else 'screen_display_focus_unknown',
                  completed=counts, batch_complete=False)
    record.checkpoint(PLAN.payload(), 'finished', counts, counts)
    rows = []
    for i, op in enumerate(('enter','client_stop_after_protocol','client_start_after_protocol')):
        oid = 'abc'[i]*32
        intent = dict(operation=op, operation_id=oid, binding=BINDING.payload())
        proof = dict(verified=True, frame=i+1, operation_id=oid, binding=BINDING.payload())
        if i == 0:
            intent.update(guild_id=1, difficulty=1)
            proof.update(**TOP, source='protocol')
        else:
            more = dict(source='maa', enter_id=175, protocol_enter_id=175,
                        package=SERVER.package, component=COMPONENT, creation_operation_id='a'*32)
            intent.update(more)
            name = 'LabyGamePort'+('Stop' if i==1 else 'Start')+'ClientOnce'
            raw = (dict(package=SERVER.package) if i==1
                   else dict(cmd=launch_command(COMPONENT), output='Status: ok\nComplete'))
            action = dict(name=name, success=True, raw=raw)
            native = dict(task_id=i, tasker_inited=True, native_ok=True,
                          nodes=[dict(completed=True, name=name, action=action)])
            proof.update(more, client_ready_verified=False, native=native, input_native=native)
            proof['stop_app_action_verified' if i==1 else 'start_app_action_verified'] = True
        rows.extend([dict(intent,state='in_flight'),dict(intent,state='settled',result=proof)])
    if change == 'mismatch':
        rows[1]['result']['enter_id'] = 174
    if change == 'same_id':
        for x in rows[-2:]:
            x['operation_id'] = 'b'*32
        rows[-1]['result']['operation_id'] = 'b'*32
    if change == 'no_stop':
        rows[3]['result']['stop_app_action_verified'] = False
    if change == 'lost_start':
        rows[5]['result']['native']['nodes'][0]['action']['raw']['output'] = 'Status: ok\nError: failed'
    if change == 'wrong_link':
        rows[5]['result']['creation_operation_id'] = '9'*32
    if change == 'wrong_account':
        rows[1]['result']['binding'] = Binding(124,'synthetic').payload()
    if change == 'later':
        more = dict(operation='opening_select', operation_id='d'*32, binding=BINDING.payload(), enter_id=175)
        rows.extend([dict(more,state='in_flight'),dict(more,state='settled',result={})])
    if change == 'pending':
        rows.pop()
    with journal.locked():
        for row in rows:
            journal.append(row)
    return journal


class Client:
    phase = 'protocol'
    logged_in = True
    auth = NS(viewer_id=BINDING.account_id)

    def __init__(self, change=None):
        self.calls = []
        self.session_generation = object()
        self.active = TOP.copy()
        self.data = dict(guild_id=1, block_id=101, map_list=[node.payload() for node in map_nodes()],
                         unit_list=[], deck_list=[])
        self.change = change
        if change == 'advanced':
            self.data['block_id'] = 102
        if change == 'joined':
            self.data['unit_list'] = [1]
        if change == 'team':
            self.data['deck_list'] = [1]
        if change == 'missing':
            del self.data['deck_list']

    async def top(self):
        self.calls.append('top')
        return dict(self.active)

    async def resume(self, enter_id):
        self.calls.append('resume')
        assert enter_id == 175
        if self.change == 'changed':
            self.active['enter_id'] = 176
        if self.change == 'generation':
            self.session_generation = object()
        return self.data

    def close(self):
        self.phase = 'closed'


def prepare(folder, change=None):
    journal = prior(folder, change)
    client = Client(change)
    port = ProtocolAcquisitionPort(client, NS(server=SERVER), BINDING)
    request = NS(settings=Settings((Goal(1, 2),), difficulty=1) if change=='settings' else PLAN, server=SERVER.server_id, keep_old_run=True)
    prepare_restart(request, port, journal, lambda: False, lambda _:pytest.fail('no retirement'))
    return client, port, journal


def observe(port):
    return port.observe_existing_opening(1, 1, 'e'*32)


def test_interrupted_client_requires_original_ack_and_new_observed_receipt(tmp_path):
    client, port, journal = prepare(tmp_path)
    try:
        original = journal.path.read_bytes()
        batch = Batch(PLAN,port,journal,BINDING,keep_old_run=True)
        with journal.locked():
            initial = batch.observation(port.top())
            assert initial['enter_id'] == 175
            receipt = observe(port)
            assert receipt and receipt['protocol_current_block_id'] == 101
            assert receipt['opening_origin']=='observed_existing' and receipt['previous_launch_id']=='c'*32
            assert receipt['previous_creation_id']=='a'*32 and receipt['operation_id']=='e'*32
            row = batch.transaction('existing_opening', TOP, lambda _:receipt, operation_id='e'*32)
            snapshot = port.require_opening_snapshot(row)
            assert snapshot.protocol_current_block_id == snapshot.initial_start_block_id == 101
            assert port.require_created_opening(snapshot,batch=batch) is snapshot
            assert client.calls == ['top','top','top','resume','top']
            assert journal.path.read_bytes().startswith(original)
            assert [x['operation'] for x in journal.events()[6:]] == ['existing_opening']*2
            assert not port._creation_acks
    finally:
        port.close()


@pytest.mark.parametrize('reason', ['mismatch','same_id','no_stop','lost_start','wrong_link','wrong_account',
                                    'later','outcome','stack','settings','advanced','joined','team','missing'])
def test_ambiguous_or_progressed_opening_is_never_taken_over(tmp_path, reason):
    client, port, journal = prepare(tmp_path,reason)
    try:
        before = journal.path.read_bytes()
        assert observe(port) is None
        assert not port.creations and journal.path.read_bytes()==before
        assert set(client.calls) <= {'top','resume'}
    finally:
        port.close()


def test_lost_launch_ack_keeps_existing_unknown_block(tmp_path):
    with pytest.raises(BatchStopped, match='kept_run_unknown'):
        prepare(tmp_path,'pending')


@pytest.mark.parametrize('change', ['changed','generation','disappeared','account'])
def test_fresh_binding_must_match_prior_run_at_each_read(tmp_path,change):
    client,port,journal = prepare(tmp_path,change)
    try:
        with pytest.raises(BatchStopped):
            if change in ('disappeared','account'):
                client.active['enter_id'] = 0 if change=='disappeared' else 23
                port.top()
            else:
                observe(port)
        assert not port.creations and len(journal.events())==6
    finally:
        port.close()


def test_existing_without_retained_launch_rejects_even_the_first_positive_cursor():
    client = Client()
    port = ProtocolAcquisitionPort(client,NS(server=SERVER),BINDING)
    try:
        with pytest.raises(ValueError,match='mid_run_not_supported'):
            OpeningSnapshot.read(123,175,TOP,client.data)
        assert observe(port) is None
    finally:
        port.close()


def test_intervening_journal_write_revokes_interrupted_launch(tmp_path):
    _, port, journal = prepare(tmp_path)
    try:
        with journal.locked():
            rows = journal.recent_events(6)
            rows[-1]['result']['native'].clear()
            assert journal.last_event()['result']['native']
            with pytest.raises(ValueError):
                journal.recent_events(0)
            journal.append(dict(state='in_flight', operation='opening_invite',
                                operation_id='9'*32, enter_id=175, binding=BINDING.payload()))
            with pytest.raises(BatchStopped, match='opening_changed'):
                observe(port)
            assert journal.last_event()['state']=='in_flight'
    finally:
        port.close()


def test_launch_cannot_be_reused_or_forged_into_a_created_opening(tmp_path):
    client, port, journal = prepare(tmp_path)
    try:
        assert observe(port)
        assert observe(port) is None
        assert not port._creation_acks
        snapshot = port.openings[175]
        port.creations[175]['previous_launch_id'] = '9'*32
        with pytest.raises(BatchStopped, match='opening_creation_unknown'):
            port.require_created_opening(snapshot)
    finally:
        port.close()
