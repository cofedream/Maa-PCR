import pytest

from pcr_maa.labyrinth.decision_selection import adopted_choice


@pytest.mark.parametrize(('kind', 'name', 'identity'), [
    ('unit_choice', 'select_unit', 'unit_id'),
    ('relic_choice', 'select_relic', 'relic_id'),
    ('ticket_choice', 'select_ticket', 'ticket_id'),
])
def test_card_has_to_be_the_visible_card_the_service_selected(kind, name, identity):
    choices = [{'choice_num': 1, identity: 115001}, {'choice_num': 2, identity: 116001}]
    actions = [dict(row, type=name) for row in choices]
    frame = dict(scene=kind, choices=choices, candidate_actions=actions)
    reply = dict(action='select', choice_num=2)
    assert adopted_choice(kind, reply, frame, actions[1])
    assert not adopted_choice(kind, reply, frame, actions[0])
    assert not adopted_choice(kind, reply, frame, dict(actions[1], **{identity: 115001}))
    assert not adopted_choice(kind, dict(action='noop'), frame, actions[1])


def test_event_slot_must_match_the_enabled_event_control():
    action = dict(type='event_select', event_id=1110, choice_id=11102)
    frame = dict(scene='event', event_id=1110, candidate_actions=[action],
                 options=[dict(choice_num=1, choice_id=11102), dict(choice_num=2, choice_id=11101)])
    assert adopted_choice('event', dict(action='select', choice_num=1), frame, action)
    assert not adopted_choice('event', dict(action='select', choice_num=2), frame, action)


def test_shop_checks_the_item_quote_and_zero_based_slot():
    from pcr_maa.labyrinth.screen_shop import _item_quote
    item = dict(slot=1, kind='relic', reward_type=26, catalog_id=40001, reward_id=40001,
                name='遗物', price=250, verified=True, purchasable=True)
    shelf = dict(balance=720, items=[item])
    frame = dict(scene='shop', shop_reading=shelf)
    action = dict(type='shop_buy_quote', quote=_item_quote(shelf, item))
    reply = dict(action='select', choice_num=2)
    assert adopted_choice('relic_choice', reply, frame, action)
    assert not adopted_choice('relic_choice', reply, frame, dict(action, quote=dict(action['quote'], price=300)))
    assert not adopted_choice('relic_choice', reply, frame, dict(type='shop_leave'))


def test_route_requires_a_unique_reachable_visible_binding():
    nodes = [dict(id=1, block_id=10001, kind='start'), dict(id=2, block_id=10101, kind='link')]
    graph = dict(current=1, edges=[[1, 2]], nodes=nodes, complete=True, service_map=[dict(block_id=10101)])
    frame = dict(scene='map', block_id=10001, map=graph)
    action = dict(type='move', target=2, kind='link')
    reply = dict(action='move', next_block_id=10101)
    assert adopted_choice('path', reply, frame, action)
    graph['complete'] = False
    assert not adopted_choice('path', reply, frame, action)
    graph['complete'] = True
    nodes.append(dict(id=3, block_id=10101, kind='link'))
    graph['edges'].append([1, 3])
    assert not adopted_choice('path', reply, frame, action)
    assert not adopted_choice('path', reply, dict(scene='map'), action)


def test_same_local_party_is_not_evidence_of_adoption():
    reply = dict(action='team', parties=[[116001, 115001]])
    frame = dict(scene='team', page='boss')
    action = dict(type='formation_toggle', page='boss', tables=[['1150', '1160'], [], []],
                  plan_note='采用决策器推荐的队伍。关卡 501。')
    assert adopted_choice('team', reply, frame, action)
    assert not adopted_choice('team', reply, frame, dict(action, plan_note='使用本地编队。'))
    assert not adopted_choice('team', reply, frame, dict(action, tables=[['1150'], [], []]))
