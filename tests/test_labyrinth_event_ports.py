"""Event inputs are bound to the observed node, not to a projected prize."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import event_battle
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.event_context import (
    bind_event, condition_met, legal_controls, protocol_boundary, protocol_forecast,
    unavailable_preferences,
)
from pcr_maa.labyrinth.event_funds import next_protocol_link
from pcr_maa.labyrinth.event_outcomes import OPTIONS, PRINCIPAL
from pcr_maa.labyrinth.routes import Node, Route


def _settings(chain='auto', overrides=None):
    strategy = dict(event_chain_policy=chain, event_choice_overrides=overrides or {})
    return NS(difficulty=5, policy=NS(target_score=50000), buy_relics=True, refresh_shop=True,
              strategy=strategy)


def _protocol(gold=8820, kind=5):
    path = (Node(40301, 4, 3, 1, 2, (40401,)), Node(40401, 4, 4, 1, kind, (40501, 40502)),
            Node(40501, 4, 5, 1, 7, (50101,)), Node(50101, 5, 1, 1, 1, (50201,)),
            Node(50201, 5, 2, 1, 7, (50301,)), Node(50301, 5, 3, 1, 8, ()))
    route = Route(45, path, (*path, Node(40502, 4, 5, 2, 7, (50101,))), 'protocol')
    score = NS(enhancements=(101, 102), revived_blocks=[40201], high_water={'relics': 2})
    batch = NS(settings=_settings(), game_session=lambda r: NS(guild_id=1), score=score)
    state = dict(gold=gold, gold_verified=True, units=18, relics=9, inventory_verified=True)
    actions = NS(batch=batch, enter_id=45, owned=['1047', '1002'], owned_relic_ids={12, 41},
                 score_observation=((45, 40301), state))
    return actions, route, path[1]


def _controls(event_id):
    return [dict(slot=i, choice_id=uid) for i, uid in enumerate(OPTIONS[event_id])]


def _receipt(uid):
    clicked = dict(name='LabyEventSelectOnce', completed=True, action=dict(success=True))
    return dict(verified=True, source='maa', phase='event_choice_observed', operation_id='record',
                enter_id=45, block_id=40401, event_id=uid // 10, choice_id=uid, page='item_reward',
                choices_attempted=[uid], event_rejections=[], input_native=dict(native_ok=True, nodes=[clicked]))


def test_protocol_boundary_shares_only_confirmed_node_assets_and_selected_suffix(monkeypatch):
    actions, route, node = _protocol()
    monkeypatch.setattr(event_battle, 'battle_inputs', lambda a, r, n: {'models': 'batch'})
    forecast = protocol_forecast(actions, route, node)
    assert forecast.target == 50000 and forecast.difficulty == 5 and forecast.area == 4
    assert forecast.route is route and forecast.offset == 2 and forecast.shops == (4, 5)
    assert forecast.wallet == 8820 and forecast.battle == {'models': 'batch'}
    assert forecast.state['guild_id'] == 1 and forecast.state['jun_owned']
    assert forecast.state['route_mode'] == 'smart_score'
    actions.batch.settings.policy.mode = 'fast'
    assert protocol_forecast(actions, route, node).state['route_mode'] == 'fast'
    assert forecast.state['enhance_node_ids'] == (101, 102)
    assert forecast.state['revived_blocks'] == {40201}
    assert forecast.state['owned_relic_ids'] == (12, 41)
    assert forecast.state['units'] == 18 and forecast.state['relics'] == 9
    # A reward won after an event cannot inherit the money from before the event.
    assert protocol_boundary(actions, route, node).wallet is None
    assert protocol_boundary(*_protocol(kind=6)).wallet == 8820
    actions.batch.settings.buy_relics = False
    assert protocol_forecast(actions, route, node).shops == ()
    actions.batch.settings.buy_relics = True
    actions.batch.score.high_water['relics'] = 12
    state = protocol_forecast(actions, route, node).state
    assert 'relics' not in state and not state['inventory_verified']
    actions.shop_balance = ((45, 40301), 9000)
    assert protocol_forecast(actions, route, node).wallet is None
    actions.shop_balance = None
    actions.score_observation = ((44, 40301), actions.score_observation[1])
    assert protocol_forecast(actions, route, node).wallet is None
    for other in (replace(route, enter_id=44), replace(route, source='visual'),
                  replace(route, nodes=route.nodes[:-1])):
        partial = protocol_forecast(actions, other, node)
        assert partial.wallet is None and partial.route is None and partial.shops is None and not partial.battle


@pytest.mark.parametrize('gold', [0, 1999, 2000, 5999, 6000, 8820])
def test_slot_chain_eligibility_uses_a_floor_after_debits_not_expected_winnings(gold):
    forecast = protocol_boundary(*_protocol(gold), event_start=True)
    link = next_protocol_link(forecast, _receipt(13161))
    second = bind_event(forecast, 2316, link)
    assert second.wallet is None and second.spendable == gold
    assert [c['choice_id'] for c in legal_controls(2316, _controls(2316), second)] == (
        [23162, 23161] if gold >= 2000 else [23162])
    link2 = next_protocol_link(second, _receipt(23161))
    assert (link2 is not None) == (gold >= 2000)
    third = bind_event(forecast, 3316, link2)
    assert third.wallet is None and third.spendable == max(0, gold - 2000)
    assert [c['choice_id'] for c in legal_controls(3316, _controls(3316), third)] == (
        [33162, 33161] if gold >= 6000 else [33162])
    assert next_protocol_link(third, _receipt(33161)) is None
    assert bind_event(forecast, 3316, link).spendable == 0
    assert bind_event(forecast, 2316).spendable == 0


def test_missing_changed_rejected_or_cross_node_receipts_never_authorize_a_stake():
    forecast = protocol_boundary(*_protocol(), event_start=True)
    receipt = _receipt(13161)
    for changes in (dict(verified=False), dict(source='server'), dict(enter_id=46), dict(block_id=40402),
                    dict(page='map'), dict(choices_attempted=[13161, 13161]), dict(event_rejections=[13161]),
                    dict(input_native={}), dict(operation_id=None), dict(event_id=2316)):
        assert next_protocol_link(forecast, dict(receipt, **changes)) is None
    link = next_protocol_link(forecast, receipt)
    for other in (replace(forecast, route=replace(forecast.route)), replace(forecast, offset=1)):
        assert not bind_event(other, 2316, link).spendable
    assert next_protocol_link(replace(forecast, state=dict(forecast.state, gold_verified=False)), receipt) is None
    assert next_protocol_link(forecast, _receipt(23161)) is None
    child = bind_event(forecast, 2314)
    assert 'relics' not in child.state and not child.state['inventory_verified'] and child.wallet is None


def test_catalogue_slots_and_amounts_match_every_screen_control():
    from pcr_maa.labyrinth.event_observation import catalogue
    events = catalogue()['events']
    assert set(OPTIONS) == {int(e['id']) for e in events}
    for entry in events:
        event = int(entry['id'])
        options = {int(c['id']): dict(choice_num=c['slot'], condition_type=c.get('conditionType', 0),
                                          condition_value=c.get('conditionValue', 0)) for c in entry['choices']}
        assert legal_controls(event, _controls(event), None) == [
            c for c in _controls(event) if c['choice_id'] not in PRINCIPAL]
        for uid, row in options.items():
            assert OPTIONS[event][row['choice_num'] - 1] == uid
            assert row['condition_value'] == PRINCIPAL.get(uid, 0)
            assert condition_met(row['condition_type'], row['condition_value'], None) == (uid not in PRINCIPAL)
    assert condition_met(1, 0, None) and not condition_met(1, 1, True)
    assert not condition_met(1, -1, 123) and not condition_met(9, 0, 0)
    with pytest.raises(BatchStopped):
        legal_controls(2316, [dict(slot=0, choice_id=23161), dict(slot=1, choice_id=23162)], None)
    with pytest.raises(BatchStopped):
        legal_controls(2316, _controls(2316)[1:], None)


def _page(event_id, disabled=()):
    controls = [dict(c, box=[80, 120 + c['slot'] * 90, 90, 42],
                     enabled_confidence=.1 if c['choice_id'] in disabled else .95) for c in _controls(event_id)]
    return dict(event_id=event_id, controls=controls)


@pytest.mark.parametrize('gold, second, third', [(1999, 23162, None), (2000, 23161, 33162), (6000, 23161, 33161)])
def test_run_actions_and_native_event_adapter_use_exact_chain_and_log_fallback(monkeypatch, gold, second, third):
    from pcr_maa.labyrinth import autoplay, shop_execution
    from pcr_maa.labyrinth.scene import Scene
    from test_labyrinth_reward_shop_upstream import event_retry_harness

    actions, route, node = _protocol(gold)
    actions.tasker, actions.stamp = object(), object()
    actions._context, actions.relic_focus, actions.stacks = lambda node: None, None, {}
    actions.batch.timings = None
    actions.owned = []
    monkeypatch.setattr(event_battle, 'battle_inputs', lambda *a: {})
    log = []
    for expected in (13161, second, third):
        if expected is None:
            break
        adapter, batch, current, selected, _, _ = event_retry_harness(monkeypatch)
        batch.log = log.append
        batch.game_session = actions.batch.game_session
        batch.settings = _settings('continue', {'2316': 23161, '3316': 33161})
        actions.batch = batch
        page = _page(expected // 10)
        current.update(event_id=page['event_id'], choices=page['controls'])
        adapter.scene.wait_for = lambda *a, **kw: Scene('item_reward', {}, {})
        monkeypatch.setattr(shop_execution, 'MaaEvent', lambda *a, **kw: adapter)
        result = autoplay.MaaRunActions.event(actions, route, node, None)
        assert result['choices_attempted'] == [expected] and result['verified'] is True
        assert selected == [OPTIONS[expected // 10].index(expected)]
        assert actions.last_role_event == (route.enter_id, node.block_id, expected // 10, expected)
        assert len(batch.journal.events()) == 2
        if expected % 10 == 2:
            assert any('未确认足够支付' in msg and '单事件指定' in msg for msg in log)
    assert actions._event_link is None


def test_protocol_rejected_manual_logs_reason_and_keeps_transaction_boundary(monkeypatch):
    from test_labyrinth_reward_shop_upstream import event_retry_harness
    adapter, batch, current, selected, _, _ = event_retry_harness(monkeypatch)
    log = []
    batch.log = log.append
    result = adapter.run(batch, 1, 20303, stacks={})
    assert selected == [0, 1] and result['choice_id'] == 11081
    assert any('11082' in line and '已被拒绝' in line for line in log)
    assert adapter.next_link is None


@pytest.mark.parametrize('kind', [3, 5])
def test_retained_map_reuses_only_the_two_existing_reads_and_resets_event_hud_flag(monkeypatch, kind):
    from pcr_maa.labyrinth import relics, scene, score_assets
    from pcr_maa.labyrinth.autoplay import MaaRunActions

    old, route, node = _protocol(kind=kind)
    actions = MaaRunActions.__new__(MaaRunActions)
    actions.__dict__.update(vars(old))
    actions.batch.settings.policy.mode = 'stable'
    actions.tasker, actions.batch.timings, actions.batch.score = object(), None, None
    actions.score_assets_enabled, actions.map_read_nodes = False, set()
    actions.score_observation = None
    readings, installs = [], []
    monkeypatch.setattr(scene, 'runtime_resource', lambda obj: obj)
    monkeypatch.setattr(score_assets, 'install', lambda resource: installs.append(resource) or True)
    monkeypatch.setattr(relics, 'map_relic_consensus', lambda *a: {})

    def read(tasker, batch, **kwargs):
        readings.append(getattr(batch, 'event_asset_read', False))
        native = dict(native_ok=True, tasker_inited=True, task_id=len(readings),
                      nodes=[dict(name='LabyRelicBusinessMap', completed=True)])
        return dict(same_frame=True, status='observed', native=native, score_assets=dict(gold=4000))

    monkeypatch.setattr(relics, 'read_map_relic_stacks', read)
    actions.calibrate_map(route, route.nodes[0])
    actions.calibrate_map(route, route.nodes[0])
    assert readings == [kind == 5] * 2
    assert len(installs) == int(kind == 5)
    assert not getattr(actions.batch, 'event_asset_read', False)
    assert not actions._event_assets_needed(route, route.nodes[0])
    assert protocol_boundary(actions, route, node, event_start=True).wallet == (4000 if kind == 5 else None)
    if kind == 5:
        actions.map_read_nodes.clear()
        monkeypatch.setattr(relics, 'read_map_relic_stacks', lambda *a, **k: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            actions.calibrate_map(route, route.nodes[0])
        assert not actions.batch.event_asset_read
