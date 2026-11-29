"""A finished node may return to a local map without persistent block numbers."""
from copy import deepcopy
from hashlib import sha256

import pytest

from pcr_maa.labyrinth.screen_map_checkpoint import update_map_checkpoint


def digest(tag):
    return sha256(str(tag).encode()).hexdigest()


def view(read, kind, *, origin=False, branches=1):
    frame = digest(read)
    if origin:
        columns = [[None, 'normal', 'normal'], [kind, 'event', 'event'], ['normal'] * 3]
        current, paths = 0, [3, 4]
    else:
        columns = [[None, 'event', 'event'], ['normal'] * 3, ['ex', 'normal', 'normal']]
        current, paths = 0, list(range(3, 3 + branches))
    nodes = [dict(id=col * 3 + row, kind=node_kind, box=[215 + 350 * col, 87 + 175 * row, 149, 166],
                  active=col * 3 + row in paths)
             for col, kinds in enumerate(columns) for row, node_kind in enumerate(kinds)]
    # The original selected edge is in the old journal; its raw rail trace was not retained.
    rails = {'pairs': []} if origin else dict(frame_sha256=frame, pairs=[
        dict(source=current, target=idx, state='connected', evidence='bright_ribbon') for idx in paths])
    graph = dict(current=current, frame_sha256=frame, nodes=nodes, edges=[[current, n] for n in paths],
                 rails=rails, actor_template='labyrista', region=4, total_areas=5,
                 gold=3950 if origin else 4450, unit_count=31, relic_count=10,
                 survey=dict(frame_sha256=frame, columns=[[0, 1, 2], [3, 4, 5], [6, 7, 8]], end=None,
                             start=None, map_layout_version='202611131613', expected_columns=8))
    return dict(scene='map', handler='map', map_read_id=read, region=4, total_areas=5, frame=frame,
                map=graph, choices=list(paths), unit_count=31, relic_count=10, gold=graph['gold'])


def finished(kind='event', branches=1):
    last = view(130, kind, branches=branches)
    seen = view(140, kind, branches=branches)
    origin = view(100, kind, origin=True)['map']
    move = dict(kind=kind, target=3, map=origin, encounter=dict(kind=kind, frame=digest(110), scene=kind))
    state = dict(run_id='1' * 32, target_guild_id=5, actual_guild_id=5, actual_difficulty=3,
                 region=4, total_areas=5, gold=4450, move_target=move, last_after=last,
                 known_unit_ids=[101101, 110401], known_relic_ids=[21002])
    if kind == 'event':
        source = dict(type='event_select', event_id=1316, choice_id=13161)
        signature = ['获得道具', '阿尔法金币×500']
        action = dict(type='close_event_result', signature=signature, event_source=source)
        before = dict(scene='event_obtained', handler='encounters', signature=list(signature),
                      event_source=dict(source), items=[dict(name='阿尔法金币', quantity=500)])
    elif kind == 'shop':
        action = dict(type='shop_leave_confirm')
        words = dict(DialogTitle=[dict(text='商店确认')], DialogBody=[dict(text='将退出商店。'),
                     dict(text='确定退出吗？'), dict(text='一旦退出后，将无法再次进入。')], Confirm=[dict(text='确认')])
        before = dict(scene='shop', handler='shop', shop_state='exit_confirmation', shop_reading=dict(
            state='exit_confirmation', status='observed', source='maa', same_frame=True, words=words))
        origin['gold'] = 4950
    elif kind == 'relic':
        move['encounter']['scene'] = 'relic_choice'
        action = dict(type='close_relic', choice_num=3, relic_id=21002, name='星泪辉盾', remaining=1)
        before = dict(scene='relic_obtained', handler='encounters', relic_id=21002, relic_name='星泪辉盾',
                      remaining=1, quantity=1, inventory_added=True, added_relic_ids=[21002])
        origin.update(gold=4450, relic_count=9)
    else:
        challenge = 'normal_challenge' if kind == 'normal' else 'ex_challenge'
        move['encounter']['scene'] = challenge
        state.update(battle_started=True, challenge_kind=challenge, challenge_region=4)
        action = dict(type='battle_next', stage='win')
        before = dict(scene='battle_victory', handler='battle', battle_result_stage='win', can_advance=True)
    state.update(last_action=action, last_before=dict(before, candidate_actions=[deepcopy(action)], frame=digest(120)))
    return state, seen


def narrow(page):
    """Remove overlapping historical landmarks; this case can only use the local return."""
    graph = page['map']
    graph['nodes'] = [node for node in graph['nodes'] if node['id'] == graph['current'] or node['active']]
    graph['survey']['columns'] = []


@pytest.mark.parametrize('kind', ['event', 'shop', 'relic', 'normal', 'ex'])
@pytest.mark.parametrize('branches', [1, 2])
def test_completed_encounter_can_use_the_visible_outgoing_paths(kind, branches):
    state, seen = finished(kind, branches)
    narrow(state['last_after'])
    narrow(seen)
    assert update_map_checkpoint(state, seen, same_binding=True)
    assert 'move_target' not in state and state['map_anchor']['current'] == seen['map']['current']
    assert state['last_landing']['registration']['method'] == 'completed_encounter_return'
    assert seen['choices'] == list(range(3, 3 + branches))


@pytest.mark.parametrize('defect', ['other_row', 'wrong_neighbour', 'actor', 'wrong_region', 'unlit',
                                  'no_fresh_frame', 'debt', 'missing_close', 'source_mismatch', 'signature',
                                  'unconfirmed_return', 'unbound', 'currency', 'awaiting_join', 'pending'])
def test_closed_event_needs_original_award_and_current_map(defect):
    state, seen = finished()
    narrow(state['last_after'])
    narrow(seen)
    if defect == 'other_row':
        seen['map']['nodes'][0]['box'][1] += 70
    elif defect == 'wrong_neighbour':
        seen['map']['nodes'][1]['kind'] = 'shop'
    elif defect == 'actor':
        seen['map']['actor_template'] = 'saren'
    elif defect == 'wrong_region':
        seen['region'] = seen['map']['region'] = 5
    elif defect == 'unlit':
        seen['map']['rails']['pairs'][0]['evidence'] = 'grey_ribbon'
    elif defect == 'no_fresh_frame':
        seen = deepcopy(state['last_after'])
    elif defect == 'debt':
        state['shop_balance_due'] = dict(before=4950, price=500)
    elif defect == 'missing_close':
        state['last_before']['candidate_actions'] = []
    elif defect == 'source_mismatch':
        state['last_before']['event_source']['choice_id'] = 13162
    elif defect == 'signature':
        state['last_before']['signature'][-1] = '阿尔法金币×50'
    elif defect == 'unconfirmed_return':
        state['last_after'] = deepcopy(state['last_before'])
    elif defect == 'currency':
        seen['gold'] = seen['map']['gold'] = 4451
    elif defect == 'awaiting_join':
        state['last_before']['awaiting_join_ids'] = [130101]
    elif defect == 'pending':
        state['pending'] = dict(id='a' * 32, action=dict(type='event_select', event_id=1316, choice_id=13161))
    before = deepcopy(state)
    assert not update_map_checkpoint(state, seen, same_binding=defect != 'unbound', resuming=defect == 'no_fresh_frame')
    assert state == before


@pytest.mark.parametrize('kind,defect', [('relic', 'wrong_item'), ('relic', 'multiple_items'),
                                       ('shop', 'purchase_dialog'), ('normal', 'no_battle'),
                                       ('ex', 'not_victorious')])
def test_each_return_requires_its_own_settled_game_action(kind, defect):
    state, seen = finished(kind)
    narrow(state['last_after'])
    narrow(seen)
    if defect == 'wrong_item':
        state['last_before']['added_relic_ids'] = [12004]
    elif defect == 'multiple_items':
        state['last_before']['quantity'] = 2
    elif defect == 'purchase_dialog':
        state['last_before']['shop_reading']['words']['DialogBody'] = [dict(text='确认购买此遗物吗？')]
    elif defect == 'no_battle':
        state['battle_started'] = False
    else:
        state['last_before']['scene'] = 'battle_defeat'
    original = deepcopy(state)
    assert not update_map_checkpoint(state, seen, same_binding=True) and state == original


@pytest.mark.parametrize('kind,completion', [('event', 'normal'), ('ex', 'relic'), ('event', 'legacy')])
def test_other_completed_actions_and_older_receipts_keep_the_full_map_registration(kind, completion):
    state, seen = finished(kind)
    if completion == 'legacy':
        state['last_before'].pop('candidate_actions')
    else:
        secondary, _ = finished(completion)
        state.update(last_action=secondary['last_action'], last_before=secondary['last_before'])
    assert update_map_checkpoint(state, seen, same_binding=True)
    assert 'move_target' not in state and 'last_landing' not in state
    assert state['map_anchor']['current'] == seen['map']['current']


def test_same_worker_may_plan_from_its_just_observed_return_map():
    state, _ = finished()
    narrow(state['last_after'])
    seen = deepcopy(state['last_after'])
    assert update_map_checkpoint(state, seen, same_binding=True)
    assert state['last_landing']['registration']['method'] == 'completed_encounter_return'
