"""The shop wallet is evidence for spending and for post-purchase reconciliation."""
import json
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa.labyrinth import shop_execution as shop
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_reward_shop_upstream import harness, word
from test_labyrinth_shop_refresh114 import row_words


def observe(readings, *, guard=None, stopped=None):
    frame = np.full((720, 1280, 3), 200, np.uint8)
    # The wallet fixture has no scroll bar. A grey track without a thumb
    # is an unresolved viewport and cannot authorize even a funded purchase.
    frame[151:567, 1218:1223, :] = 245
    calls, receipts = [], []
    fields = {'Currency': '持有阿尔法金币', 'Refresh': '用300更新',
              'Name0': '攻击型职能的随机印记', 'Price0': '780', 'Buy0': '购买',
              'Name1': '治疗型职能的选择印记', 'Price1': '1820', 'Buy1': '购买',
              'Name2': '攻击型职能的选择印记', 'Price2': '1820', 'Buy2': '购买'}

    def recognize(name, image, override=None):
        key = name.removeprefix('LabyShopRead_')
        if key == 'Balance':
            rect = override[name]['roi'] if override else shop._READS[key][1]
            calls.append((image is frame, rect))
            value = readings[len(calls)-1]
            if value is None:
                return None
            values = value if isinstance(value, list) else [value]
            receipt = NS(hit=True, raw_detail={'filtered': [
                dict(text=text, box=[rect[0]+5, rect[1]+5, 20, 10], score=.99) for text in values]})
            receipts.append(receipt)
            return receipt
        if key not in fields:
            return None
        return NS(hit=True, raw_detail={'filtered': [
            dict(text=fields[key], box=shop._READS[key][1], score=.99)]})

    result = shop.ShopRecognition(stopped=stopped).analyze(
        NS(run_recognition=recognize), NS(image=frame, custom_recognition_param=json.dumps(guard or {})))
    return result, calls, receipts


@pytest.mark.parametrize('first,second,expected', [
    ('7,205', '7205', 7205), ('0', '0', 0), ('10，000', '10,000', 10000)])
def test_primary_and_independent_padded_wallet_agree(first, second, expected):
    observed, calls, _ = observe([first, second])
    assert observed.box is not None
    assert observed.detail['balance'] == expected
    assert observed.detail['balance_reads'] == [expected, expected]
    assert observed.detail['refresh_allowed'] is (expected >= 300)
    assert calls == [(True, [830, 625, 115, 48]), (True, [827, 622, 121, 54])]


@pytest.mark.parametrize('readings,expected', [
    ([None, '0', '0'], 0), (['7205', None, '7,205'], 7205),
    (['1,2,3', '8,900', '8900'], 8900)])
def test_empty_or_unusable_crop_does_not_starve_remaining_regions(readings, expected):
    observed, calls, receipts = observe(readings)
    assert observed.box is not None and observed.detail['balance'] == expected
    assert observed.detail['balance_reads'].count(expected) == 2
    assert len(calls) == 3 and calls[-1][0] is False
    assert receipts[-1].raw_detail['filtered'][0]['box'] == [5, 5, 20, 10]


@pytest.mark.parametrize('readings,reason', [
    (['900', '90'], 'shop_balance_conflict'),
    ([None, '10', '0'], 'shop_balance_conflict'),
    (['900', None, '90'], 'shop_balance_conflict'),
    (['900', ['900', '90']], 'shop_balance_conflict'),
    (['900', None, None], 'shop_balance_unconfirmed'),
    ([None, '900', None], 'shop_balance_unconfirmed'),
    ([None, None, None], 'shop_balance_unconfirmed'),
    (['9,00', '9,00', '9,00'], 'shop_balance_unconfirmed')])
@pytest.mark.parametrize('guard', [
    dict(state='shop', refresh_balance=900, price=300),
    dict(state='shop', name='攻击型职能的随机印记', price=780, slot=0)])
def test_conflict_or_one_read_never_authorizes_a_purchase_or_refresh(readings, reason, guard):
    observed, calls, _ = observe(readings, guard=guard)
    assert observed.box is None and observed.detail['status'] == 'unknown'
    assert observed.detail['reason'] == reason and not observed.detail['refresh_allowed']
    assert 'balance' not in observed.detail and len(calls) <= 3


def test_cancellation_at_the_cross_check_has_no_action():
    stops = iter((False, True))
    observed, calls, _ = observe(['900'], stopped=lambda: next(stops))
    assert observed.box is None and observed.detail['reason'] == 'stopped'
    assert len(calls) == 1


@pytest.mark.parametrize('balance,purchase_balance,allowed', [
    (900, 900, True), (890, 900, False), (770, 770, False)])
def test_purchase_control_rechecks_planned_wallet_and_current_affordability(balance, purchase_balance, allowed):
    observed, _, _ = observe([str(balance), str(balance)], guard=dict(
        state='shop', name='攻击型职能的随机印记', price=780, slot=0, purchase_balance=purchase_balance))
    assert (observed.box is not None) is allowed


def refresh_dialog(held):
    body = row_words()
    if held is None:
        body = body[:-2]
    else:
        body[-1]['text'] = f'{held:,}'
    return dict(state='refresh_confirmation', words={
        'DialogTitle': [dict(word('更新确认'), box=[530, 140, 160, 28])],
        'DialogBody': body, 'Confirm': [dict(word('确认'), box=[590, 500, 55, 25])]})


@pytest.mark.parametrize('held,accepted', [(3160, True), (3159, False), (3161, False), (None, False),
                                            ('31,60', False), ('3,,160', False), ('3,160,', False)])
def test_fresh_click_frame_requires_the_original_refresh_balance(held, accepted):
    words = refresh_dialog(3160 if isinstance(held, str) else held)['words']
    if isinstance(held, str):
        words['DialogBody'][-1]['text'] = held

    def recognize(name, image, *args):
        values = words.get(name.removeprefix('LabyShopRead_'), [])
        return NS(hit=bool(values), raw_detail=dict(filtered=values))

    guard = dict(state='refresh_confirmation', price=300, dialog_balance=3160)
    observed = shop.ShopRecognition().analyze(NS(run_recognition=recognize),
        NS(image=np.zeros((720, 1280, 3), np.uint8), custom_recognition_param=json.dumps(guard)))
    assert (observed.box is not None) is accepted


@pytest.mark.parametrize('held', [3159, 3161, None])
def test_refresh_conflict_or_missing_wallet_never_creates_a_paid_intent(monkeypatch, held):
    from pcr_maa.labyrinth import autoplay

    batch, stamp = harness()
    adapter = shop.MaaShop.__new__(shop.MaaShop)
    adapter.stamp, adapter.tasker = stamp, NS()
    adapter._probe_state = lambda *a: (refresh_dialog(held), {})
    adapter._capture = lambda: (refresh_dialog(held), {})
    calls, clock = [], [100.]
    adapter._input = lambda stage, *a, **k: calls.append(stage) or {}
    monkeypatch.setattr(shop.native, 'active_now', lambda: clock[0])
    monkeypatch.setattr(autoplay, '_poll_pause', lambda *a: clock.__setitem__(0, clock[0]+1))
    current = dict(balance=3160, refresh_allowed=True, words={'Refresh': [word('用300更新')]})
    token = shop.native.RUN_DEADLINE.set(102.)
    try:
        with pytest.raises(BatchStopped, match='shop_refresh_quote_unknown'):
            adapter._refresh(batch, 1, 30601, current, 0)
    finally:
        shop.native.RUN_DEADLINE.reset(token)
    assert clock[0] == (102. if held is None else 100.)
    assert calls == ['refresh']
    assert {event['operation'] for event in batch.journal.events()} == {'shop_refresh_proposal'}


def test_late_wallet_confirms_once_after_independent_readback():
    batch, stamp = harness()
    adapter = shop.MaaShop.__new__(shop.MaaShop)
    adapter.stamp, adapter.tasker = stamp, NS()
    adapter._probe_state = lambda *args: (refresh_dialog(None), {})
    current = dict(balance=3160, refresh_allowed=True, words={'Refresh': [word('用300更新')]})
    frames = iter([refresh_dialog(3160), dict(state='shop', balance=2860)])
    adapter._capture = lambda: (next(frames), {})
    calls = []
    adapter._input = lambda stage, *a, **k: calls.append((stage, k)) or {}
    assert adapter._refresh(batch, 1, 30601, current, 0)['refresh_verified']
    assert calls == [('refresh', dict(price=300, refresh_balance=3160)),
                     ('refresh_confirmation', dict(price=300, dialog_balance=3160))]


def test_valid_late_dialog_cannot_start_a_paid_intent_after_the_run_deadline(monkeypatch):
    batch, stamp = harness()
    adapter = shop.MaaShop.__new__(shop.MaaShop)
    adapter.stamp, adapter.tasker = stamp, NS()
    adapter._probe_state = lambda *a: (None, None)
    calls, clock = [], [100.]
    monkeypatch.setattr(shop.native, 'active_now', lambda: clock[0])
    adapter._input = lambda stage, *a, **kw: calls.append(stage) or {}

    def late(*args):
        clock[0] = 102.
        return refresh_dialog(3160), {}

    adapter._capture_once = late
    current = dict(balance=3160, refresh_allowed=True, words={'Refresh': [word('用300更新')]})
    token = shop.native.RUN_DEADLINE.set(102.)
    try:
        with pytest.raises(BatchStopped, match='shop_refresh_quote_unknown'):
            adapter._refresh(batch, 1, 30601, current, 0)
    finally:
        shop.native.RUN_DEADLINE.reset(token)
    assert calls == ['refresh']
    assert {event['operation'] for event in batch.journal.events()} == {'shop_refresh_proposal'}
