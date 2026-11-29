"""Synthetic successor views of a three-way LINK / EVENT / EVENT fork."""

import pytest

from pcr_maa.labyrinth.screen_map_registration import landed_after_encounter


def _node(uid, x, y, kind, *, active=False):
    return dict(id=uid, box=[x,y,149,166], kind=kind, active=active)


def _view(current, nodes, choices, col, digest):
    return dict(region=1, actor_template='labyrista', current=current, nodes=nodes,
                frame_sha256=digest, edges=[[current, dest] for dest in choices],
                survey=dict(frame_sha256=digest, columns=[col], start=None),
                rails=dict(frame_sha256=digest, pairs=[dict(source=current, target=dest,
                           state='connected', evidence='bright_ribbon') for dest in choices]))


def _fork(selected, occupied):
    # The first view models three lit branches, including two of the same
    # type. The second view is constructed, not a recorded game outcome.
    lanes = [(2,78,'link'), (3,263,'event'), (4,438,'event')]
    ahead = [(5,86), (6,261), (7,436)]
    origin = _view(0, [_node(0,215,162,None), _node(1,215,361,'normal'),
        *[_node(i,565,y,kind,active=True) for i,y,kind in lanes],
        *[_node(i,915,y,'normal') for i,y in ahead]], [2,3,4], [2,3,4], 'a'*64)
    # Camera translated one column. Every frame-local ID is different.
    post_nodes = [_node(i+10,215,y+(3 if i==occupied else 0),None if i==occupied else kind)
                  for i,y,kind in lanes]
    post_nodes += [_node(i+10,565,y,'normal',active=i==6) for i,y in ahead]
    after = _view(occupied+10, post_nodes, [16], [12,13,14], 'b'*64)
    return dict(map=origin, target=selected, kind=next(kind for i,_,kind in lanes if i==selected)), after


@pytest.mark.parametrize('selected', [2,3,4])
def test_each_member_of_three_way_fork_has_its_own_landing(selected):
    move, after = _fork(selected, selected)
    proof = landed_after_encounter(move, after)
    assert proof['target'] == selected and proof['current'] == selected+10
    assert {(row['before'], row['after']) for row in proof['siblings']} == {
        (i,i+10) for i in (2,3,4) if i != selected}


@pytest.mark.parametrize(('selected','occupied'), [(3,4),(4,3),(3,2),(2,4)])
def test_other_identically_named_event_or_link_cannot_settle_choice(selected, occupied):
    move, after = _fork(selected, occupied)
    assert landed_after_encounter(move, after) is None


@pytest.mark.parametrize('fault', ['sibling_still_lit','lost_original_rail','uncertified_destination_column'])
def test_three_way_fork_requires_every_sibling_and_its_original_rail(fault):
    move, after = _fork(3, 3)
    if fault == 'sibling_still_lit':
        after['nodes'][2]['active'] = True
    elif fault == 'lost_original_rail':
        move['map']['rails']['pairs'].pop()
    else:
        after['survey']['columns'] = [[12,13]]
    assert landed_after_encounter(move, after) is None
