"""Compare confirmed free relics and the thresholds their marks unlock.

Adapted independently from Flysky701/LimingjieDesktop 6271e88f,
MarginalEval.kt:291–329 (CC BY-NC-SA 4.0). Use our actual remaining route,
shop rules and verified CN inventory. No simulated award changes a live state.
"""
from dataclasses import replace
from time import monotonic

from .event_forecast import Continuation, EventForecast
from .route_planning import BOSS, EX, RATES, RELIC, WIN_POINTS


def from_actions(actions, route, node):
    """Capture the verified inventory and the remaining route at this offer."""
    from .event_context import protocol_boundary
    from .event_battle import verified_inventory

    forecast = protocol_boundary(actions, route, node)
    if forecast.route is None:
        return forecast
    battle = {}
    if (node.block_type == RELIC and forecast.wallet is not None
            and forecast.state.get('inventory_verified') is True):
        # This screen was reached directly from the last confirmed map HUD.
        # A combat/event reward may already have changed the wallet or roster.
        battle = verified_inventory(actions, route, route.nodes[forecast.offset - 2])
    owned = tuple(actions.owned)
    if getattr(actions, 'role_pending', ()) or forecast.state.get('units', len(owned)) != len(owned):
        owned = ()
    data = dict(forecast.state, owned=owned)
    # A previous verified inventory still identifies duplicates even if
    # the current wallet or model binding cannot be confirmed.
    planner = getattr(actions, 'battle_planner', None)
    known = set(getattr(planner, 'known_relics', ())).union(data.get('owned_relic_ids', ()))
    data['owned_relic_ids'] = battle.get('relic_ids', tuple(sorted(known)))
    return replace(forecast, state=data, battle=battle)


def from_screen(progress):
    """A visible subgraph cannot prove the next shop, its stock, or a boss."""
    units = progress.get('owned_unit_ids')
    owned = ()
    if (isinstance(units, (tuple, list)) and progress.get('unit_count', len(units)) == len(units)
            and all(type(i) is int and 100001 <= i <= 999901 and i % 100 == 1 for i in units)):
        owned = tuple(str(i // 100) for i in units)
    relics = progress.get('owned_relic_ids')
    if relics is None:
        relics = progress.get('known_relic_ids')
    if not isinstance(relics, (tuple, list)) or any(type(i) is not int or i <= 0 for i in relics):
        relics = ()
    return EventForecast(state=dict(owned=owned, owned_relic_ids=tuple(relics)))


def _discount_points(forecast):
    """Compare two copies of this route with/without the 10% discount."""
    state = forecast.state
    owned = state.get('owned_relic_ids') or ()
    if (40003 in owned or state.get('guild_id') in (3, None) or forecast.wallet is None
            or not forecast.shops or state.get('enhance_node_ids') is None):
        return 0
    simulated = replace(forecast, state=dict(state, owned_relic_ids=(*owned, 40003)))
    return Continuation(simulated).baseline - Continuation(forecast).baseline


def _battle_values(forecast, cards):
    """One bounded, all-or-none single-team comparison for a known encounter."""
    data = forecast.battle
    models = data.get('models')
    state = forecast.state
    if (models is None or not forecast.route or not forecast.offset or forecast.wallet is None
            or data.get('gold') != forecast.wallet or data.get('difficulty') != forecast.difficulty
            or state.get('inventory_verified') is not True
            or not isinstance(data.get('stacks'), dict)
            or any(data['stacks'].get(o.mark) != o.current for o in cards.values())
            or not isinstance(data.get('owned'), tuple) or len(data['owned']) != state.get('units')
            or not isinstance(data.get('relic_ids'), tuple) or len(data['relic_ids']) != state.get('relics')
            or len(data['relic_ids']) >= 32):
        return {}
    encounter = next((n for n in forecast.route.nodes[forecast.offset:]
                      if n.block_type in (EX, BOSS) and type(n.quest_id) is int and n.quest_id > 0), None)
    if encounter is None:
        return {}
    from .battle_runtime import _MARKS
    from .battle_search import Unavailable
    from .route_battle import evaluate_encounter

    deadline = monotonic() + .25

    def compare():
        # The worker sees detached facts only. It must never consult the
        # controller or use a previous match's team as the current party.
        relics = sorted(data['relic_ids'])
        counts = models.mark_stacks_for_relics(relics)
        if counts != [data['stacks'].get(mark) for mark in _MARKS]:
            raise Unavailable('mark_stacks_mismatch')
        before, _ = evaluate_encounter(node=encounter, **data)
        values = {}
        for uid, card in cards.items():
            if monotonic() >= deadline:
                raise Unavailable('model_timeout')
            after = sorted([*relics, uid])
            marks = models.mark_stacks_for_relics(after)
            expected = dict(data['stacks'])
            expected[card.mark] += card.bonus
            if marks != [expected[m] for m in _MARKS] or max(marks) > 30:
                raise Unavailable('mark_stacks_mismatch')
            win, seconds = evaluate_encounter(node=encounter, **dict(
                data, relic_ids=tuple(after), stacks=expected,
                revive_available=data['revive_available'] or uid == 50002))
            if not (0 <= before <= 1 and 0 <= win <= 1 and 0 <= seconds <= 90):
                raise Unavailable('invalid_model_value')
            points = WIN_POINTS[encounter.block_type] * RATES[forecast.difficulty - 1] / 100
            values[uid] = ((win - before) * points, seconds)
        return values

    try:
        result = models.run_bounded(compare, deadline)
        return result if monotonic() < deadline and result.keys() == cards.keys() else {}
    except (Unavailable, ArithmeticError, AttributeError, LookupError, OSError, RuntimeError, TypeError, ValueError):
        return {}


def _party_fit(owned, cards):
    """Prefer a useful effect in a small known party. Never treat this as a win rate."""
    if not owned or len(owned) > 5 or len(set(owned)) != len(owned):
        return {}
    from .roles import load_optimizer

    try:
        profiles = load_optimizer().profiles
    except (OSError, ValueError, LookupError, TypeError):
        return {}
    if any(uid not in profiles or not profiles[uid].data.get('roleClass') for uid in owned):
        return {}
    roles = {profiles[uid].data['roleClass'] for uid in owned}
    # CN catalogue families use the same final four digits across the
    # three tiers. A matching effect breaks a tie only; it earns no points.
    effects = set()
    if '治疗者' in roles:
        effects.add(5001)  # healing boost
    if '掩护者' not in roles:
        effects.update((5002, 4005))  # HP or both defenses
    if '增益者' in roles or '增幅者' in roles:
        effects.add(4001)  # buff strength
    return {uid: uid < 40000 and uid % 10000 in effects for uid in cards}


def break_tie(offers, forecast, weights, *, explain=None):
    """Compare trusted IDs only; all input offers have the same highest tier."""
    cards = {o.identity['id']: o for o in offers}
    owned = set(forecast.state.get('owned_relic_ids') or ())
    # A second copy earns no new collection or mark award. Do not infer the
    # reverse: an ID omitted from a partial scan is only a potential addition.
    fresh = {uid: o for uid, o in cards.items() if uid not in owned}
    options = fresh or cards
    useful = {uid: min(o.bonus, max(0, 15 - o.current)) for uid, o in options.items()}
    highest_gain = max(useful.values())
    preferred = {uid: weights.get(o.mark, 0) if useful[uid] == highest_gain else 0
                 for uid, o in options.items()}
    priority = max(preferred.values())
    options = {uid: o for uid, o in options.items() if preferred[uid] == priority}
    if len(options) == 1:
        choice = next(iter(options))
        reason = '按设置的同星系列顺序' if priority else '避开已有遗物'
    else:
        discount = _discount_points(forecast) if 40003 in options else 0
        battle = _battle_values(forecast, options) if fresh else {}
        fit = {} if battle or not fresh else _party_fit(forecast.state.get('owned'), options)

        def rank(uid):
            change, seconds = battle.get(uid, (0., 0.))
            return (change + (discount if uid == 40003 else 0), -seconds,
                    useful[uid], fit.get(uid, False))

        choice = max(options, key=rank)
        reason = '按当前阵容和已知敌人做单队估算' if battle else (
            '按当前阵容和有效层数' if any(fit.values()) else '按有效层数和显示顺序')
        if battle:
            # Keep the ordinary tie order when a fractional expected point
            # is all that separates the winner from the usual selection.
            ordinary = max(options, key=useful.get)
            gain = rank(choice)[0] - rank(ordinary)[0]
            saved = battle[ordinary][1] - battle[choice][1]
            if choice != ordinary and (0 < gain < 1 or (gain == 0 and saved < 1)):
                choice = ordinary
                reason = '单队估算差异小，沿用有效层数和显示顺序'
        if discount:
            reason += f'，商店折扣预计影响 {discount:+d} 分'
    selected = options[choice]
    if explain is not None:
        explain(f'同为 {selected.rarity} 星，选择第 {selected.slot + 1} 格，{reason}')
    return selected


def mark_gain(current, bonus):
    """All five series use these trigger counts in CN labyrinth_relic_mark_effect."""
    after = min(15, current + bonus)
    unlocked = next((n for n in (15, 9, 4) if current < n <= after), 0)
    return unlocked, max(0, after - current)


def choose_free(offers, forecast, weights, *, explain=None):
    """A new relic scores equally at any tier. Compare the effects separately."""
    from .decision import Decision, DecisionPolicy
    owned = set(forecast.state.get('owned_relic_ids', ()))
    cards = {o.identity['id']: o for o in offers}
    fresh = {uid: o for uid, o in cards.items() if uid not in owned}
    cards = fresh or cards
    battle = _battle_values(forecast, cards) if len(cards) > 1 and fresh else {}
    party = _party_fit(forecast.state.get('owned'), cards) if not battle else {}
    discount = _discount_points(forecast) if 40003 in fresh else 0
    mode = forecast.state['route_mode']
    rows = []
    for uid, card in cards.items():
        win_points, seconds = battle.get(uid, (0., 0.))
        unlock, useful = mark_gain(card.current, card.bonus)
        # The trigger count is a tie breaker, not an extra score award.
        fit = (bool(unlock), weights.get(card.mark, 0), useful, party.get(uid, False), card.rarity)
        points = win_points + (discount if uid == 40003 else 0)
        rows.append((fit, Decision(card, points=points, seconds=seconds,
                                   reason=f'{card.mark}达到 {unlock} 层' if unlock else f'{card.mark}有效增加 {useful} 层')))
    if battle and mode in ('stable', 'fast'):
        # Preserve the safest option before comparing kill times.
        safest = max(battle[o.identity['id']][0] for o in cards.values())
        rows = [row for row in rows if battle[row[1].action.identity['id']][0] == safest]
    rows.sort(key=lambda row: row[0], reverse=True)
    choice = DecisionPolicy.decide(mode, (row for _, row in rows), 'relic', 0)
    if explain:
        reason = choice.reason
        if discount and choice.action.identity['id'] == 40003:
            reason += f'，商店折扣预计增加 {discount} 分'
        if battle:
            reason += '，已比较下一场极难或首领战'
        explain(f'免费遗物选择第 {choice.action.slot + 1} 格，{reason}')
    return choice.action
