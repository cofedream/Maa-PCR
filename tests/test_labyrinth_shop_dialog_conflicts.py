"""Synthetic shop dialogs and final-frame guards. No controller or screenshots."""
import json
import re
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa import native
from pcr_maa.labyrinth import screen_shop, shop_execution as shop
from pcr_maa.labyrinth.batch import BatchStopped

NAME = '攻击型职能的选择印记'
QUOTE = dict(kind='role_imprint', name=NAME, price=780, gold=6002)
TITLES = {'confirmation': '购买确认', 'refresh_confirmation': '更新确认', 'complete': '购买完成'}


def word(text, x, y):
    return dict(text=text, box=[x, y, 90, 17], score=.99)


def reading(state, extra=(), *, name=NAME):
    refresh = state == 'refresh_confirmation'
    if refresh:
        body = [word('要更新商店吗？', 340, 215), word('所需阿尔法金币', 340, 265), word('780', 740, 265)]
    else:
        body = [word('消耗阿尔法金币×780', 340, 215),
                word(('购买了' if state == 'complete' else '是否购买') + name, 340, 265)]
    body.extend(word(label, 340, 295 + i * 20) for i, label in enumerate(extra))
    body += [word('持有阿尔法金币', 340, 420), word('6002', 640, 420)]
    if not refresh:
        body.append(word('5,222', 760, 420))
    return dict(state=state, source='maa', same_frame=True, status='observed',
                words=dict(DialogTitle=[word(TITLES[state], 530, 165)], DialogBody=body,
                           Confirm=[word('确认', 580, 500)]))


def recognize(value, *, click):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    seen = []

    def read(node, image):
        assert image is frame
        field = node.removeprefix('LabyShopRead_')
        seen.append(field)
        words = value['words'].get(field, [])
        return NS(hit=bool(words), raw_detail={'filtered': words})

    guard = {}
    if click:
        state = value['state']
        guard = dict(state=state, price=780)
        if state == 'confirmation':
            guard.update(name=NAME, identity_method='exact_ocr')
        elif state == 'refresh_confirmation':
            guard.update(dialog_balance=6002)
        else:
            guard.update(paid_quote=QUOTE, full_receipt=True)
    result = shop.ShopRecognition().analyze(NS(run_recognition=read), NS(
        image=frame, custom_recognition_param=json.dumps(guard)))
    assert seen.count('DialogBody') == seen.count('DialogTitle') == seen.count('Confirm') == 1
    return result


@pytest.mark.parametrize('extra', [
    ('攻击型职能的随机印记',), ('治疗型职能的选择印记',), ('隨機職能的選擇印記',),
    ('购买了全体选择印记。',), ('攻击型职能', '的随机印记'), ('治療型職能的自選印記',),
])
def test_conflicting_imprints_never_authorize_a_purchase(extra):
    value = reading('confirmation', extra)
    with pytest.raises(BatchStopped, match='shop_quote_changed'):
        shop._item_identity(value, NAME, 'role_imprint')
    assert recognize(value, click=False).box is None
    assert recognize(value, click=True).box is None


@pytest.mark.parametrize('extra', [
    (NAME,), ('攻击職能的選擇印記',), ('攻击型識能的選擇印記',), ('攻擊型職能的自選印記',),
    ('攻击型职能', '的选择印记'), ('职能',), ('选择印记',),
])
def test_agreeing_or_incomplete_secondary_labels_are_not_a_contradiction(extra):
    value = reading('confirmation', extra)
    assert shop._item_identity(value, NAME, 'role_imprint') == 'exact_ocr'
    assert recognize(value, click=True).box is not None


def test_ocr_split_name_and_traditional_synonyms_still_match():
    value = reading('confirmation', ('的选择印记',), name='攻击型职能')
    assert recognize(value, click=True).box is not None
    value['words']['DialogBody'][1]['text'] = '攻击型識能的選擇印記'
    assert shop._item_identity(value, NAME, 'role_imprint') == 'imprint_semantics'
    assert recognize(value, click=True).box is not None


@pytest.mark.parametrize('state', TITLES)
@pytest.mark.parametrize('extra', [
    ('通信错误',), ('错误代码：', '6002'), ('连接', '中断。'), ('错误提示',),
    ('返回标题',), ('回到标题界面',), ('重新连接',), ('日期变更',), ('日期已', '变更。'),
])
def test_interrupted_dialog_cannot_be_observed_clicked_or_settled(state, extra):
    value = reading(state, extra)
    assert recognize(value, click=False).box is None
    assert recognize(value, click=True).box is None
    with pytest.raises(BatchStopped):
        shop.confirmation_terms(value)
    if state == 'complete':
        assert not shop.paid_details_match(value, QUOTE, require_all=True)
        assert not screen_shop.paid_receipt_matches(screen_shop.observed_fields(value), QUOTE)


@pytest.mark.parametrize('state', TITLES)
def test_currency_6002_and_calendar_numbers_do_not_prove_an_interruption(state):
    value = reading(state, ('日期 2026/12/24', '04:00', '6,002'))
    assert shop.confirmation_terms(value)[1] == 780
    assert recognize(value, click=False).box is not None
    assert recognize(value, click=True).box is not None
    if state == 'complete':
        assert shop.paid_details_match(value, QUOTE, require_all=True)
        assert screen_shop.paid_receipt_matches(screen_shop.observed_fields(value), QUOTE)


@pytest.mark.parametrize('title', ['错误提示', '通信错误', '日期变更'])
def test_title_only_interrupt_is_kept_by_the_existing_ocr_and_vetoes_mixed_words(title):
    pattern = shop.shop_pipeline()['LabyShopRead_DialogTitle']['expected']
    assert re.fullmatch(pattern, title)
    value = reading('confirmation')
    value['words']['DialogTitle'].append(word(title, 640, 165))
    with pytest.raises(BatchStopped):
        shop.confirmation_terms(value)
    assert recognize(value, click=True).box is None


@pytest.mark.parametrize('error', ['错误代码：6002', '连接中断', '日期已变更。', '攻击型职能的随机印记'])
def test_pay_guard_and_receipt_reconciliation_check_their_own_frame(error):
    assert recognize(reading('confirmation'), click=True).box is not None
    assert recognize(reading('confirmation', (error,)), click=True).box is None
    value = reading('complete', (error,))
    assert not shop.paid_details_match(value, QUOTE, require_all=True)
    assert not screen_shop.paid_receipt_matches(screen_shop.observed_fields(value), QUOTE)
    assert recognize(value, click=True).box is None


@pytest.mark.parametrize('state', TITLES)
def test_price_6002_is_not_an_error_code(state):
    value = reading(state)
    for item in value['words']['DialogBody']:
        item['text'] = item['text'].replace('780', '6002').replace('5,222', '0')
    assert shop.confirmation_terms(value)[1] == 6002


def test_shelf_names_behind_a_refresh_are_not_a_purchase_identity():
    value = reading('refresh_confirmation', (NAME, '治疗型职能的选择印记'))
    assert shop.confirmation_terms(value)[1] == 780
    assert recognize(value, click=True).box is not None


@pytest.mark.parametrize('error', ['日期已变更。', '攻击型职能的随机印记'])
def test_fresh_capture_vetoes_a_previously_valid_purchase(error):
    buyer = shop.MaaShop.__new__(shop.MaaShop)
    quote = dict(QUOTE, item_id='test', enter_id=1)
    intent = dict(operation_id='ack', operation='purchase', state='in_flight', item_id='test', price=780)
    batch = NS(checkpoint=lambda: None, journal=NS(last_event=lambda: intent))
    buyer.pending, buyer.spent, buyer.blocked = (quote, batch), set(), False
    buyer._capture = lambda: (reading('confirmation', (error,)), {})
    buyer._input = lambda *args, **kwargs: pytest.fail('no input allowed on changed evidence')
    with pytest.raises(native.NativeInputNotSent):
        buyer.purchase_once(quote, 'ack')
    assert buyer.blocked
