"""A missed lower-row proposal can be re-read once. A payment cannot."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import shop_execution as shop
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_reward_shop_upstream import harness, word


def shelf(y, *, coins=7820, string_keys=True):
    words = dict(Currency=[word('持有阿尔法金币')], Balance=[word(f'{coins:,}')])
    buttons = {}
    for slot, (name, price, x) in enumerate([
            ('攻击型职能的选择印记', 1820, 303), ('增益型职能的随机印记', 780, 688),
            ('干扰型职能的随机印记', 780, 1072)]):
        words[f'Name{slot}'] = [word(name)]
        words[f'Price{slot}'] = [word(str(price))]
        words[f'Buy{slot}'] = [dict(word('购买'), box=[x, y, 48, 25])]
        buttons[slot] = dict(enabled=True, luma=180., box=[x, y, 48, 25])
    balance, items = shop.parse_shop_inventory(words, buttons)
    # The Maa recognition callback crosses a JSON boundary before _readback.
    if string_keys:
        buttons = {str(slot): value for slot, value in buttons.items()}
    return dict(source='maa', same_frame=True, status='observed', state='shop',
                viewport='bottom', stock_state='exhausted', balance=balance,
                balance_reads=[balance, balance], items=items, words=words, buttons=buttons)


def reading(value, task_id):
    hit = dict(detail=value)
    node = dict(name=shop.NODE, completed=True, recognition=dict(all=[hit], filtered=[hit], best=hit))
    return dict(native_ok=True, tasker_inited=True, task_id=task_id, nodes=[node])


def missed(**changes):
    # This is the legacy Timings input proof used by native.run(reset_hits=...).
    proof = dict(entry='LabyShopActionOnce', started=True, finished=True, failed=True,
                 recognition_failed=True, action_started=False, non_input_actions=[])
    proof.update(changes)
    return native.NativeInputNotSent(dict(native_ok=False, tasker_inited=True, task_id=11,
        nodes=[], native_evidence=proof, input_execution='not_sent'))


@pytest.fixture
def visit():
    batch, stamp = harness()
    adapter = shop.MaaShop.__new__(shop.MaaShop)
    adapter.stamp, adapter.tasker, adapter.observer = stamp, NS(), NS()
    adapter.scene = NS(observer=NS())
    adapter.blocked, adapter.pending, adapter.spent = False, None, set()
    case = NS(batch=batch, adapter=adapter, original=shelf(514), fresh=shelf(522),
              failures=[missed()], inputs=[], reads=[], slot=1)

    def capture():
        receipt = reading(case.fresh, 12 + len(case.reads))
        case.reads.append(receipt)
        return shop._readback(receipt), receipt

    def send(state, box, **params):
        intent = batch.journal.last_event()
        assert intent['state'] == 'in_flight'
        case.inputs.append((state, box, params))
        if case.failures:
            raise case.failures.pop(0)
        return dict(native_ok=True, tasker_inited=True, task_id=13)

    def propose():
        selected = dict(case.original['items'][case.slot])
        identity = selected['relic']['relic_id'] if selected['kind'] == 'relic' else selected['item_id']
        fields = dict(enter_id=1, item_id='1:40601:0:0:' + identity, phase='shop_confirmation')
        return adapter._propose_item(batch, enter_id=1, current=case.original, receipt=reading(case.original, 10),
                                     selected=selected, fields=fields)

    adapter._capture, adapter._input = capture, send
    case.propose = propose
    return case


@pytest.mark.parametrize('string_keys', [True, False])
def test_shift_after_scroll_uses_new_box_and_separate_intent(visit, string_keys):
    visit.original, visit.fresh = (shelf(y, string_keys=string_keys) for y in (514, 522))
    clicked, current, receipt, selected = visit.propose()
    assert len(visit.reads) == 1 and receipt == visit.reads[0] and current == visit.fresh
    assert selected == current['items'][1]
    assert [(stage, box, params['name'], params['price'], params['purchase_balance'])
            for stage, box, params in visit.inputs] == [
                ('shop', [688, y, 48, 25], '增益型职能的随机印记', 780, 7820) for y in (514, 522)]
    first, declined, second, accepted = visit.batch.journal.events()
    assert all(e['operation'] == 'shop_proposal' for e in (first, declined, second, accepted))
    assert [e['state'] for e in (first, declined, second, accepted)] == ['in_flight', 'settled'] * 2
    assert first['operation_id'] == declined['operation_id'] != second['operation_id']
    assert second['operation_id'] == accepted['operation_id'] == clicked['operation_id']
    assert first['item_id'] == second['item_id']
    assert declined['result']['input_execution'] == 'not_sent'
    assert declined['result']['business_result_verified'] is False
    assert accepted['result']['input_action_verified'] is True


@pytest.mark.parametrize('change', [
    dict(entry='LabyShopScrollOnce'), dict(started=False), dict(finished=False), dict(failed=False),
    dict(recognition_failed=False), dict(action_started=True), dict(action_started=None),
])
def test_incomplete_or_contradictory_native_evidence_stops(visit, change):
    visit.failures = [missed(**change)]
    with pytest.raises(BatchStopped, match='native_input_not_sent'):
        visit.propose()
    assert len(visit.inputs) == 1 and not visit.reads


@pytest.mark.parametrize('change', [dict(input_execution='unknown'), dict(pre_input_validation_failed=True),
                                    dict(native_evidence={}), dict(native_ok=True), dict(tasker_inited=False),
                                    dict(task_id=None), dict(nodes=[{'action': {'name': 'Click'}}])])
def test_preflight_or_missing_noninput_proof_cannot_reopen_proposal(visit, change):
    visit.failures[0].receipt.update(change)
    with pytest.raises(BatchStopped, match='native_input_not_sent'):
        visit.propose()
    assert len(visit.inputs) == 1 and not visit.reads


@pytest.mark.parametrize('where,change', [
    ('shelf', dict(state='confirmation')), ('shelf', dict(viewport='top')),
    ('shelf', dict(stock_state='unknown')), ('shelf', dict(source='cache')),
    ('shelf', dict(same_frame=False)), ('shelf', dict(status='unknown')),
    ('shelf', dict(balance_reads=[7820])), ('shelf', dict(balance_reads=[7820, 7810])),
    ('selected', dict(slot=2)), ('selected', dict(name='干扰型职能的随机印记')),
    ('selected', dict(price=781)), ('selected', dict(item_id='other')),
    ('selected', dict(currency='jewels')), ('selected', dict(balance=7819)),
    ('selected', dict(choice_imprint=True)), ('selected', dict(role_class='攻击者')),
    ('selected', dict(verified=False)), ('selected', dict(purchasable=False)),
    ('selected', dict(box=[1072, 522, 48, 25])), ('other', dict(name='治疗型职能的随机印记')),
    ('button', dict(enabled=False)), ('button', dict(sold=True)),
    ('button', dict(box=[1072, 522, 48, 25])), ('other_button', dict(enabled=False, sold=True)),
])
def test_changed_or_untrusted_row_never_retargets_another_780_card(visit, where, change):
    view = visit.fresh
    targets = dict(shelf=view, selected=view['items'][1], other=view['items'][2],
                   button=view['buttons']['1'], other_button=view['buttons']['2'])
    targets[where].update(change)
    with pytest.raises(BatchStopped):
        visit.propose()
    assert len(visit.inputs) == 1 and len(visit.batch.journal.events()) == 2


def test_new_consistent_wallet_still_cannot_replace_original_wallet(visit):
    visit.fresh = shelf(522, coins=7040)
    with pytest.raises(BatchStopped):
        visit.propose()
    assert len(visit.inputs) == 1


@pytest.mark.parametrize('reused', [10, 11])
def test_reused_read_or_action_id_is_not_a_fresh_observation(visit, reused):
    visit.adapter._capture = lambda: (visit.fresh, reading(visit.fresh, reused))
    with pytest.raises(BatchStopped, match='native_input_not_sent'):
        visit.propose()
    assert len(visit.inputs) == 1


def test_swapping_two_valid_random_imprints_at_same_price_cancels_proposal(visit):
    view = visit.fresh
    words = view['words']
    words['Name1'], words['Name2'] = words['Name2'], words['Name1']
    _, view['items'] = shop.parse_shop_inventory(words, {int(k): v for k, v in view['buttons'].items()})
    with pytest.raises(BatchStopped):
        visit.propose()
    assert len(visit.inputs) == 1


@pytest.mark.parametrize('box', [[1072, 522, 48, 25], [688, 336, 48, 25], [688, 570, 48, 25],
                                 [688, 522, 0, 25]])
def test_even_agreeing_item_and_button_boxes_must_fit_the_selected_lower_slot(visit, box):
    visit.fresh['items'][1]['box'] = visit.fresh['buttons']['1']['box'] = box
    with pytest.raises(BatchStopped):
        visit.propose()
    assert len(visit.inputs) == 1


@pytest.mark.parametrize('already_sold', [True, False])
def test_sold_seals_are_valid_only_if_the_same_slot_was_already_sold(visit, already_sold):
    for view in ([visit.original, visit.fresh] if already_sold else [visit.fresh]):
        view['items'].pop(2)
        view['buttons']['2'] = dict(enabled=False, sold=True)
    if already_sold:
        _, _, _, selected = visit.propose()
        assert selected['slot'] == 1 and len(visit.inputs) == 2
    else:
        with pytest.raises(BatchStopped):
            visit.propose()
        assert len(visit.inputs) == 1


@pytest.mark.parametrize('case', ['top', 'choice', 'partial', 'unverified', 'wrong_column'])
def test_original_proposal_must_itself_be_a_trusted_lower_random_card(visit, case):
    if case == 'top':
        visit.original = dict(shelf(336), viewport='top')
    elif case == 'choice':
        visit.slot = 0
    elif case == 'partial':
        visit.original['buttons'].pop('2')
    elif case == 'unverified':
        visit.original['items'][1]['verified'] = False
    else:
        visit.original['items'][1]['box'] = [1072, 514, 48, 25]
    with pytest.raises(BatchStopped):
        visit.propose()
    assert len(visit.inputs) <= 1 and not visit.reads


def test_second_miss_stops_with_two_closed_noninput_intents(visit):
    visit.failures.append(missed())
    with pytest.raises(BatchStopped, match='native_input_not_sent'):
        visit.propose()
    assert len(visit.inputs) == 2 and len(visit.reads) == 1
    closed = [e for e in visit.batch.journal.events() if e['state'] == 'settled']
    assert len(closed) == 2 and all(e['result']['input_execution'] == 'not_sent' for e in closed)


def test_unknown_result_preserves_unsettled_intent(visit):
    visit.failures = [BatchStopped('shop_input_unknown')]
    with pytest.raises(BatchStopped, match='shop_input_unknown'):
        visit.propose()
    assert len(visit.inputs) == 1 and not visit.reads
    assert visit.batch.journal.last_event()['state'] == 'in_flight'


@pytest.mark.parametrize('when', ['after_miss', 'after_read'])
def test_cancellation_prevents_second_intent(visit, when):
    visit.batch.stopped = lambda: bool(visit.inputs if when == 'after_miss' else visit.reads)
    with pytest.raises(BatchStopped, match='^stopped$'):
        visit.propose()
    assert len(visit.inputs) == 1 and len(visit.reads) == int(when == 'after_read')
    assert len(visit.batch.journal.events()) == 2


def test_recovered_proposal_does_not_retry_a_payment_miss(visit):
    dialog = dict(source='maa', same_frame=True, status='observed', state='confirmation',
                  words=dict(DialogBody=[word('要消耗阿尔法金币×780购买增益型职能的随机印记')],
                             Confirm=[word('确认')]))
    pages = iter([visit.original, visit.fresh, dialog, dialog])

    def capture():
        receipt = reading(next(pages), 20 + len(visit.reads))
        visit.reads.append(receipt)
        return shop._readback(receipt), receipt

    send = visit.adapter._input

    def inject_payment_failure(state, box, **params):
        if state == 'confirmation':
            visit.failures.append(missed())
        return send(state, box, **params)

    visit.adapter._capture, visit.adapter._input = capture, inject_payment_failure
    with pytest.raises(BatchStopped, match='native_input_not_sent'):
        visit.adapter.run(visit.batch, 1, 40601, area=4, characters=NS())
    assert [s for s, _, _ in visit.inputs] == ['shop', 'shop', 'confirmation']
    payments = [e for e in visit.batch.journal.events() if e['operation'] == 'purchase']
    assert [e['state'] for e in payments] == ['in_flight', 'settled']
    assert payments[-1]['result']['input_execution'] == 'not_sent'


def test_bottom_bounce_waits_for_two_matching_frames_before_proposing(visit, monkeypatch):
    frames = iter([shelf(y) for y in (506, 522, 522)])
    monkeypatch.setattr('pcr_maa.labyrinth.autoplay._poll_pause', lambda *args: None)
    adapter = visit.adapter
    adapter._scroll = lambda *_: {'native_ok': True}
    reads = []

    def capture():
        value = next(frames)
        reads.append(value)
        return value, reading(value, len(reads))

    adapter._capture = capture
    observed, receipt = adapter._change_row(visit.batch, 1, 40801, dict(balance=7820), 'bottom')
    assert receipt['task_id'] == len(reads) == 3
    assert observed['items'][1]['box'][1] == 522
    assert [row['operation'] for row in visit.batch.journal.events()] == ['shop_scroll'] * 2
    assert not visit.inputs


def test_bottom_scroll_does_not_accept_a_different_card(visit, monkeypatch):
    before, changed = shelf(506), shelf(522)
    changed['items'][1]['item_id'] += '-other'
    frames = iter((before, changed))
    monkeypatch.setattr('pcr_maa.labyrinth.autoplay._poll_pause', lambda *args: None)
    visit.adapter._scroll = lambda *_: {'native_ok': True}
    visit.adapter._capture = lambda: (next(frames), {'native_ok': True})
    with pytest.raises(BatchStopped, match='^shop_scroll_readback_unknown$'):
        visit.adapter._change_row(visit.batch, 1, 40801, dict(balance=7820), 'bottom')
    assert not visit.inputs


def _scroll_readings(visit, monkeypatch, frames, balance=7820, target="bottom"):
    frames = iter(frames)
    monkeypatch.setattr('pcr_maa.labyrinth.autoplay._poll_pause', lambda *args: None)
    visit.adapter._scroll = lambda *_: {'native_ok': True}

    def capture():
        value = next(frames)
        receipt = reading(value, len(visit.reads) + 1)
        visit.reads.append(receipt)
        return value, receipt

    visit.adapter._capture = capture
    return visit.adapter._change_row(visit.batch, 1, 50701, dict(balance=balance), target)


@pytest.mark.parametrize('sold_count,coins,role', [(1, 9475, '坦克'), (2, 1800, '增益')])
def test_bottom_scroll_waits_for_sold_seals_before_first_imprint(visit, monkeypatch, sold_count, coins, role):
    def lower(y, settled):
        value = shelf(y, coins=coins)
        words = value['words']
        words['Name0'] = [word(f'{role}型职能的随机印记')]
        words['Name1'] = [word('强化型职能的随机印记')]
        words['Price0'], words['Price1'] = [word('900')], [word('900')]
        buttons = value['buttons']
        for i in range(3 - sold_count, 3):
            words[f'Name{i}'] = [word('踏风鞋')]
            words[f'Price{i}'] = [word('1,350')]
            buttons[str(i)]['enabled'] = False
            if settled:
                buttons[str(i)] = dict(enabled=False, sold=True)
        _, value['items'] = shop.parse_shop_inventory(words, {int(i): b for i, b in buttons.items()})
        return value

    frames = [lower(506, False), lower(522, True), lower(522, True)]
    observed, receipt = _scroll_readings(visit, monkeypatch, frames, coins)
    assert receipt['task_id'] == 3
    assert not visit.inputs
    visit.failures.clear()
    selected = observed['items'][0]
    fields = dict(enter_id=1, item_id='1:50701:0:1:' + selected['item_id'], phase='shop_confirmation')
    visit.adapter._propose_item(visit.batch, enter_id=1, current=observed, receipt=receipt,
                                selected=selected, fields=fields)
    assert [(action, box, params['price']) for action, box, params in visit.inputs] == [
        ('shop', [303, 522, 48, 25], 900)]


def test_bottom_scroll_partial_frame_breaks_consecutive_reads(visit, monkeypatch):
    partial = shelf(522)
    partial['buttons'].pop('2')
    partial['stock_state'] = 'unknown'
    _, receipt = _scroll_readings(visit, monkeypatch, [shelf(522), partial, shelf(522), shelf(522)])
    assert receipt['task_id'] == 4
    assert not visit.inputs


def test_bottom_scroll_partial_frame_does_not_allow_a_card_change(visit, monkeypatch):
    changed = shelf(522)
    changed['items'][0]['price'] += 1
    with pytest.raises(BatchStopped, match='^shop_scroll_readback_unknown$'):
        _scroll_readings(visit, monkeypatch, [shelf(522), dict(shelf(522), stock_state='unknown'), changed])
    assert not visit.inputs


def test_bottom_scroll_all_sold_is_complete(visit, monkeypatch):
    sold = dict(shelf(522), items=[], buttons={str(i): dict(enabled=False, sold=True) for i in range(3)})
    observed, _ = _scroll_readings(visit, monkeypatch, [sold])
    assert observed == sold
    assert not visit.inputs


def test_bottom_scroll_unreadable_shelf_times_out_without_proposal(visit, monkeypatch):
    from itertools import repeat

    clock = iter(range(1000))
    monkeypatch.setattr(native, 'active_now', lambda: next(clock))
    partial = dict(shelf(522), stock_state='unknown')
    with pytest.raises(BatchStopped, match='^shop_scroll_readback_unknown$'):
        _scroll_readings(visit, monkeypatch, repeat(partial))
    assert 1 < len(visit.reads) < 30
    assert not visit.inputs
    assert all(row['operation'] == 'shop_scroll' for row in visit.batch.journal.events())


def top_shelf(y=338):
    value = dict(shelf(y), viewport='top', stock_state='ready')
    for i, name in enumerate(('杀戮之矛', '裂空拳套')):
        value['items'][i] = dict(kind='relic', slot=i, name=name, price=1350, balance=7820,
            box=value['buttons'][str(i)]['box'], verified=True, currency='run_coins',
            purchasable=True, rarity=1, current_stacks=8, catalog_id=13001+2*i,
            relic=dict(relic_id=name, mark='暴击', bonus=1, recognized=True))
    return value


@pytest.mark.parametrize('delta,reads', [(0,2), (5,2), (6,3), (7,3), (12,3)])
def test_top_scroll_needs_stable_boxes_before_replanning(visit, monkeypatch, delta, reads):
    first = top_shelf(338+delta)
    first['items'][0]['catalog_match'] = {'score': .98}
    result, receipt = _scroll_readings(visit, monkeypatch, [first, top_shelf(), top_shelf()], target='top')
    assert receipt['task_id'] == reads and result == top_shelf()
    assert not visit.inputs


@pytest.mark.parametrize('change', ['name','price','catalog_id','current_stacks','unknown','wallet',
                                    'sold','missing','other_page','unreadable','same_price_swap'])
def test_top_scroll_resets_on_uncertain_or_changed_frame(visit, monkeypatch, change):
    gap = top_shelf()
    if change == 'unknown':
        gap['stock_state'] = 'unknown'
    elif change == 'wallet':
        gap['balance_reads'][0] = 1
    elif change == 'sold':
        gap['buttons']['1'] = dict(sold=True, enabled=False)
        del gap['items'][1]
    elif change == 'missing':
        del gap['buttons']['2']
    elif change == 'other_page':
        gap['state'] = 'confirmation'
    elif change == 'unreadable':
        gap = None
    elif change == 'same_price_swap':
        a,b = gap['items'][:2]
        gap['items'][:2] = [dict(b, slot=0, box=a['box']), dict(a, slot=1, box=b['box'])]
    else:
        gap['items'][1][change] = '别的遗物' if change == 'name' else 42
    _, receipt = _scroll_readings(visit, monkeypatch, [top_shelf(), gap, top_shelf(), top_shelf()], target='top')
    assert receipt['task_id'] == 4 and not visit.inputs


def test_top_scroll_respects_stop_before_replanning(visit, monkeypatch):
    visit.batch.stopped = lambda: bool(visit.reads)
    with pytest.raises(BatchStopped, match='^stopped$'):
        _scroll_readings(visit, monkeypatch, [top_shelf(), top_shelf()], target='top')
    assert not visit.inputs


def test_upper_miss_records_the_target_without_retry_or_payment(visit, monkeypatch):
    messages = []
    monkeypatch.setattr(shop.player_log, 'text', messages.append)
    visit.original = top_shelf()
    with pytest.raises(BatchStopped, match='^native_input_not_sent$'):
        visit.propose()
    assert any('第 2 格 裂空拳套' in m and '1350 币' in m and '[688, 338' in m for m in messages)
    assert len(visit.inputs) == 1 and not visit.reads
    assert all(e['operation'] == 'shop_proposal' for e in visit.batch.journal.events())


def test_upper_shelf_never_stabilizes_no_proposal(visit, monkeypatch):
    from itertools import cycle
    clock = iter(range(1000))
    monkeypatch.setattr(native, 'active_now', lambda: next(clock))
    with pytest.raises(BatchStopped, match='^shop_scroll_readback_unknown$'):
        _scroll_readings(visit, monkeypatch, cycle([top_shelf(345), top_shelf()]), target='top')
    assert len(visit.reads) > 2 and not visit.inputs
