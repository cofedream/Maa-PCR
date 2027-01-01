"""Protocol shop planning uses real quotes and reconsiders one purchase at a time."""
from dataclasses import asdict
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import shop_execution as shop
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Strategy
from pcr_maa.labyrinth.scene import Scene
from pcr_maa.labyrinth.shop_planning import choose_shop, refresh_floor
from pcr_maa.labyrinth.strategies import MARKS, Relic
from test_labyrinth_reward_shop_upstream import harness, word


def relic(slot, price, mark='加速', bonus=1, level=0):
    return dict(kind='relic', name=f'遗物{slot}', slot=slot, price=price,
                currency='run_coins', purchasable=True, verified=True, rarity=2,
                box=[235+slot*384, 325, 60, 25], current_stacks=level,
                relic=Relic(f'id{slot}', mark, bonus))


def imprint(slot, price, choice=False):
    return dict(kind='role_imprint', name='攻击型职能的选择印记' if choice else '攻击型职能的随机印记',
                slot=slot, price=price, currency='run_coins', purchasable=True, verified=True,
                item_id=f'imprint{slot}', choice_imprint=choice, box=[235+slot*384, 325, 60, 25])


@pytest.mark.parametrize('changed', ['price', 'name', 'item_id', 'currency', 'verified', 'balance'])
def test_compacted_imprint_hint_expires_on_any_changed_quote_or_balance(changed):
    lower = (imprint(0, 900), imprint(1, 1200))
    moved = dict(lower[0], slot=2)
    reading = dict(state='shop', viewport='top', balance=2000, balance_reads=[2000,2000],
                   same_frame=True, items=[moved])
    assert shop._remaining_imprints(lower, reading) == (dict(lower[1], slot=0),)
    if changed == 'balance':
        reading['balance_reads'][0] = 1999
    else:
        moved[changed] = {'price':1000, 'name':'other', 'item_id':'other', 'currency':'other',
                          'verified':False}[changed]
    assert shop._remaining_imprints(lower, reading) is None


def scoring_shelf():
    return [dict(relic(0, 1820, '弱体', 3, 14), catalog_id=32002),
            dict(relic(1, 900, '守备'), catalog_id=13001),
            dict(relic(2, 900, '强化'), catalog_id=14003)]


@pytest.mark.parametrize('change', [
    {'verified': False}, {'currency': 'jewels'}, {'price': True}, {'price': 0},
    {'purchasable': False}, {'slot': 3}, {'relic': Relic('bad', '弱体', 2, recognized=False)},
    {'rarity': None}, {'rarity': True}, {'rarity': 0}])
def test_unverified_offer_is_never_bought(change):
    assert not shop._verified_offers([dict(relic(0, 100), **change)], 1200, set(), set(), True, 'top')


@pytest.mark.parametrize('area', [1, 2, 3, 4, 5])
def test_rank_by_grade_and_identity_not_stack_or_price(area):
    first = dict(relic(0, 1170, '加速', 1, 15), rarity=1)
    second = dict(relic(1, 1820, '弱体', 2, 14), rarity=2)
    random, choice = imprint(2, 780), imprint(1, 1820, True)
    pick = lambda items: choose_shop(area=area, balance=4000, offers=items, final_shop=True).offer
    assert pick([random, second, first]) is (random if area == 4 else first)
    assert pick([random, second]) is (random if area == 4 else second)
    assert pick([choice, random]) is random
    assert pick([choice]) is None
    assert pick([second]) is (None if area == 4 else second)


def test_unknown_prices_and_identity_do_not_create_buying_power():
    assert refresh_floor([]) == 1200
    assert refresh_floor([imprint(0, 1820, True)]) == 780
    assert refresh_floor([dict(relic(1, 1350), rarity=1)]) == 900
    assert choose_shop(area=5, balance=6000, offers=[dict(imprint(0, 780), choice_imprint=None)]).offer is None
    assert choose_shop(area=None, balance=6000, offers=[relic(0, 780)]).action == 'leave'
    with pytest.raises(ValueError):
        choose_shop(area=5, balance=True, offers=[])


def test_idle_budget_only_buys_three_star_on_last_shelf_in_five():
    high = dict(relic(1, 2470, '弱体', 1), rarity=3)
    for area in range(1,6):
        for final in (True, False):
            options = dict(area=area, final_shop=final, balance=3000, offers=[high])
            assert (choose_shop(**options).offer is high) == (area == 5 and final)
            assert (choose_shop(**options, refresh_price=300).action == 'refresh') == (area in (3, 5))
    for balance in (1079, 1080):
        plan = choose_shop(area=3, balance=balance, offers=[high], refresh_price=300)
        assert (plan.action == 'refresh') == (balance == 1080)


def test_settings_default_keeps_old_checkpoints_and_unknown_planners_fail_closed():
    assert 'shop_planning' not in Strategy.parse({}).payload()
    assert Strategy.parse(Strategy(shop_planning='adaptive').payload()).shop_planning == 'adaptive'
    with pytest.raises(ValueError, match='invalid_shop_planning'):
        Strategy.parse(dict(shop_planning='unrecognized'))


def visit(monkeypatch, *, balance=3000, remaining=1, final=False, strategy=None, area=3,
          buy=True, refresh=False, shelf=None, mismatch=False, mode='value', owned_relic_ids=(), lower=None,
          unknown_top=False, can_recruit=True, compact=False):
    batch, stamp = harness(Strategy.parse({'shop_planning':'adaptive', **(strategy or {})}))
    batch.settings.policy = NS(mode=mode)
    adapter = shop.MaaShop.__new__(shop.MaaShop)
    adapter.stamp, adapter.observer, adapter.tasker = stamp, NS(), NS(stopping=False)
    adapter.blocked, adapter.spent, adapter.pending = False, set(), None
    log, plans = [], []
    batch.statistics.event = lambda kind, **values: plans.append((kind, values))
    state = {'page': 'shop', 'coins': balance, 'fee': 300}
    if shelf is None:
        shelf = [relic(0, 1200, '守备', 2), dict(relic(1, 800, '加速', 1), rarity=3)]

    state['viewport'] = 'top' if lower is not None else 'absent'

    def visible():
        return lower if state['viewport'] == 'bottom' else shelf

    def scroll(current, target):
        assert current['balance'] == state['coins']
        log.append(target)
        state['viewport'] = target
        return {'native_ok': True}

    adapter._scroll = scroll
    adapter._imprint_following = lambda batch, enter, item_id, roles, *a: [str(2000 + len(roles))]

    def capture():
        if state['page'] == 'shop':
            items = [dict(i, relic=asdict(i['relic'])) if i['kind'] == 'relic' else i for i in visible()]
            value = dict(state='shop', items=items, balance=state['coins'], viewport=state['viewport'],
                         stock_state='ready' if any(i['kind'] == 'relic' for i in items) else 'exhausted',
                         refresh_allowed=True, words={'Refresh': [word(f"用{state['fee']}更新")]})
            if compact or state['viewport'] in ('bottom', 'top'):
                value.update(source='maa', status='observed', same_frame=True, balance_reads=[state['coins']] * 2)
            if state['viewport'] == 'bottom':
                buttons = {i: dict(sold=True, enabled=False) for i in range(3)}
                for item in items:
                    enabled = item['price'] <= state['coins']
                    item.update(shop.imprint_identity(item['name']), balance=state['coins'], purchasable=enabled)
                    item['box'][1] = 500
                    buttons[item['slot']] = dict(enabled=enabled, box=item['box'])
                value['buttons'] = buttons
            if state['viewport'] == 'top':
                value['buttons'] = {i: dict(enabled=False, sold=True) for i in range(3)}
                for item in items:
                    item['balance'] = state['coins']
                    value['buttons'][item['slot']] = dict(enabled=item['purchasable'], box=item['box'])
            if unknown_top and state['viewport'] == 'top':
                value['stock_state'] = 'unknown'
        else:
            item = state['item']
            verb = '购买' if state['page'] == 'confirmation' else '购买了'
            price = item['price'] + int(mismatch)
            text = f"要消耗阿尔法金币×{price}{verb}{item['name']}"
            if item['kind'] == 'relic':
                text += f"【{item['relic'].mark}+{item['relic'].bonus}】"
            value = dict(state=state['page'], words={'DialogBody': [word(text)], 'Confirm': [word('确认')]})
        return value, value

    def send(stage, box, **kwargs):
        log.append(stage)
        if stage == 'shop':
            assert kwargs['purchase_balance'] == state['coins']
            state.update(item=next(i for i in visible() if i['box'] == box), page='confirmation')
        elif stage == 'confirmation':
            assert batch.journal.last_event()['operation'] == 'purchase'
            state['coins'] -= state['item']['price']
            state['page'] = 'complete'
        elif stage == 'complete':
            visible().remove(state['item'])
            if compact:
                if len(shelf)<3 and lower:shelf.append(lower.pop(0))
                for row, y in ((shelf,325),(lower,500)):
                    for slot,item in enumerate(row):
                        item.update(slot=slot,box=[235+384*slot,y,60,25])
            state['page'] = 'shop'
        return {'native_ok': True}

    def refresh_shelf(*args):
        log.append('refresh')
        state['coins'] -= state['fee']
        state['fee'] = 600
        shelf.clear()
        state['viewport'] = 'absent'
        return {'refresh_verified': True}

    adapter._capture, adapter._input, adapter._refresh = capture, send, refresh_shelf
    adapter.scene = NS(observer=NS(), observe=lambda **k: Scene('shop', {}, {}),
                       perform=lambda scene, action: log.append(action) or {},
                       wait_for=lambda *a, **k: Scene('map', {}, {'area': area}))
    batch.port.buy_relic = lambda quote, oid: adapter.purchase_once(quote, oid, batch=batch)
    monkeypatch.setattr(shop, '_readback', lambda value: value)

    def run():
        return adapter.run(batch, 1, area * 10000 + 601, stacks=dict.fromkeys(MARKS, 0),
                           owned=tuple(str(1000+i) for i in range(15)), characters=NS() if can_recruit else None,
                           area=area, refresh_shop=refresh, buy_relics=buy, final_shop=final,
                           remaining_shops=remaining, owned_relic_ids=owned_relic_ids)
    return run, batch, state, log, plans


def test_compacted_imprints_stay_in_budget_without_rescanning_after_each_relic(monkeypatch):
    # Three lower imprints move up one by one as the upper relics are bought.
    # The two identically named imprints are independent physical slots.
    shelf = [dict(relic(i, 1350, mark), rarity=1) for i, mark in enumerate(('守备','弱体','强化'))]
    lower = [imprint(i, 900) for i in range(3)]
    lower[2]['item_id'] = lower[0]['item_id']
    run, batch, state, actions, plans = visit(monkeypatch, balance=6750, mode='smart_score',
        shelf=shelf, lower=lower, compact=True)
    result = run()
    assert [p['price'] for p in result['purchases']] == [1350] * 3 + [900] * 3
    assert state['coins'] == 0 and len(result['roles']) == 18
    assert [a for a in actions if a in ('top','bottom')] == ['bottom','top']
    assert actions.count('confirmation') == actions.count('complete') == 6
    assert [e['state'] for e in batch.journal.events() if e['operation']=='purchase'] == ['in_flight','settled'] * 6


@pytest.mark.parametrize('after_fee,minimum,refreshes', [(899, 0, 0), (900, 0, 1), (1199, 1200, 0), (1500, 0, 1)])
def test_empty_shelf_keeps_the_confirmed_discount_only_until_refresh(monkeypatch, after_fee, minimum, refreshes):
    # Three discounted relics and the entire lower row disappear. After the
    # first refresh the fixture supplies no new quote, so the full floor applies.
    shelf = [dict(relic(i, 1350, mark), rarity=1) for i, mark in enumerate(('守备', '弱体', '强化'))]
    run, _, state, actions, _ = visit(monkeypatch, balance=6750 + 300 + after_fee, area=3,
        strategy={'shop_planning': 'legacy', 'refresh_min_balance': minimum},
        shelf=shelf, lower=[imprint(i, 900) for i in range(3)], refresh=True, compact=True)
    assert [p['price'] for p in run()['purchases']] == [1350] * 3 + [900] * 3
    assert actions.count('refresh') == refreshes
    assert state['coins'] == after_fee + (0 if refreshes else 300)


def test_each_purchase_uses_its_own_confirmed_intent_without_reserving_a_share(monkeypatch):
    run, batch, state, log, plans = visit(monkeypatch, balance=3900, remaining=3,
        shelf=[dict(relic(0, 1820), rarity=2), dict(relic(1, 1170), rarity=1), imprint(2, 780)])
    result = run()
    assert [p['price'] for p in result['purchases']] == [1170, 1820, 780]
    assert state['coins'] == 130 and len(result['roles']) == 16
    assert log == ['shop', 'confirmation', 'complete'] * 3 + ['leave_shop']
    assert {p['reserved'] for _, p in plans} == {0}
    assert [e['state'] for e in batch.journal.events() if e['operation'] == 'purchase'] == ['in_flight', 'settled'] * 3


@pytest.mark.parametrize('mode', ['value', 'smart_score', 'stable', 'score', 'fast'])
@pytest.mark.parametrize('setting', ['legacy', 'adaptive'])
def test_confirmed_catalog_and_same_named_relic_do_not_add_more_points(monkeypatch, mode, setting):
    first = scoring_shelf()[1]
    second = dict(first, slot=0, box=[235, 325, 60, 25])
    del second['catalog_id']
    run, _, state, actions, plans = visit(monkeypatch, balance=4000, mode=mode,
        strategy={'shop_planning': setting}, shelf=[first, second, scoring_shelf()[2]],
        owned_relic_ids=[14003])
    assert len(run()['purchases']) == 1
    assert state['coins'] == 3100 and actions.count('confirmation') == 1
    assert [p['estimated_base_points'] for _, p in plans] == [200, None]


@pytest.mark.parametrize('area', [1, 2, 3, 4, 5])
def test_old_area_limits_cannot_change_refresh_areas_or_make_choice_eligible(monkeypatch, area):
    run, _, state, actions, _ = visit(monkeypatch, area=area, refresh=True,
        strategy=dict(refresh_from_area=5, shop_refresh_limit=1),
        shelf=[imprint(0, 1820, True)])
    assert run()['refresh_performed'] == (area in (3,5))
    assert actions == (['refresh', 'leave_shop'] if area in (3,5) else ['leave_shop'])
    assert state['coins'] == (2700 if area in (3,5) else 3000)


@pytest.mark.parametrize('area', [3,4,5])
def test_scroll_to_end_read_both_random_cards_return_to_top_once(monkeypatch, area):
    # Identical titles do not imply identical characters. Verified wallet after
    # every purchase authorizes a fresh decision, never a replayed click.
    run, batch, state, actions, _ = visit(monkeypatch, area=area, balance=2400, final=True,
        shelf=[dict(relic(0, 2470), rarity=3)], lower=[imprint(0,1820,True), imprint(1,780), imprint(2,780)])
    result = run()
    assert [p['price'] for p in result['purchases']] == [780,780]
    assert actions == ['bottom'] + ['shop','confirmation','complete'] * 2 + ['top','leave_shop']
    assert state['coins'] == 840 and len(result['roles']) == 17
    assert [e['state'] for e in batch.journal.events() if e['operation'] == 'shop_scroll'] == [
        'in_flight','settled','in_flight','settled']


def test_unbought_choice_below_three_star_does_not_suppress_refresh(monkeypatch):
    run, _, state, actions, _ = visit(monkeypatch, area=5, final=True, balance=4000, refresh=True,
        strategy={'shop_refresh_limit':1}, shelf=[dict(relic(1, 2470), rarity=3)],
        lower=[imprint(0,1820,True)])
    assert run()['refresh_performed']
    assert state['coins'] == 3700
    assert actions == ['bottom','top','refresh','leave_shop']


def test_lower_row_never_enters_purchase_when_disabled(monkeypatch):
    run, _, state, actions, _ = visit(monkeypatch, area=4, buy=False, lower=[imprint(1,780)])
    assert not run()['purchases'] and actions == ['leave_shop']


@pytest.mark.parametrize('balance,can_recruit,scrolls', [
    (3400, True, ['bottom', 'top']), (3400, False, []), (0, True, []),
])
def test_area4_partial_top_allows_inspection_only(monkeypatch, balance, can_recruit, scrolls):
    # A verified random imprint does not settle the other two missing slots.
    # The same incomplete upper shelf is still unsafe after scrolling back.
    run, batch, state, actions, plans = visit(monkeypatch, area=4, balance=balance,
        refresh=True, shelf=[imprint(1, 780)], lower=[imprint(0, 1820, True)],
        unknown_top=True, can_recruit=can_recruit)
    result = run()
    assert actions == scrolls + ['leave_shop']
    assert state['coins'] == balance and result['purchases'] == [] and not result['refresh_performed']
    assert all(row['action'] != 'buy' for kind, row in plans if kind == 'shop')
    assert not any(e['operation'] in ('shop_proposal', 'purchase') for e in batch.journal.events())


def test_area4_only_the_independently_verified_lower_random_card_can_be_bought(monkeypatch):
    run, batch, state, actions, _ = visit(monkeypatch, area=4, balance=3400,
        refresh=True, shelf=[imprint(1, 780)], lower=[imprint(2, 780)], unknown_top=True)
    assert [item['price'] for item in run()['purchases']] == [780]
    assert state['coins'] == 2620
    assert actions == ['bottom', 'shop', 'confirmation', 'complete', 'top', 'leave_shop']
    paid = [e for e in batch.journal.events() if e['operation'] == 'purchase' and e['state'] == 'settled']
    assert len(paid) == 1 and paid[0]['item_id'].endswith(':imprint2')


@pytest.mark.parametrize('minimum,expected', [(2700, True), (2701, False)])
def test_refresh_checks_exact_reserve_and_limit_even_with_large_budget(monkeypatch, minimum, expected):
    run, _, state, log, _ = visit(monkeypatch, shelf=[imprint(0, 1820, True)], refresh=True,
        strategy=dict(refresh_min_balance=minimum, refresh_from_area=3, shop_refresh_limit=1))
    assert run()['refresh_performed'] is expected
    assert log == (['refresh', 'leave_shop'] if expected else ['leave_shop'])
    assert state['coins'] == 3000 - (300 if expected else 0)


def test_changed_quote_after_planning_stops_before_payment(monkeypatch):
    run, batch, state, log, _ = visit(monkeypatch, mismatch=True)
    with pytest.raises(BatchStopped, match='shop_quote_unknown'):
        run()
    assert state['coins'] == 3000 and log == ['shop']
    assert all(e['operation'] != 'purchase' for e in batch.journal.events())
