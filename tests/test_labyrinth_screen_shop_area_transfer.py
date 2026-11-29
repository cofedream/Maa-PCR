from copy import deepcopy
from hashlib import sha256

import pytest

from pcr_maa.labyrinth import screen_map, screen_shop_area_transfer as shop_transfer
from pcr_maa.labyrinth.screen_map_checkpoint import update_map_checkpoint
from pcr_maa.labyrinth.screen_run import _advance


def digest(value):
    return sha256(str(value).encode()).hexdigest()


def map_view(region, read_id, *, gold):
    start = region == 5
    frame = digest(read_id)
    target_kind = 'ex' if start else 'shop'
    graph = dict(region=region, total_areas=5, frame_sha256=frame, actor_template='labyrista', current=0,
                 nodes=[dict(id=0, kind=None, active=False, box=[565, 262, 149, 166]),
                        dict(id=1, kind=target_kind, active=True, box=[915, 257, 150, 174])],
                 edges=[[0, 1]], rails=dict(frame_sha256=frame, pairs=[
                     dict(source=0, target=1, state='connected', evidence='bright_ribbon')]),
                 survey=dict(frame_sha256=frame, start=0 if start else None, end=None if start else 1,
                             columns=[[1]], expected_columns=8, map_layout_version='202611131613'),
                 unit_count=10, relic_count=2, gold=gold)
    return dict(handler='map', scene='map', map_read_id=read_id, map=graph, frame=frame, choices=[1],
                region=region, total_areas=5, unit_count=10, relic_count=2, gold=gold)


def leave_dialog(frame_id):
    words = {'DialogTitle': [{'text': '商店确认'}],
             'DialogBody': [{'text': '将退出商店。'}, {'text': '确定退出吗？'},
                            {'text': '一旦退出后，将无法再次进入。'}],
             'Confirm': [{'text': '确认'}]}
    return dict(scene='shop', handler='shop', shop_state='exit_confirmation', frame=digest(frame_id),
                shop_reading=dict(state='exit_confirmation', status='observed', source='maa',
                                  same_frame=True, words=words))


def case():
    origin = map_view(4, 40, gold=1000)['map']
    shelf = dict(scene='shop', handler='shop', shop_state='shop', gold=400, frame=digest(43),
                 shop_reading=dict(state='shop', status='observed', same_frame=True, source='maa',
                                   balance=400, items=[]))
    # The last shelf already reflects an expenditure of 600. Exiting is free.
    state = dict(run_id='2' * 32, guild_id=5, target_guild_id=5, actual_guild_id=5, entry_tickets=43,
                 last_action={'type': 'shop_leave'}, last_before=shelf, last_after=leave_dialog(44),
                 move_target=dict(map=origin, kind='shop', target=1,
                                  encounter=dict(scene='shop', kind='shop', frame=digest(41))),
                 gold=400, owned_unit_ids=list(range(11, 21)), owned_relic_ids=[40005, 21001])
    pending = dict(action={'type': 'shop_leave_confirm'}, before=leave_dialog(45), id='a' * 32)
    home = dict(handler='entry', scene='labyrinth_home', run_active=True, ticket_count=42, frame=digest(46))
    return state, pending, home, map_view(5, 47, gold=400), map_view(5, 48, gold=400)


def test_shop_exit_reconciles_same_balance_and_two_next_start_reads():
    state, pending, home, first, second = case()
    original = deepcopy(state)
    receipt = shop_transfer.shop_area_receipt(state, pending, first, second, same_binding=True, home=home)
    assert receipt['from_region'] == 4 and receipt['to_region'] == 5
    assert receipt['map_reads'] == [47, 48] and receipt['map_anchor']['current'] == 0
    assert receipt['shop_exit']['source_frame'] == state['move_target']['map']['frame_sha256']
    assert receipt['shop_exit']['exit_gold'] == receipt['gold'] == 400
    assert receipt['operation_id'] == pending['id'] and receipt['home_tickets'] == 42
    assert state == original
    assert shop_transfer.shop_area_receipt(state, pending, first, second, same_binding=True)['home_frame'] is None


def test_already_settled_shop_exit_survives_transient_old_map():
    state, pending, _, first, second = case()
    proof = shop_transfer.selected_shop_exit(state, pending)
    assert proof
    state['move_target']['terminal_shop_exit'] = proof
    state.update(last_action=pending['action'], last_before=pending['before'], last_after=map_view(4, 49, gold=400))
    receipt = shop_transfer.shop_area_receipt(state, None, first, second, same_binding=True)
    assert receipt['shop_exit'] == proof
    state['move_target']['terminal_shop_exit'] = dict(proof, source_frame=digest('different tile'))
    assert shop_transfer.shop_area_receipt(state, None, first, second, same_binding=True) is None


@pytest.mark.parametrize('shows_transition', [False, True])
def test_checkpoint_keeps_shop_intent_until_two_matching_paid_in_full_start_reads(shows_transition):
    state, pending, _, first, second = case()
    state['move_target']['terminal_shop_exit'] = shop_transfer.selected_shop_exit(state, pending)
    old_map = map_view(4, 49, gold=400)
    state.update(last_action=pending['action'], last_before=pending['before'], last_after=old_map)
    if shows_transition:
        assert update_map_checkpoint(state, {'scene': 'area_transition'})
    initial = deepcopy(state)
    assert not update_map_checkpoint(state, old_map, same_binding=True)
    assert not update_map_checkpoint(state, first, same_binding=True)
    assert not update_map_checkpoint(state, second, previous_map=second, same_binding=True)
    wrong_a, wrong_b = deepcopy(first), deepcopy(second)
    for page in (wrong_a, wrong_b):
        page['gold'] = page['map']['gold'] = 399
    assert not update_map_checkpoint(state, wrong_b, previous_map=wrong_a, same_binding=True)
    assert state == initial
    assert update_map_checkpoint(state, second, previous_map=first, same_binding=True)
    assert 'move_target' not in state and state['map_anchor']['region'] == 5
    receipt = state['last_area_transfer']
    assert receipt['map_reads'] == [47, 48] and receipt['shop_exit']['exit_gold'] == 400


def test_settled_next_area_after_shop_keeps_and_verifies_the_original_exit():
    state, pending, _, first, second = case()
    proof = shop_transfer.selected_shop_exit(state, pending)
    old = map_view(4, 49, gold=400)
    state = _advance(state, pending['action'], pending['before'], old)
    state['move_target']['terminal_shop_exit'] = proof
    assert not update_map_checkpoint(state, old, same_binding=True)
    transition = {'scene': 'area_transition', 'handler': 'map', 'frame': digest('area4 transition')}
    assert update_map_checkpoint(state, transition)
    action = screen_map.choose(None, transition, state, None)
    assert action == {'type': 'next_area', 'region': 4}
    assert screen_map.reconcile(action, transition, first)
    state = _advance(state, action, transition, first)
    assert state['last_action'] == action and state['region'] == 5
    for key, change in (('last_action', {'type': 'next_area', 'region': 3}),
                        ('last_before', dict(transition, scene='shop')),
                        ('last_after', dict(first, frame=digest('wrong frame')))):
        invalid = dict(state, **{key: change})
        assert not update_map_checkpoint(invalid, second, previous_map=first, same_binding=True)
        assert 'move_target' in invalid
    wrong_a, wrong_b = deepcopy(first), deepcopy(second)
    for page in (wrong_a, wrong_b):
        page['gold'] = page['map']['gold'] = 399
    assert not update_map_checkpoint(state, wrong_b, previous_map=wrong_a, same_binding=True)
    assert not update_map_checkpoint(state, second, previous_map=second, same_binding=True)
    assert update_map_checkpoint(state, second, previous_map=first, same_binding=True)
    assert state['last_area_transfer']['shop_exit'] == proof and 'move_target' not in state


@pytest.mark.parametrize('change', [
    lambda s, p, h, a, b: s.update(shop_balance_due={'before': 1000, 'price': 600}),
    lambda s, p, h, a, b: s.update(last_action={'type': 'shop_buy_close'}),
    lambda s, p, h, a, b: p.update(action={'type': 'shop_refresh_confirm'}),
    lambda s, p, h, a, b: s['last_after']['shop_reading']['words']['DialogBody'].append({'text': '购买了遗物'}),
    lambda s, p, h, a, b: p['before']['shop_reading'].update(same_frame=False),
    lambda s, p, h, a, b: p['before']['shop_reading']['words'].update(Confirm=[]),
    lambda s, p, h, a, b: s['last_before']['shop_reading'].update(balance=401),
    lambda s, p, h, a, b: s['move_target']['encounter'].update(scene='purchase'),
    lambda s, p, h, a, b: s['move_target']['map']['survey'].update(frame_sha256=digest('stale')),
    lambda s, p, h, a, b: s['move_target']['map']['nodes'][1].update(kind='relic'),
    lambda s, p, h, a, b: s['move_target']['map'].update(rails={}),
    lambda s, p, h, a, b: a.update(map_read_id=b['map_read_id']),
    lambda s, p, h, a, b: b['map']['survey'].update(start=1),
    lambda s, p, h, a, b: b['map'].update(region=4),
    lambda s, p, h, a, b: b['map'].update(actor_template='another'),
    lambda s, p, h, a, b: h.update(ticket_count=41),
    lambda s, p, h, a, b: h.update(run_active=False),
    lambda s, p, h, a, b: s.update(target_guild_id=4),
    lambda s, p, h, a, b: s.update(owned_unit_ids=[100, 200]),
])
def test_rejects_pending_debit_other_confirmation_or_changed_destination(change):
    state, pending, home, first, second = case()
    change(state, pending, home, first, second)
    assert shop_transfer.shop_area_receipt(state, pending, first, second, same_binding=True, home=home) is None


def test_consistent_wrong_balance_never_settles_and_requires_owner_binding():
    state, pending, home, first, second = case()
    assert shop_transfer.shop_area_receipt(state, pending, first, second, home=home) is None
    for page in (first, second):
        page['gold'] = page['map']['gold'] = 1000
    assert shop_transfer.shop_area_receipt(state, pending, first, second, same_binding=True, home=home) is None


@pytest.mark.parametrize('missing', [('relic_count',), ('unit_count',), ('unit_count', 'relic_count')])
def test_settled_exit_needs_actual_balance_but_not_unrelated_inventory(missing):
    state, pending, _, first, second = case()
    for page in (first, second):
        page['map']['survey']['start'] = None
        for field in missing:
            del page[field], page['map'][field]
    receipt = shop_transfer.shop_area_receipt(state, pending, first, second, same_binding=True)
    assert receipt['gold'] == 400 and receipt['map_anchor']['region'] == 5
    assert all(field not in receipt for field in missing)
    for page in (first, second):
        del page['gold'], page['map']['gold']
    assert shop_transfer.shop_area_receipt(state, pending, first, second, same_binding=True) is None


def test_single_inventory_read_does_not_claim_confirmed_count():
    state, pending, _, first, second = case()
    del first['relic_count'], first['map']['relic_count']
    receipt = shop_transfer.shop_area_receipt(state, pending, first, second, same_binding=True)
    assert receipt['unit_count'] == 10 and 'relic_count' not in receipt
