from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_shop as S


def port(minimum=500, suggest=None):
    settings = {'buy_relics': True, 'refresh_shop': True,
                'strategy': {'refresh_from_area': 4, 'refresh_min_balance': minimum}}
    return SimpleNamespace(settings=settings, suggest=suggest)


def shelf(balance, price=600, *, enabled=True, items=(), stock='exhausted'):
    raw = {'state': 'shop', 'status': 'observed', 'same_frame': True, 'balance': balance,
           'words': {'Refresh': [{'text': f'用{price}更新', 'box': [0, 0, 1, 1]}]},
           'refresh_allowed': enabled and price <= balance, 'refresh_enabled': enabled,
           'items': list(items), 'stock_state': stock}
    return dict(S.observed_fields(raw), region=5)


def dialog(state, body, price, *, balance=1100):
    raw = {'state': state, 'status': 'observed', 'same_frame': True, 'words': {
        'DialogBody': [{'text': body, 'box': [1, 1, 1, 1]},
                       {'text': f'消耗阿尔法金币×{price}', 'box': [3, 1, 1, 1]}],
        'Confirm': [{'text': '确认', 'box': [50, 50, 50, 50]}]}}
    if state == 'refresh_confirmation' and balance is not None:
        raw['words']['DialogBody'].extend([{'text': '持有阿尔法金币', 'box': [10, 40, 20, 6]},
                                         {'text': f'{balance:,}', 'box': [40, 40, 10, 6]}])
    return S.observed_fields(raw)


def test_refresh_has_two_distinct_steps_and_a_debit():
    view = shelf(1800)
    offer = S.choose(port(), view, {}, None)
    assert offer == {'type': 'shop_refresh_quote', 'quote': {'gold': 1800, 'price': 600}}
    modal = dialog('refresh_confirmation', '刷新商店', 600, balance=1800)
    assert S.reconcile(offer, view, modal)
    assert not S.reconcile(offer, view, dialog('refresh_confirmation', '刷新商店', 900))
    confirm = S.choose(port(), modal, {'last_action': offer, 'region': 5}, None)
    assert confirm['type'] == 'shop_refresh_confirm'
    assert S.choose(port(), modal, {}, None) is None
    assert not S.reconcile(confirm, modal, modal)
    assert not S.reconcile(confirm, modal, shelf(1800))
    assert S.reconcile(confirm, modal, shelf(1200))
    assert S.choose(port(1201), modal, {'last_action': offer, 'region': 5}, None) is None
    for wrong_balance in (None, 1300, 800):
        other = dialog('refresh_confirmation', '刷新商店', 600, balance=wrong_balance)
        assert not S.reconcile(offer, view, other)
        assert S.choose(port(), other, {'last_action': offer, 'region': 5}, None) is None


@pytest.mark.parametrize('balance,enabled,area', [(800, True, 5), (1800, False, 5), (1800, True, 4), (1799, True, 5)])
def test_refresh_respects_reserve_button_and_area(balance, enabled, area):
    view = dict(shelf(balance, enabled=enabled), region=area)
    assert S.choose(port(), view, {}, None)['type'] == 'shop_leave'


def test_shop_debit_mismatch_blocks_new_purchase_and_leaving():
    due = {'before': 1100, 'price': 600}
    assert S.choose(port(), shelf(1100), {'shop_balance_due': due}, None) is None
    assert S.choose(port(), shelf(500), {'shop_balance_due': due}, None)['type'] == 'shop_leave'


def test_an_unrelated_confirmation_never_authorizes_spending():
    modal = dialog('confirmation', '购买其他印记', 600)
    quote = {'name': '正确印记', 'price': 600, 'gold': 1200, 'slot': 0, 'kind': 'role_imprint',
             'mark': None, 'bonus': None, 'catalog_id': None}
    offer = {'type': 'shop_buy_quote', 'quote': quote}
    assert S.choose(port(), modal, {'last_action': offer}, None) is None
    assert not S.reconcile(offer, shelf(1200), modal)


def test_partial_inventory_does_not_request_an_external_recommendation():
    def unexpected(*args):
        pytest.fail('partial shelf was submitted as a complete lineup')
    reading = shelf(1800)
    assert S.choose(port(suggest=unexpected), reading, {}, object())['type'] == 'shop_refresh_quote'
    assert S.choose(port(), dict(reading, shop_reading=dict(reading['shop_reading'],
                    stock_state='unknown')), {}, None) is None


def test_decision_ranks_only_visible_equal_cost_relics_with_confirmed_ids():
    def item(slot, uid, price):
        return {'verified': True, 'purchasable': True, 'kind': 'relic', 'name': str(uid),
                'slot': slot, 'catalog_id': uid, 'identity_source': 'static_icon',
                'balance': 700, 'price': price, 'current_stacks': 1, 'currency': 'run_coins', 'rarity': 1,
                'relic': {'relic_id': str(uid), 'mark': '弱体', 'bonus': 1, 'recognized': True}}

    view = shelf(700, stock='available', items=[item(0, 13001, 400), item(1, 13002, 400), item(2, 13003, 500)])
    def recommend(decision, kind, observed, before, progress):
        assert kind == 'relic_choice'
        assert observed == {'choices': [{'choice_num': 1, 'relic_id': 13001, 'count': 1},
                                        {'choice_num': 2, 'relic_id': 13002, 'count': 1}]}
        return {'action': 'select', 'choice_num': 2}
    action = S.choose(port(suggest=recommend), view, {}, object())
    assert (action['type'], action['quote']['reward_type'], action['quote']['reward_id'],
            action['quote']['price']) == ('shop_buy_quote', 26, 13002, 400)


def test_exit_needs_the_exit_body_on_the_native_action_frame():
    from pcr_maa.labyrinth.shop_execution import _is_exit_confirmation

    button = {'Confirm': [{'text': '确认'}]}
    assert _is_exit_confirmation('商店确认', '将退出商店。确定退出吗？一旦退出后，将无法再次进入。', button)
    assert not _is_exit_confirmation('确认', '将更新商店。所需阿尔法金币300持有阿尔法金币3160', button)
    assert not _is_exit_confirmation('商店确认', '将退出商店。确定退出吗？', {'Confirm': []})
    reading = {'state': 'exit_confirmation', 'same_frame': True, 'status': 'observed', 'words': button}
    view = S.observed_fields(reading)
    leave = {'type': 'shop_leave'}
    confirm = S.choose(port(), view, {'last_action': leave}, None)
    assert confirm == {'type': 'shop_leave_confirm'}
    assert S.choose(port(), view, {}, None) is None
    assert not S.reconcile(leave, {}, dialog('refresh_confirmation', '刷新商店', 300, balance=3160))
    assert S.reconcile(leave, {}, view) and S.reconcile(confirm, view, {'scene': 'map'})


def test_paid_receipt_matches_r595_item_price_and_both_balances():
    # Words and coordinates from the native R595 purchase-complete observation.
    def word(text, box):
        return {'text': text, 'box': box}
    title = word('购买完毕', [580, 177, 118, 37])
    before = word('8,120', [680, 395, 54, 20])
    after = word('6,770', [856, 395, 58, 21])
    paid = word('购买了防守铠甲。', [553, 287, 162, 21])
    label = word('阿尔法金币', [380, 395, 107, 23])
    amount = word('消耗阿尔法金币×1350', [529, 260, 224, 21])
    quote = {'name': '防守铠甲', 'price': 1350, 'gold': 8120}
    def page(*rows):
        return {'scene': 'shop', 'shop_state': 'complete', 'shop_reading': {
            'source': 'maa', 'status': 'observed', 'state': 'complete', 'same_frame': True,
            'words': {'DialogTitle': [title], 'DialogBody': list(rows),
                      'Confirm': [word('确认', [607, 476, 61, 35])]}}}
    receipt = page(title, amount, paid, label, before, after)
    assert S.paid_receipt_matches(receipt, quote)
    for mismatch in ({'name': '铠甲'}, {'name': '防守铠甲(改)'}, {'price': 1300}, {'gold': 8110}):
        assert not S.paid_receipt_matches(receipt, dict(quote, **mismatch))
    for rows in ([amount, paid, label, after], [amount, paid, label, before, after, after],
                 [amount, paid, label, before, dict(after, box=[856, 300, 58, 21])],
                 [amount, paid, label, dict(before, text='6,770'), dict(after, text='8,120')]):
        assert not S.paid_receipt_matches(page(*rows), quote)
    assert not S.paid_receipt_matches(receipt, {})
    assert not S.paid_receipt_matches(None, quote)
    recognized = dict(quote, identity_method='native_observed_catalog', kind='relic')
    last = {'last_action': {'type': 'shop_buy_confirm', 'quote': recognized}}
    assert S.choose(port(), receipt, last, None)['type'] == 'shop_buy_close'
    assert S.choose(port(), page(title, amount, dict(paid, text='购买了其他铠甲。'), label, before, after), last, None) is None
    assert S.choose(port(), page(title, amount, paid, label, before, dict(after, text='6,760')), last, None) is None
    # Older notices identify the purchase but omit the balance row.
    short = page(title, amount, paid)
    assert S.choose(port(), short, last, None)['type'] == 'shop_buy_close'
    assert not S.paid_receipt_matches(short, recognized)


def relic(slot, tier, price=1820, **extra):
    return dict(kind='relic', verified=True, purchasable=True, slot=slot, price=price, rarity=tier,
                currency='run_coins', name=f'遗物{slot}', current_stacks=15,
                relic=dict(relic_id=str(slot), mark='会心', bonus=1, recognized=True),
                box=[120, 120, 100, 30], **extra)


def imprint(slot, price=780, *, choice=False):
    return dict(kind='role_imprint', choice_imprint=choice, verified=True, purchasable=True, slot=slot,
                price=price, currency='run_coins', item_id=f'ticket{slot}',
                name='攻击型职能的选择印记' if choice else '攻击型职能的随机印记', box=[88, 420, 100, 30])


def page(area, viewport, *items, wallet=4400, stock='ready', enabled=True):
    view = shelf(wallet, price=300, items=items, enabled=enabled, stock=stock)
    view['region'] = area
    view['shop_reading']['viewport'] = viewport
    return view


@pytest.mark.parametrize('area', [1, 2, 3, 4, 5])
def test_player_rule_applies_in_all_areas_even_with_a_full_team(area):
    old = port()
    old.settings['strategy'].update(refresh_from_area=5, area3_shop_min_relic_rarity=3)
    progress = {'region': area, 'owned_unit_ids': list(range(20))}
    first = page(area, 'top', imprint(0), relic(1, 2), relic(2, 1, 1170))
    assert S.choose(old, first, progress, None)['quote']['slot'] == (0 if area == 4 else 2)
    second = page(area, 'top', imprint(0), relic(1, 2), imprint(2, 1820, choice=True))
    assert S.choose(old, second, progress, None)['quote']['slot'] == (0 if area == 4 else 1)
    lower = page(area, 'bottom', imprint(0, 1820, choice=True), imprint(1, 780))
    assert S.choose(old, lower, progress, None)['quote']['slot'] == 1
    empty = page(area, 'absent', imprint(0, 1820, choice=True), relic(1, 3, 2470))
    assert S.choose(old, empty, progress, None)['type'] == (
        'shop_refresh_quote' if area in (3, 5) else 'shop_leave')


def test_unknown_or_duplicate_relic_and_forged_imprint_do_not_authorize_payment():
    unknown = relic(0, None, 1170)
    disputed = dict(imprint(1, 780, choice=True), choice_imprint=False)
    held = relic(2, 1, 1170, catalog_id=12003)
    view = page(2, 'absent', unknown, disputed, held)
    assert S.choose(port(), view, {'known_relic_ids': [12003]}, None) == {'type': 'shop_leave'}
    assert S.choose(port(), view, {'region': 3}, None) is None


def test_only_area_five_can_spend_leftovers_on_three_stars_after_refresh():
    p = port()
    for area in (1, 2, 3, 4, 5):
        view = page(area, 'absent', relic(0, 3, 2470), enabled=False)
        action = S.choose(p, view, {}, None)
        assert action['type'] == ('shop_buy_quote' if area == 5 else 'shop_leave')
    assert S.choose(p, dict(view, final_shop=False), {}, None)['type'] == 'shop_leave'
    view['shop_reading']['refresh_known'] = False
    assert S.choose(p, view, {}, None) is None
    p.settings['refresh_shop'] = False
    assert S.choose(p, view, {}, None)['type'] == 'shop_buy_quote'


@pytest.mark.parametrize('area', [3, 4, 5])
def test_scroll_is_one_bound_action_per_direction_before_refresh_or_departure(area):
    from pcr_maa.labyrinth.screen_run import _advance
    p = port()
    p.progress = {'region': area}
    movements = []
    p._screen_shop = SimpleNamespace(_scroll=lambda reading, target: movements.append((reading['viewport'], target)))
    top = page(area, 'top', relic(0, 3, 2470), stock='unknown' if area == 4 else 'ready')
    down = S.choose(p, top, p.progress, None)
    assert down == {'type': 'shop_scroll', 'target': 'bottom', 'gold': 4400}
    S.dispatch(p, down, top)
    for changed in (page(area, 'top'), page(area, 'middle'), page(area, 'bottom', wallet=4399)):
        assert not S.reconcile(down, top, changed)
    lower = page(area, 'bottom', imprint(0, 1820, choice=True), stock='exhausted')
    assert S.reconcile(down, top, lower)
    p.progress = _advance(p.progress, down, top, lower)
    up = S.choose(p, lower, p.progress, None)
    assert up == {'type': 'shop_scroll', 'target': 'top', 'gold': 4400}
    S.dispatch(p, up, lower)
    assert movements == [('top', 'bottom'), ('bottom', 'top')]
    assert S.reconcile(up, lower, top)
    p.progress = _advance(p.progress, up, lower, top)
    assert p.progress['shop_bottom_floor'] == 780
    action = S.choose(p, top, p.progress, None)
    if area == 4:
        assert action == {'type': 'shop_leave'}
        left = _advance(p.progress, action, top, {'scene': 'map'})
        assert 'shop_bottom_floor' not in left
    else:
        assert action['type'] == 'shop_refresh_quote'
        fresh = page(area, 'top', wallet=4100)
        assert S.reconcile(action, top, fresh)
        renewed = _advance(p.progress, action, top, fresh)
        assert 'shop_bottom_floor' not in renewed
        assert renewed['shop_refresh_count'] == 1
        assert S.choose(p, fresh, renewed, None)['target'] == 'bottom'


def test_partial_scroll_or_unclassified_lower_stock_never_buys_or_refreshes():
    for viewport in ('middle', 'unknown', 'bottom'):
        assert S.choose(port(), page(3, viewport, imprint(1), stock='unknown'), {}, None) is None
    blocked = page(4, 'top', stock='unknown', wallet=0)
    assert S.choose(port(), blocked, {}, None) == {'type': 'shop_leave'}
    p = port()
    p.settings['buy_relics'] = False
    assert S.choose(p, page(4, 'top'), {}, None) == {'type': 'shop_leave'}


def test_old_choice_imprint_quote_cannot_be_confirmed_or_dispatched():
    from pcr_maa.labyrinth.batch import BatchStopped
    for forbidden in (True, False):
        item = imprint(0, price=1820 if forbidden else 780, choice=forbidden)
        previous = page(4, 'bottom', item)
        quote = S._item_quote(previous['shop_reading'], item)
        action = dict(type='shop_buy_quote', quote=quote)
        p = port()
        p.progress = {'region': 4, 'last_action': action, 'last_before': previous}
        p._screen_shop = SimpleNamespace(_input=lambda *args, **kwargs: args)
        modal = dialog('confirmation', item['name'], item['price'])
        accepted = S.choose(p, modal, p.progress, None)
        if forbidden:
            assert accepted is None
            accepted = dict(type='shop_buy_confirm', quote=dict(quote, identity_method='exact_ocr'))
            with pytest.raises(BatchStopped, match='shop_quote_changed'):
                S.dispatch(p, action, previous)
            with pytest.raises(BatchStopped, match='shop_quote_changed'):
                S.dispatch(p, accepted, modal)
        else:
            assert accepted['type'] == 'shop_buy_confirm'
            assert S.dispatch(p, accepted, modal)[0] == 'confirmation'
            p.settings['buy_relics'] = False
            assert S.choose(p, modal, p.progress, None) is None


def test_compacted_upper_imprint_row_does_not_probe_sold_cards():
    sold = [dict(imprint(i), purchasable=False) for i in range(3)]
    sold[0] = imprint(0, 1820, choice=True)
    # Only a choice imprint remains, and all three imprints are on top.
    upper = page(3, 'top', *sold, stock='exhausted')
    assert S.choose(port(), upper, {}, None)['type'] == 'shop_refresh_quote'
    assert S.choose(port(), dict(upper, region=4), {}, None)['type'] == 'shop_leave'
    sold[1]['purchasable'] = True
    assert S.choose(port(), upper, {}, None)['quote']['slot'] == 1


def test_duplicate_slots_and_conflicting_stacks_never_reach_the_advisor():
    from pcr_maa.labyrinth.batch import BatchStopped
    duplicate = page(3, 'top', relic(0, 1), imprint(0))
    with pytest.raises(BatchStopped, match='shop_item_conflict'):
        S.choose(port(), duplicate, {}, object())
    conflict = page(3, 'top', relic(0, 1), dict(relic(1, 1), current_stacks=7))
    with pytest.raises(BatchStopped, match='relic_stacks_conflicting'):
        S.choose(port(), conflict, {}, object())


def test_external_tiebreaker_cannot_promote_a_different_tier_or_held_relic():
    def no_request(*args):
        pytest.fail('one eligible low-tier relic should not trigger the advisor')
    only_new = page(3, 'top', relic(0, 1, 1170, identity_source='static_icon', catalog_id=12003),
                    relic(1, 1, 1170, identity_source='static_icon', catalog_id=14003),
                    relic(2, 2, 1170, identity_source='static_icon', catalog_id=24004))
    action = S.choose(port(suggest=no_request), only_new, {'owned_relic_ids': [12003]}, object())
    assert action['quote']['catalog_id'] == 14003


def test_no_rescan_of_an_exhausted_lower_row_after_late_relic_purchase():
    from pcr_maa.labyrinth.screen_run import _advance
    p = port()
    p.settings['refresh_shop'] = False
    original = page(5, 'top', relic(0, 3, 2470))
    assert S.choose(p, original, {}, None)['target'] == 'bottom'
    bottom = page(5, 'bottom', imprint(1, 1820, choice=True))
    up = S.choose(p, bottom, {}, None)
    state = _advance({'region': 5}, up, bottom, original)
    action = S.choose(p, original, state, None)
    assert action['type'] == 'shop_buy_quote' and action['quote']['price'] == 2470
    state = _advance(state, action, original, {'scene': 'shop', 'shop_state': 'confirmation'})
    assert state['shop_bottom_floor'] == 780
    assert S.choose(p, page(5, 'top', wallet=1930), state, None)['type'] == 'shop_leave'


@pytest.mark.parametrize('case', ['top_checked', 'no_lower_row', 'refresh_limit', 'legacy', 'not_final',
                                  'lower_unseen', 'one_star', 'imprint', 'refresh', 'unknown_refresh',
                                  'partial', 'duplicate', 'lower_pending'])
def test_unpaid_three_star_preview_needs_actual_leftover_evidence(case):
    from pcr_maa.labyrinth.batch import BatchStopped
    p = port()
    candidate = relic(0, 3, 2470, catalog_id=32002)
    view = page(5, 'top', candidate, enabled=False)
    reading = view['shop_reading']
    quote = S._item_quote(reading, candidate)
    action = dict(type='shop_buy_quote', quote=quote)
    p.progress = {'last_action': action, 'last_before': view, 'region': 5, 'shop_bottom_floor': 780}
    p._screen_shop = SimpleNamespace(_input=lambda *args, **kwargs: args)
    if case == 'no_lower_row':
        reading['viewport'] = 'absent'
        p.progress.pop('shop_bottom_floor')
    if case == 'legacy':
        reading.pop('viewport')
        p.progress.pop('shop_bottom_floor')
    if case == 'not_final':
        view['final_shop'] = False
    if case == 'lower_unseen':
        p.progress.pop('shop_bottom_floor')
    if case == 'one_star':
        reading['items'].append(relic(1, 1, 1170))
    if case == 'imprint':
        reading['items'].append(imprint(1))
    if case in ('refresh', 'refresh_limit', 'unknown_refresh'):
        reading.update(refresh_allowed=True, refresh_enabled=True)
    if case == 'refresh_limit':
        p.settings['strategy']['shop_refresh_limit'] = p.progress['shop_refresh_count'] = 1
    if case == 'unknown_refresh':
        reading['words']['Refresh'] = []
        reading['refresh_known'] = False
    if case == 'partial':
        reading['stock_state'] = 'unknown'
    if case == 'duplicate':
        p.progress['owned_relic_ids'] = [32002]
    if case == 'lower_pending':
        p.progress['shop_bottom_floor'] = True
    modal = dialog('confirmation', '遗物0【会心+1】', 2470)
    confirm = dict(type='shop_buy_confirm', quote=dict(quote, identity_method='exact_ocr'))
    assert S.reconcile(action, view, modal)  # The dialog matches even if buying is now disallowed.
    if case in ('top_checked', 'no_lower_row', 'refresh_limit'):
        assert S.choose(p, modal, p.progress, None) == confirm
        assert S.dispatch(p, action, view)[0] == 'shop'
        assert S.dispatch(p, confirm, modal)[0] == 'confirmation'
    else:
        assert S.choose(p, modal, p.progress, None) is None
        with pytest.raises(BatchStopped, match='shop_quote_changed'):
            S.dispatch(p, action, view)
        with pytest.raises(BatchStopped, match='shop_quote_changed'):
            S.dispatch(p, confirm, modal)


def test_old_area_four_refresh_preview_cannot_authorize_a_debit():
    from pcr_maa.labyrinth.batch import BatchStopped
    p = port()
    p._screen_shop = SimpleNamespace(_input=lambda *args, **kwargs: pytest.fail('forbidden refresh'))
    p.progress = dict(region=4, last_action=dict(type='shop_refresh_quote', quote=dict(gold=2800, price=300)))
    modal = dialog('refresh_confirmation', '刷新商店', 300, balance=2800)
    assert S.choose(p, modal, p.progress, None) is None
    with pytest.raises(BatchStopped, match='shop_quote_changed'):
        S.dispatch(p, dict(p.progress['last_action'], type='shop_refresh_confirm'), modal)
