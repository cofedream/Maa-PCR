import json
from pathlib import Path

import pytest

from pcr_maa.labyrinth.screen_formation import formation_continuation_context, reconcile
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore


def checkpoint(directory):
    binding = dict(server='cn-bilibili', device='isolated', account_id=123)
    store = ScreenRunStore(directory,binding,dict(difficulty=3,goals=[dict(guild_id=5,clears=1)]))
    roles = ['1001','1002','1003']
    plan = dict(roster=roles,tables=[[r] for r in roles],plan_note='本地编队',page='boss',type='formation_tab')
    view = dict(roster=roles, scene='team', handler='battle', team_mode='boss', page='boss',
                selected=[], visible=roles, tab=1, frame='1'*64)
    graph = dict(region=3,nodes=[dict(id=2,kind='boss')],frame_sha256='a'*64)
    store.update(dict(run_id=store.run_id,challenge_kind='boss_challenge',region=3,challenge_region=3,
                      actual_guild_id=5,target_guild_id=5,actual_difficulty=3,battle_started=False,
                      move_target=dict(kind='boss',target=2,map=graph,
                                       encounter=dict(kind='boss',scene='boss_challenge',frame='b'*64)),
                      known_unit_ids=[100101,100201,100301],last_action=dict(plan,target_tab=2,step=1),
                      last_before=view,last_after=dict(view,tab=2,frame='2'*64)))
    store.begin(dict(plan,target_tab=3,step=2),dict(view,tab=2,frame='3'*64))
    return store, binding


def test_tab_context_is_a_detached_read_without_any_new_file(tmp_path):
    empty = tmp_path/'absent'
    assert formation_continuation_context(empty,'cn-bilibili','isolated') is None and not empty.exists()
    store, binding = checkpoint(tmp_path)
    before = store.path.read_bytes()
    context = formation_continuation_context(tmp_path,binding['server'],binding['device'])
    assert context['binding'] == binding and context['pending'] == store.pending
    context['state']['region'] = 0
    assert formation_continuation_context(tmp_path,binding['server'],binding['device'])['state']['region'] == 3
    assert not formation_continuation_context(tmp_path,binding['server'],'other')
    assert not formation_continuation_context(tmp_path,'other',binding['device'])
    assert store.path.read_bytes() == before


def test_first_tab_switch_does_not_require_a_previous_pagination_or_complete_roster(tmp_path):
    store, binding = checkpoint(tmp_path)
    row = json.loads(store.path.read_bytes())
    row['state'].update(last_action=dict(type='enter_challenge'),last_before={},last_after={})
    row['state'].pop('known_unit_ids')
    row['pending']['before']['tab'] = 1
    row['pending']['action'].update(target_tab=2,step=1)
    store.path.write_text(json.dumps(row),'utf-8')
    assert formation_continuation_context(tmp_path,binding['server'],binding['device'])['pending'] == row['pending']


@pytest.mark.parametrize('path,value', [
    (('state','battle_started'),True), (('state','shop_balance_due'),{'before':600}),
    (('state','challenge_kind'),'normal_challenge'), (('pending','before','page'),'battle'),
    (('pending','action','type'),'start_battle'), (('pending','action','target_tab'),4),
    (('pending','before','scene'),'inventory_roles'), (('pending','before','tab'),3),
    (('pending','action','tables'),[['1001']]), (('binding','account_id'),None),
])
def test_unrelated_or_inconsistent_tab_checkpoint_is_left_intact(tmp_path,path,value):
    store, binding = checkpoint(tmp_path)
    row = json.loads(store.path.read_bytes())
    target=row
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    raw=json.dumps(row).encode()
    store.path.write_bytes(raw)
    assert formation_continuation_context(tmp_path,binding['server'],binding['device']) is None
    assert store.path.read_bytes()==raw


@pytest.mark.private_replay
def test_r326_original_boss_tab_read_reproduces_the_pending_plan(tmp_path):
    path=(Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-onsite/audit'
          / 'guild5-formation_tab-r326-private.json')
    if not path.is_file():
        pytest.skip('Original R326 tab checkpoint unavailable')
    raw=path.read_bytes()
    row=json.loads(raw)
    (tmp_path/'current.json').write_bytes(raw)
    context=formation_continuation_context(tmp_path,row['binding']['server'],row['binding']['device'])
    assert context['revision']==326 and context['binding']==row['binding']
    assert context['pending']['before']['tab']==2 and context['pending']['action']['target_tab']==3
    assert all(len(party)==5 for party in context['pending']['action']['tables'])
    assert (tmp_path/'current.json').read_bytes()==raw


@pytest.mark.parametrize('case', ['three', 'single_first', 'single_last', 'two', 'wrong_party',
                                  'duplicate', 'all_empty', 'wrong_tab', 'shop_debt'])
def test_pending_start_observes_third_tab_for_any_valid_party_count(tmp_path, case):
    store, binding = checkpoint(tmp_path)
    row = json.loads(store.path.read_bytes())
    action, before = row['pending']['action'], row['pending']['before']
    action['type'] = 'start_battle'
    for key in ('target_tab', 'step'):
        action.pop(key)
    before.update(tab=3, selected=action['tables'][2].copy())
    row['state']['last_action'] = dict(type='enter_challenge')
    if case == 'single_first':
        action['tables'][1:] = [[],[]]
        before['selected'] = []
    elif case == 'single_last':
        action['tables'][:2] = [[],[]]
    elif case == 'two':
        action['tables'][1] = []
    elif case == 'wrong_party':
        before['selected'] = action['tables'][0]
    elif case == 'duplicate':
        action['tables'][0] = action['tables'][1].copy()
    elif case == 'all_empty':
        action['tables'] = [[],[],[]]
        before['selected'] = []
    elif case == 'wrong_tab':
        before['tab'] = 2
    elif case == 'shop_debt':
        row['state']['shop_balance_due'] = {'before':600}
    raw=json.dumps(row).encode()
    store.path.write_bytes(raw)
    context=formation_continuation_context(tmp_path,binding['server'],binding['device'])
    assert bool(context) == (case in ('three', 'single_first', 'single_last', 'two'))
    if context:
        assert not reconcile(action,before,before)
        assert all(reconcile(action,before,dict(scene=s)) for s in ('battle','boss_summary'))
    assert store.path.read_bytes()==raw


@pytest.mark.private_replay
def test_r382_uses_original_pending_start_without_touching_the_checkpoint(tmp_path):
    path = (Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-onsite/audit'
            / 'guild5-start_battle-r382-private.json')
    if not path.is_file():
        pytest.skip('Original R382 boss-start checkpoint unavailable')
    raw=path.read_bytes()
    row=json.loads(raw)
    (tmp_path/'current.json').write_bytes(raw)
    context=formation_continuation_context(tmp_path,row['binding']['server'],row['binding']['device'])
    assert context['revision']==382 and context['pending']==row['pending']
    assert context['pending']['action']['type']=='start_battle'
    assert context['pending']['before']['selected']==context['pending']['action']['tables'][2]
    assert (tmp_path/'current.json').read_bytes()==raw
