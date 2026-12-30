"""Reconcile the screen-only owner's purchase against four real, read-only captures."""
from types import SimpleNamespace

from pcr_maa.labyrinth import screen_shop as shop
from pcr_maa.labyrinth.screen_run import _advance
from pcr_maa.labyrinth.shop_planning import choose_shop
from test_labyrinth_shop_relic_identity import AFTER, COMPLETE, CONFIRM, PRE, _image, replay


def test_shared_and_screen_strategy_on_the_same_recognized_shelf(replay):
    controller, tasker, recognizer = replay([_image(PRE)])
    # Neither the old preferred mark nor a locked focus can promote an expensive relic.
    levels = {'加速': 0, '会心': 0, '守备': 0, '强化': 1, '弱体': 0}
    port = SimpleNamespace(tasker=tasker, _screen_shop=recognizer, stop=lambda: False,
                           settings=dict(strategy=dict(relic_mark_priority=['强化'])))
    for focus in (None, '弱体'):
        port.progress = dict(region=5, relic_focus=focus, relic_stacks=levels)
        frame = shop.observe(port, SimpleNamespace(kind='shop'))
        plan = choose_shop(area=5, balance=frame['gold'], offers=frame['shop_reading']['items'])
        action = shop.choose(port, frame, port.progress, None)
        assert action['quote']['catalog_id'] == plan.offer['catalog_id'] == 12003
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
    # The historical run chose a three-star relic. The new planner would
    # choose the one-star offer. Reconcile the actual old intent separately.
    chosen = shop.choose(port, shelf, {'region': 3}, None)
    assert chosen['type'] == 'shop_buy_quote' and chosen['quote']['catalog_id'] == 12003
    quoted = next(item for item in shelf['shop_reading']['items'] if item['catalog_id'] == 32002)
    quote = shop._item_quote(shelf['shop_reading'], quoted)
    proposal = dict(type='shop_buy_quote', quote=quote)
    assert (quote['name'], quote['catalog_id'], quote['price']) == ('深渊蚀杖诅咒', 32002, 2850)
    assert shop.reconcile(proposal, shelf, confirmation)
    # A settled receipt still matches. An unpaid area-three preview cannot
    # create a fresh purchase of the old high-priced relic.
    progress = {'last_action': proposal, 'region': 3, 'last_before': shelf}
    assert shop.choose(port, confirmation, progress, None) is None
    accepted = dict(type='shop_buy_confirm', quote=dict(quote, identity_method='native_observed_catalog'))
    assert shop.reconcile(accepted, confirmation, complete)
    close = shop.choose(port, complete, {'last_action': accepted}, None)
    assert close['type'] == 'shop_buy_close'
    assert not shop.reconcile(close, complete, complete)
    assert not shop.reconcile(close, complete, shelf)
    assert shop.reconcile(close, complete, after)
    due = {'before': 5585, 'price': 2850}
    assert shop.choose(port, shelf, {'region': 3, 'shop_balance_due': due}, None) is None
    assert not controller.clicks and not controller.swipes



def test_screen_shop_obeys_areas_and_verified_refresh_count_despite_old_options(replay):
    controller, tasker, recognizer = replay([_image(PRE)])
    strategy = dict(refresh_from_area=5, shop_refresh_limit=1, area3_shop_min_relic_rarity=3)
    port = SimpleNamespace(tasker=tasker, _screen_shop=recognizer, stop=lambda: False,
                           settings=dict(strategy=strategy), progress=dict(region=3))
    before = shop.observe(port, SimpleNamespace(kind='shop'))
    reading = before['shop_reading']
    assert shop.choose(port, before, port.progress, None)['quote']['catalog_id'] == 12003
    reading['items'] = [item for item in reading['items'] if item.get('rarity') == 3]
    reading.update(refresh_allowed=True, refresh_enabled=True, stock_state='ready')
    reading['words']['Refresh'] = [dict(text='用200刷新商店')]
    # Isolate the refresh rule from the lower row after its verified scan.
    port.progress['shop_bottom_floor'] = 900
    quoted = shop.choose(port, before, port.progress, None)
    assert quoted == dict(type='shop_refresh_quote', quote=dict(gold=5585, price=200))

    dialog = dict(scene='shop', shop_state='refresh_confirmation')
    assert _advance(port.progress, quoted, before, dialog).get('shop_refresh_count', 0) == 0
    paid = dict(scene='shop', shop_state='shop', gold=5385)
    for action in (quoted, dict(quoted, type='shop_refresh_confirm')):
        assert shop.reconcile(action, before, paid)
        state = _advance(port.progress, action, before, paid)
        assert state['shop_refresh_count'] == 1
        assert 'shop_bottom_floor' not in state
        state['shop_bottom_floor'] = 900
        assert shop.choose(port, before, state, None) == {'type': 'shop_leave'}
        left = _advance(state, {'type': 'shop_leave_confirm'}, before, {'scene': 'map'})
        assert 'shop_refresh_count' not in left

    assert shop.choose(port, before, {'region': 4, 'shop_bottom_floor': 900}, None)['type'] == 'shop_leave'
    assert not controller.clicks and not controller.swipes
