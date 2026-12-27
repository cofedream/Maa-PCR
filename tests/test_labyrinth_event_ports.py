"""Event inputs are bound to the observed node, not to a projected prize."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import event_battle, screen_event_choice as screen
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.event_context import (
    bind_event, condition_met, legal_controls, protocol_boundary, protocol_forecast, screen_forecast,
    unavailable_preferences,
)
from pcr_maa.labyrinth.event_funds import next_protocol_link, screen_floor, slot_return_matches
from pcr_maa.labyrinth.event_outcomes import OPTIONS, PRINCIPAL
from pcr_maa.labyrinth.routes import Node, Route
from pcr_maa.labyrinth.screen_map_checkpoint import update_map_checkpoint
from pcr_maa.labyrinth.screen_run import _advance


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
    assert set(OPTIONS) == set(screen._option_data())
    for event, options in screen._option_data().items():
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
    event = dict(event_id=event_id, trusted=True, same_frame=True, choices=controls,
                 frame_pixel_sha256=f'{event_id:064x}')
    before = screen.observe(NS(), NS(kind='event', payload=dict(event=event)))
    return dict(before, handler='encounters')


def _map(gold, read_id, actor=0):
    nodes = [dict(id=10 + i, kind=kind, box=[x, y, 90, 100])
             for i, (x, y, kind) in enumerate([(160, 260, None), (350, 160, 5), (350, 360, 8), (530, 250, 4)])]
    frame = f'{read_id:064x}'
    graph = dict(region=4, current=10 + actor, nodes=nodes, edges=[[10, 11]], frame_sha256=frame,
                 gold=gold, unit_count=28, relic_count=14)
    return dict(handler='map', scene='map', region=4, map=graph, gold=gold, frame=frame, map_read_id=read_id)


def _departure(gold=8820, read_id=2, event_id=1316):
    saved = dict(decision_run_id=888, actual_guild_id=1, region=4, gold=gold, last_after=_map(gold, 1))
    return _advance(saved, dict(type='move', target=11, kind='event'), _map(gold, read_id), _page(event_id))


def _take(saved, uid, amount, then, *, broken=False):
    offer = saved['last_after']
    select = next(a for a in offer['candidate_actions'] if a['choice_id'] == uid)
    signature = ['获得道具', f'阿尔法金币×{amount}']
    close = dict(type='close_event_result', signature=signature, event_source=select)
    reward = dict(scene='event_obtained', frame=f'{100000 + uid:064x}', handler='encounters',
                  items=[dict(name='阿尔法金币', quantity=amount)], event_source=select,
                  signature=signature, candidate_actions=[close])
    clicked = _advance(saved, select, offer, reward)
    if broken:
        clicked['last_after'] = dict(reward, items=[dict(name='阿尔法金币', quantity=1)])
    return _advance(clicked, close, reward, then)


def _ids(view, saved):
    return set(screen._eligible(view, saved))


@pytest.mark.parametrize('gold', [1999, 2000, 5999, 6000, 8820])
def test_screen_bound_receipts_survive_save_without_treating_a_prize_as_a_wallet(gold):
    second = _take(_departure(gold), 13161, 2000, _page(2316))
    second = json.loads(json.dumps(second))
    forecast = screen_forecast(_settings(), _page(2316), second, ())
    assert forecast.wallet is None and forecast.spendable == gold and forecast.shops is None
    assert forecast.state['units'] == 28 and forecast.state['relics'] == 14
    assert _ids(_page(2316), second) == ({23161, 23162} if gold >= 2000 else {23162})
    if gold < 2000:
        return
    third = _take(second, 23161, 4000, _page(3316))
    assert screen_floor(_page(3316), third) == gold - 2000
    assert _ids(_page(3316), third) == ({33161, 33162} if gold >= 6000 else {33162})
    assert slot_return_matches(third, 33162, None, gold + 4000)
    assert not slot_return_matches(third, 33162, None, gold + 6000)
    if gold >= 6000:
        final = _take(third, 33161, 8000, _map(gold + 8000, 3, 1))
        assert slot_return_matches(final, 33161, 8000, gold + 8000)
        assert not slot_return_matches(final, 33161, 8000, gold + 14000)


def test_screen_evidence_gaps_never_use_stale_map_or_estimated_prize():
    view = _page(2316)
    for start, broken in ((_departure(read_id=1), False), (_departure(), True)):
        assert _ids(view, _take(start, 13161, 2000, view, broken=broken)) == {23162}
    state = _take(_departure(), 13161, 2000, view)
    for mutate in (
            lambda s: s.update(decision_run_id=1), lambda s: s.update(region=3),
            lambda s: s.update(actual_guild_id=2), lambda s: s.update(gold=9800),
            lambda s: s['move_target'].update(event_origin_id=1107),
            lambda s: s['last_before']['items'][0].update(quantity=8900),
            lambda s: s.update(shop_balance_due=dict(price=780)), lambda s: s.update(last_action={}),
            lambda s: s['move_target'].update(target=12), lambda s: s['move_target'].pop('slot_receipts'),
            lambda s: s['move_target']['map'].update(gold=100000), lambda s: s['last_after'].update(event_id=3316),
            lambda s: s['last_before'].update(frame='0' * 64)):
        other = deepcopy(state)
        mutate(other)
        assert _ids(view, other) == {23162}
    port = NS(progress={}, stop=lambda: False)
    with pytest.raises(BatchStopped, match='event_input_unknown'):
        screen.dispatch(port, screen._eligible(view, state)[23161], view)


def test_manual_then_chain_then_local_and_explanations_even_without_roster(monkeypatch):
    logs = []
    monkeypatch.setattr(screen.player_log, 'text', logs.append)
    port = NS(settings=_settings('continue', {'2315': 23152}), suggest=lambda *a: pytest.fail('unexpected service'))
    assert screen.choose(port, _page(2315), {}, object())['choice_id'] == 23152
    assert '单事件指定' in logs[-1]
    assert screen.choose(port, _page(2315, {23152}), {}, object())['choice_id'] == 23151
    assert '按钮缺失或未启用' in logs[-1] and '连续事件策略' in logs[-1]
    port.settings = _settings('continue', {'2316': 23161})
    assert screen.choose(port, _page(2316), {'gold': 50000}, None)['choice_id'] == 23162
    assert '未核实' in logs[-1] and '2000' in logs[-1] and '仅此项' in logs[-1]
    assert screen.choose(port, _page(2316, {23162}), {}, None) is None
    assert '没有可用选项' in logs[-1] and '未核实' in logs[-1]
    assert '已被拒绝' in unavailable_preferences(2316, port.settings.strategy, {23162}, 8820, [23161])
    port.settings = _settings()
    assert screen.choose(port, _page(1108), {}, None)['choice_id'] in OPTIONS[1108]
    assert '1108' in logs[-1]


def test_screen_free_stop_verifies_cumulative_map_wallet():
    second = _take(_departure(), 13161, 2000, _page(2316))
    stop = screen._eligible(_page(2316), second)[23162]
    saved = _advance(second, stop, _page(2316), _map(10820, 3, 1))
    wrong = deepcopy(saved)
    assert not update_map_checkpoint(wrong, _map(8820, 4, 1))
    assert wrong == saved
    assert update_map_checkpoint(saved, _map(10820, 4, 1))


def test_replay_second_slot_loss_and_refuse_an_unverifiable_final_debit():
    # Recorded prior wallet and two observed amounts. No third stake in this case.
    second = _take(_departure(8820), 13161, 2000, _page(2316))
    final = _take(second, 23161, 500, _map(9320, 3, 1))
    for mutate in (
            lambda s: s['move_target'].pop('slot_receipts'),
            lambda s: s['move_target']['slot_receipts']['rows'][0].update(amount=6000),
            lambda s: s['last_after'].update(gold=11320),
            lambda s: s['last_before'].pop('items')):
        broken = deepcopy(final)
        mutate(broken)
        assert not update_map_checkpoint(broken, _map(9320, 4, 1))
        assert 'move_target' in broken
    assert not update_map_checkpoint(final, _map(11320, 4, 1))
    assert update_map_checkpoint(final, _map(9320, 4, 1))


def test_paid_screen_choice_requires_same_run_wallet_and_untouched_slot_fields(monkeypatch):
    before = _page(1107)
    original = _departure(2000, event_id=1107)
    assert _ids(before, _departure(2000, event_id=1316)) == {11073}
    assert _ids(before, original) == {11071, 11072, 11073}
    for changes in (dict(gold=1999), dict(pending={'id': 1}), dict(move_target=None)):
        assert _ids(before, dict(original, **changes)) == {11073}
    assert _ids(before, _departure(2000, read_id=1, event_id=1107)) == {11073}
    paid = screen._eligible(before, original)[11072]
    port = NS(progress=original, stop=lambda: False)
    for key in ('controls', 'options'):
        changed = deepcopy(before)
        paid_item = next(c for c in changed[key] if c['choice_id'] == 11072)
        if key == 'controls':
            paid_item['enabled_confidence'] = 0
        else:
            paid_item['condition_value'] = 0
        with pytest.raises(BatchStopped, match='event_input_unknown'):
            screen.dispatch(port, paid, changed)
    assert _ids(_page(1107), original) == {11071, 11072, 11073}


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
