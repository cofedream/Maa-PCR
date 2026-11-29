from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_inventory_resume import inventory_scan_receipt, validate_inventory_home
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore


BINDING = dict(server='cn-bilibili',device='isolated:5555',account_id=123)
SETTINGS = dict(goals=[dict(guild_id=5,clears=1)])


def map_view(read_id, frame):
    boxes = [(0,'ex',[215,261,150,171]), (1,'normal',[215,436,144,168]),
             (2,None,[565,262,149,166]), (3,'boss',[889,366,203,141])]
    facts = dict(region=3, gold=420, unit_count=25, relic_count=8)
    graph = dict(**facts, current=2, actor_template='labyrista', frame_sha256=frame,
                 nodes=[dict(id=i,kind=k,box=box) for i,k,box in boxes])
    return dict(**facts, scene='map', handler='map', map=graph, frame=frame, map_read_id=read_id)


@pytest.fixture
def recovery(tmp_path):
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    origin = map_view(317,'a'*64)
    settled = dict(scene='inventory_roles',handler='inventory',unit_count=25,region=3,frame='b'*64)
    panel = dict(settled, frame='c'*64, signature='d'*64, position_in_list=.677,
                 direction=None, steps=0, seen_ids=list(range(1001,1025)))
    store.update(dict(run_id=store.run_id, resume_map_inventory=True, region=3, gold=420,
                      map_anchor=origin['map'], last_before=origin, last_after=settled,
                      last_action=dict(type='inventory_roles_open',unit_count=25,region=3),
                      actual_guild_id=5,target_guild_id=5,actual_difficulty=3,entry_tickets=43,
                      known_unit_ids=[1001,1025],
                      opening_grant_receipt=dict(operation_id='opening',guild_id=5,difficulty=3,
                                    run_active=True,home_tickets=42,home_frame='e'*64,map_frame='f'*64)))
    store.begin(dict(type='inventory_roles_scroll', unit_count=25,region=3,direction='up',
                     steps=1, signature=panel['signature'],seen_ids=panel['seen_ids']),panel)
    home = dict(scene='labyrinth_home',handler='entry',run_active=True,ticket_count=42,frame='e'*64)
    return store,dict(state=store.state,pending=store.pending,home=home,previous=map_view(22,'1'*64),
                      seen=map_view(33,'2'*64),saved_binding=BINDING.copy(),current_binding=BINDING.copy())


def test_partial_roster_is_preserved_without_claiming_an_economic_action_or_full_roster(recovery):
    store, inputs = recovery
    evidence = inventory_scan_receipt(**inputs)
    assert evidence['seed']['seen_ids'] == inputs['pending']['before']['seen_ids']
    before = json.loads(store.path.read_bytes())
    stale = ScreenRunStore(store.directory, BINDING, SETTINGS)
    store.retire_inventory_scan(evidence)
    saved = json.loads(store.path.read_bytes())
    assert saved['revision'] == before['revision'] + 1 and saved['completed'] == before['completed']
    assert saved['inventory_scan_receipts'][evidence['operation_id']] == dict(original=before['pending'],evidence=evidence)
    assert saved['pending'] is None and saved['state']['inventory_role_seed'] == evidence['seed']
    assert saved['state']['known_unit_ids'] == list(range(1001,1026))
    for key in ('owned_unit_ids','owned_relic_ids','resume_map_inventory'):
        assert key not in saved['state']
    with pytest.raises(BatchStopped, match='changed'):
        stale.retire_inventory_scan(evidence)
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        store.retire_inventory_scan(evidence)


@pytest.mark.parametrize('path,value', [
    (('pending','action','type'),'confirm_buy'), (('pending','action','seen_ids'),[1101]),
    (('pending','before','direction'),'down'), (('pending','before','signature'),'bad'),
    (('state','last_action','type'),'shop_leave_confirm'), (('state','move_target'),{'kind':'shop'}),
    (('state','shop_balance_due'),{}), (('state','map_anchor','current'),0),
    (('home','ticket_count'),41), (('home','run_active'),False), (('current_binding','account_id'),222),
    (('seen','map_read_id'),22), (('seen','map','current'),0), (('seen','map','actor_template'),'saren'),
    (('seen','relic_count'),9), (('seen','unit_count'),24), (('previous','map','gold'),419),
])
def test_unmatched_inventory_and_landing_cannot_retire_the_old_scroll(recovery,path,value):
    store, inputs = recovery
    original = store.path.read_bytes()
    valid = inventory_scan_receipt(**inputs)
    row = inputs
    for key in path[:-1]:
        row = row[key]
    row[path[-1]] = value
    assert inventory_scan_receipt(**inputs) is None
    forged = deepcopy(valid)
    forged['seed']['seen_ids'].append(99999)
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        store.retire_inventory_scan(forged)
    assert store.path.read_bytes() == original
