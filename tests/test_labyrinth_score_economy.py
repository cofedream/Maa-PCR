"""Score forecasts are conditional scenarios. Only confirmed balances settle."""
from dataclasses import replace
from itertools import product

import pytest

from pcr_maa.labyrinth.config import Strategy
from pcr_maa.labyrinth.route_planning import summarize_route
from pcr_maa.labyrinth.routes import Node, Route
from pcr_maa.labyrinth.score_economy import project_score


def path(*floors):
    nodes = []
    for area, kinds in enumerate(floors, 1):
        for column, kind in enumerate(kinds, 1):
            key = area * 10000 + column * 100 + 1
            next_ids = (key + 100,) if column < len(kinds) else ()
            quest = 770000001 + area * 100000 + 30100 if kind == '8' else None
            nodes.append(Node(key, area, column, 1, int(kind), next_ids, quest))
    return Route(1, tuple(nodes), tuple(nodes), 'protocol')


# Synthetic single-lane maps retaining only the per-area business node types.
SCORE = path('124246', '1426356', '1265378', '14253247', '12636378')
STABLE = path('124246', '1427246', '1254278', '14252247', '12626278')
ADAPTIVE = dict(shop_planning='adaptive')


@pytest.mark.parametrize('route,guild,old,direct,units,relics,result,shops,ex', [
    (SCORE, 3, 39800, 28600, 37, 20, 44000, [3, 4, 5], 5),
    (STABLE, 1, 29200, 19600, 42, 13, 33200, [2, 3, 4, 5], 0)])
def test_opening_preserves_observed_potential_and_tail_reproduces_settlement(
        route, guild, old, direct, units, relics, result, shops, ex):
    state = dict(guild_id=guild, shop_strategy=ADAPTIVE, refresh_shop=False)
    assert summarize_route(route, 5)['estimated_score'] == old
    report = project_score(route, 5, 0, state)
    assert report['confirmed_score'] == 0
    assert report['route_score'] == report['conservative_score'] == direct
    assert report['ex_battles'] == ex
    assert [s['area'] for s in report['economy']['shops']] == shops
    assert old < report['expected_score'] <= result <= report['upper_score'] <= report['theoretical_score']
    assert not report['upper_certified'] and not report['enhancements_known']
    assert 'probability_percent' not in report
    state.update(units=units, relics=relics, gold=0, inventory_verified=True)
    for done in (len(route.nodes)-1, len(route.nodes)):
        tail = project_score(route, 5, done, state)
        assert tail['confirmed_score'] == result - 4200 * (len(route.nodes) - done)
        assert tail['upper_certified']
        assert tail['conservative_score'] == tail['expected_score'] == tail['upper_score'] == result
        assert tail['theoretical_score'] == result
        assert tail['remaining_shops'] == 0 and tail['economy']['final_gold'] == 0
        assert tail['ex_battles'] == ex and tail['risk'] == 0


@pytest.mark.parametrize('update', [
    dict(inventory_verified=False), dict(inventory_verified=1), dict(units=None),
    dict(units=True), dict(relics=0), dict(relics=1000), dict(units=0), dict(relics=-1),
    dict(pending_rewards=True), dict(conflict=True)])
def test_tail_cannot_certify_partial_or_implausible_inventory(update):
    state = dict(units=37, relics=20, inventory_verified=True)
    state.update(update)
    assert not project_score(SCORE, 5, len(SCORE.nodes)-1, state)['upper_certified']


def test_terminal_shop_and_unverified_map_never_certify_even_with_known_assets():
    state = dict(units=37, relics=20, gold=0, inventory_verified=True)
    assert not project_score(SCORE, 5, len(SCORE.nodes)-2, state)['upper_certified']
    assert not project_score(replace(SCORE, source='visual'), 5, len(SCORE.nodes)-1, state)['upper_certified']
    assert not project_score(path('18'), 1, 1, state)['upper_certified']


def test_only_explicitly_disabled_purchases_allow_certification_before_the_last_shop():
    state = dict(units=37, relics=20, gold=0, inventory_verified=True)
    start = len(SCORE.nodes)-2
    for flag in (True, None, 0):
        assert not project_score(SCORE, 5, start, dict(state, buy_relics=flag))['upper_certified']
    state.update(buy_relics=False, refresh_shop=True)
    at_shop = project_score(SCORE, 5, start, state)
    assert at_shop['upper_certified'] and at_shop['remaining_shops'] == 0
    assert at_shop['theoretical_score'] == at_shop['upper_score'] == at_shop['expected_score'] == 44000
    assert not project_score(SCORE, 5, start-1, state)['upper_certified']
    assert not project_score(SCORE, 5, start, dict(state, inventory_verified=False))['upper_certified']
    assert not project_score(SCORE, 5, start, dict(state, conflict=True))['upper_certified']


def test_starts_have_no_move_score_and_the_area_is_earned_only_when_finished():
    route = path('12', '14', '138')
    state = dict(units=10, relics=3, gold=200, inventory_verified=True)
    assert project_score(route, 1, 1, state)['confirmed_score'] == 1600
    for offset in (2, 3):
        report = project_score(route, 1, offset, state)
        assert report['route_score'] == 4500
        assert report['confirmed_score'] == 2300
        assert report['conservative_score'] == 6100
        assert report['expected_score'] == 6700  # link: 3, EX: 1 + 1 relic
        assert report['economy']['final_units'] == 14 and report['economy']['final_relics'] == 4
        assert report['economy']['final_gold'] == 950  # No prior battle or opening grant again.
    weak = project_score(route, 1, 3, dict(state, inventory_verified=False))
    assert weak['confirmed_score'] == 700 and weak['expected_score'] == 6700


@pytest.mark.parametrize('guild,flags,units,relics,gold,discount', [
    (1, [], 3, 1, 1000, 0), (3, [], 3, 1, 1000, 10),
    (3, [11, 21, 31, 41], 3, 2, 2000, 35), (5, [], 4, 1, 1000, 0),
    (5, [31], 4, 3, 1000, 0), (9, [11, 21], 3, 1, 5000, 25)])
def test_opening_guild_grants_and_known_empty_enhancement_list(guild, flags, units, relics, gold, discount):
    report = project_score(SCORE, 5, 0, dict(guild_id=guild, enhance_node_ids=flags))
    assert report['enhancements_known']
    for row in (report['economy'], report['upper_economy']):
        assert (row['units'], row['relics'], row['gold'], row['discount_percent']) == (units, relics, gold, discount)
    zero = project_score(SCORE, 5, 0, dict(guild_id=guild, enhance_node_ids=flags, gold=0))
    assert zero['economy']['gold'] == zero['upper_economy']['gold'] == 0


@pytest.mark.parametrize('guild,flags,normal,extreme', [
    (1, [], 450, 750), (1, [41], 675, 1125), (9, [], 315, 525), (9, [41], 472, 787)])
def test_coin_rounding_is_per_battle_and_last_boss_has_no_payout(guild, flags, normal, extreme):
    route = path('122', '13', '18')
    state = dict(guild_id=guild, enhance_node_ids=flags, gold=123)
    economy = project_score(route, 1, 0, state)['economy']
    assert economy['battle_gold'] == 2 * normal + extreme
    assert economy['final_gold'] == 123 + 2 * normal + extreme


def test_unknown_event_mix_is_not_assumed_to_be_a_map_victory():
    route = path('15', '15', '18')
    report = project_score(route, 1, 0, dict(guild_id=9, enhance_node_ids=[]))
    assert report['ex_battles'] == 0 and report['risk'] == report['remaining_events'] == 2
    assert report['economy']['battle_gold'] == 0
    # Guild nine. Area one averages 259 coins, area two 420. The arenas
    # grant collections and coins but no extra map win points.
    assert report['economy']['event_gold'] == 679
    assert report['expected_score'] - report['no_event_score'] == 420
    assert report['upper_score'] - report['no_event_score'] == 600
    assert report['upper_economy']['event_relics'] == 2
    assert not report['upper_certified']


def test_favorable_scenario_named_recruit_is_unique_and_an_arena_is_not_an_ex_node():
    state = dict(guild_id=1, enhance_node_ids=[], buy_relics=False)
    route = path('12', '16', '158', '15', '158')
    ideas = project_score(route, 5, 0, state)
    first, middle, last = ideas['upper_economy']['event_cases']
    assert first == dict(area=3, choice=11122, units=5, relics=0, gold=0, includes_jun=True)
    assert middle['choice'] == last['choice'] == 11172
    assert ideas['ex_battles'] == 0 and ideas['risk'] == 3
    assert ideas['upper_economy']['event_units'] == 7
    assert ideas['upper_economy']['event_relics'] == 2
    assert ideas['upper_score'] - ideas['no_event_score'] == 2200
    assert ideas['no_event_score'] < ideas['expected_score'] < ideas['upper_score']
    owned = project_score(route, 5, 0, dict(state, jun_owned=True))
    assert owned['upper_score'] == ideas['upper_score'] - 200
    assert not owned['upper_economy']['event_cases'][0]['includes_jun']
    assert not ideas['upper_certified']


def test_event_options_cannot_grant_two_exclusive_rewards():
    state = dict(guild_id=1, buy_relics=False, shop_strategy=dict(event_choice_overrides={
        '1112': 11121, '1117': 11171}))
    third, fourth = project_score(STABLE, 5, 0, state)['upper_economy']['event_cases']
    assert third == dict(area=3, choice=11121, units=0, relics=0, gold=2000)
    assert fourth['choice'] == 11171 and fourth['relics'] == 0 and fourth['units'] == 1


def test_theoretical_collection_uses_event_support_once_per_draw_and_limited_shelves():
    state = dict(guild_id=3, shop_strategy=ADAPTIVE, refresh_shop=True)
    regular = project_score(SCORE, 5, 0, state)
    # 3 and 5 can each see three shelves. Area four allows only imprints.
    assert regular['theoretical_score'] == 43400 + 2 * (6*900 + 300)
    assert regular['upper_score'] < regular['theoretical_score'] and not regular['upper_certified']
    without = project_score(SCORE, 5, 0, dict(state, buy_relics=False))
    assert without['theoretical_score'] == 43400
    no_refresh = project_score(SCORE, 5, 0, dict(state, refresh_shop=False))
    assert no_refresh['theoretical_score'] == 43400 + 2 * (2*900 + 300)
    once = project_score(SCORE, 5, 0, dict(state, shop_strategy=dict(ADAPTIVE, shop_refresh_limit=1)))
    assert once['theoretical_score'] == 43400 + 2 * (4*900 + 300)
    visit_four = project_score(SCORE, 5, 0, dict(state, shop_strategy=dict(ADAPTIVE, refresh_from_area=4)))
    assert visit_four == regular
    assert not visit_four['upper_certified']


def test_known_inventory_replaces_all_previous_collections_in_theory():
    state = dict(guild_id=5, units=30, relics=10, gold=0, inventory_verified=True, refresh_shop=False)
    near_shop = project_score(SCORE, 5, len(SCORE.nodes)-2, state)
    assert near_shop['theoretical_score'] == 28600 + (30*100 + 10*200 + 900)*2
    assert near_shop['upper_score'] == 38600 and not near_shop['upper_certified']


def test_grants_and_purchases_are_not_replayed_when_a_new_suffix_is_considered():
    short = path('127', '14', '18')
    longer = path('127', '147', '178')
    state = dict(guild_id=3, shop_strategy=ADAPTIVE, gold=9000, gold_verified=False)
    first, second = (project_score(route, 1, 3, state) for route in (short, longer))
    for report in (first, second):
        assert not report['gold_verified']
        assert report['economy']['gold'] == 0
        assert report['economy']['units'] == 4 and report['economy']['relics'] == 1
    assert first['confirmed_score'] == second['confirmed_score']
    assert first['remaining_shops'] == 0 and second['remaining_shops'] == 2


def test_equal_counts_commute_only_between_shops_and_respect_current_balance():
    settings = dict(gold=1200, refresh_shop=False, shop_strategy=ADAPTIVE)
    left = project_score(path('1237', '16', '18'), 1, 0, settings)
    right = project_score(path('1327', '16', '18'), 1, 0, settings)
    early = project_score(path('1723', '16', '18'), 1, 0, settings)
    assert left == right
    assert left['economy']['shops'][0]['initial'] == 2400
    assert early['economy']['shops'][0]['initial'] == 1200
    assert left['expected_score'] > early['expected_score']


def test_reference_basket_and_actual_wallet_stay_distinct_after_a_different_shelf():
    state = dict(guild_id=3, gold=10380, units=20, relics=8, inventory_verified=True,
                 shop_strategy=Strategy(shop_planning='adaptive'), refresh_shop=False,
                 enhance_node_ids=[11, 21, 31, 41])
    before = next(i for i, n in enumerate(SCORE.nodes) if n.block_type == 7)
    model = project_score(SCORE, 5, before, state)['economy']
    first, fourth, last = model['shops']
    assert (first['initial'], first['reserved'], first['balance']) == (10380, 0, 3880)
    # At -35% a two-star relic and a choice imprint cost exactly the same.
    assert first['prices'] == [1170, 1170, 1820, 780, 780, 780] and last['reserved'] == 0
    assert fourth['prices'] == [780, 780] and fourth['relics'] == 0
    # Replace the first shop's projected future by the next absolute wallet.
    before_last = len(SCORE.nodes) - 2
    final = project_score(SCORE, 5, before_last, dict(state, gold=14790))['economy']
    # A 1/1/2-star forecast differs from a 1/2/2 roll by 650 coins.
    assert final['shop_cost'] == 5720 and final['final_gold'] == 9070
    assert final['shop_relics'] == 3 and final['shop_units'] == 2
    after = project_score(SCORE, 5, before_last + 1, dict(state, gold=14790 - 8190))['economy']
    assert after['gold'] == after['final_gold'] == 6600 and after['shop_cost'] == 0


def test_smart_score_and_score_both_choose_the_higher_collection_bundle(monkeypatch):
    from test_labyrinth_shop_planning import visit, scoring_shelf

    for mode in ('score', 'smart_score'):
        run, _, state, _, plans = visit(monkeypatch, balance=1820, remaining=0, final=True,
                                        area=5, shelf=scoring_shelf(), mode=mode)
        assert len(run()['purchases']) == 2
        assert state['coins'] == 20
        assert [p['estimated_base_points'] for _, p in plans if p['action'] == 'buy'] == [200, 200]


def test_area_and_refresh_policy_limits_and_balance_floor_are_applied_per_shop():
    state = dict(gold=50000, shop_strategy=dict(ADAPTIVE, shop_refresh_limit=1, refresh_from_area=4),
                 refresh_shop=True)
    model = project_score(SCORE, 5, 0, state)['economy']
    assert [s['area'] for s in model['shops']] == [3, 4, 5]
    assert [s['refresh_cost'] for s in model['shops']] == [300, 0, 300]
    assert model['refresh_cost'] == 600
    stopped = project_score(SCORE, 5, 0, dict(state, shop_strategy=dict(
        state['shop_strategy'], refresh_min_balance=50_000)))['economy']
    # Stop three has exactly enough after one relic and one imprint.
    # Refresh now instead of buying out both rows and missing the floor.
    first = stopped['shops'][0]
    assert stopped['refresh_cost'] == first['refresh_cost'] == 300
    assert first['initial'] - sum(first['prices'][:2]) - first['refresh_cost'] == 50_000
    too_high = dict(state, shop_strategy=dict(state['shop_strategy'], refresh_min_balance=60_000))
    assert project_score(SCORE, 5, 0, too_high)['economy']['refresh_cost'] == 0
    no_shops = project_score(SCORE, 5, 0, dict(state, buy_relics=False))
    assert no_shops['shop_score'] == no_shops['remaining_shops'] == 0
    assert no_shops['economy']['refresh_cost'] == no_shops['economy']['shop_cost'] == 0
    limited = project_score(SCORE, 5, 0, dict(state, shop_strategy=dict(
        ADAPTIVE, area3_shop_min_relic_rarity=2), refresh_shop=False))['economy']
    assert limited['shops'][0]['prices'] == [1800, 1800, 2800, 1200, 1200, 1200]


def test_old_equal_share_reserve_and_first_area_refresh_are_retired():
    route = path('17', '17', '18')
    state = dict(units=15, gold=6600, refresh_shop=True, shop_strategy=dict(ADAPTIVE, refresh_from_area=1))
    first, last = project_score(route, 1, 0, state)['economy']['shops']
    assert first['reserved'] == 0 and first['prices'] == [1800, 1800, 1200]
    assert first['refreshes'] == 0 and first['refresh_cost'] == 0
    assert first['balance'] == last['initial'] == 1800
    assert last['prices'] == [1800] and last['balance'] == 0
    assert project_score(route, 1, 0, state)['shop_score'] > project_score(
        route, 1, 0, dict(state, shop_strategy={}))['shop_score']


@pytest.mark.parametrize('settings', [None, 'legacy', 'adaptive', Strategy(
    shop_planning='adaptive', refresh_from_area=5, area3_shop_min_relic_rarity=3)])
def test_every_mode_spends_on_both_rows_and_only_refreshes_at_three_and_five(settings):
    route = path('17', '17', '178', '17', '178')
    state = dict(guild_id=3, enhance_node_ids=[21], gold=100000, units=25, relics=10,
                 inventory_verified=True, refresh_shop=True, shop_strategy=settings)
    report = project_score(route, 5, 0, state)
    first, second, third, fourth, last = report['economy']['shops']
    shelf = [1170, 1170, 1820, 780, 780]
    for visit in (first, second):
        assert visit['prices'] == shelf and visit['refreshes'] == 0
    for visit, row, units in ((third, shelf + [780], 9), (last, shelf, 6)):
        assert visit['prices'] == row * 3 and visit['refresh_cost'] == 900
        assert visit['refreshes'] == 2 and visit['units'] == units and visit['relics'] == 9
    assert fourth['prices'] == [780, 780] and fourth['refreshes'] == 0
    assert report['shop_score'] == 2 * (8 * (3 * 200 + 2 * 100) + 3 * 100 + 2 * 100)
    assert not report['upper_certified']
    # Cached projections must never share a mutable ledger with a later call.
    third['prices'].clear()
    assert project_score(route, 5, 0, state)['economy']['shops'][2]['prices'] == (shelf + [780]) * 3


@pytest.mark.parametrize('surplus,floor,spent', [(779, 0, False), (780, 0, True),
                                                 (780, 900, False), (900, 900, True)])
def test_third_area_refresh_after_both_rows_requires_an_affordable_next_purchase(surplus, floor, spent):
    state = dict(guild_id=3, enhance_node_ids=[21], gold=6500 + 300 + surplus,
                 shop_strategy=dict(refresh_from_area=5, refresh_min_balance=floor))
    third, = project_score(path('16', '16', '178'), 1, 0, state)['economy']['shops']
    assert third['refresh_cost'] == (300 if spent else 0)
    assert third['prices'] == [1170, 1170, 1820, 780, 780, 780] + ([780] if spent else [])
    assert third['balance'] == (surplus - 780 if spent else 300 + surplus)


@pytest.mark.parametrize('area,final,bonus', [(3, True, False), (5, False, False), (5, True, True)])
def test_mixed_stock_spends_on_three_star_only_after_the_last_refresh(monkeypatch, area, final, bonus):
    from pcr_maa.labyrinth import score_economy

    def mixed(*args):
        return [dict(kind='relic', rarity=3, price=2470),
                dict(kind='relic', rarity=2, price=1820),
                dict(kind='relic', rarity=1, price=1170),
                dict(kind='role_imprint', choice_imprint=True, price=1820),
                dict(kind='role_imprint', choice_imprint=False, price=780),
                dict(kind='role_imprint', choice_imprint=False, price=780)]

    monkeypatch.setattr(score_economy, '_shelf', mixed)
    # Avoid storing the synthetic stock under a production cache key.
    basket = score_economy._basket.__wrapped__
    initial = 2 * (1170 + 1820 + 2 * 780) + 300 + 2470
    left, prices, relics, cycles = basket(area, initial, 35, False, final, (300,), 0)
    assert cycles == 1 and relics == 4 + bonus
    assert prices == (1170, 1820, 780, 780) * 2 + (2470,) * bonus
    assert left == (0 if bonus else 2470)
    # Preserve the player's two-star priority even when two imprints cost less.
    assert basket(area, 1170 + 1820, 35, False, final, (), 0) == (0, (1170, 1820), 2, 0)


def test_bad_hud_values_can_neither_authorize_a_bound_nor_inflate_the_estimate():
    damaged = dict(inventory_verified=True, gold_verified=True, units=1000, relics=1000, gold=10_000_000)
    assert project_score(SCORE, 5, 20, damaged) == project_score(SCORE, 5, 20, None)


def test_every_plan_reconciles_its_own_ledger_and_preserves_forecast_ordering():
    for balance, index, active, mode in product((0, 990, 3000, 20000), range(len(SCORE.nodes)+1),
                                                 (True, False), ('adaptive', 'legacy')):
        state = dict(gold=balance, shop_strategy=dict(shop_planning=mode, refresh_from_area=3),
                     units=25, relics=10, inventory_verified=True, refresh_shop=active)
        row = project_score(SCORE, 5, index, state)
        assert (0 <= row['confirmed_score'] <= row['conservative_score'] <= row['expected_score']
                <= row['upper_score'] <= row['theoretical_score'])
        for ledger in (row['economy'], row['upper_economy']):
            assert ledger['gold'] == balance
            assert ledger['final_gold'] == (balance + ledger['battle_gold'] + ledger['event_gold']
                                            - ledger['shop_cost'] - ledger['refresh_cost'])
            for shop in ledger['shops']:
                assert shop['balance'] >= shop['reserved'] >= 0
                assert shop['balance'] == shop['initial'] - sum(shop['prices']) - shop['refresh_cost']
                assert shop['refreshes'] <= 2


@pytest.mark.parametrize('offset', [-1, True, 1.0, 37])
def test_offset_must_be_a_completed_node_count(offset):
    with pytest.raises(ValueError, match='invalid_score_offset'):
        project_score(SCORE, 5, offset, None)


@pytest.mark.parametrize('reads,amount', [
    ([None, 1800, 1800], 1800), ([1800], None), ([1800, 1801], None), ([1800, 1800, 1801], None),
    (1800, None)])
def test_only_final_cross_checked_shop_balance_is_reported_to_the_planner(monkeypatch, reads, amount):
    from pcr_maa.labyrinth import shop_execution
    from test_labyrinth_shop_planning import visit

    original = shop_execution.MaaShop._wait_state

    def verified_shelf(adapter, batch, expected, **kwargs):
        value, receipt = original(adapter, batch, expected, **kwargs)
        if expected == 'shop':
            votes = reads if value['balance'] == 1800 else [3000, 3000]
            value = dict(value, balance_reads=votes, same_frame=True)
        return value, receipt

    monkeypatch.setattr(shop_execution.MaaShop, '_wait_state', verified_shelf)
    run, _, _, actions, _ = visit(monkeypatch)
    result = run()
    assert actions == ['shop', 'confirmation', 'complete', 'leave_shop']
    assert result.get('gold') == amount
    assert (result.get('gold_verified') is True) is (amount is not None)
