"""A one-exit encounter with one downstream landmark, using R312's measured geometry."""
from copy import deepcopy

import pytest

from pcr_maa.labyrinth.screen_map_registration import landed, landed_after_encounter, landed_at_single_exit


def frames():
    def node(uid, kind, active, box):
        return dict(id=uid, kind=kind, active=active, box=box)

    old = dict(region=3, current=0, actor_template='labyrista', frame_sha256='1'*64,
               edges=[[0,3]], rails=dict(frame_sha256='1'*64, pairs=[
                   dict(source=0,target=3,state='connected',evidence='bright_ribbon'),
                   dict(source=3,target=4,state='unknown',evidence='ambiguous_corridor')]),
               nodes=[node(0,None,False,[215,87,149,166]), node(1,'ex',False,[215,261,150,171]),
                      node(2,'normal',False,[215,436,144,168]), node(3,'shop',True,[567,254,147,172]),
                      node(4,'boss',False,[888,370,204,119])])
    move = dict(map=old, kind='shop', target=3, encounter=dict(kind='shop',scene='shop',frame='2'*64))
    after = dict(region=3, current=0, actor_template='labyrista', frame_sha256='3'*64,
                 edges=[], rails=dict(frame_sha256='3'*64, pairs=[
                     dict(source=0,target=1,state='unknown',evidence='ambiguous_corridor')]),
                 nodes=[node(0,None,False,[215,262,149,166]), node(1,'boss',True,[539,366,203,141])])
    return move, after


@pytest.mark.parametrize('bright_edge',[False,True])
def test_single_exit_locates_player_separately_from_next_edge(bright_edge):
    move, after = frames()
    if bright_edge:
        after['edges'] = [[0,1]]
        after['rails']['pairs'][0].update(state='connected',evidence='bright_ribbon')
    assert not landed(move['map'],after,3)
    assert not landed_after_encounter(move,after)
    proof = landed_at_single_exit(move,after)
    assert proof == dict(registration='single_exit_landmark_activated', kind='shop',landmark_kind='boss',
                         source_frame='1'*64,arrival_frame='3'*64,source=0,target=3,current=0,
                         landmark_before=4,landmark_after=1,dx=-351.0)


def test_independent_centered_read_has_its_own_horizontal_translation():
    move, after = frames()
    for row in after['nodes']:
        row['box'][0] += 350
    after['nodes'].extend(dict(deepcopy(row),id=row['id']+4) for row in move['map']['nodes'][1:3])
    proof = landed_at_single_exit(move,after)
    assert proof and proof['dx'] == -1.0 and proof['target'] == 3 and proof['current'] == 0


@pytest.mark.parametrize('change',['missing_source_edge','false_source_ribbon','two_lit_targets',
                                    'missing_encounter','stale_frame','wrong_actor','wrong_region','wrong_row',
                                    'landmark_was_lit','landmark_still_dark','landmark_shifted','different_kind',
                                    'repeated_landmark','returned_to_origin'])
def test_single_exit_requires_positive_independent_landmark(change):
    move, after = frames()
    old = move['map']
    if change == 'missing_source_edge':
        old['edges'].clear()
    elif change == 'false_source_ribbon':
        old['rails']['pairs'][0]['evidence'] = 'grey_ribbon'
    elif change == 'two_lit_targets':
        extra = dict(id=5,kind='event',active=True,box=[567,440,147,172])
        old['nodes'].append(extra)
        old['edges'].append([0,5])
        old['rails']['pairs'].append(dict(source=0,target=5,state='connected',evidence='bright_ribbon'))
    elif change == 'missing_encounter':
        del move['encounter']
    elif change == 'stale_frame':
        after['frame_sha256'] = old['frame_sha256']
    elif change == 'wrong_actor':
        after['actor_template'] = 'saren'
    elif change == 'wrong_region':
        after['region'] = 4
    elif change == 'wrong_row':
        after['nodes'][0]['box'][1] -= 175
    elif change == 'landmark_was_lit':
        old['nodes'][4]['active'] = True
    elif change == 'landmark_still_dark':
        after['nodes'][1]['active'] = False
    elif change == 'landmark_shifted':
        after['nodes'][1]['box'][0] += 50
    elif change == 'different_kind':
        after['nodes'][1]['kind'] = 'normal'
    elif change == 'repeated_landmark':
        after['nodes'].append(dict(after['nodes'][1],id=2,box=[539,190,203,141]))
    else:
        after = dict(old,frame_sha256='4'*64)
    assert landed_at_single_exit(move,after) is None
