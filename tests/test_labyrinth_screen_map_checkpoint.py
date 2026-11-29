import json
from copy import deepcopy

import pytest

from pcr_maa.labyrinth.screen_map_checkpoint import update_map_checkpoint


def observed(actor=0, *, first_id=10, shift=0, region=2, frame='frame1'):
    nodes = [
        {'id': first_id + offset, 'kind': kind, 'box': [x + shift, y, 90, 100]}
        for offset, (x, y, kind) in enumerate([
            (160, 260, None), (350, 160, 2), (350, 360, 8), (530, 250, 4)])
    ]
    graph = dict(region=region, current=first_id + actor, nodes=nodes,
                 edges=[[first_id, first_id + 1]], frame_hash=frame)
    return dict(scene='map', region=region, map=graph, position=dict(graph), frame_hash=frame)


def outstanding():
    before = observed()
    state = {}
    assert update_map_checkpoint(state, before)
    state['move_target'] = dict(map=before['map'], target=11, kind='relic')
    return state


def rejected(state, screen, *, resuming=False):
    before = deepcopy(state)
    assert not update_map_checkpoint(state, screen, resuming=resuming)
    assert state == before


def test_new_checkpoint_ignores_frame_and_other_observation_changes():
    state = {}
    seen = observed()
    assert update_map_checkpoint(state, seen)
    before = deepcopy(state)
    assert state['map_anchor'].keys() == {'current', 'nodes', 'region'}
    seen['map']['nodes'].reverse()
    seen['map']['frame_hash'] = 'unrelated'
    seen['map']['gold'] = 200
    assert update_map_checkpoint(state, seen)
    assert state == before


def test_resume_relocates_actor_after_pan_and_node_renumbering():
    state = {}
    assert update_map_checkpoint(state, observed())
    state = json.loads(json.dumps(state))
    shifted = observed(shift=100, first_id=40)
    assert update_map_checkpoint(state, shifted, resuming=True)
    assert state['map_anchor']['current'] == 40
    assert state['map_anchor']['nodes'][0]['box'][0] == 260


def test_resume_rejects_wrong_actor_and_weak_landmarks():
    state = {}
    assert update_map_checkpoint(state, observed())
    rejected(state, observed(2), resuming=True)
    weak = observed()
    weak['map']['nodes'] = weak['map']['nodes'][:2]
    rejected(state, weak, resuming=True)
    rejected(state, observed(region=3), resuming=True)


def test_resume_existing_position_written_by_original_screen_worker():
    state = {'position': observed()['position']}
    rejected(state, observed(2), resuming=True)
    assert update_map_checkpoint(state, observed(first_id=30), resuming=True)


def test_delayed_move_rejects_stale_map_and_accepts_only_registered_landing():
    state = outstanding()
    previous = deepcopy(state)
    assert update_map_checkpoint(state, {'scene': 'relic_reward'})
    assert state == previous
    rejected(state, observed())
    rejected(state, observed(2))
    assert update_map_checkpoint(state, observed(1, shift=-90, first_id=55), resuming=True)
    assert 'move_target' not in state
    assert state['map_anchor']['current'] == 56


def test_new_region_requires_transition_and_exact_next_region():
    state = outstanding()
    rejected(state, observed(region=3))
    assert update_map_checkpoint(state, {'scene': 'area_transition'})
    assert state['move_target']['area_transition'] is True
    assert state['map_anchor']['region'] == 2
    state = json.loads(json.dumps(state))
    rejected(state, observed(region=4))
    assert update_map_checkpoint(state, observed(region=3), resuming=True)
    assert 'move_target' not in state
    assert state['map_anchor']['region'] == 3


@pytest.mark.parametrize('break_move', [
    lambda m: m.update(target=True),
    lambda m: m.update(target=m['map']['current']),
    lambda m: m.update(target=99),
    lambda m: m.update(map=None),
])
def test_malformed_outstanding_move_cannot_silently_unlock_next_region(break_move):
    state = outstanding()
    state['move_target']['area_transition'] = True
    break_move(state['move_target'])
    rejected(state, observed(region=3))


def test_bad_map_readback_leaves_trusted_checkpoint_untouched():
    state = outstanding()
    rejected(state, {'scene': 'map', 'map': None})
    conflict = observed(1)
    conflict['region'] = 4
    rejected(state, conflict)


def closed_area_relic():
    from pcr_maa.labyrinth.screen_map_registration import landed
    from pcr_maa.labyrinth.screen_run import _advance
    from test_labyrinth_screen_area_transfer import case, map_view

    state, pending, _, first, second = case()
    origin = state['move_target']['map']
    # The occupied relic is positively registered on this old-area frame.
    # Ordinary landing logic alone would consume the saved edge too early.
    origin['nodes'].extend([
        dict(id=2, box=[215, 140, 149, 166], active=False, kind='normal'),
        dict(id=3, box=[215, 445, 149, 166], active=False, kind='event')])
    temporary = map_view(1, 54)
    occupied = deepcopy(origin['nodes'])
    occupied[1].update(active=False, kind=None)
    temporary['map'].update(nodes=occupied, current=1, edges=[], relic_count=2)
    temporary.update(choices=[], relic_count=2)
    assert landed(origin, temporary['map'], 1)
    state = _advance(state, pending['action'], pending['before'], temporary)
    assert state['move_target']['terminal_relic_close']['relic_id'] == 21001
    return state, temporary, first, second


def test_transient_terminal_landing_waits_for_two_next_area_start_reads():
    state, temporary, first, second = closed_area_relic()
    old = deepcopy(state)
    for previous in (None, temporary):
        assert not update_map_checkpoint(state, temporary, previous_map=previous, same_binding=True)
        assert state == old
    # A late reward can be handled while the old move remains accounted for.
    assert update_map_checkpoint(state, {'scene': 'unit_choice'}, same_binding=True)
    assert state == old
    assert not update_map_checkpoint(state, first, previous_map=temporary, same_binding=True)
    assert state == old
    assert update_map_checkpoint(state, second, previous_map=first, same_binding=True)
    assert 'move_target' not in state
    assert state['map_anchor']['region'] == 2
    assert state['map_anchor']['current'] == second['map']['current']
    assert state['last_area_transfer']['map_reads'] == [first['map_read_id'], second['map_read_id']]
    assert state['last_area_transfer']['relic']['relic_id'] == 21001
    assert state['area_transfer_receipt'] == state['last_area_transfer']


@pytest.mark.parametrize('fault', ['unbound_account', 'single_read', 'reused_read', 'skipped_area'])
def test_invalid_area_transition_keeps_original_terminal_edge(fault):
    state, _, first, second = closed_area_relic()
    if fault == 'single_read':
        first = None
    elif fault == 'reused_read':
        first = deepcopy(second)
    elif fault == 'skipped_area':
        for view in (first, second):
            view['region'] = view['map']['region'] = 3
    old = deepcopy(state)
    assert not update_map_checkpoint(state, second, previous_map=first, same_binding=fault != 'unbound_account')
    assert state == old
