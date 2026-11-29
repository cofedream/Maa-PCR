"""Known dark platforms remain landmarks without becoming walkable destinations."""
import pytest

from pcr_maa.labyrinth.screen_map_registration import landed_after_encounter


def _node(uid, x, y, kind, active=False):
    return dict(id=uid, box=[x,y,149,166], kind=kind, active=active)


def _view(stamp, current, nodes, column, edges):
    return dict(region=1, actor_template='labyrista', frame_sha256=stamp*64, current=current, nodes=nodes,
        edges=edges, survey=dict(frame_sha256=stamp*64, columns=[column], start=None),
        rails=dict(frame_sha256=stamp*64, pairs=[dict(source=a, target=b, state='connected',
                   evidence='bright_ribbon') for a,b in edges]))


def _views(heights=(83,258,436), lit=(0,1), chosen=0, rich=False):
    ids = list(range(4, 4+len(heights)))
    x = 565 if rich else 915
    rows = [_node(1,x-350,87,None), *[_node(uid,x,y,'normal',i in lit)
            for i,(uid,y) in enumerate(zip(ids,heights))]]
    if rich:
        rows.append(_node(30,x+350,88,'event'))
    before = _view('a',1,rows,ids,[[1,ids[i]] for i in lit])
    for i in set(range(len(heights)))-set(lit):
        before['rails']['pairs'].append(dict(source=1,target=ids[i],state='unknown',evidence='ambiguous_corridor'))
    now_ids = [uid+10 for uid in ids]
    rows = [_node(uid,215,y+(4 if i==chosen else 0),None if i==chosen else 'normal')
            for i,(uid,y) in enumerate(zip(now_ids,heights))]
    rows.append(_node(60,565,88,'event',True))
    after = _view('b',now_ids[chosen],rows,now_ids,[[now_ids[chosen],60]])
    return dict(map=before,target=ids[chosen],kind='normal'), after


@pytest.mark.parametrize(('heights','lit','chosen'), [
    ((158,358),(1,),1), ((83,258,436),(0,1),0), ((83,258,436),(0,1),1),
    ((83,258,436),(0,2),2), ((51,201,351,501),(0,3),3),
])
def test_full_column_can_have_one_or_more_real_bright_edges(heights, lit, chosen):
    move, after = _views(heights, lit, chosen)
    receipt = landed_after_encounter(move, after)
    assert receipt['target'] == move['target'] and receipt['current'] == after['current']
    assert receipt['reachable'] == [4+i for i in lit]
    assert receipt['previously_inactive'] == [4+i for i in range(len(heights)) if i not in lit]
    assert len(receipt['siblings']) == len(heights)-1


@pytest.mark.parametrize('fault', ['select_middle', 'select_original_dark', 'dark_occupied',
    'original_dark_glows', 'dark_now_glows', 'fake_bright_rail', 'original_dark_unknown',
    'now_dark_unknown', 'dark_missing_interior', 'wrong_mid_type'])
def test_wrong_row_unknown_landmarks_and_inconsistent_illumination_do_not_settle(fault):
    move, after = _views()
    before = move['map']
    if fault == 'select_middle':
        move['target'] = 5
    elif fault == 'select_original_dark':
        move['target'] = 6
    elif fault == 'dark_occupied':
        after['current'] = 16
    elif fault == 'original_dark_glows':
        before['nodes'][3]['active'] = True
    elif fault == 'dark_now_glows':
        after['nodes'][2]['active'] = True
    elif fault == 'fake_bright_rail':
        before['rails']['pairs'][-1].update(state='connected',evidence='bright_ribbon')
    elif fault == 'original_dark_unknown':
        before['nodes'][3]['kind'] = 'unidentified'
    elif fault == 'now_dark_unknown':
        after['nodes'][2]['kind'] = None
    elif fault == 'dark_missing_interior':
        after['nodes'].pop(1)
        after['survey']['columns'] = []
    elif fault == 'wrong_mid_type':
        after['nodes'][1]['kind'] = 'shop'
    assert landed_after_encounter(move, after) is None


@pytest.mark.parametrize(('rich','lit','valid'), [(True,(0,1),True),(False,(0,1),False),(True,(0,),False)])
def test_clipped_fourth_row_needs_a_fading_sibling_and_independent_landmark(rich, lit, valid):
    move, after = _views((51,201,351,501),lit,0,rich)
    # The bottom platform was fully identified before the move. Its glyph
    # now falls behind the lower HUD. The other three remain visible.
    after['nodes'].pop(3)
    after['survey']['columns'] = []
    result = landed_after_encounter(move, after)
    assert bool(result) is valid
    if valid:
        assert result['previously_inactive'] == [6]
        assert {r['before'] for r in result['siblings']} == {5,6}


@pytest.mark.parametrize('lit_arrival', [True,False])
def test_a_positive_incoming_bridge_can_reidentify_a_vacated_source(lit_arrival):
    move, after = _views((51,201,351,501))
    after['nodes'].pop(3)
    after['survey']['columns'] = []
    for row in after['nodes']:
        row['box'][0] += 350
    after['nodes'].append(_node(77,215,87,'link'))
    after['rails']['pairs'].append(dict(source=77, target=after['current'],
        state='connected', evidence='bright_ribbon' if lit_arrival else 'grey_ribbon'))
    assert bool(landed_after_encounter(move, after)) is lit_arrival
