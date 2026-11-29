"""Resume a selected relic from its obtained dialog and independently read destination."""
from copy import deepcopy

import pytest

from pcr_maa.labyrinth.screen_relic_reward_recovery import build_relic_reward, selected_relic


def _page(read, character, current, relic_count):
    frame = character * 64
    nodes = [dict(id=0, kind=None, box=[215, 260, 149, 166]),
             dict(id=1, kind='relic', box=[565, 150, 149, 166]),
             dict(id=2, kind='normal', box=[565, 390, 149, 166]),
             dict(id=3, kind='link', box=[915, 260, 149, 166])]
    destination = 1 if current == 0 else 3
    if current == 1:
        nodes[0]['kind'] = 'event'
        nodes[1]['kind'] = None
    for node in nodes:
        node['active'] = node['id'] == destination
    hud = dict(region=3, total_areas=5, gold=7160, unit_count=18, relic_count=relic_count)
    graph = dict(hud, frame_sha256=frame, actor_template='labyrista', current=current, nodes=nodes,
                 edges=[[current, destination]], rails=dict(frame_sha256=frame, pairs=[
                     dict(source=current, target=destination, state='connected', evidence='bright_ribbon')]))
    return dict(hud, scene='map', handler='map', frame=frame, map_read_id=read, map=graph)


@pytest.fixture
def reward():
    cards = [(23002, '绯红太刀'), (12004, '破守帽退散'), (21002, '星泪辉盾')]
    actions = [dict(type='select_relic', relic_id=uid, name=name, remaining=1, choice_num=slot)
               for slot, (uid, name) in enumerate(cards, 1)]
    offer = dict(scene='relic_choice', handler='encounters', remaining=1, frame='b' * 64,
                 candidate_actions=actions, choices=[dict(choice_num=slot, relic_id=uid, count=1)
                                                     for slot, (uid, _) in enumerate(cards, 1)])
    origin = _page(31, 'a', 0, 4)['map']
    state = dict(run_id='0' * 32, target_guild_id=5, actual_guild_id=5, actual_difficulty=3,
                 region=3, entry_tickets=43, gold=7160, owned_unit_ids=list(range(100101, 100119)),
                 owned_relic_ids=[40005, 21001, 21004, 24005], last_action=dict(type='confirm_move', kind='relic'),
                 last_before=dict(scene='move_confirmation', node_kind='relic', move_target_verified=True,
                                  handler='map', frame='f' * 64), last_after=offer,
                 move_target=dict(map=origin, target=1, kind='relic', encounter=dict(
                     kind='relic', scene='relic_choice', frame=offer['frame'])))
    picked = deepcopy(actions[-1])
    pending = dict(id='1' * 32, action=picked, before=dict(deepcopy(offer), frame='c' * 64))
    close = dict(picked, type='close_relic')
    received = dict(scene='relic_obtained', handler='encounters', relic_id=picked['relic_id'], relic_name=picked['name'],
                    inventory_added=True, identity_method='static_icon', observed_result_text='星泪辉盾×1',
                    frame='d' * 64, result_frame='d' * 64, result_read_id=40, quantity=1, remaining=1,
                    added_relic_ids=[picked['relic_id']], candidate_actions=[close])
    award = dict(deepcopy(received), frame='e' * 64, result_frame='e' * 64, result_read_id=41)
    first, second = _page(51, '2', 1, 5), _page(52, '3', 1, 5)
    side = dict(status='closed', operation_id=pending['id'], run_id=state['run_id'], revision=230,
                navigation_id='4' * 32, source_relic_id=picked['relic_id'], action=deepcopy(close),
                first_read=received, award=award, after=deepcopy(first))
    home = dict(scene='labyrinth_home', handler='entry', run_active=True, ticket_count=42, frame='5' * 64)
    return state, pending, side, home, first, second


def test_one_relic_is_added_after_two_map_observations(reward):
    state, pending, side, home, first, second = reward
    before = deepcopy(reward)
    assert selected_relic(state, pending) == pending['action']
    updated, receipt = build_relic_reward(*reward, same_binding=True)
    assert updated['owned_relic_ids'] == [*state['owned_relic_ids'], 21002]
    assert updated['owned_unit_ids'] == state['owned_unit_ids'] and updated['gold'] == 7160
    assert 'move_target' not in updated and receipt['operation_id'] == pending['id']
    assert receipt['relic_id'] == 21002 and receipt['quantity'] == 1
    assert (receipt['unit_count'], receipt['relic_count'], receipt['gold']) == (18, 5, 7160)
    assert receipt['map_reads'] == [51, 52] and receipt['map_anchor']['current'] == 1
    assert reward == before


@pytest.mark.parametrize('arrived', [False, True])
@pytest.mark.parametrize('partial', [False, True], ids=['full-inventory', 'partial-inventory'])
def test_area_ending_relic_waits_for_the_next_area_start(reward, arrived, partial):
    from test_labyrinth_screen_area_transfer import map_view

    state, pending, side, home, _, _ = reward
    if partial:
        state['known_unit_ids'] = state.pop('owned_unit_ids')[:2]
        state['known_relic_ids'] = state.pop('owned_relic_ids')[:1]
    move = state['move_target']
    source = map_view(1, 31)['map']
    source.update(gold=7160, unit_count=18, relic_count=4)
    source['survey']['end'] = 1
    state['region'] = 1
    move.update(map=source, target=1)
    first, second = (map_view(2 if arrived else 1, read, start=arrived) for read in (51, 52))
    for page in (first, second):
        for obj in (page, page['map']):
            obj.update(gold=7160, unit_count=18, relic_count=5)
    side['after'] = deepcopy(first)
    result = build_relic_reward(state, pending, side, home, first, second, same_binding=True)
    if arrived:
        updated, receipt = result
        assert updated['region'] == 2 and receipt['relic_id'] == 21002
        assert receipt['landing']['method'] == 'automatic_area_start'
        assert updated['area_transfer_receipt']['map_reads'] == [51, 52]
        if partial:
            assert 'owned_relic_ids' not in updated and 'owned_unit_ids' not in updated
            assert receipt['known_unit_ids'] == state['known_unit_ids']
            assert receipt['known_relic_ids'] == updated['known_relic_ids'] == [40005, 21002]
            assert (receipt['relic_count_before'], receipt['relic_count'], receipt['unit_count'], receipt['gold']) == (4, 5, 18, 7160)
        else:
            assert updated['owned_relic_ids'][-1] == 21002
    else:
        assert result is None


@pytest.mark.parametrize('fault', ('unread_count', 'missing_relic', 'wrong_gold', 'wrong_award',
                                  'repeated_award', 'other_button', 'repeated_map', 'other_tile',
                                  'old_inventory', 'different_choice', 'unbound', 'idle_home'))
def test_incomplete_or_different_relic_observations_leave_the_original_ledger_intact(reward, fault):
    state, pending, side, home, first, second = reward
    if fault == 'unread_count':
        second.pop('unit_count')
        second['map'].pop('unit_count')
    elif fault == 'missing_relic':
        first['relic_count'] = first['map']['relic_count'] = 4
    elif fault == 'wrong_gold':
        second['gold'] = second['map']['gold'] = 7100
    elif fault == 'wrong_award':
        side['award']['added_relic_ids'] = [12004]
    elif fault == 'repeated_award':
        side['award']['result_read_id'] = side['first_read']['result_read_id']
    elif fault == 'other_button':
        side['first_read']['candidate_actions'][0]['choice_num'] = 1
    elif fault == 'repeated_map':
        second['map_read_id'] = first['map_read_id']
    elif fault == 'other_tile':
        second['map']['current'] = 2
    elif fault == 'old_inventory':
        state['owned_relic_ids'].pop()
    elif fault == 'different_choice':
        pending['action'] = deepcopy(pending['before']['candidate_actions'][0])
    elif fault == 'idle_home':
        home['run_active'] = False
    original = deepcopy(reward)
    assert build_relic_reward(*reward, same_binding=fault != 'unbound') is None
    assert reward == original


@pytest.mark.parametrize('partial', [('units',), ('relics',), ('units', 'relics')])
def test_one_item_can_be_accounted_against_hud_counts_with_partial_inventory(reward, partial):
    state, pending, *_ = reward
    if 'units' in partial:
        state['known_unit_ids'] = state.pop('owned_unit_ids')[:2]
    if 'relics' in partial:
        # Two earlier copies must remain recorded separately from the one just awarded.
        state.pop('owned_relic_ids')
        state['known_relic_ids'] = [21002, 21002]
    assert selected_relic(state, pending) == pending['action']
    original = deepcopy(reward)
    updated, receipt = build_relic_reward(*reward, same_binding=True)
    assert reward == original
    assert (receipt['unit_count_before'], receipt['unit_count'], receipt['relic_count_before'],
            receipt['relic_count']) == (18, 18, 4, 5)
    if 'units' in partial:
        assert 'owned_unit_ids' not in receipt and 'owned_unit_ids' not in updated
        assert updated['known_unit_ids'] == receipt['known_unit_ids'] == state['known_unit_ids']
    if 'relics' in partial:
        assert 'owned_relic_ids' not in updated and 'owned_relic_ids' not in receipt and 'old_relic_ids' not in receipt
        assert updated['known_relic_ids'] == receipt['known_relic_ids'] == [21002, 21002, 21002]


def test_a_known_list_matching_the_map_count_is_still_reported_as_partial(reward):
    state = reward[0]
    for kind in ('unit_ids', 'relic_ids'):
        state['known_' + kind] = state.pop('owned_' + kind)
    updated, receipt = build_relic_reward(*reward, same_binding=True)
    assert all('owned_' + k not in m for k in ('unit_ids', 'relic_ids') for m in (updated, receipt))
    assert len(updated['known_relic_ids']) == receipt['relic_count'] == 5


@pytest.mark.parametrize('which', ['first', 'second', 'both'])
def test_explicit_full_inventory_on_arrival_can_replace_partial_knowledge(reward, which):
    state, pending, _, _, first, second = reward
    roster = state.pop('owned_unit_ids')
    relics = state.pop('owned_relic_ids') + [21002]
    state.update(known_unit_ids=roster[1:3], known_relic_ids=[21001])
    pages = (first, second) if which == 'both' else (first,) if which == 'first' else (second,)
    for page in pages:
        page.update(owned_unit_ids=list(reversed(roster)), owned_relic_ids=list(reversed(relics)))
    updated, receipt = build_relic_reward(*reward, same_binding=True)
    assert sorted(updated['owned_unit_ids']) == sorted(receipt['owned_unit_ids']) == sorted(roster)
    assert sorted(updated['owned_relic_ids']) == sorted(receipt['owned_relic_ids']) == sorted(relics)
    assert 'old_relic_ids' not in receipt


@pytest.mark.parametrize('conflict', ['contradictory_panels', 'roster_duplicates', 'lost_copy', 'missing_acquired',
                                      'contradictory_origin', 'excess_known', 'unknown_origin_count', 'wrong_map_count'])
def test_partial_inventory_does_not_override_conflicting_evidence(reward, conflict):
    state, _, _, _, first, second = reward
    roster = state.pop('owned_unit_ids')
    state.update(known_unit_ids=[roster[0]], known_relic_ids=[21001])
    prior = state.pop('owned_relic_ids')
    if conflict == 'contradictory_panels':
        first['owned_unit_ids'] = roster
        second['owned_unit_ids'] = [*roster[:-1], 130901]
    elif conflict == 'roster_duplicates':
        first['owned_unit_ids'] = [*roster[:-1], roster[0]]
    elif conflict == 'lost_copy':
        state['known_relic_ids'] = [21002]
        first['owned_relic_ids'] = [*prior, 21002]
    elif conflict == 'missing_acquired':
        first['owned_relic_ids'] = [*prior, 21003]
    elif conflict == 'contradictory_origin':
        state.update(owned_unit_ids=roster, known_unit_ids=[130901])
    elif conflict == 'excess_known':
        state['known_relic_ids'] = [21001] * 5
    elif conflict == 'unknown_origin_count':
        state['move_target']['map'].pop('unit_count')
    elif conflict == 'wrong_map_count':
        second['map']['unit_count'] -= 1
    assert build_relic_reward(*reward, same_binding=True) is None
