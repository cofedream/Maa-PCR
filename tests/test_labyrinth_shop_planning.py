"""Protocol shop planning uses real quotes and reconsiders one purchase at a time."""
from dataclasses import asdict
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import shop_execution as shop
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Strategy
from pcr_maa.labyrinth.scene import Scene
from pcr_maa.labyrinth.shop_planning import ShopBudget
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


def decision(budget, balance, offers, *, role_count=15, refresh_price=None, no_more_refresh=True, **policy):
    stacks = dict.fromkeys(MARKS, 0)
    stacks = shop.calibrated_stacks(stacks, offers)
    return budget.decide(balance=balance, offers=offers, stacks=stacks, owned=range(role_count),
                         team_slots=15, refresh_price=refresh_price, no_more_refresh=no_more_refresh, **policy)


def test_reserve_is_locked_on_entry_and_last_shop_can_use_the_balance():
    budget = ShopBudget(7205, 2)
    assert budget.reserve == 4804
    offer = relic(0, 2401)
    assert decision(budget, 7205, [offer]).offer is offer
    assert decision(budget, 4804, [relic(0, 100)]).action == 'save'
    assert decision(ShopBudget(4804, 0), 4804, [relic(0, 4804)]).action == 'buy'
    with pytest.raises(ValueError, match='invalid_shop_balance'):
        decision(budget, 4803, [offer])


def test_budget_comparison_looks_at_the_whole_shelf_and_respects_priority():
    # A single expensive +3 would prevent both lower-priced +2s.
    offers = [relic(0, 2000, '弱体', 3), relic(1, 1000, '守备', 2), relic(2, 1000, '强化', 2)]
    budget = ShopBudget(4000, 1)
    assert decision(budget, 4000, offers).offer in offers[1:]
    assert decision(budget, 4000, offers, priority=('弱体',)).offer is offers[0]
    # The finish at 15 takes precedence over the cheap pair.
    offers[0] = relic(0, 2000, '弱体', 3, 14)
    assert decision(budget, 4000, offers).offer is offers[0]
    offers[0] = relic(0, 2000, '弱体', 3, 15)
    assert decision(budget, 4000, offers).offer in offers[1:]


def test_recruitment_depends_on_the_current_roster_and_rechecks_after_join():
    budget = ShopBudget(3600, 2)
    offers = [relic(0, 1000), imprint(1, 790), imprint(2, 790, True)]
    assert decision(budget, 3600, offers, role_count=14).offer is offers[2]
    assert decision(budget, 3600, offers, role_count=15).offer is offers[0]
    assert decision(budget, 2810, offers, role_count=15).action == 'save'
    assert decision(ShopBudget(790, 0), 790, offers[1:]).offer is offers[2]


@pytest.mark.parametrize('price,expected', [(300, 'refresh'), (600, 'save'), (None, 'save')])
def test_refresh_keeps_room_for_a_real_offer_and_future_shops(price, expected):
    budget = ShopBudget(2400, 1)
    assert decision(budget, 2400, [imprint(0, 900)], refresh_price=price).action == expected
    # An empty row does not erase the price history within this shop.
    assert decision(budget, 2400, [], refresh_price=price).action == expected
    assert decision(ShopBudget(2400, 1), 2400, [], refresh_price=price).action == 'save'


def scoring_shelf():
    return [dict(relic(0, 1820, '弱体', 3, 14), catalog_id=32002),
            dict(relic(1, 900, '守备'), catalog_id=13001),
            dict(relic(2, 900, '强化'), catalog_id=14003)]


def test_final_score_mode_can_trade_one_capstone_for_two_new_relics():
    offers = scoring_shelf()
    final = ShopBudget(1820, 0, score_mode=True)
    plan = decision(final, 1820, offers, locked_focus='弱体')
    assert plan.offer in offers[1:] and plan.estimated_base_points == 400
    forced = decision(final, 1820, offers, priority=('弱体',))
    assert forced.offer is offers[0] and forced.estimated_base_points == 200
    for other, coins in [(ShopBudget(1820, 0), 1820), (ShopBudget(3640, 1, score_mode=True), 3640)]:
        pick = decision(other, coins, offers)
        assert pick.offer is offers[0] and pick.estimated_base_points is None


def test_score_planning_counts_each_product_once_and_excludes_confirmed_inventory():
    offers = scoring_shelf()
    offers[2]['catalog_id'] = offers[1]['catalog_id']
    budget = ShopBudget(1820, 0, score_mode=True, owned_relic_ids=[32002])
    pick = decision(budget, 1820, offers)
    assert pick.estimated_base_points == 200 and pick.offer in offers[1:]
    budget.confirmed(pick.offer)
    assert decision(budget, 920, offers).action == 'leave'
    # A known identity is still excluded on a later frame without catalog art.
    same = dict(pick.offer)
    del same['catalog_id']
    assert decision(budget, 920, [same]).action == 'leave'


def test_score_estimate_for_imprints_is_conditional_and_preserves_roster_needs():
    budget = ShopBudget(1800, 0, score_mode=True)
    offers = [imprint(0, 450), dict(imprint(1, 450), item_id='imprint0'), relic(2, 900)]
    assert decision(budget, 1800, offers).estimated_base_points == 300
    assert decision(budget, 900, offers, role_count=15).estimated_base_points == 200
    gap = decision(budget, 900, offers, role_count=14)
    assert gap.estimated_base_points == 100 and gap.offer['kind'] == 'role_imprint'


@pytest.mark.parametrize('change', [
    {'verified': False}, {'currency': 'jewels'}, {'price': True}, {'price': 0},
    {'purchasable': False}, {'slot': 3}, {'relic': Relic('bad', '弱体', 2, recognized=False)}])
def test_unverified_offer_is_never_bought(change):
    assert decision(ShopBudget(1200, 0), 1200, [dict(relic(0, 100), **change)]).action == 'leave'


def test_settings_default_keeps_old_checkpoints_and_unknown_planners_fail_closed():
    assert 'shop_planning' not in Strategy.parse({}).payload()
    assert Strategy.parse(Strategy(shop_planning='adaptive').payload()).shop_planning == 'adaptive'
    with pytest.raises(ValueError, match='invalid_shop_planning'):
        Strategy.parse(dict(shop_planning='unrecognized'))


def visit(monkeypatch, *, balance=3000, remaining=1, final=False, strategy=None, area=3,
          buy=True, refresh=False, shelf=None, mismatch=False, mode='value', owned_relic_ids=()):
    batch, stamp = harness(Strategy.parse(dict(shop_planning='adaptive', **(strategy or {}))))
    batch.settings.policy = NS(mode=mode)
    adapter = shop.MaaShop.__new__(shop.MaaShop)
    adapter.stamp, adapter.observer, adapter.tasker = stamp, NS(), NS()
    adapter.blocked, adapter.spent, adapter.pending = False, set(), None
    log, plans = [], []
    batch.statistics.event = lambda kind, **values: plans.append((kind, values))
    state = {'page': 'shop', 'coins': balance, 'fee': 300}
    if shelf is None:
        shelf = [relic(0, 1200, '守备', 2), relic(1, 800, '加速', 1)]

    def capture():
        if state['page'] == 'shop':
            items = [dict(i, relic=asdict(i['relic'])) if i['kind'] == 'relic' else i for i in shelf]
            value = dict(state='shop', items=items, balance=state['coins'],
                         stock_state='ready' if any(i['kind'] == 'relic' for i in items) else 'exhausted',
                         refresh_allowed=True, words={'Refresh': [word(f"用{state['fee']}更新")]})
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
            state.update(item=next(i for i in shelf if i['box'] == box), page='confirmation')
        elif stage == 'confirmation':
            assert batch.journal.last_event()['operation'] == 'purchase'
            state['coins'] -= state['item']['price']
            state['page'] = 'complete'
        elif stage == 'complete':
            shelf.remove(state['item'])
            state['page'] = 'shop'
        return {'native_ok': True}

    def refresh_shelf(*args):
        log.append('refresh')
        state['coins'] -= state['fee']
        state['fee'] = 600
        shelf.clear()
        return {'refresh_verified': True}

    adapter._capture, adapter._input, adapter._refresh = capture, send, refresh_shelf
    adapter.scene = NS(observer=NS(), observe=lambda **k: Scene('shop', {}, {}),
                       perform=lambda scene, action: log.append(action) or {},
                       wait_for=lambda *a, **k: Scene('map', {}, {'area': area}))
    batch.port.buy_relic = lambda quote, oid: adapter.purchase_once(quote, oid, batch=batch)
    monkeypatch.setattr(shop, '_readback', lambda value: value)

    def run():
        return adapter.run(batch, 1, area * 10000 + 601, stacks=dict.fromkeys(MARKS, 0),
                           owned=tuple(str(1000+i) for i in range(15)), characters=NS(),
                           area=area, refresh_shop=refresh, buy_relics=buy, final_shop=final,
                           remaining_shops=remaining, owned_relic_ids=owned_relic_ids)
    return run, batch, state, log, plans


def test_adaptive_purchase_uses_existing_intent_and_then_saves(monkeypatch):
    run, batch, state, log, plans = visit(monkeypatch)
    result = run()
    assert len(result['purchases']) == 1 and state['coins'] == 1800
    assert log == ['shop', 'confirmation', 'complete', 'leave_shop']
    assert [p['action'] for kind, p in plans if kind == 'shop'] == ['buy', 'save']
    assert {p['reserved'] for _, p in plans} == {1500}
    assert [e['state'] for e in batch.journal.events() if e['operation'] == 'purchase'] == ['in_flight', 'settled']


def test_score_ledger_records_a_new_plan_after_each_verified_balance(monkeypatch):
    run, batch, state, actions, plans = visit(monkeypatch, balance=1820, remaining=0, final=True,
                                             area=5, shelf=scoring_shelf(), mode='score')
    lines = []
    batch.log = lines.append
    result = run()
    assert {row['relic_id'] for row in result['purchases']} == {13001, 14003}
    assert actions == ['shop', 'confirmation', 'complete'] * 2 + ['leave_shop']
    assert state['coins'] == 20
    assert [p['estimated_base_points'] for _, p in plans] == [400, 200, None]
    assert [p['balance'] for _, p in plans] == [1820, 920, 20]
    assert any('预计增加 400 基础分' in line for line in lines)


def smart_final_with_prior_quote():
    budget = ShopBudget(13230, 0, smart_score=True)
    seen = imprint(0, 900)
    assert decision(budget, 5280, [seen]).offer is seen
    budget.confirmed(seen)
    return budget


def test_smart_final_saves_a_known_purchase_even_with_automatic_focus():
    # This row has no cheap imprint yet. Only a later view can confirm one.
    budget = smart_final_with_prior_quote()
    offers = [relic(0, 2100, '会心', 2, 4), relic(1, 1350, '会心', 1, 4)]
    pick = decision(budget, 2430, offers, locked_focus='会心')
    assert pick.offer is offers[1] and pick.estimated_base_points == 200
    budget.confirmed(pick.offer)
    revealed = imprint(2, 900)
    next_pick = decision(budget, 1080, [offers[0], revealed])
    assert next_pick.offer is revealed and next_pick.estimated_base_points == 100
    # Do not count replenishment as an actual recruit.
    assert decision(budget, 180, [offers[0]]).action == 'leave'


@pytest.mark.parametrize('coins,level,count,priority,expected', [
    (2430, 4, 15, (), 1), (2430, 13, 15, (), 0), (2430, 14, 15, (), 1),
    (2430, 4, 14, (), 0), (2430, 4, 15, ('会心',), 0),
    (2250, 4, 15, (), 1), (2249, 4, 15, (), 0)])
def test_smart_final_preserves_capstones_requested_marks_team_slots_and_useful_stacks(
        coins, level, count, priority, expected):
    offers = [relic(0, 2100, '会心', 2, level), relic(1, 1350, '会心', 1, level)]
    chosen = decision(smart_final_with_prior_quote(), coins, offers, role_count=count, priority=priority)
    assert chosen.offer is offers[expected]


def test_smart_final_keeps_the_winning_capstone_even_with_a_cheaper_other_mark():
    offers = [relic(0, 2100, '弱体', 2, 13), relic(1, 1350, '会心', 1, 14)]
    pick = decision(smart_final_with_prior_quote(), 2430, offers)
    assert pick.offer is offers[0]


def test_smart_final_keeps_the_original_combination_until_refresh_is_ruled_out():
    offers = [relic(0, 2100, '会心', 2, 4), relic(1, 1350, '会心', 1, 4)]
    budget = smart_final_with_prior_quote()
    # A missing quote while a relic is on the shelf does not prove a refresh cap.
    unknown = budget.decide(balance=2430, offers=offers, stacks=dict.fromkeys(MARKS, 4),
                            owned=range(15), team_slots=15, refresh_price=None)
    assert unknown.offer is offers[0]
    assert decision(budget, 2430, offers, no_more_refresh=False).offer is offers[0]
    assert decision(budget, 2430, offers, refresh_price=300).offer is offers[0]
    assert decision(budget, 2430, offers, no_more_refresh=True).offer is offers[1]


def test_smart_final_does_not_change_which_mark_reaches_fifteen():
    offers = [relic(0, 2850, '弱体', 3, 14), relic(1, 1350, '加速', 1, 14),
              relic(2, 2100, '会心', 2, 13)]
    pick = decision(smart_final_with_prior_quote(), 3000, offers, area=5)
    assert pick.offer is offers[2] and pick.estimated_base_points == 200


def test_smart_final_rejects_a_two_level_loss_without_an_intermediate_swap():
    offers = [relic(0, 1350, '弱体', 1, 9), relic(1, 2100, '加速', 2, 11),
              relic(2, 2850, '会心', 3, 4)]
    pick = decision(smart_final_with_prior_quote(), 5550, offers, area=5)
    assert pick.offer is offers[1] and pick.estimated_base_points == 400


def test_smart_final_preserves_the_next_refresh_opportunity():
    offers = [relic(0, 1350, '守备', 1, 10), relic(1, 2100, '会心', 2, 4),
              relic(2, 2850, '弱体', 3, 9)]
    pick = decision(ShopBudget(5850, 0, smart_score=True), 5850, offers,
                    no_more_refresh=False, area=5, locked_focus='强化')
    assert pick.offer is offers[2] and pick.estimated_base_points == 400


def test_smart_final_does_not_trade_one_relic_for_two_conditional_new_members():
    offers = [relic(0, 2100, '会心', 2, 4), imprint(1, 900), imprint(2, 900)]
    pick = decision(ShopBudget(3000, 0, smart_score=True), 3000, offers[:1] + [
        dict(imprint(i, 600), imprint_label=str(i)) for i in (1, 2)])
    assert pick.offer is offers[0] and pick.estimated_base_points == 300
    tie = decision(ShopBudget(2430, 0, smart_score=True), 2430, offers)
    assert tie.offer is offers[0] and tie.estimated_base_points == 200


@pytest.mark.parametrize('bad_price', [
    {'purchasable': False}, {'currency': 'jewels'}, {'verified': False}, {'price': True}])
def test_smart_final_does_not_save_for_an_unavailable_quote(bad_price):
    budget = ShopBudget(2430, 0, smart_score=True)
    assert decision(budget, 2430, [dict(imprint(1, 900), **bad_price)]).action == 'leave'
    offers = [relic(0, 2100, '会心', 2, 4), relic(1, 1350, '会心', 1, 4)]
    assert decision(budget, 2430, offers).offer is offers[0]


@pytest.mark.parametrize('offer', [dict(imprint(0, 900), purchasable=False),
                                  dict(relic(1, 900), catalog_id=32002)])
def test_smart_final_never_refreshes_on_an_unavailable_or_duplicate_price_alone(offer):
    smart = ShopBudget(1200, 0, smart_score=True, owned_relic_ids=(32002,))
    legacy = ShopBudget(1200, 0, score_mode=True, owned_relic_ids=(32002,))
    assert decision(smart, 1200, [offer], refresh_price=300).action == 'leave'
    assert decision(legacy, 1200, [offer], refresh_price=300).action == 'refresh'
    # A real purchase at this price on an earlier row is sufficient.
    prior = imprint(2, 900)
    assert decision(smart, 1200, [prior]).offer is prior
    smart.confirmed(prior)
    assert decision(smart, 1200, [offer], refresh_price=300).action == 'refresh'
    assert decision(smart_final_with_prior_quote(), 1199, [], refresh_price=300).action == 'leave'


def test_smart_final_never_refreshes_ahead_of_an_affordable_imprint():
    budget = smart_final_with_prior_quote()
    offer = imprint(2, 2100, True)
    assert decision(budget, 3750, [offer], refresh_price=300).offer is offer
    assert decision(budget, 3750, [], refresh_price=None).action == 'leave'


@pytest.mark.parametrize('mode,slot', [('smart_score', 1), ('score', 0), ('value', 0)])
def test_one_affordable_offer_saved_only_in_smart_final(monkeypatch, mode, slot):
    # Both bundles are worth 200. The cheaper one leaves another seen price.
    shelf = [relic(0, 2100, '会心', 2, 4), relic(1, 1050, '会心', 1, 4)]
    run, _, state, actions, plans = visit(monkeypatch, balance=2250, remaining=0, final=True,
        area=5, shelf=shelf, mode=mode)
    run()
    assert plans[0][1]['slot'] == slot
    assert state['coins'] == 2250 - (2100 if slot == 0 else 1050)
    assert actions == ['shop', 'confirmation', 'complete', 'leave_shop']


@pytest.mark.parametrize('limit', [0, 2])
def test_no_visible_refresh_price_does_not_treat_first_shelf_as_last(monkeypatch, limit):
    shelf = [relic(0, 2100, '会心', 2, 4), relic(1, 1050, '会心', 1, 4)]
    run, _, state, actions, plans = visit(monkeypatch, balance=2250, remaining=0, final=True,
        area=5, shelf=shelf, mode='smart_score', refresh=True, strategy={'shop_refresh_limit': limit})
    run()
    assert plans[0][1]['slot'] == 0 and state['coins'] == 150
    assert actions == ['shop', 'confirmation', 'complete', 'leave_shop']


def test_score_ledger_does_not_buy_or_register_a_known_duplicate(monkeypatch):
    run, _, state, log, plans = visit(monkeypatch, balance=1820, remaining=0, final=True,
        area=5, shelf=scoring_shelf(), mode='score', owned_relic_ids=(32002, 13001, 14003))
    assert run()['purchases'] == [] and log == ['leave_shop'] and state['coins'] == 1820
    assert plans[0][1]['estimated_base_points'] is None


@pytest.mark.parametrize('remaining,final', [(0, True), (None, False)])
def test_last_visit_or_unknown_route_keeps_both_affordable_purchases(monkeypatch, remaining, final):
    run, _, state, _, plans = visit(monkeypatch, remaining=remaining, final=final)
    assert len(run()['purchases']) == 2 and state['coins'] == 1000
    assert bool(plans) is (remaining == 0)


@pytest.mark.parametrize('options', [
    dict(buy=False), dict(area=4), dict(strategy=dict(area3_shop_min_relic_rarity=3))])
def test_adaptive_honors_existing_item_gates(monkeypatch, options):
    run, _, state, log, _ = visit(monkeypatch, **options)
    assert run()['purchases'] == [] and state['coins'] == 3000 and log == ['leave_shop']


@pytest.mark.parametrize('minimum,expected', [(2700, True), (2701, False)])
def test_refresh_checks_exact_reserve_and_limit_even_with_large_budget(monkeypatch, minimum, expected):
    run, _, state, log, _ = visit(monkeypatch, shelf=[imprint(0, 600)], refresh=True,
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
