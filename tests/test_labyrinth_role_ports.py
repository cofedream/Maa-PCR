"""Only a verified offer enters role planning. Only an acquisition updates inventory."""
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import (
    event_battle, rewards, role_planning, screen_encounters, screen_free_roles, shop_execution,
)
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.event_forecast import EventForecast
from pcr_maa.labyrinth.route_planning import BOSS, EVENT, EX, NORMAL, SHOP
from pcr_maa.labyrinth.routes import Node, Route
from pcr_maa.labyrinth.scene import Scene
from test_labyrinth_event_free_roles import Characters, harness


def _inputs(monkeypatch, kind=NORMAL, *, gold=3950):
    nodes = (Node(30101, 3, 1, 1, 1, (30201,)), Node(30201, 3, 2, 1, kind, (30301,)),
             Node(30301, 3, 3, 1, SHOP, (30401,)), Node(30401, 3, 4, 1, BOSS, ()),
             Node(50101, 5, 1, 1, 1, (50201,)), Node(50201, 5, 2, 1, SHOP, (50301,)),
             Node(50301, 5, 3, 1, BOSS, ()))
    route = Route(111, nodes, nodes, 'protocol')
    settings = NS(difficulty=5, strategy=NS(boss_mode='single'), policy=NS(target_score=50500),
                  buy_relics=True, refresh_shop=True)
    batch = NS(settings=settings, score=NS(enhancements=[21, 41]), game_session=lambda r: NS(guild_id=3))
    actions = NS(batch=batch, enter_id=111, owned=['1001', '1002', '1004', '1005', '1007'],
                 owned_relic_ids={40003})
    previous = dict(models=object(), difficulty=5, owned=tuple(actions.owned),
                    relic_ids=(40003,), stacks={'守备': 1}, gold=gold, revive_available=False)

    def inventory(a, r, source):
        assert a is actions and r is route and source is nodes[0]
        return dict(previous)

    monkeypatch.setattr(event_battle, 'verified_inventory', inventory)
    return actions, route, nodes[1], previous


@pytest.mark.parametrize('kind', [NORMAL, EX, BOSS])
@pytest.mark.parametrize('amount', [0, 3950, 13000])
def test_battle_reward_uses_only_bounds_and_excludes_the_finished_node(monkeypatch, kind, amount):
    actions, route, node, source = _inputs(monkeypatch, kind, gold=amount)
    f = rewards.forecast_for_reward(actions, route, node, kind='role_reward')
    assert f.wallet is None and 'gold' not in f.battle
    assert f.battle['gold_bounds'] == (amount, max(amount, 10000))
    assert f.battle['models'] is source['models'] and f.battle['boss_mode'] == 'single'
    assert source['gold'] == amount and f.state['inventory_verified'] is False
    assert f.target == 50500 and f.shops == (3, 5) and f.difficulty == 5
    assert f.offset == 2 and f.route.nodes[f.offset] is route.nodes[2]
    assert f.state['units'] == 5 and f.state['relics'] == 1


@pytest.mark.parametrize('receipt, lower', [
    ((111, 30201, 1107, 11072), 1950), ((111, 30201, 1113, 11132), 3950),
    ((111, 30201, 3315, 33152), 3950), ((111, 30201, 3315, 33151), 3950),
    ((111, 30201, 2315, 23152), None), ((111, 30201, 2316, 23161), None),
    ((111, 30201, 1108, 11081), None), ((111, 30201, 1112, 11122), None),
    ((111, 30201, 1107, 11071), None), ((111, 30201, 1107, 11132), None),
    ((111, 30101, 1107, 11072), None), ((109, 30201, 1107, 11072), None), (None, None),
])
def test_event_reward_matches_the_bound_observed_choice_and_cost(monkeypatch, receipt, lower):
    actions, route, node, source = _inputs(monkeypatch, EVENT)
    actions.last_role_event = receipt
    f = rewards.forecast_for_reward(actions, route, node, kind='free_role_reward')
    assert f.wallet is None
    assert f.battle.get('gold_bounds') == ((lower, 10000) if lower is not None else None)
    assert source['gold'] == 3950 and len(actions.owned) == 5


@pytest.mark.parametrize('missing', [None, 'gold', 'relic_ids', 'stacks'])
def test_shop_bound_reward_uses_updated_proven_inventory_and_skips_current_shop(monkeypatch, missing):
    actions, route, node, previous = _inputs(monkeypatch, SHOP)
    shop = dict(owned=(*actions.owned, '1047'), relic_ids=[20011], stacks={'守备': 2}, gold=1210)
    if missing:
        shop[missing] = None
    f = rewards.forecast_for_reward(actions, route, node, kind='shop', shop=shop)
    assert f.shops == (3, 5) and f.offset == 2
    assert f.state['jun_owned'] is True
    if missing:
        assert not f.battle and not f.state['inventory_verified']
    else:
        assert f.battle['owned'] == shop['owned'] and f.battle['stacks'] == shop['stacks']
        assert f.state['units'] == 6 and f.state['relics'] == 2
        assert f.battle['relic_ids'] == (20011, 40003) and f.wallet == f.battle['gold'] == 1210
    assert previous['relic_ids'] == (40003,) and previous['gold'] == 3950
    assert actions.owned_relic_ids == {40003} and '1047' not in actions.owned


def test_unbound_route_and_incomplete_inventory_never_run_a_model(monkeypatch):
    actions, route, node, _ = _inputs(monkeypatch)
    monkeypatch.setattr(event_battle, 'verified_inventory',
                        lambda *a: dict(unavailable_reason='inventory_unverified'))
    f = rewards.forecast_for_reward(actions, route, node, kind='role_reward')
    assert f.battle == {'unavailable_reason': 'inventory_unverified'}
    actions.enter_id += 1
    f = rewards.forecast_for_reward(actions, route, node, kind='role_reward')
    assert not f.battle and f.route is None and f.shops is None
    assert rewards.forecast_for_reward(actions, None, node, kind='role_reward') is None


def test_free_selection_replans_after_each_verified_toggle_before_the_actual_join(monkeypatch):
    batch, stamp = harness()
    people = Characters(2)
    optimizer = NS(profiles={str(i): NS(rating=i) for i in range(4)})
    forecast = EventForecast()
    seen = []

    def plan(opt, keys, acquired, context, **options):
        seen.append((keys, acquired))
        assert opt is optimizer and options['free'] and options['forecast'] is forecast
        return [dict(character_id=keys[0], explanation='测试')]

    monkeypatch.setattr(role_planning, 'plan_roles', plan)
    reward = rewards.MaaRoleReward(NS(), stamp, characters=people, optimizer=optimizer, forecast=forecast)
    result = reward.choose_free(batch, 1, 'choose', ('0',))
    assert seen == [(('1', '2', '3'), ('0',)), (('2', '3'), ('0', '1'))]
    assert [name for name, _ in people.calls] == ['ToggleOnce', 'ToggleOnce', 'InviteOnce']
    assert result['roles_joined'] == ['1', '2'] and result['inventory_added'] is True
    with pytest.raises(BatchStopped, match='already_attempted'):
        reward.choose_free(batch, 1, 'choose', ('0',))
    assert len(people.calls) == 3


@pytest.mark.parametrize('recommendation,joined', [('1002', True), ('1001', False), ('9999', False)])
def test_bound_reward_must_still_be_new_visible_and_confirmed(monkeypatch, recommendation, joined):
    batch, stamp = harness()
    batch.settings.strategy = dict(deployment_weights=(1, .5, .3))
    optimizer = NS(profiles={key: NS(rating=5) for key in ('1001', '1002', '1003')})
    cards = [dict(slot=i, character_id=key, trusted=True, name=key, identity_source='maa_name')
             for i, key in enumerate(optimizer.profiles)]
    forecast, clicks = EventForecast(), []

    def read(owner, page, **kwargs):
        if page == 'joined':
            assert kwargs['expected_role'] == '1002' and len(clicks) == 1
            return dict(roles_joined=['1002']), {}
        return dict(page='reward', cards=cards), {}

    def plan(opt, keys, acquired, context, **options):
        assert acquired == ('1001',) and keys == ('1002', '1003')
        assert options == dict(weights=(1, .5, .3), forecast=forecast, free=False)
        return [dict(character_id=recommendation)]

    def send(tasker, entry, **options):
        clicks.append(entry)
        return dict(native_ok=True, nodes=[dict(name=entry, completed=True, action=dict(success=True))])

    monkeypatch.setattr(rewards, 'portrait_selection', lambda *a: nullcontext())
    monkeypatch.setattr(rewards, 'joined_guard', lambda *a: nullcontext())
    monkeypatch.setattr(rewards.native, 'run', send)
    monkeypatch.setattr(role_planning, 'plan_roles', plan)
    reward = rewards.MaaRoleReward(NS(), stamp, optimizer=optimizer, characters=NS(read=read), forecast=forecast)
    if joined:
        result = reward.choose(batch, 1, 'reward', ('1001',))
        assert result['role_id'] == '1002' and result['inventory_added']
        assert clicks == ['LabyRoleRewardSelectOnce']
    else:
        with pytest.raises(BatchStopped, match='strategy_unknown'):
            reward.choose(batch, 1, 'reward', ('1001',))
        assert not clicks and not batch.journal.events()


@pytest.mark.parametrize('known', ['owned_unit_ids', 'known_unit_ids'])
def test_screen_pending_and_confirmed_roles_are_never_selected_twice(monkeypatch, known):
    opt = NS(profiles={key: NS(rating=score) for key, score in [('1001', 9), ('1002', 8), ('1003', 1)]})
    for module in (screen_encounters, screen_free_roles):
        monkeypatch.setattr(module, 'configured_optimizer', lambda s: opt)
    state = {known: [100101]}
    port = NS(settings=NS(strategy={}), progress=state, suggest=lambda *a: pytest.fail('partial choice'))
    actions = [dict(type='select_unit', choice_num=i, unit_id=100001 + i * 100) for i in range(1, 4)]
    before = dict(scene='unit_choice', awaiting_join_ids=[100201], candidate_actions=actions)
    snap = deepcopy((before, state))
    opt.choose_role = lambda keys, *a, **kw: [dict(character_id=keys[0])]
    assert screen_encounters.choose(port, before, state, None) == actions[-1]
    with pytest.raises(BatchStopped, match='offer_changed'):
        screen_encounters.dispatch(port, actions[1], before)
    assert (before, state) == snap
    free = dict(scene='free_role_reward', awaiting_join_ids=[100201], count=0, required_count=1,
                free_selected_unit_ids=[], free_selected_roles=[], visible_unit_ids=[100101, 100201, 100301],
                visible_role_keys={str(a['unit_id']): str(a['unit_id'] // 100) for a in actions})
    assert screen_free_roles.choose(port, free, state, None) == dict(type='free_role_toggle', unit_id=100301)
    with pytest.raises(BatchStopped, match='unbound'):
        screen_free_roles.dispatch(port, dict(type='free_role_toggle', unit_id=100201), free)


def test_random_imprint_cannot_become_a_choice_after_loading_forecast():
    batch, stamp = harness()
    shop = shop_execution.MaaShop.__new__(shop_execution.MaaShop)
    shop.stamp, shop.tasker = stamp, NS()
    shop.scene = NS(wait_for=lambda *a, **kw: Scene('free_role_reward', {}, {}))
    with pytest.raises(BatchStopped, match='imprint_result_unknown'):
        shop._imprint_following(batch, 1, 'item', [], NS(), dict(choice_imprint=False),
                                lambda *args: pytest.fail('random imprint never has an authorized picker'))
    assert not batch.journal.events()


def test_screen_uses_observed_difficulty_without_reusing_old_map_wallet_or_route():
    settings = NS(strategy={}, difficulty=5, policy=NS(target_score=38500))
    progress = dict(actual_difficulty=3, actual_guild_id=2, region=3, gold=7000,
                    move_target=dict(map=dict(gold=6500, region=4)))
    forecast = rewards.screen_role_forecast(settings, {}, progress, ('1047',))
    assert forecast.difficulty == 3 and forecast.area == 4 and forecast.target == 38500
    assert forecast.state['jun_owned'] and forecast.state['guild_id'] == 2
    assert forecast.wallet is None and forecast.route is None and forecast.shops is None


def test_shop_picker_forecasts_only_verified_joins_and_never_buys(monkeypatch):
    batch, stamp = harness()
    shop = shop_execution.MaaShop.__new__(shop_execution.MaaShop)
    shop.stamp, shop.tasker, shop.timings = stamp, NS(), NS()
    observed = iter([Scene('free_role_reward', {}, {}), Scene('shop', {}, {})])
    shop.scene = NS(wait_for=lambda *a, **kw: next(observed),
                    perform=lambda scene, action: dict(native_ok=True))
    calls = []
    characters = NS(read=lambda *a, **kw: (dict(roles_joined=['1002', '1003']), dict(native_ok=True)))

    class Picker:
        def __init__(self, *a, forecast, **kw):
            assert forecast == ('1001',)

        def choose_free(self, batch, enter_id, key, acquired, *, defer_joined):
            assert defer_joined
            calls.append(acquired)
            if len(calls) == 1:
                return dict(roles_pending=['1002'], following_scene=Scene('free_role_reward', {}, {}))
            return dict(roles_pending=['1003'], following_scene=Scene('joined', {}, {}))

    monkeypatch.setattr(rewards, 'MaaRoleReward', Picker)
    result = shop._imprint_following(batch, 1, 'item', ['1001'], characters,
                                     dict(choice_imprint=True), lambda roster: roster)
    assert calls == [('1001',), ('1001', '1002')]
    assert result == ['1002', '1003']
    assert all(row.get('operation') not in ('purchase', 'refresh') for row in batch.journal.events())


@pytest.mark.parametrize('used', [False, True, None])
def test_shop_missing_revive_history_never_restores_a_consumed_revive(monkeypatch, used):
    actions, route, node, original = _inputs(monkeypatch, SHOP)
    actions.battle_planner = NS(used_revive=used)
    shop = dict(owned=actions.owned, relic_ids=[50002], stacks={'守备': 2}, gold=0)
    f = rewards.forecast_for_reward(actions, route, node, kind='shop', shop=shop)
    assert f.battle['revive_available'] is (used is False)
    assert f.wallet == 0 and original['revive_available'] is False
