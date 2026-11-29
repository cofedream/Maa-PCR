"""The normalized area map scrolls horizontally even when several rows repeat."""
from copy import deepcopy
import json
import os
from pathlib import Path

import pytest

from pcr_maa.labyrinth.screen_map_registration import correspondence, landed, same_position
from pcr_maa.labyrinth.screen_run import _ready_to_plan


def repeated_rows():
    old, new = [], []
    for col, x in enumerate((215,565,915)):
        for row, y in enumerate((87,262,437)):
            i = 3*col+row
            old.append(dict(id=i, box=[x,y,149,166], kind=('normal','event','normal')[col]))
            new.append(dict(id=i+10, box=[x,y,149,166], kind=('event','normal','ex')[col]))
    old[0]['kind'] = None
    new[0]['kind'] = None
    return dict(region=4,current=0,nodes=old), dict(region=4,current=10,nodes=new)


def test_same_type_rows_register_after_one_column_of_camera_scroll():
    old, new = repeated_rows()
    assert correspondence(old,new) == {3:10,4:11,5:12,6:13,7:14,8:15}
    assert landed(old,new,3)
    assert not landed(old,new,4) and not landed(old,new,5)
    assert same_position(old,deepcopy(old))


@pytest.mark.parametrize('dy,recognized',[(26,True),(27,False),(-26,True),(-27,False)])
def test_icon_top_tolerance_is_measured_in_screen_rows(dy,recognized):
    old = dict(region=2,current=0,nodes=[dict(id=i,kind=k,box=[x,y,110,70])
               for i,(k,x,y) in enumerate((('start',200,280),('shop',550,180),('relic',900,380)))])
    new = deepcopy(old)
    for row in new['nodes']:
        row['box'][1] += dy
    assert same_position(old,new) is recognized


def test_r457_seven_post_reward_reads_settle_only_the_upper_event():
    folder = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    root = Path(folder).parents[2] if folder else Path(__file__).resolve().parents[1]/'.runtime/clan-nov28'
    ledger = root/'lab-onsite/audit/guild5-none-r457-private.json'
    logs = root/'integration/lab/app/.runtime/labyrinth-work/runs/081f080a817f40f3a7dfb292141f9774/native/maa'
    if not ledger.is_file() or not logs.is_dir():
        pytest.skip('requires the R457 checkpoint and its original successful GUI map reads')
    record = json.loads(ledger.read_text(encoding='utf-8-sig'))
    state = record['state']
    move = state['move_target']
    assert record['revision'] == 457 and record['pending'] is None
    assert state['last_action']['signature'] == ['获得道具','阿尔法金币×500']
    assert move['target'] == 4 and move['kind'] == 'event'
    assert move['map']['frame_sha256'] == '148fb4e802d19ddba97b2267326c31ba5ef9af0eb8ef754730acdcfb8838b3d2'
    expected = {200000542,200000591,200000640,200000689,200000738,200000787,200000836}
    observed = {}
    for log in logs.glob('maafw*.log'):
        with log.open('rb') as stream:
            for line in stream:
                if b'[msg=Node.PipelineNode.Succeeded]' not in line or b'LabyScreenMapRead' not in line:
                    continue
                receipt = json.loads(line.split(b'[details=',1)[1].rstrip()[:-1])
                tid = receipt['task_id']
                if tid not in expected:
                    continue
                assert tid not in observed
                assert receipt['name'] == 'LabyScreenMapRead' and receipt['action_details']['success'] is True
                assert receipt['action_details']['action'] == 'DoNothing'
                graph = receipt['reco_details']['detail']['best']['detail']
                observed[tid] = graph['frame_sha256']
                assert graph['edges'] == [[0,3]] and (graph['gold'],graph['unit_count'],graph['relic_count']) == (4450,31,10)
                assert correspondence(move['map'],graph) == {4:0,5:1,6:2,7:3,8:4,9:5}
                assert landed(move['map'],graph,4) and not any(landed(move['map'],graph,i) for i in (5,6))
                result = deepcopy(state)
                seen = dict(state['last_after'],map=graph,frame=graph['frame_sha256'],map_read_id=tid)
                assert _ready_to_plan(result,seen,True,same_binding=True) and 'move_target' not in result
                assert result['last_action'] == state['last_action']
    assert set(observed) == expected and len(set(observed.values())) == 7
