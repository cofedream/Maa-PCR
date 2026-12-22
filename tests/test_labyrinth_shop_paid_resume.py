"""A relic payment survives a misspelled shelf label, never a contradictory payment record."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_shop as shop, screen_shop_resume as resume
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_paid_shop_owner import PaidShop
from test_labyrinth_relic_area_owner import open_owner
from test_labyrinth_unpaid_shop_owner import quote_checkpoint, word


def purchase():
    row, _ = quote_checkpoint()
    state = row['state']
    initial = state['last_before']
    initial['gold'] = initial['shop_reading']['balance'] = state['gold'] = 5860
    common = dict(kind='relic', identity_source='static_icon', current_stacks=10, reward_type=26,
                  verified=True, purchasable=True)
    item = dict(common, slot=2, price=2850, catalog_id=32002, reward_id=32002, name='深渊蚀杖退咒',
                catalog_name='深渊蚀杖诅咒', relic=dict(mark='弱体', bonus=3))
    other = dict(common, slot=1, price=1350, catalog_id=12004, reward_id=12004, name='破守帽退散',
                 catalog_name='破守帽退散', relic=dict(mark='弱体', bonus=1))
    initial['shop_reading']['items'] = [item, other]
    initial['relic_awards'] = {'2': dict(mark='弱体', current=10, bonus=3)}
    state.update(relic_stacks={'弱体': 10}, owned_relic_ids=[12001])
    quote = state['last_action']['quote'] = shop._item_quote(initial['shop_reading'], item)
    preview = state['last_after']
    preview['shop_reading']['dialog_catalog'] = dict(id=32002, name='深渊蚀杖诅咒', mark='弱体', bonus=3)
    body = preview['shop_reading']['words']['DialogBody']
    body[0]['text'], body[2]['text'], body[4]['text'] = '要消耗阿尔法金币×2850', '深渊蚀杖诅咒', '【削弱+3】'
    action = dict(type='shop_buy_confirm', quote=dict(quote, identity_method='native_observed_catalog'))
    row['pending'] = dict(id='5' * 32, action=action, before=deepcopy(preview))
    words = dict(DialogTitle=[word('购买完毕', 580, 177, 118)], Confirm=[word('确认', 607, 476, 61)],
                 DialogBody=[word('消耗阿尔法金币×2850', 529, 260, 224), word('购买了深渊蚀杖诅咒。', 553, 287, 170),
                             word('阿尔法金币', 380, 395, 107), word('5,860', 680, 395, 54), word('3,010', 856, 395, 58)])
    received = dict(scene='shop', handler='shop', shop_state='complete', frame='c' * 64,
                    shop_reading=dict(state='complete', source='maa', status='observed', same_frame=True, words=words))
    shelf = deepcopy(initial)
    shelf['gold'] = shelf['shop_reading']['balance'] = 3010
    shelf['frame'] = 'd' * 64
    shelf['shop_reading']['items'] = [dict(other, current_stacks=13)]
    return json.loads(json.dumps([row, received, shelf]))


@pytest.mark.parametrize('case', ['match', 'wrong_name', 'same_price_other', 'wrong_gold', 'extra', 'missing',
                                  'stale', 'wrong_icon', 'foreign_reward', 'wrong_series', 'uncertain', 'original_typo'])
def test_only_exact_catalog_receipt_can_correct_shelf_ocr(case):
    row, receipt, _ = purchase()
    action = row['pending']['action']
    quote = action['quote']
    reading = receipt['shop_reading']
    body = reading['words']['DialogBody']
    if case == 'wrong_name':
        body[1]['text'] = '购买了深渊蚀杖。'
    if case == 'same_price_other':
        body[1]['text'] = '购买了其他道具。'
    if case == 'wrong_gold':
        body[-1]['text'] = '3,009'
    if case == 'extra':
        body.append(body[-1])
    if case == 'missing':
        body.pop()
    if case == 'stale':
        reading['same_frame'] = False
    if case == 'wrong_icon':
        quote['catalog_id'] += 1
    if case == 'foreign_reward':
        quote['reward_id'] += 1
    if case == 'wrong_series':
        quote['mark'] = '会心'
    if case == 'uncertain':
        quote['identity_method'] = 'native_observed_icon'
    if case == 'original_typo':
        body[1]['text'] = '购买了深渊蚀杖退咒。'
    original = deepcopy(quote)
    assert shop.paid_receipt_matches(receipt, quote) == (case == 'match')
    assert shop.reconcile(action, row['pending']['before'], receipt) == (case == 'match')
    if case == 'match':
        port = SimpleNamespace(_screen_shop=SimpleNamespace(_input=lambda *args, **kw: (args, kw)))
        close = shop.choose(port, receipt, dict(last_action=action), None)
        assert close == dict(type='shop_buy_close', quote=original)
        args, params = shop.dispatch(port, close, receipt)
        assert args[0] == 'complete' and params['full_receipt'] is True
        assert params['paid_quote'] == dict(gold=5860, price=2850, name='深渊蚀杖诅咒')
    assert quote == original


def _tasks(row, receipt):
    before = row['pending']['before']['shop_reading']
    def event(name, data, number, click=False):
        chunk = dict(name='LabyShopActionGuard' if click else name, detail=dict(best=dict(detail=data)))
        control = dict(name='LabyShopActionControl', detail=dict(best=before['words']['Confirm'][0]))
        box = before['words']['Confirm'][0]['box']
        action = dict(action='Click' if click else 'DoNothing', success=True, action_id=number,
                      box=box, detail=dict(point=box[:2]))
        return dict(id=number, entry=name, success=True, starts=[dict(name=name, action_id=number)],
                    actions=[dict(name=name, action_details=action)], nodes=[dict(name=name,
                    action_details=action, reco_details=dict(detail=[control, chunk] if click else [chunk]))])
    scene = dict(payload=dict(frame_pixel_sha256=receipt['frame'], same_frame=True))
    return [event('LabySceneObserved', {}, 1), event('LabyShopStateObserved', before, 2),
            event('LabyShopActionOnce', before, 3, True), event('LabySceneObserved', scene, 4),
            event('LabyShopStateObserved', receipt['shop_reading'], 5), event('LabySceneObserved', scene, 6),
            event('LabyShopStateObserved', receipt['shop_reading'], 7), dict(entry='MaaTaskerPostStop')]


@pytest.mark.parametrize('case', ['closed', 'open', 'wrong_account', 'no_archive', 'duplicate', 'extra_click',
                                  'wrong_click', 'bad_preview', 'old_preview', 'wrong_slot', 'changed', 'wrong_balance',
                                  'no_gain', 'same_item', 'mixed_receipts', 'not_a_relic', 'untrusted', 'stale'])
def test_owner_verifies_payment_before_retiring_one_intent(tmp_path, monkeypatch, case):
    row, received, shelf = purchase()
    tasks = _tasks(row, received)
    if case == 'extra_click':
        tasks[6] = tasks[2]
    if case == 'wrong_click':
        tasks[2]['nodes'][0]['action_details']['detail']['point'] = [1, 1]
    if case == 'bad_preview':
        row['pending']['before']['shop_reading']['dialog_catalog']['id'] += 1
    if case == 'old_preview':
        row['state']['last_after']['shop_reading']['dialog_catalog']['id'] += 1
    if case == 'wrong_slot':
        row['pending']['action']['quote']['slot'] = 0
    if case == 'wrong_balance':
        shelf['gold'] = 3011
    if case == 'no_gain':
        shelf['shop_reading']['items'][0]['current_stacks'] = 10
    if case == 'same_item':
        shelf['shop_reading']['items'].append(row['state']['last_before']['shop_reading']['items'][0])
    if case == 'mixed_receipts':
        tasks[4] = deepcopy(tasks[4])
        tasks[4]['nodes'][0]['reco_details']['detail'][0]['detail']['best']['detail']['words']['DialogBody'].pop()
    if case == 'not_a_relic':
        row['pending']['action']['quote']['kind'] = 'role_imprint'
    if case == 'untrusted':
        row['state']['last_before']['shop_reading']['items'][0]['identity_source'] = 'ocr'
    owners = [] if case == 'no_archive' else [tmp_path] * (2 if case == 'duplicate' else 1)
    monkeypatch.setattr(resume, '_runs', lambda _: owners)
    monkeypatch.setattr(resume, 'closed_tasks', lambda *_: (tasks, 'f' * 64, 1, '', ()))
    game = PaidShop(received if case == 'open' else shelf, shelf)
    owner, area, game.path = open_owner(tmp_path, monkeypatch, row, game)
    owner.request.account_id = BINDING['account_id'] + (case == 'wrong_account')
    game.read_account_id = lambda: (_ for _ in ()).throw(BatchStopped('unverified'))
    game.restore_after_identity = lambda *_: pytest.fail('left the shop')
    original = game.observe
    def observe():
        value = original()
        if case == 'changed' and len(game.observations) > 1:
            value['gold'] += 1
        if case == 'stale' and value.get('closed_shop_receipt'):
            value['closed_shop_receipt']['revision'] -= 1
        return value
    game.observe = observe
    if case == 'stale':
        read = resume.read_closed_receipt
        monkeypatch.setattr(resume, 'read_closed_receipt', lambda *a: dict(read(*a), revision=0))
    def inspect(*_):
        raise BatchStopped('inspected_next_action')
    game.choose_action = inspect
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    after = json.loads(game.path.read_bytes())
    assert not game.inputs
    if case in ('closed', 'open'):
        assert str(stopped.value) == 'inspected_next_action'
        assert not after['pending'] and after['revision'] == row['revision'] + 1
        state = after['state']
        assert state['last_action'] == row['pending']['action']
        if case == 'closed':
            assert state['closed_shop_receipt']['operation_id'] == row['pending']['id']
            assert state['gold'] == 3010 and 'shop_balance_due' not in state
            assert state['owned_relic_ids'] == [12001, 32002] and state['relic_stacks']['弱体'] == 13
        else:
            assert state['shop_balance_due']['price'] == 2850
            assert state['owned_relic_ids'] == [12001]
    else:
        assert after == row and str(stopped.value) != 'inspected_next_action'
