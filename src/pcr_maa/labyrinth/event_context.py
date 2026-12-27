"""Bind event forecasts to the last settled map of the current run.

Only wallet observations can authorize a conditional choice. A map projection,
an event's stated prize and an enabled button cannot prove an account balance.
"""
from dataclasses import replace

from .config import DEFAULT_DIFFICULTY, valid_guild_id
from .event_outcomes import CHAIN_DECISIONS, OPTIONS, PRINCIPAL
from .roles import strategy_value
from .route_geometry import can_move
from .routes import Route

_CHAIN_EVENTS = frozenset((2314, 2315, 2316, 3314, 3315, 3316))


def _amount(value):
    return value if type(value) is int and 0 <= value <= 9_999_999 else None


def condition_met(kind, required, gold):
    if type(kind) is not int or type(required) is not int or required < 0:
        return False
    return kind == 0 or (kind == 1 and (required == 0 or _amount(gold) is not None and gold >= required))


def unavailable_preferences(event_id, strategy, eligible, gold, rejected=(), *, lower_bound=False):
    """Explain skipped settings, including when only a single choice remains."""
    overrides = strategy_value(strategy, 'event_choice_overrides', {}) or {}
    manual = overrides.get(str(event_id), overrides.get(event_id))
    chain = strategy_value(strategy, 'event_chain_policy', 'auto')
    branches = CHAIN_DECISIONS.get(event_id, {}).get(chain, ())
    reasons = []
    for label, uid in (('单事件指定', manual), ('连续事件策略', branches[0] if branches else None)):
        if uid is None:
            continue
        if uid in eligible:
            break
        cost = PRINCIPAL.get(uid, 0)
        if uid in rejected:
            reason = '该选项已被拒绝'
        elif cost and _amount(gold) is None:
            reason = f'当前余额未核实，需要 {cost} 币'
        elif cost and gold < cost:
            reason = (f'仅能核实至少 {gold} 币，未确认足够支付 {cost} 币' if lower_bound
                      else f'仅有 {gold} 币，需要 {cost} 币')
        else:
            reason = '按钮缺失或未启用'
        reasons.append(f'{label}的选项 {uid} 不可用（{reason}）')
    return '，'.join(reasons)


def base_forecast(settings, area, guild_id, owned):
    from .event_forecast import EventForecast
    policy = strategy_value(settings, 'policy')
    target = strategy_value(policy, 'target_score')
    difficulty = strategy_value(settings, 'difficulty')
    state = dict(
        shop_strategy=strategy_value(settings, 'strategy'),
        route_mode=strategy_value(policy, 'mode', 'smart_score'),
        buy_relics=strategy_value(settings, 'buy_relics', True) is True,
        refresh_shop=strategy_value(settings, 'refresh_shop', True) is True,
        guild_id=guild_id if valid_guild_id(guild_id) else None,
        jun_owned='1047' in owned, gold_verified=False, inventory_verified=False,
    )
    return EventForecast(difficulty=difficulty if type(difficulty) is int and 1 <= difficulty <= 5 else DEFAULT_DIFFICULTY,
                         area=area if type(area) is int and 1 <= area <= 5 else None,
                         state=state, target=target if type(target) is int and target > 0 else None)


def protocol_boundary(actions, route, node, *, event_start=False):
    """Describe the selected suffix, keeping old HUD data out of a reward phase.

    A standalone relic offer or an unplayed root event can use the wallet at
    the immediately preceding node. After combat or an event that wallet and
    its counters may already have changed.
    """
    from .score_run import map_assets
    batch = actions.batch
    if (type(route) is not Route or route.source != 'protocol'
            or getattr(actions, 'enter_id', None) != route.enter_id or node not in route.nodes):
        return base_forecast(batch.settings, node.area, None, actions.owned)
    handle = batch.game_session(route)
    forecast = base_forecast(batch.settings, node.area, handle.guild_id, actions.owned)
    index = route.nodes.index(node)
    if (not index or not can_move(route.nodes[index - 1], node)
            or route.nodes[-1].area != (3 if forecast.difficulty == 1 else 5)
            or route.nodes[-1].block_type != 8):
        return forecast

    score = getattr(batch, 'score', None)
    state = dict(forecast.state)
    if node.block_type == 6 or (event_start and node.block_type == 5):
        # map_assets keys both counters and the shop receipt by enter_id and
        # block_id. An earlier opening or a nearby node cannot donate a wallet.
        state.update(map_assets(actions, route, route.nodes[index - 1]))
        high = getattr(score, 'high_water', {})
        for key in ('units', 'relics'):
            if key in state and state[key] < high.get(key, 0):
                state.pop(key)
                state['inventory_verified'] = False
        if (state.get('gold_verified') is not True or state.get('conflict')
                or _amount(state.get('gold')) is None):
            state.pop('gold', None)
            state['gold_verified'] = False
    read = getattr(getattr(batch, 'port', None), 'score_enhancements', None)
    state['enhance_node_ids'] = (getattr(score, 'enhancements', None) if score is not None else
                                 read(route.enter_id) if callable(read) else None)
    state['revived_blocks'] = frozenset(getattr(score, 'revived_blocks', ()))
    state['owned_relic_ids'] = tuple(sorted(getattr(actions, 'owned_relic_ids', ())))
    shops = tuple(n.area for n in route.nodes[index + 1:] if n.block_type == 7)
    return replace(forecast, state=state, route=route, offset=index + 1, future_shop_areas=shops)


def protocol_forecast(actions, route, node):
    from .event_battle import battle_inputs
    forecast = protocol_boundary(actions, route, node, event_start=True)
    if forecast.route is not None and node.block_type == 5:
        return replace(forecast, battle=battle_inputs(actions, route, node))
    return forecast


def bind_event(forecast, event_id, link=None):
    """A follow-up is another draw on the same node, after a possible award."""
    if forecast is None or event_id not in _CHAIN_EVENTS:
        return forecast
    from .event_funds import protocol_floor
    state = dict(forecast.state, gold_verified=False)
    state.pop('gold', None)
    state.pop('event_gold_floor', None)
    floor = protocol_floor(forecast, event_id, link)
    if floor is not None:
        state['event_gold_floor'] = floor
    if event_id in (2314, 3314):
        # A fishing continuation follows a relic acquisition.
        state.pop('relics', None)
        state['inventory_verified'] = False
    return replace(forecast, state=state, battle={})


def legal_controls(event_id, controls, forecast):
    """Keep catalogue identities bound to their real slots, even after filtering."""
    from .batch import BatchStopped
    options = OPTIONS.get(event_id)
    if (not options or len(controls) != len(options)
            or {c.get('slot') for c in controls} != set(range(len(options)))
            or any(type(c.get('slot')) is not int or c.get('choice_id') != options[c['slot']] for c in controls)):
        raise BatchStopped('event_strategy_unknown')
    budget = forecast.spendable if forecast is not None else None
    return [c for c in controls if condition_met(1, PRINCIPAL.get(c['choice_id'], 0), budget)]


def screen_balance(before, progress):
    if (progress.get('shop_balance_due') or before.get('event_id') in _CHAIN_EVENTS
            or progress.get('pending') or progress.get('pending_action')):
        return None
    # Screen mode carries the latest observed amount. Once a move is recorded,
    # require this event's origin map rather than a leftover from an older map.
    move = progress.get('move_target')
    if move:
        from .event_funds import departure_balance
        gold = departure_balance(progress, before.get('event_id'))
        return gold if before.get('gold', gold) == gold else None
    if progress.get('decision_run_id') or progress.get('last_action'):
        return None  # An interrupted run without its map origin has no current wallet.
    return _amount(before.get('gold', progress.get('gold')))


def screen_budget(before, progress):
    from .event_funds import screen_floor
    exact = screen_balance(before, progress)
    return exact if exact is not None else screen_floor(before, progress)


def screen_forecast(settings, before, progress, owned):
    """Screen mode knows this encounter, not a full route or future shops."""
    source = (progress.get('move_target') or {}).get('map') or {}
    area = before.get('region', source.get('region', progress.get('region')))
    guild_id = before.get('actual_guild_id', progress.get('actual_guild_id'))
    forecast = base_forecast(settings, area, guild_id, owned)
    state = dict(forecast.state)
    gold = screen_balance(before, progress)
    if gold is not None:
        state.update(gold=gold, gold_verified=True)
    for key, count, ids in (('units', 'unit_count', 'owned_unit_ids'), ('relics', 'relic_count', 'owned_relic_ids')):
        observed = before.get(count, source.get(count))
        full = before.get(ids, progress.get(ids))
        if type(observed) is int and 0 <= observed <= 999:
            state[key] = observed
        elif isinstance(full, list) and all(type(n) is int and n > 0 for n in full):
            state[key] = len(full)
    state['inventory_verified'] = 'units' in state and 'relics' in state
    state['owned_relic_ids'] = tuple(before.get('owned_relic_ids', progress.get('owned_relic_ids',
                                              progress.get('known_relic_ids', ()))) or ())
    difficulty = before.get('actual_difficulty', progress.get('actual_difficulty'))
    if type(difficulty) is int and 1 <= difficulty <= 5:
        forecast = replace(forecast, difficulty=difficulty)
    forecast = bind_event(replace(forecast, state=state, battle=dict(unavailable_reason='model_unavailable')),
                          before['event_id'])
    if gold is None:
        floor = screen_budget(before, progress)
        if floor is not None:
            forecast = replace(forecast, state=dict(forecast.state, event_gold_floor=floor))
    return forecast
