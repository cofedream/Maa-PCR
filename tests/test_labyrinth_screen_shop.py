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
    view = shelf(1100)
    offer = S.choose(port(), view, {}, None)
    assert offer == {'type': 'shop_refresh_quote', 'quote': {'gold': 1100, 'price': 600}}
    modal = dialog('refresh_confirmation', '刷新商店', 600)
    assert S.reconcile(offer, view, modal)
    assert not S.reconcile(offer, view, dialog('refresh_confirmation', '刷新商店', 900))
    confirm = S.choose(port(), modal, {'last_action': offer}, None)
    assert confirm['type'] == 'shop_refresh_confirm'
    assert S.choose(port(), modal, {}, None) is None
    assert not S.reconcile(confirm, modal, modal)
    assert not S.reconcile(confirm, modal, shelf(1100))
    assert S.reconcile(confirm, modal, shelf(500))
    assert S.choose(port(501), modal, {'last_action': offer}, None) is None
    for wrong_balance in (None, 1300, 800):
        other = dialog('refresh_confirmation', '刷新商店', 600, balance=wrong_balance)
        assert not S.reconcile(offer, view, other)
        assert S.choose(port(), other, {'last_action': offer}, None) is None


@pytest.mark.parametrize('balance,enabled,area', [(800, True, 5), (1100, False, 5), (1100, True, 3)])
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
    reading = shelf(1200)
    assert S.choose(port(suggest=unexpected), reading, {}, object())['type'] == 'shop_refresh_quote'
    assert S.choose(port(), dict(reading, shop_reading=dict(reading['shop_reading'],
                    stock_state='unknown')), {}, None) is None


def test_decision_ranks_only_visible_equal_cost_relics_with_confirmed_ids():
    def item(slot, uid, price):
        return {'verified': True, 'purchasable': True, 'kind': 'relic', 'name': str(uid),
                'slot': slot, 'catalog_id': uid, 'identity_source': 'static_icon',
                'balance': 700, 'price': price, 'current_stacks': 1,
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
