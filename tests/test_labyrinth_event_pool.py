"""Unknown events are hypothetical, independent of confirmed inventory and the score floor."""
from itertools import product

import pytest

from pcr_maa.labyrinth import event_pool, score_economy as economy
from pcr_maa.labyrinth.event_outcomes import BATTLES, OPTIONS, PRINCIPAL, ROOTS
from test_labyrinth_score_economy import path


def pool(guild=1, mode='smart_score', **strategy):
    return event_pool.EventPool(strategy.get, guild, mode)


@pytest.mark.parametrize('area,units,relics,gold,jun', [
    (1, 9 / 5, 1 / 5, 1850 / 5, 0),
    (2, 11 / 8, 2.5 / 8, 4800 / 8, 0),
    (3, 6 / 7, 2.5 / 7, (1750 + 1200 + 5000 / 3 + 2000 + 1350) / 7, 1 / 7),
    # Fishing grants 1/2 + 1/8 + 1/80 relics and 500 if the chain ends early.
    (4, 6 / 8, (2 + .6375) / 8,
     (5000 / 3 + 2000 + 1350 + 500 * 79 / 80 + 250 + 1250 + 1500) / 8, 1 / 8),
    (5, 2 / 4, (1 + .6375) / 4, (500 * 79 / 80 + 250 + 1250 + 1500) / 4, 0),
])
def test_one_equally_weighted_draw_per_area_including_cn_arena_receipts(area, units, relics, gold, jun):
    assert all(root < 2000 for root in ROOTS[area])
    assert pool().draw(area, True, 450, 750) == pytest.approx((units, relics, gold, jun))


@pytest.mark.parametrize('event,choice', [(e, c) for e, choices in OPTIONS.items() for c in choices])
def test_explicit_choice_precedes_chain_policy_and_automatic_when_eligible(event, choice):
    model = pool(event_choice_overrides={str(event): choice}, event_chain_policy='continue')
    assert model.choose(event, True, 6000) == choice
    if choice in PRINCIPAL:
        assert model.choose(event, True, PRINCIPAL[choice] - 1) != choice
        assert model.choose(event, True, None) != choice
        assert model.choose(event, True, PRINCIPAL[choice]) == choice


def test_automatic_choices_and_unknown_conditions():
    model = pool(event_choice_overrides={1107: 11071, 2315: 99999}, event_chain_policy='stop')
    assert model.choose(1107, True, 1999) == 11073
    assert model.choose(1108, True) == 11081
    assert model.choose(1111, True) == 11111 and model.choose(1111, False) == 11112
    assert model.choose(1112, False) == 11122 and model.choose(2315, False) == 23152
    assert model.choose(9999, True) is None
    assert model.draw(99, True, 450, 750) == (0, 0, 0, 0)
    assert pool(None).draw(3, True, 450, 750) == (0, 0, 0, 0)
    assert pool(event_chain_policy='continue').choose(3315, False) == 33151
    assert pool(event_chain_policy='continue', event_choice_overrides={3315: 33152}).choose(3315, False) == 33152


@pytest.mark.parametrize('event', [1105, 1109, 1113, 1117])
def test_arenas_respect_overrides_modes_and_zero_win_estimates(event, monkeypatch):
    normal, extreme = OPTIONS[event]
    assert pool().choose(event, True) == extreme
    assert pool(normal_win_rate=95, extreme_win_rate=70).choose(event, True) == extreme
    assert pool(normal_win_rate=95, extreme_win_rate=10).choose(event, True) == normal
    assert pool(normal_win_rate=90, extreme_win_rate=30).choose(event, True) == normal
    assert pool(extreme_win_rate=10, event_choice_overrides={event: extreme}).choose(event, True) == extreme
    assert pool(mode='stable').choose(event, True) == normal
    assert pool(mode='fast').choose(event, True) == normal
    assert pool(extreme_win_rate=0).choose(event, True) == normal
    assert pool(normal_win_rate=0, mode='fast').choose(event, True) == extreme
    monkeypatch.setattr(event_pool, 'ROOTS', {1: (event,)})
    assert pool(extreme_win_rate=10).draw(1, True, 450, 750) == (1, 0, 450 + BATTLES[normal][1], 0)
    assert pool(extreme_win_rate=70).draw(1, True, 450, 750) == (1, 1, 750 + BATTLES[extreme][1], 0)
    zero = pool(event_choice_overrides={event: extreme}, extreme_win_rate=0)
    assert zero.choose(event, True) == extreme
    assert zero.draw(1, True, 450, 750) == (0, 0, 0, 0)
    assert pool(9).draw(1, True, 315, 525) == (1, 1, 525 + BATTLES[extreme][1] * 7 // 10, 0)


def test_slot_chain_deducts_stakes_from_same_node_lower_bound_without_projected_jackpots(monkeypatch):
    monkeypatch.setattr(event_pool, 'ROOTS', {4: (1316,)})
    model = pool(event_chain_policy='continue')
    # A win on stage 1 is not a verified wallet for stage 2. If 2000 is
    # verified, that stake still leaves stage 3 unaffordable until 6000.
    for wallet in (None, 0, 1999):
        assert model.draw(4, True, 450, 750, wallet).gold == 1250
    for wallet in (2000, 5999):
        assert model.draw(4, True, 450, 750, wallet).gold == 1250 + .5 * (2250 - 2000)
    assert model.draw(4, True, 450, 750, 6000).gold == 1250 + .5 * 250 + .25 * (4250 - 4000)
    stop = pool(event_chain_policy='continue', event_choice_overrides={2316: 23162})
    assert stop.draw(4, True, 450, 750, 6000).gold == 1250
    reduced = pool(9, event_chain_policy='continue')
    assert reduced.draw(4, True, 315, 525, 6000).gold == 875 + .5 * (1575 - 2000) + .25 * (2975 - 4000)


def test_chain_rewards_are_aggregated_once_and_overrides_apply_at_each_stage(monkeypatch):
    monkeypatch.setattr(event_pool, 'ROOTS', {4: (1315,)})
    assert pool().draw(4, False, 0, 0) == (1, 0, 250, 0)
    both = pool(event_chain_policy='continue')
    assert both.draw(4, False, 0, 0) == (.25, 0, 437.5, 0)
    stop = pool(event_chain_policy='continue', event_choice_overrides={'3315': 33152})
    assert stop.draw(4, False, 0, 0) == (.5, 0, 375, 0)


def test_named_join_is_paid_at_most_once_and_never_enters_confirmed_totals(monkeypatch):
    monkeypatch.setattr(event_pool, 'ROOTS', {3: (1112, 1111)})
    route = path('12', '12', '1558')
    state = dict(guild_id=1, enhance_node_ids=[], buy_relics=False, inventory_verified=True,
                 gold_verified=True, units=3, relics=1, gold=0)
    before = dict(state)
    fresh = economy.project_score(route, 1, 5, state)
    owned = economy.project_score(route, 1, 5, dict(state, jun_owned=True))
    assert fresh['expected_score'] - owned['expected_score'] == 75  # chance of at least one Jun is 3/4
    assert fresh['confirmed_score'] == owned['confirmed_score'] and state == before
    assert fresh['economy']['units'] == 3 and fresh['economy']['relics'] == 1
    assert fresh['remaining_events'] == 2 and fresh['event_basis'] == 'equal_roots'
    assert fresh['no_event_score'] == owned['no_event_score']
    after = economy.project_score(route, 1, 7, state)
    assert after['no_event_score'] == after['expected_score'] and after['remaining_events'] == 0


def test_future_wallet_spends_only_on_the_first_covered_card_and_never_recredits_a_past_draw(monkeypatch):
    monkeypatch.setattr(event_pool, 'ROOTS', {3: (1107,)})
    route = path('12', '12', '1558')
    state = dict(guild_id=1, enhance_node_ids=[], buy_relics=False, inventory_verified=True,
                 units=3, relics=1, gold=2000, gold_verified=True,
                 shop_strategy=dict(event_choice_overrides={'1107': 11071}))
    row = economy.project_score(route, 1, 5, state)
    assert row['economy']['event_gold'] == -2000 + 1750
    assert row['economy']['event_relics'] == 1 and row['economy']['final_gold'] == 1750
    assert row['economy']['gold'] == 2000 and row['expected_score'] - row['no_event_score'] == 200
    for update in (dict(gold=1999), dict(gold_verified=False), dict(pending_rewards=True), dict(conflict=True)):
        other = economy.project_score(route, 1, 5, dict(state, **update))
        assert other['economy']['event_relics'] == 0
        assert other['economy']['event_gold'] == 3500
    opening = economy.project_score(route, 1, 0, state)
    assert opening['economy']['event_relics'] == 0


def test_later_shop_and_no_shop_use_different_event_options_without_converting_terminal_gold(monkeypatch):
    monkeypatch.setattr(event_pool, 'ROOTS', {3: (1111,)})
    route = path('16', '16', '15758')
    state = dict(guild_id=1, enhance_node_ids=[], gold=0)
    row = economy.project_score(route, 1, 0, state)
    assert row['economy']['event_relics'] == 1
    assert row['economy']['event_gold'] == 2000
    assert row['economy']['shops'][0]['initial'] == 2000
    assert row['expected_score'] - row['no_event_score'] == 400
    disabled = economy.project_score(route, 1, 0, dict(state, buy_relics=False))
    assert disabled['economy']['event_relics'] == 2 and disabled['economy']['event_gold'] == 0
    cash = economy.project_score(route, 1, 0, dict(state, buy_relics=False, shop_strategy=dict(
        event_choice_overrides={'1111': 11111})))
    assert cash['economy']['final_gold'] == 4000 and cash['expected_score'] == cash['no_event_score']


@pytest.mark.parametrize('guild,discount', [(1, 0), (3, 10), (5, 0), (9, 0)])
def test_discount_relic_does_not_stack_with_guild_three_or_change_other_grants(guild, discount):
    route = path('16', '16', '178')
    state = dict(guild_id=guild, enhance_node_ids=[21], gold=1170, refresh_shop=False)
    def estimate(**extra):
        return economy.project_score(route, 1, 0, dict(state, **extra))['economy']
    before = estimate()
    after = estimate(owned_relic_ids=(40003, 40003))
    assert before['discount_percent'] == 25 + discount and after['discount_percent'] == 35
    assert after['units'] == before['units'] and after['gold'] == before['gold'] == 1170
    assert after['shops'][0]['prices'] == [1170]
    assert before['shops'][0]['prices'] == ([1170] if guild == 3 else [900])
    assert estimate(owned_relic_ids=['40003', 40003.0, True]) == before


def test_opening_spending_bands_match_exact_live_policy_around_all_purchase_and_refresh_boundaries():
    reuse = economy._OpeningBaskets()
    for area, favorable, discount, minimum in product((2, 3, 4, 5), (True, False), (0, 35), (0, 1500)):
        fees = (300, 600) if area in (3, 5) else ()
        for gold in (50000, 0, 1, 900, 780, 1170, 779, 1819, 1820, 5600, 6000, 6500, 6800, 7300, 11999):
            args = (area, gold, discount, favorable, area == 5, fees, minimum)
            assert reuse(*args) == economy._basket.__wrapped__(*args)
        table, = [v for key, v in reuse.tables.items() if key == (area, discount, favorable, area == 5, fees, minimum)]
        for edge in {e for row in table for e in row[:2] if e != float('inf')}:
            for gold in (max(0, edge - 1), edge, edge + 1):
                args = (area, gold, discount, favorable, area == 5, fees, minimum)
                assert reuse(*args) == economy._basket.__wrapped__(*args)
