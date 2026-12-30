"""Shop decisions retain unknown stock/refresh evidence until a bounded observation."""
from types import SimpleNamespace as NS
import time

import pytest

from pcr_maa.labyrinth import shop_execution as shops, autoplay
from pcr_maa import native
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Strategy
from pcr_maa.labyrinth.scene import Scene
from pcr_maa.labyrinth.strategies import MARKS
from pcr_maa.labyrinth.shop_planning import choose_shop
from test_labyrinth_reward_shop_upstream import harness


def shelf(*, state='exhausted', known=True, allowed=True, balance=3000):
    return dict(state='shop', items=[], balance=balance, stock_state=state,
        refresh_known=known, refresh_allowed=allowed, words={'Refresh':[dict(text='用600更新')] if known else []})


def make_shop(monkeypatch, states, *, area=5, start=5, refresh=True, stop=False, minimum_balance=0,
              final_shop=False, **strategy):
    batch, stamp = harness(Strategy.parse(dict(refresh_from_area=start, refresh_min_balance=minimum_balance, **strategy)))
    shop = shops.MaaShop.__new__(shops.MaaShop)
    shop.stamp, shop.tasker, shop.blocked = stamp, NS(), False
    shop.observer, shop.pending, shop.spent = NS(), None, set()
    log, reads, clock = [], [], [0.]
    monkeypatch.setattr(time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(autoplay, '_poll_pause', lambda *args: clock.__setitem__(0, clock[0] + .5))
    current = [dict(value) if value is not None else None for value in states]
    def capture():
        value = current.pop(0) if len(current) > 1 else current[0]
        reads.append(value)
        if stop and len(reads) >= 2:
            batch.stopped = lambda: True
        if value is None:
            raise BatchStopped('shop_readback_unknown')
        return value, {}
    shop._capture = capture
    def refreshed(*args):
        log.append('refresh')
        current[:] = [shelf(allowed=False, balance=0)]
    shop._refresh = refreshed
    class Runtime:
        observer = NS()
        def observe(self, **kwargs): return Scene('shop', {}, {})
        def perform(self, _, action): log.append(action); return {}
        def wait_for(self, *args, **kwargs): return Scene('map', {}, {'area':area})
    shop.scene = Runtime()
    run = lambda: shop.run(batch, 1, area * 10000 + 601, stacks=dict.fromkeys(MARKS, 0),
        area=area, refresh_shop=refresh, final_shop=final_shop)
    return run, log, reads, clock, shop


@pytest.mark.parametrize('balance,minimum,expected', [
    (800, 0, False), (1799, 0, False), (1800, 0, True),
    (1800, 1201, False), (1801, 1201, True),
])
@pytest.mark.parametrize('final_shop', [False, True])
def test_refresh_budget_for_each_shop(monkeypatch, balance, minimum, expected, final_shop):
    run, actions, _, _, _ = make_shop(monkeypatch, [shelf(balance=balance)],
        minimum_balance=minimum, final_shop=final_shop)
    assert run()['refresh_performed'] is expected
    assert actions == (['refresh', 'leave_shop'] if expected else ['leave_shop'])


def test_refresh_minimum_balance_legacy_and_roundtrip():
    assert Strategy.parse({}).refresh_min_balance == 0
    for amount in (0, 500, 2**31-1):
        assert Strategy.parse(Strategy(refresh_min_balance=amount).payload()).refresh_min_balance == amount
    for invalid in (-1, 2**31, True, 1.2):
        with pytest.raises(ValueError, match='invalid_refresh_min_balance'):
            Strategy.parse(dict(refresh_min_balance=invalid))


@pytest.mark.parametrize('area', [3, 5])
def test_shop_stops_after_two_confirmed_refreshes_even_with_legacy_start(monkeypatch, area):
    states = [shelf(balance=7000), shelf(balance=6400), shelf(known=False, balance=5800)]
    run, actions, reads, _, shop = make_shop(monkeypatch, states, area=area, start=5,
        minimum_balance=5000, shop_refresh_limit=2)
    shop._refresh = lambda *args: actions.append('refresh')
    assert run()['refresh_performed']
    assert actions == ['refresh', 'refresh', 'leave_shop']
    assert reads == states


@pytest.mark.parametrize('rarity', [None, 3])
def test_area3_does_not_buy_unknown_or_three_star_relic(monkeypatch, rarity):
    current = shelf(state='ready')
    current['items'] = [dict(kind='relic', currency='run_coins', price=2470, verified=True,
        slot=0, name='候选遗物', box=[233, 320, 100, 40], purchasable=True, current_stacks=0,
        rarity=rarity, relic=dict(relic_id='candidate', mark='加速', bonus=3))]
    run, actions, _, _, _ = make_shop(monkeypatch, [current], area=3, refresh=False,
        area3_shop_min_relic_rarity=3)
    assert run()['purchases'] == []
    assert actions == ['leave_shop']


@pytest.mark.parametrize('area', [1, 2, 4])
@pytest.mark.parametrize('start', [1, 4, 5])
def test_legacy_refresh_start_never_enables_other_areas(monkeypatch, area, start):
    run, log, _, _, _ = make_shop(monkeypatch, [shelf()], area=area, start=start)
    assert not run()['refresh_performed'] and log == ['leave_shop']


@pytest.mark.parametrize('area', [3, 5])
def test_refresh_switch_disables_both_refresh_areas(monkeypatch, area):
    run, log, _, _, _ = make_shop(monkeypatch, [shelf()], area=area, start=1, refresh=False)
    assert not run()['refresh_performed'] and log == ['leave_shop']


@pytest.mark.parametrize('final_shop', [True, False])
def test_area4_rejects_all_relic_tiers_and_choice_even_with_surplus(final_shop):
    choice = dict(kind='role_imprint', price=1820, choice_imprint=True)
    random = dict(kind='role_imprint', price=780, choice_imprint=False)
    for rarity in (1, 2, 3):
        relic = dict(kind='relic', price=1170, rarity=rarity)
        visit = dict(area=4, balance=10000, refresh_price=300, final_shop=final_shop)
        assert choose_shop(offers=[relic, choice], **visit).action == 'leave'
        assert choose_shop(offers=[relic, choice, random], **visit).offer is random


@pytest.mark.parametrize('start,refresh', [(5, True), (4, False)])
def test_area4_default_saving_and_disabled_refresh_stay_unchanged(monkeypatch, start, refresh):
    run, log, _, _, _ = make_shop(monkeypatch, [shelf()], area=4, start=start, refresh=refresh)
    assert not run()['refresh_performed'] and log == ['leave_shop']


@pytest.mark.parametrize('initial', [shelf(known=False, allowed=False), shelf(state='unknown')])
def test_unknown_refresh_or_stock_waits_then_refreshes_without_early_exit(monkeypatch, initial):
    run, log, reads, _, _ = make_shop(monkeypatch, [initial, initial, shelf()])
    assert run()['refresh_performed'] and log == ['refresh', 'leave_shop']
    assert len(reads) >= 3


def test_disabled_stock_without_titles_recovers_refresh(monkeypatch):
    run, log, _, _, _ = make_shop(monkeypatch, [shelf()])
    assert run()['refresh_performed'] and log[0] == 'refresh'


@pytest.mark.parametrize('obstruction', [None, dict(state='complete')])
@pytest.mark.parametrize('settles', [True, False])
def test_shop_entry_waits_for_the_previous_dialog_to_clear(monkeypatch, obstruction, settles):
    states = [obstruction, shelf()] if settles else [obstruction]
    run, log, reads, clock, shop = make_shop(monkeypatch, states, refresh=False)
    if settles:
        assert run()['page'] == 'map'
        assert reads == states and log == ['leave_shop']
    else:
        with pytest.raises(BatchStopped, match='^shop_readback_unknown$'):
            run()
        assert clock[0] == 30 and not log and shop.blocked


def test_permanently_unknown_stock_stops_in_original_budget_with_zero_inputs(monkeypatch):
    run, log, _, clock, shop = make_shop(monkeypatch, [shelf(state='unknown')])
    with pytest.raises(BatchStopped, match='^shop_readback_unknown$'):
        run()
    assert clock[0] == 30 and not log and shop.blocked


def test_stop_while_waiting_never_refreshes_or_leaves(monkeypatch):
    run, log, _, _, _ = make_shop(monkeypatch, [shelf(state='unknown')], stop=True)
    with pytest.raises(BatchStopped, match='^stopped$'):
        run()
    assert not log


@pytest.mark.parametrize('missing', [False, True])
def test_stock_status_uses_complete_buttons_not_missing_titles(missing):
    buttons = {slot:dict(enabled=False) for slot in range(3)}
    if missing:
        del buttons[2]
    assert shops._stock_state({}, buttons, []) == ('unknown' if missing else 'exhausted')


def test_parent_deadline_is_shorter_and_restored_after_unknown_stock(monkeypatch):
    run, log, _, clock, _ = make_shop(monkeypatch, [shelf(state='unknown')])
    token = native.RUN_DEADLINE.set(2.)
    try:
        with pytest.raises(BatchStopped, match='^shop_readback_unknown$'):
            run()
        assert clock[0] == 2. and native.RUN_DEADLINE.get() == 2. and not log
    finally:
        native.RUN_DEADLINE.reset(token)


def test_only_excluded_imprints_can_be_skipped_without_purchase_quotes():
    words = {f'Name{slot}':[dict(text='攻击型职能的随机印记')] for slot in range(3)}
    buttons = {slot:dict(enabled=True) for slot in range(3)}
    assert shops._stock_state(words, buttons, []) == 'unknown'
    words = {f'Name{slot}':[dict(text='攻击型职能的选择印记')] for slot in range(3)}
    assert shops._stock_state(words, buttons, []) == 'exhausted'
    words['Name2'] = [dict(text='未确定商品')]
    assert shops._stock_state(words, buttons, []) == 'unknown'


@pytest.mark.parametrize('enabled,expected', [(True,'unknown'),(False,'exhausted')])
def test_category_only_imprint_never_becomes_a_purchase(enabled,expected):
    from test_labyrinth_reward_shop_upstream import word
    words=dict(Currency=[word('持有阿尔法金币')],Balance=[word('1200')],
               Name0=[word('职能印记')],Price0=[word('900')])
    buttons={slot:dict(enabled=(slot==0 and enabled),box=[0,0,1,1]) for slot in range(3)}
    balance,items=shops.parse_shop_inventory(words,buttons)
    assert balance==1200 and not items
    assert shops._stock_state(words,buttons,items)==expected
    words['Attribute0']=[word('无系列')]
    assert shops._stock_state(words,buttons,items)==expected


def test_unmarked_relic_is_known_stock_without_a_series_purchase(monkeypatch):
    words = {'Name0': [dict(text='元素涌动宝珠')], 'Attribute0': [dict(text='无系列')]}
    buttons = {slot: dict(enabled=slot == 0) for slot in range(3)}
    state = shops._stock_state(words, buttons, [])
    assert state == 'exhausted'
    run, actions, _, _, _ = make_shop(monkeypatch, [shelf(state=state)], refresh=False)
    assert run()['purchases'] == [] and actions == ['leave_shop']
    words['Attribute0'] = [dict(text='系列')]
    assert shops._stock_state(words, buttons, []) == 'unknown'


def test_partial_stock_does_not_buy_known_imprint_before_other_slots_settle(monkeypatch):
    initial = shelf(state='unknown')
    initial['items'] = [dict(kind='role_imprint', purchasable=True)]
    run, log, _, _, _ = make_shop(monkeypatch, [initial, initial, shelf()])
    assert run()['refresh_performed'] and log == ['refresh', 'leave_shop']
