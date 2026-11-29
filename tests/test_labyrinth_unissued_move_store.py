"""Recover a declined native dispatch without advancing the occupied platform."""
from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_move_resume import unissued_move_receipt, validate_unissued_move_home
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore


BINDING = dict(server='cn-bilibili', device='isolated', account_id=123)
SETTINGS = dict(goals=[dict(guild_id=5, clears=1)])


def map_view(read_id, frame):
    choices = [1, 2, 3]
    nodes = [dict(id=0, block_id=30001, box=[565, 262, 149, 166], kind=None, active=False)]
    for target, y in zip(choices, (83, 258, 433)):
        nodes.append(dict(id=target, block_id=30001+target, box=[914, y, 150, 187], kind='normal', active=True))
    graph = dict(nodes=nodes, edges=[[0, target] for target in choices], region=3, current=0, block_id=30001,
                 frame_sha256=frame, actor_template='labyrista', survey=dict(start=0, frame_sha256=frame),
                 rails=dict(frame_sha256=frame, pairs=[dict(source=0, target=target, state='connected',
                            evidence='bright_ribbon') for target in choices]))
    return dict(scene='map', handler='map', map=graph, frame=frame, map_read_id=read_id,
                choices=choices, region=3, gold=6380, unit_count=17, relic_count=4)


@pytest.fixture
def recovery(tmp_path):
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    before = map_view(354, 'a' * 64)
    grant = dict(operation_id='opening', guild_id=5, difficulty=3, run_active=True,
                 home_tickets=42, home_frame='1' * 64, map_frame='2' * 64)
    transfer = dict(operation_id='exit-2', run_id=store.run_id, guild_id=5, from_region=2, to_region=3,
                    home_tickets=42, gold=6380, unit_count=17, relic_count=4, map_anchor=before['map'],
                    registration='automatic_area_start', frames=['3'*64, '4'*64], map_reads=[256,305])
    store.update(dict(run_id=store.run_id, region=3, actual_guild_id=5, target_guild_id=5, actual_difficulty=3,
                      opening_grant_receipt=grant, area_transfer_receipt=transfer, map_anchor=before['map'],
                      entry_tickets=43, gold=6380, owned_unit_ids=list(range(100, 117)), owned_relic_ids=[20,21,22,23],
                      last_after=map_view(305, '4'*64)))
    operation_id = store.begin(dict(type='move', target=1, kind='normal'), before)
    entry = 'LabyScreenMapMoveOnce'
    native = dict(source='native_task_events', entry=entry, task_id=363, node_id=491, recognition_id=599,
                  started=True, finished=True, failed=True, recognition_failed=True, action_started=False,
                  complete=True, non_input_actions=[])
    trace = dict(reason='native_input_not_sent', entry=entry, run_id=store.run_id, operation_id=operation_id,
                 binding=BINDING, gui_run='gui', owner_run='owner', sdk_sha256='c' * 64,
                 target=1, target_kind='normal', source_block_id=30001, target_block_id=30002,
                 source_frame=before['frame'], map_read_id=354, region=3, task_id=363, node_id=491,
                 recognition_id=599, native_evidence=native)
    home = dict(scene='labyrinth_home', handler='entry', run_active=True, ticket_count=42, frame='b' * 64)
    reopened = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    # Static pixels can agree between distinct, completed native observations.
    return reopened, dict(progress=reopened.state, pending=reopened.pending, home=home,
                          first=map_view(10, 'd'*64), second=map_view(20, 'd'*64),
                          saved_binding=BINDING.copy(), current_binding=BINDING.copy(), native_trace=trace)


def test_reopened_store_archives_zero_input_without_advancing_any_state(recovery):
    store, inputs = recovery
    old = json.loads(store.path.read_bytes())
    receipt = unissued_move_receipt(**inputs)
    assert [v['map_read_id'] for v in receipt['readings']] == [10, 20]
    store.settle_unissued_move(receipt)
    fresh = json.loads(store.path.read_bytes())
    assert fresh['revision'] == old['revision'] + 1 and fresh['pending'] is None
    assert fresh['state'] == old['state'] and fresh['completed'] == old['completed']
    assert fresh['guard_miss_receipts'][old['pending']['id']] == dict(original=old['pending'], evidence=receipt)
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        store.settle_unissued_move(receipt)


def test_old_area_transfer_cannot_authorize_return_from_home(recovery):
    _, inputs = recovery
    progress, pending, home = (inputs[key] for key in ('progress', 'pending', 'home'))
    assert validate_unissued_move_home(progress, pending, home)
    progress['area_transfer_receipt'].update(from_region=1, to_region=2)
    assert not validate_unissued_move_home(progress, pending, home)


@pytest.mark.parametrize('weak', ['first', 'second'])
def test_one_current_start_and_independent_corroboration_bind_the_same_cropped_branches(recovery, weak):
    store, inputs = recovery
    inputs[weak]['map']['survey']['start'] = None
    for node in inputs['first']['map']['nodes'][1:3]:
        node['box'][3] = 146
    proof = unissued_move_receipt(**inputs)
    assert [reading['start_observed'] for reading in proof['readings']] == [weak != 'first', weak != 'second']
    store.settle_unissued_move(proof)
    assert not store.pending


@pytest.mark.parametrize('path,value', [
    (('first','map','survey','start'), None), (('second','map','survey','start'), 2),
    (('second','map','survey','frame_sha256'), '0'*64), (('second','map','survey','end'), 0),
    (('progress','area_transfer_receipt','frames',1), 'e'*64),
    (('progress','last_after','map','survey','start'), None),
    (('progress','last_after','map','actor_template'), 'pecorine'),
    (('second','map','nodes',1,'box'), [914,83,150,147]),
    (('second','map','nodes',1,'box'), [914,83,149,146]),
    (('second','map','nodes',1,'box'), [914,92,150,146]),
    (('second','map','rails','pairs',1,'state'), 'unknown'),
    (('second','map','nodes',1,'kind'), 'event'),
])
def test_a_weak_survey_needs_an_independent_strong_start_and_exact_active_template(recovery, path, value):
    store, inputs = recovery
    before = store.path.read_bytes()
    inputs['second']['map']['survey']['start'] = None
    row = inputs
    for key in path[:-1]:
        row = row[key]
    row[path[-1]] = value
    assert unissued_move_receipt(**inputs) is None
    assert store.path.read_bytes() == before


@pytest.mark.parametrize('path,value', [
    (('second','map_read_id'), 10), (('second','map','actor_template'), 'saren'),
    (('second','map','survey','start'), 2), (('first','gold'), 6381),
    (('second','map','rails','pairs',1,'state'), 'unknown'),
    (('second','map','nodes',1,'box'), [930,83,150,187]),
    (('second','choices'), [1, 2]), (('progress','owned_unit_ids'), [1]),
    (('progress','map_anchor','region'), 2), (('current_binding','account_id'),124),
    (('home','ticket_count'),41), (('home','run_active'), False),
    (('native_trace','source_frame'), '0'*64), (('native_trace','map_read_id'),353),
    (('native_trace','target_block_id'),30003), (('native_trace','native_evidence','action_started'),True),
    (('native_trace','native_evidence','node_id'),490), (('native_trace','operation_id'),'other'),
])
def test_conflicting_trace_or_observations_preserve_original_intent(recovery, path, value):
    store, inputs = recovery
    evidence = unissued_move_receipt(**inputs)
    assert evidence is not None
    rejected = deepcopy(inputs)
    row = rejected
    for key in path[:-1]:
        row = row[key]
    row[path[-1]] = value
    assert unissued_move_receipt(**rejected) is None
    before = store.path.read_bytes()
    evidence['native_trace']['native_evidence']['action_started'] = True
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        store.settle_unissued_move(evidence)
    assert store.path.read_bytes() == before
