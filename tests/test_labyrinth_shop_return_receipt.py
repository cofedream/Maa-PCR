"""A settled shop exit may reveal only its occupied platform and the area's boss."""
from copy import deepcopy
from hashlib import sha256

import pytest

from pcr_maa.labyrinth.screen_shop_return import shop_return_receipt


def _frame(label):
    return sha256(str(label).encode()).hexdigest()


def _map_page(read, *, source=False):
    frame = _frame(read)
    if source:
        platforms = [(None, [215, 87, 149, 166]), ('ex', [215, 261, 150, 171]),
                     ('normal', [215, 436, 144, 168]), ('shop', [567, 254, 147, 172]),
                     ('boss', [888, 370, 204, 119])]
        columns, active, end, edges = [[0, 1, 2], [4]], 3, None, [[0, 3]]
        links = [(0, 3, 'bright_ribbon', 'connected'), (1, 3, 'grey_ribbon', 'connected'),
                 (2, 3, 'grey_ribbon', 'connected'), (3, 4, 'ambiguous_corridor', 'unknown')]
        cash, units, relics = 7920, 22, 5
    else:
        platforms = [(None, [215, 262, 149, 166]), ('boss', [539, 366, 203, 141])]
        columns, active, end, edges = [[1]], 1, 1, []
        links = [(0, 1, 'ambiguous_corridor', 'unknown')]
        cash, units, relics = 420, 25, 8
    graph = dict(region=3, total_areas=5, gold=cash, unit_count=units, relic_count=relics, current=0,
                 actor_template='labyrista', frame_sha256=frame, edges=edges,
                 nodes=[dict(id=i, kind=k, box=pos, active=i == active) for i, (k, pos) in enumerate(platforms)],
                 survey=dict(frame_sha256=frame, start=None, end=end, expected_columns=7,
                             map_layout_version='202611131613', columns=columns),
                 rails=dict(frame_sha256=frame, pairs=[dict(source=a, target=b, evidence=evidence, state=state)
                                                       for a, b, evidence, state in links]))
    return dict(frame=frame, map=graph, map_read_id=read, scene='map', handler='map', region=3, total_areas=5,
                gold=cash, unit_count=units, relic_count=relics, choices=[dest for _, dest in edges])


@pytest.fixture
def shop():
    words = dict(DialogTitle=[dict(text='商店确认')], DialogBody=[dict(text='将退出商店。'),
                 dict(text='确定退出吗？'), dict(text='一旦退出后，将无法再次进入。')], Confirm=[dict(text='确认')])
    dialog = dict(frame=_frame('exit'), scene='shop', handler='shop', shop_state='exit_confirmation',
                  shop_reading=dict(state='exit_confirmation', status='observed', same_frame=True, source='maa',
                                    words=words))
    state = dict(run_id='a' * 32, actual_guild_id=5, target_guild_id=5, actual_difficulty=3, region=3,
                 gold=420, owned_unit_ids=list(range(100101, 100126)), owned_relic_ids=list(range(21001, 21009)),
                 last_action={'type': 'shop_leave_confirm'}, last_before=dialog, last_after=_map_page(10),
                 move_target=dict(kind='shop', target=3, map=_map_page(8, source=True)['map'],
                                  encounter=dict(kind='shop', scene='shop', frame=_frame('entry'))))
    return state, _map_page(11), _map_page(12)


def test_ordinary_shop_is_registered_at_the_selected_tile_with_no_readable_outgoing_rail(shop):
    state, previous, seen = shop
    untouched = deepcopy(shop)
    assert state['move_target']['map']['nodes'][3]['kind'] == 'shop'
    assert previous['map']['nodes'][1]['kind'] == 'boss' and not seen['choices']
    receipt = shop_return_receipt(state, previous, seen, same_binding=True)
    assert receipt['registration'] == 'ordinary_shop_return' and receipt['target'] == 3
    assert (receipt['gold'], receipt['unit_count'], receipt['relic_count']) == (420, 25, 8)
    assert receipt['exit_map_read_id'] == 10 and receipt['map_reads'] == [11, 12]
    assert receipt['map_anchor']['current'] == 0 and len(receipt['landings']) == 3
    assert receipt['owned_unit_ids'] == state['owned_unit_ids'] and receipt['owned_relic_ids'] == state['owned_relic_ids']
    assert shop == untouched


def test_fresh_image_from_another_worker_may_reuse_the_original_native_task_number(shop):
    state, previous, seen = shop
    previous['map_read_id'] = state['last_after']['map_read_id']
    assert previous['frame'] != state['last_after']['frame']
    assert shop_return_receipt(state, previous, seen, same_binding=True)['map_reads'] == [10, 12]


@pytest.mark.parametrize('fault', ('balance', 'people', 'relics', 'owed', 'other_button', 'wrong_dialog',
                                  'other_account', 'same_read', 'wrong_target', 'other_landmark', 'terminal',
                                  'other_initial_map', 'wrong_recipient', 'reused_initial_map'))
def test_an_unverified_shop_exit_leaves_the_original_move_in_place(shop, fault):
    state, previous, seen = shop
    if fault in ('balance', 'people', 'relics'):
        key = {'balance': 'gold', 'people': 'unit_count', 'relics': 'relic_count'}[fault]
        for page in (previous, seen):
            page[key] -= 1
            page['map'][key] = page[key]
    elif fault == 'owed':
        state['shop_balance_due'] = dict(before=1020, price=600)
    elif fault == 'other_button':
        state['last_action'] = {'type': 'shop_buy_confirm'}
    elif fault == 'wrong_dialog':
        state['last_before']['shop_reading']['words']['DialogBody'] = [dict(text='确认购买此遗物吗？')]
    elif fault == 'same_read':
        seen.update(deepcopy(previous))
    elif fault == 'wrong_target':
        seen['map']['current'] = 1
    elif fault == 'other_landmark':
        previous['map']['nodes'][1]['kind'] = 'relic'
    elif fault == 'terminal':
        state['move_target']['terminal_shop_exit'] = dict(operation_id='b'*32)
    elif fault == 'other_initial_map':
        state['last_after']['map']['nodes'][1]['kind'] = 'shop'
    elif fault == 'wrong_recipient':
        seen['owned_unit_ids'] = [*state['owned_unit_ids'][:-1], 130901]
    elif fault == 'reused_initial_map':
        previous.update(deepcopy(state['last_after']))
    original = deepcopy(shop)
    assert shop_return_receipt(state, previous, seen, same_binding=fault != 'other_account') is None
    assert shop == original
