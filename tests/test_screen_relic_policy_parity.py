import json
from pathlib import Path
from types import SimpleNamespace

from pcr_maa.labyrinth import screen_shop
from pcr_maa.labyrinth.screen_relic_policy import bind_offers, policy, remember_view
from pcr_maa.labyrinth.screen_run import _advance, _settle_shelf_debit
from pcr_maa.labyrinth.strategies import Relic, shop_relic


def original_shelf():
    source = Path(__file__).with_name('data') / 'labyrinth-shop-relics-20261108.json'
    shop = json.loads(source.read_text(encoding='utf-8'))['expected']['shop']
    rows = [dict(slot=i['slot'], name=i['name'], kind='relic', verified=True, purchasable=True,
                 price=i['price'], currency='run_coins', balance=shop['balance'], catalog_id=i['relic_id'],
                 current_stacks=i['current'], relic=dict(relic_id=str(i['relic_id']), mark=i['mark'],
                                                        bonus=i['bonus'], recognized=True)) for i in shop['items']]
    return dict(scene='shop', shop_state='shop', region=5, gold=shop['balance'],
                shop_reading=dict(balance=shop['balance'], items=rows))


def test_observed_shelf_and_map_use_the_same_shop_strategy_and_focus_as_protocol():
    strategy = dict(relic_mark_priority=['强化'])
    port = SimpleNamespace(settings=dict(strategy=strategy))
    graph = dict(frame_sha256='f' * 64, relic_mark_counts=dict(frame_sha256='f' * 64,
                 values={'加速': 0, '会心': 0, '守备': 0}))
    for focus, expected in [(None, 14003), ('弱体', 32002)]:
        state = dict(region=5, relic_focus=focus)
        remember_view(state, dict(scene='map', map=graph, relic_count=3))
        view = screen_shop.bind_shelf(original_shelf(), state, policy(strategy, state))
        remember_view(state, view)
        assert state['relic_stacks'] == {'加速': 0, '会心': 0, '守备': 0, '弱体': 0, '强化': 1}
        legacy = shop_relic(state['relic_stacks'],
                            [dict(i, relic=Relic(**i['relic'])) for i in view['shop_reading']['items']],
                            balance=view['gold'], area=5, priority=['强化'], locked_focus=focus)
        order = screen_shop.choose(port, view, state, None)
        quote = order['quote']
        assert quote['catalog_id'] == legacy['catalog_id'] == expected
        pending = _advance(dict(state, last_before=view), dict(type='shop_buy_confirm', quote=quote),
                           dict(scene='shop'), dict(scene='shop', shop_state='complete'))
        assert pending['relic_focus'] == focus and pending['relic_stacks'] == state['relic_stacks']
        assert not _settle_shelf_debit(pending, dict(shop_state='shop', gold=view['gold']))
        assert _settle_shelf_debit(pending, dict(shop_state='shop', gold=view['gold'] - quote['price']))
        assert pending['relic_focus'] == ('弱体' if focus else '强化')
        assert pending['relic_stacks'][quote['mark']] == state['relic_stacks'][quote['mark']] + quote['bonus']


def test_partial_marks_and_external_reward_do_not_lock_an_unverified_focus():
    state = dict(region=5, relic_stacks_count=2, relic_focus='会心')
    view = dict(scene='relic_choice')
    rows = [(0, '弱体', 1, 1, True), (1, '强化', 3, 2, True)]
    bind_offers(view, rows, {}, policy({}, state))
    remember_view(state, view)
    assert set(state['relic_stacks']) == {'弱体', '强化'}
    chosen = dict(type='select_relic', relic_id=123, choice_num=1)
    after = dict(scene='relic_obtained', added_relic_ids=[123])
    result = _advance(state, chosen, view, after)
    assert result['relic_stacks'] == {'弱体': 2, '强化': 3}
    assert result['relic_focus'] == '会心'
    assert result['relic_stacks_count'] == 3
    remember_view(result, dict(scene='map', map={}, relic_count=4))
    assert 'relic_stacks' not in result
