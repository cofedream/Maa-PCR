"""Independent exhaustive checks against the shared cross-shop optimizer."""
from itertools import combinations, product
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth.shop_budget import Stop, plan
from pcr_maa.labyrinth.shop_planning import choose_shop, future_stops
from test_labyrinth_shop_planning import imprint, relic, visit


def subsets(items):
    for n in range(len(items)+1):
        yield from combinations(items, n)


def test_adaptive_shelf_value_considers_scarce_and_rich_refreshes():
    from pcr_maa.labyrinth.shop_budget import shelf_points
    # At 1,350 the expensive shelf only allows an imprint, not a relic.
    assert shelf_points((Stop(5, 1350),), 75, 0) == pytest.approx((5 * 200 + 100) / 6)
    # At 4,350 the four shelves give 600 / 500 / 500 / 400 base points.
    assert shelf_points((Stop(5, 4350),), 75, 0) == 500
    assert shelf_points((Stop(5, 899, (300, 600)),), 75, 0) == 0
    assert shelf_points((Stop(4, 4050),), 75, 0) == 200


@pytest.mark.parametrize('unit_points', [0, 57, 88, 100])
def test_each_refresh_reveals_its_own_stock_after_paying(unit_points):
    from pcr_maa.labyrinth.shop_budget import shelf_points
    # First choose a basket using only the current shelf. The cost of the
    # second shelf is known, its contents are not.
    stocks = ((1, 1, 1), (1, 1, 2), (1, 1, 2), (1, 2, 2), (1, 2, 2), (2, 2, 3))
    menus = []
    for tiers in stocks:
        items = [((0, 1350, 2100, 2850)[t], 200) for t in tiers] + [(900, unit_points)] * 2
        menus.append({(sum(c for c, _ in row), sum(p for _, p in row)) for row in subsets(items)})

    def after(cash):
        return sum(max(p for c, p in menu if c <= cash) for menu in menus) / len(menus)

    for cash, reserve in product((1349, 2100, 2700, 4350, 7080, 10980), (0, 5000)):
        def score(spent, points):
            left = cash - spent - 600
            return points + (after(left) if left >= max(900, reserve) else 0)
        expected = sum(max(score(c, p) for c, p in menu if c <= cash) for menu in menus) / len(menus)
        assert shelf_points((Stop(5, cash, (600,)),), 75, reserve, unit_points) == pytest.approx(expected)


def test_future_imprints_use_the_current_pool_without_changing_the_opening_estimate():
    from pcr_maa.labyrinth.shop_budget import imprint_points, shelf_points
    roster = NS(everyone=set(range(5)), owned={0, 1, 42}, roles={}, groups={})
    assert imprint_points(roster) == 60
    assert imprint_points(None) == imprint_points(NS(everyone=set())) == 100
    route = (Stop(4, 0), Stop(4, 1800))
    assert shelf_points(route, 75, 0, imprint_points(roster)) == 120
    assert shelf_points(route, 75, 0) == plan(route, 75)[0] == 200
    # With no new characters left, a refresh for a 900-coin imprint earns nothing.
    roster.owned = set(range(5))
    args = dict(area=5, balance=1200, offers=[], refresh_price=300, floor=900,
                final_shop=True, adaptive=True, mode='smart_score')
    assert choose_shop(**args, roster=roster).action == 'leave'
    assert choose_shop(**args).action == 'refresh'


def test_final_shop_keeps_a_useful_relic_before_an_uncertain_last_refresh():
    # Reproduce a 7,080-coin second shelf. Both random classes have duplicates.
    units = set(range(10))
    roster = NS(everyone=units, owned={0, 1}, roles={}, groups={'攻击者': units, '坦克': units - {1}})
    item = relic(0, 2100)
    stock = [item, dict(imprint(1, 900), role_class='攻击者'), dict(imprint(2, 900), role_class='坦克')]
    result = choose_shop(area=5, balance=7080, offers=stock, adaptive=True, roster=roster,
                         refresh_price=600, floor=900, final_shop=True)
    assert result.offer is item


def test_shops_forecast_separate_pace_without_fronting_future_gold():
    from pcr_maa.labyrinth.event_forecast import EventForecast
    from test_labyrinth_score_economy import path
    route = path('12', '1237', '18', '16', '1378')
    state = dict(guild_id=5, enhance_node_ids=(11, 21, 31, 41), shop_strategy=dict(shop_planning='adaptive', boss_mode='single'),
                 route_mode='smart_score', shop_pace={2: 62, 3: 55}, gold=99_999, gold_verified=True)
    f = EventForecast(route=route, offset=3, state=state)
    stops = future_stops(f)
    # Earn 930 for a normal win, 1275 for an EX and 4125 for a first-team boss.
    assert [s.income for s in stops] == [2205, 4125 + 1275]
    assert choose_shop(area=2, balance=899, offers=[imprint(0, 900)], adaptive=True,
                       future=stops, floor=900).action == 'leave'


def test_final_shop_keeps_an_affordable_relic_that_secures_the_target():
    # Unknown stock after a refresh might have two cheaper relics. It can
    # also lack them, so secure the last 400 D5 points while they are visible.
    card = dict(relic(0, 2850), rarity=3)
    kwargs = dict(area=5, balance=3000, offers=[card], refresh_price=300,
                  adaptive=True, final_shop=True, floor=900)
    assert choose_shop(**kwargs).action == 'refresh'
    assert choose_shop(**kwargs, need=200).offer is card
    assert choose_shop(**kwargs, need=400).action == 'refresh'
    assert choose_shop(**dict(kwargs, balance=2800), need=200).offer is not card


def test_shop_need_uses_verified_map_and_battles_only():
    from pcr_maa.labyrinth.event_forecast import EventForecast
    from pcr_maa.labyrinth.shop_planning import closing_need
    from test_labyrinth_score_economy import path
    route = path('12', '13', '18', '13', '1378')
    f = EventForecast(route=route, offset=len(route.nodes)-1, difficulty=5)
    report = dict(inventory_verified=True, complete=True, conservative_score=49_600,
                  offset=f.offset-1, revived_battles=0)
    wins = {n.block_id for n in route.nodes[:-2] if n.block_type in (2, 3, 8)}
    score = NS(report=report, policy=NS(settlement_min_score=50_000, target_score=50_000), won_blocks=wins)
    assert closing_need(score, f, 50301) == 200
    # A scoring goal may guide shopping without authorizing a withdrawal.
    score.policy.settlement_min_score = 0
    assert closing_need(score, f, 50301) == 200
    score.policy.target_score = 0
    assert closing_need(score, f, 50301) == 0
    score.policy.target_score = 50_000
    assert not closing_need(score, f, 50201)
    report['inventory_verified'] = False
    assert not closing_need(score, f, 50301)
    report['inventory_verified'] = True
    wins.pop()
    assert not closing_need(score, f, 50301)


def test_all_small_wallets_match_exhaustive_two_shop_search():
    # Actual 25% discount and row sizes. Area four has two random imprints.
    shelf = ((1350, 200), (1350, 200), (2100, 200), (900, 100), (900, 100), (900, 100))
    def possibilities(items):
        return set((sum(c for c, _ in row), sum(p for _, p in row)) for row in subsets(items))
    first, last = possibilities(shelf), possibilities(shelf[4:])
    for cash, earned, minimum in product(
            (0, 899, 900, 1199, 1200, 1349, 1350, 2699, 2700, 6599, 6600, 10500), (0, 400, 1850), (0, 3800)):
        attainable = []
        for spent, points in first:
            if spent > cash:
                continue
            remaining = cash - spent
            refresh = [(0, 0)]
            if remaining-300 >= max(900, minimum):
                refresh += [(300+c, p) for c, p in first if c and 300+c <= remaining]
            for (fee, extra), (cost, score) in product(refresh, last):
                change = remaining-fee+earned-cost
                if change >= 0:
                    attainable.append((points+extra+score, change))
        actual = plan((Stop(3, cash, (300,)), Stop(4, earned)), 75, minimum=minimum)
        assert actual[:2] == max(attainable)


def test_third_shop_prices_all_three_random_imprints_on_each_refresh():
    from pcr_maa.labyrinth.shop_budget import shelf_points
    from pcr_maa.labyrinth.score_economy import _shelf

    for area, slots in ((3, 3), (4, 2), (5, 2)):
        items = _shelf(area, 25, False)
        assert sum(i['kind'] == 'role_imprint' and not i['choice_imprint'] for i in items) == slots
        assert sum(i['price'] == 900 for i in items) == slots
    # A full 3rd-area standard shelf costs 7,500, with 900 base points.
    assert plan((Stop(3, 7500),), 75)[:2] == (900, 0)
    assert plan((Stop(3, 15300, (300,)),), 75)[:2] == (1800, 0)
    assert plan((Stop(5, 7500),), 75)[:2] == (800, 900)
    # Cheap, standard, scarce and two-relic shelves each have three random slots.
    assert shelf_points((Stop(3, 9000),), 75, 0) == pytest.approx((5 * 900 + 700) / 6)


def test_no_spending_the_next_battle_before_it_is_played():
    result = plan((Stop(1, 899), Stop(4, 10000)), 75)
    assert not result[2][0].prices and result[0] == 200
    decision = choose_shop(area=1, balance=899, offers=[imprint(0, 900)], adaptive=True,
                           future=(Stop(4, 10000),))
    assert decision.action == 'leave'


def test_save_for_cheaper_relic_or_buy_when_no_more_shops():
    now = relic(0, 2100)
    args = dict(area=3, balance=2700, offers=[now], adaptive=True, floor=900)
    assert choose_shop(**args, future=(Stop(5, 0),)).action == 'leave'
    assert choose_shop(**args).offer is now


@pytest.mark.parametrize('balance, action', [(1199, 'leave'), (1200, 'refresh')])
def test_refresh_threshold(balance, action):
    assert choose_shop(area=3, balance=balance, offers=[], adaptive=True,
                       floor=900, refresh_price=300).action == action


@pytest.mark.parametrize('size, first', [(1, 'relic'), (50, 'role_imprint')])
def test_imprint_pool_can_reverse_the_decision(size, first):
    units = set(map(str, range(size)))
    roster = NS(everyone=units, owned=set(), roles={}, groups={'攻击者': units})
    stock = [relic(0, 2100)] + [dict(imprint(i, 900), role_class='攻击者') for i in range(3)]
    result = choose_shop(area=5, balance=2700, offers=stock, adaptive=True, roster=roster, final_shop=True)
    assert result.offer['kind'] == first
    roster.owned = units
    assert choose_shop(area=5, balance=2700, offers=stock, adaptive=True, roster=roster,
                       final_shop=True).offer is stock[0]


def test_scan_both_rows_before_paying_for_a_more_expensive_relic(monkeypatch):
    run, _, state, actions, _ = visit(monkeypatch, area=5, balance=2700, final=True, mode='smart_score',
        shelf=[relic(0, 2100)], lower=[imprint(i, 900) for i in range(3)])
    assert [row['price'] for row in run()['purchases']] == [900, 900, 900]
    assert actions[:2] == ['bottom', 'shop'] and state['coins'] == 0


def test_refresh_is_valued_against_the_next_store_before_spending():
    assert choose_shop(area=3, balance=2700, offers=[], adaptive=True, refresh_price=300,
                       floor=900, future=(Stop(5, 0),)).action == 'leave'


def test_three_star_and_imprint_beat_two_imprints_if_both_fit(monkeypatch):
    run, _, state, _, _ = visit(monkeypatch, area=5, balance=3500, final=True,
        shelf=[dict(relic(0, 2470), rarity=3)], lower=[imprint(1, 780), imprint(2, 780)])
    assert sorted(p['price'] for p in run()['purchases']) == [780, 2470]
    assert state['coins'] == 250


def test_forecast_only_carries_net_future_gains():
    from test_labyrinth_score_economy import path
    from pcr_maa.labyrinth.event_forecast import EventForecast
    route = path('17','127','178')
    f = EventForecast(route=route, offset=2, state=dict(gold=50000, enhance_node_ids=[41],
        shop_strategy=dict(shop_planning='adaptive')), difficulty=1)
    assert future_stops(f) == (Stop(2, 675), Stop(3, 0, (300,600)))
