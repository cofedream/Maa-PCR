"""Reconcile the screen-only owner's purchase against four real, read-only captures."""
from types import SimpleNamespace

from pcr_maa.labyrinth import screen_shop as shop
from pcr_maa.labyrinth.screen_run import _advance
from pcr_maa.labyrinth.strategies import Relic, shop_relic
from test_labyrinth_shop_relic_identity import AFTER, COMPLETE, CONFIRM, PRE, _image, replay


def test_old_and_screen_strategy_on_the_same_recognized_shelf(replay):
    controller, tasker, recognizer = replay([_image(PRE)])
    # The screenshot supplies the shelf. Area, unoffered counts and focus are
    # controlled inputs shared by the two scorers in this comparison.
    levels = {'加速': 0, '会心': 0, '守备': 0, '强化': 1, '弱体': 0}
    port = SimpleNamespace(tasker=tasker, _screen_shop=recognizer, stop=lambda: False,
                           settings=dict(strategy=dict(relic_mark_priority=['强化'])))
    for focus, expected in [(None, 14003), ('弱体', 32002)]:
        port.progress = dict(region=5, relic_focus=focus, relic_stacks=levels)
        frame = shop.observe(port, SimpleNamespace(kind='shop'))
        old_items = [dict(i, relic=Relic(**i['relic'])) for i in frame['shop_reading']['items']]
        older = shop_relic(levels, old_items, balance=frame['gold'], area=5,
                           priority=['强化'], locked_focus=focus)
        action = shop.choose(port, frame, port.progress, None)
        assert action['quote']['catalog_id'] == older['catalog_id'] == expected
    assert not controller.clicks and not controller.swipes


def test_screen_only_shop_reconciles_a_purchase_before_allowing_more(replay):
    controller, tasker, recognizer = replay([_image(name) for name in (PRE, CONFIRM, COMPLETE, AFTER)])
    port = SimpleNamespace(tasker=tasker, _screen_shop=recognizer, settings={}, stop=lambda: False)
    pages = []
    for index, kind in enumerate(('shop', 'shop_confirmation', 'shop_complete', 'shop')):
        # Change the stored source frame independently of the decision being tested.
        controller.stage = index
        pages.append(shop.observe(port, SimpleNamespace(kind=kind)))
    shelf, confirmation, complete, after = pages
    assert [p['shop_state'] for p in pages] == ['shop', 'confirmation', 'complete', 'shop']
    assert shelf['gold'] == 5585 and after['gold'] == 2735
    proposal = shop.choose(port, shelf, {'region': 3}, None)
    assert proposal['type'] == 'shop_buy_quote'
    quote = proposal['quote']
    assert (quote['name'], quote['catalog_id'], quote['price']) == ('深渊蚀杖诅咒', 32002, 2850)
    assert shop.reconcile(proposal, shelf, confirmation)
    accepted = shop.choose(port, confirmation, {'last_action': proposal}, None)
    assert accepted['type'] == 'shop_buy_confirm'
    assert accepted['quote']['identity_method'] == 'native_observed_catalog'
    assert shop.reconcile(accepted, confirmation, complete)
    close = shop.choose(port, complete, {'last_action': accepted}, None)
    assert close['type'] == 'shop_buy_close'
    assert not shop.reconcile(close, complete, complete)
    assert not shop.reconcile(close, complete, shelf)
    assert shop.reconcile(close, complete, after)
    due = {'before': 5585, 'price': 2850}
    assert shop.choose(port, shelf, {'region': 3, 'shop_balance_due': due}, None) is None
    assert not controller.clicks and not controller.swipes



def test_screen_shop_respects_area_three_rarity_and_verified_refresh_count(replay):
    controller, tasker, recognizer = replay([_image(PRE)])
    strategy = dict(refresh_from_area=3, shop_refresh_limit=1, area3_shop_min_relic_rarity=3)
    port = SimpleNamespace(tasker=tasker, _screen_shop=recognizer, stop=lambda: False,
                           settings=dict(strategy=strategy), progress=dict(region=3))
    before = shop.observe(port, SimpleNamespace(kind='shop'))
    reading = before['shop_reading']
    reading['items'] = [dict(item, rarity=2) for item in reading['items'] if item['kind'] == 'relic']
    reading.update(refresh_allowed=True, refresh_enabled=True, stock_state='ready')
    reading['words']['Refresh'] = [dict(text='用200刷新商店')]
    quoted = shop.choose(port, before, port.progress, None)
    assert quoted == dict(type='shop_refresh_quote', quote=dict(gold=5585, price=200))

    dialog = dict(scene='shop', shop_state='refresh_confirmation')
    assert _advance(port.progress, quoted, before, dialog).get('shop_refresh_count', 0) == 0
    paid = dict(scene='shop', shop_state='shop', gold=5385)
    for action in (quoted, dict(quoted, type='shop_refresh_confirm')):
        assert shop.reconcile(action, before, paid)
        state = _advance(port.progress, action, before, paid)
        assert state['shop_refresh_count'] == 1
        assert shop.choose(port, before, state, None) == {'type': 'shop_leave'}
        left = _advance(state, {'type': 'shop_leave_confirm'}, before, {'scene': 'map'})
        assert 'shop_refresh_count' not in left

    reading['items'][0]['rarity'] = 3
    assert shop.choose(port, before, {'region': 3}, None)['type'] == 'shop_buy_quote'
    reading['items'][0]['rarity'] = 2
    assert shop.choose(port, before, {'region': 4}, None)['type'] == 'shop_buy_quote'
    assert not controller.clicks and not controller.swipes
