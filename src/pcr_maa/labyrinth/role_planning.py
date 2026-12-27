"""Single-choice role planning at a verified reward, never in opening screening.

Adapted to Maa-PCR's two CN feature views from Flysky701/LimingjieDesktop
6271e88f, LabyrinthRoleRewardChoicePlanner.kt and MarginalEval.kt (CC BY-NC-SA
4.0). The existing rule order remains the fallback for the whole comparison.
No projection acknowledges a click, adds a character or changes a wallet.
"""
from __future__ import annotations

from math import isfinite
from time import monotonic

from ..character.catalog import game_unit_id
from .event_forecast import Continuation
from .route_planning import BOSS, EX, RATES, ROLE_POINTS, WIN_POINTS
from .routes import Route

_MODEL_SECONDS = .25
_PICKER_SECONDS = .65
_DECISION_SECONDS = 1.1
# With one forced candidate this still permits all three deployment layers.
_RULE_ROSTER = 14
_MIN_WIN_GAIN = .01
_MIN_SECONDS_SAVED = 3.


def _identity(uid):
    # Preserve non-game keys of auxiliary scoring adapters. They cannot enter
    # inference: battle_context requires each ID in the active CN catalogue.
    if isinstance(uid, str) and len(uid) in (4, 6) and uid.isascii() and uid.isdigit():
        return game_unit_id(uid)
    return uid


def _rule(optimizer, candidates, owned, context, weights, free, reason, direct, deadline):
    if free:
        items = [dict(character_id=key, score=optimizer.profiles[key].rating)
                 for key in candidates if optimizer.profiles[key].rating is not None]
        rows = sorted(items, key=lambda row: -row['score'])
        label = '按当前可选角色评分'
    else:
        from .roles import Optimizer
        if owned is None or any(key not in optimizer.profiles for key in owned):
            return None
        label = '按队伍搭配和玩家评分'
        if isinstance(optimizer, Optimizer):
            def priority(key):
                return optimizer.priority(optimizer.profiles[key], context)
            if len(owned) > _RULE_ROSTER:
                shortlist = set(sorted(owned, key=priority, reverse=True)[:_RULE_ROSTER])
                owned = tuple(key for key in owned if key in shortlist)
                label = f'按已有角色前 {_RULE_ROSTER} 名的搭配和玩家评分'
            rows = optimizer.choose_role(candidates, owned, context, weights=weights, deadline=deadline)
            if monotonic() >= deadline:
                # A complete cheap comparison still covers all visible cards.
                rows = [dict(character_id=key, score=priority(key)) for key in candidates]
                rows.sort(key=lambda row: -row['score'])
                label = '队伍比较超时，采用角色优先级'
        else:
            rows = optimizer.choose_role(candidates, owned, context, weights=weights)
    if not rows:
        return None
    return tuple(dict(row, source='rating' if free else 'rule', collection_delta=direct,
                      explanation=f'{reason}，{label}') for row in rows)


def _wallet_cases(forecast):
    data = forecast.battle
    gold = data.get('gold')
    if type(gold) is int and 0 <= gold <= 9_999_999 and forecast.wallet == gold:
        return (gold,)
    bounds = data.get('gold_bounds')
    if (gold is None and forecast.wallet is None and isinstance(bounds, (tuple, list))
            and len(bounds) == 2 and all(type(x) is int for x in bounds)
            and 0 <= bounds[0] <= bounds[1] <= 9_999_999):
        # The two NN inputs saturate at 10,000. These are sensitivity checks,
        # never actual balances or evidence for a purchase.
        return tuple(dict.fromkeys(min(10000, x) for x in bounds))
    return ()


def _exam(forecast, owned):
    route, offset, data = forecast.route, forecast.offset, forecast.battle
    state = forecast.state
    relics, observed = data.get('relic_ids'), data.get('owned')
    if (not isinstance(route, Route) or route.source != 'protocol'
            or type(offset) is not int or not 0 < offset < len(route.nodes)
            or forecast.area not in (None, route.nodes[offset - 1].area)
            or data.get('enter_id', route.enter_id) != route.enter_id
            or data.get('difficulty') != forecast.difficulty or state.get('conflict')
            or state.get('pending_rewards') or not 5 <= len(owned) < 64
            or not isinstance(observed, (list, tuple)) or len(observed) != len(owned)
            or len(set(map(_identity, owned))) != len(owned)
            or set(map(_identity, observed)) != set(map(_identity, owned))
            or not isinstance(relics, (list, tuple))
            or state.get('units', len(owned)) != len(owned)
            or state.get('relics', len(relics)) != len(relics)):
        return None
    held = state.get('owned_relic_ids', relics)
    if (not isinstance(held, (list, tuple, set, frozenset)) or len(held) != len(relics)
            or any(type(uid) is not int or uid not in relics for uid in held)):
        return None
    # An EX with no quest ID cannot identify an enemy. The next known Boss
    # provides a one-team comparison, never a claim about the full run.
    return next((node for node in route.nodes[offset:] if node.block_type in (EX, BOSS)
                 and type(node.quest_id) is int and node.quest_id > 0), None)


def _best(models, context, teams):
    from .battle_search import Unavailable
    limit = models.catalog.rows['quests'][context['quest_id']]['limit_time']
    views = models.evaluate_batch(context, teams)
    scores = []
    for team, left, right in zip(teams, *views, strict=True):
        if any(not 0 <= row['p_win'] <= 1 or not 0 <= row['win_remaining_seconds'] <= limit
               for row in (left, right)):
            raise Unavailable('invalid_model_value')
        # The adapters use the same weights; never treat the two evaluations
        # as independent trials or choose the more flattering view.
        p = min(left['p_win'], right['p_win'])
        seconds = min(left['win_remaining_seconds'], right['win_remaining_seconds'])
        scores.append((p, seconds, team))
    return max(scores)


def _compare(models, node, facts, owned, candidates, cases, deadline):
    """A complete, bounded experiment using detached input data only."""
    from .battle_search import Unavailable
    from .route_battle import battle_context
    results = []
    for gold in cases:
        inputs = battle_context(models, node, owned=owned, gold=gold, **facts)
        units = inputs['owned_unit_ids']
        seeds = [tuple(units)]
        if len(units) > 5:
            views = models.affinities(inputs, units)
            seeds = []
            for index in (0, 1):
                order = sorted(units, key=lambda uid: (-sum(v[uid][index] for v in views), uid))
                team = tuple(sorted(order[:5]))
                if team not in seeds:
                    seeds.append(team)
        before = _best(models, inputs, seeds)
        seed = before[2]
        after = {}
        for key in candidates:
            if monotonic() >= deadline:
                raise Unavailable('model_timeout')
            uid = game_unit_id(key)
            added = battle_context(models, node, owned=(*owned, uid), gold=gold, **facts)
            swaps = [tuple(sorted(seed[:index] + (uid,) + seed[index + 1:])) for index in range(5)]
            # The player can always keep the original five. Only take the
            # marginal gain of an actual team containing the new character.
            after[key] = max(before, _best(models, added, swaps))
        results.append((before, after))
    return results


def _suffix(forecast, node):
    """Reprice a known wallet only when the exam comes before any other income."""
    from .score_economy import battle_payout
    continuation = Continuation(forecast)
    state = forecast.state
    guild, enhancements = state.get('guild_id'), state.get('enhance_node_ids')
    wallet = forecast.wallet
    # Moving a payout across an earlier purchase or paid event would let the
    # planner spend tomorrow's money. Multi-team Boss income is not identifiable
    # from a single-team win-time estimate either.
    can_reprice = (wallet is not None and forecast.shops and type(guild) is int and enhancements is not None
                   and forecast.route.nodes[forecast.offset] is node
                   and (node.block_type == EX or forecast.battle.get('boss_mode') == 'single'))
    fixed = 300 if node.block_type == EX else 2300

    def score(remaining, *, jun=False):
        coins = wallet
        if can_reprice:
            delta = (battle_payout(int(remaining), guild, enhancements, fixed=fixed)
                     - battle_payout(45, guild, enhancements, fixed=fixed))
            if coins + delta < 0:
                # Negative starting balances are not legal. Decline the speed
                # adjustment rather than silently clipping the projected cost.
                return None
            coins += delta
        return continuation.score(coins, 0, 0, jun or continuation.jun)
    return score


def _rank(forecast, node, candidates, ratings, weight, direct, outcome, suffix, uncertain):
    before, after = outcome
    battle_points = WIN_POINTS[node.block_type] * RATES[forecast.difficulty - 1] / 100
    limit = forecast.battle['models'].catalog.rows['quests'][node.quest_id]['limit_time']
    base = suffix(before[1])
    details = []
    for key in candidates:
        win, remaining, _ = after[key]
        change = battle_points * (win - before[0])
        following = suffix(remaining, jun=key == '1047')
        neutral = suffix(before[1], jun=key == '1047')
        # Monetary changes only matter insofar as the same shop planner can
        # actually buy more. Adding a role alone never discounts an item.
        shop = following - neutral if None not in (following, neutral) else 0
        future = neutral - base if None not in (neutral, base) else 0
        utility = direct + change + shop + future
        # Weight ratings on a common 0..100 scale. Keep them out of official
        # point deltas and out of the conditional clear forecast.
        preference = (100 * utility / battle_points) * (1 - weight) + weight * ratings[key]
        projected = following + direct if following is not None and not uncertain else None
        target = forecast.target
        reaches = (projected is not None and type(target) is int and target > 0 and projected >= target)
        label = 'Boss' if node.block_type == BOSS else 'EX'
        note = '，按余额范围核对' if forecast.wallet is None else ''
        goal = f'，预计 {projected} 分，目标 {target} 分' if projected is not None and target else ''
        details.append(dict(
            character_id=key, source='role_nn', score=preference, collection_delta=direct,
            battle_delta=change, shop_delta=shop, future_delta=future, total_delta=utility,
            pass_before=before[0], pass_after=win, seconds_before=limit - before[1],
            seconds_after=limit - remaining, projected_score=projected, target_reached=reaches,
            explanation=(f'第 {node.area} 区已知 {label} 单队对照，预计胜率 {before[0]:.1%}→{win:.1%}，'
                         f'取胜用时 {limit - before[1]:.1f}→{limit - remaining:.1f} 秒，'
                         f'新增收集 {direct} 分，后续购物变化 {shop:+g} 分{goal}{note}')))
    return tuple(sorted(details, key=lambda row: (-row['score'], -int(row['target_reached']),
                                                   -row['pass_after'], row['seconds_after'])))


def _improves(rows, baseline):
    # A one-team proxy may be noisy, especially against a multi-team Boss.
    # Keep the rule pick unless a real purchase, probability or time changes.
    first = rows[0]
    if first['character_id'] == baseline:
        return True
    previous = next(row for row in rows if row['character_id'] == baseline)
    gain = first['total_delta'] - previous['total_delta']
    probability = first['pass_after'] - previous['pass_after']
    saved = previous['seconds_after'] - first['seconds_after']
    shopping = first['shop_delta'] + first['future_delta'] - previous['shop_delta'] - previous['future_delta']
    if gain > 0 and (shopping > 0 or probability + 1e-12 >= _MIN_WIN_GAIN):
        return True
    return gain >= 0 and probability >= 0 and saved >= _MIN_SECONDS_SAVED


def plan_roles(optimizer, candidates, acquired, context, *, weights=(1, .35, .2), forecast=None, free=False):
    """Rank already verified visible cards. Never turn an unknown offer into an ID."""
    started = monotonic()
    candidates = tuple(candidates)
    owned = tuple(acquired) if acquired is not None else None
    seen = set(map(_identity, owned or ()))
    if (not candidates or len(set(map(_identity, candidates))) != len(candidates)
            or any(key not in optimizer.profiles for key in candidates)):
        return None
    candidates = tuple(key for key in candidates if _identity(key) not in seen)
    if not candidates:
        return None
    difficulty = getattr(forecast, 'difficulty', None)
    direct = (ROLE_POINTS * RATES[difficulty - 1] // 100
              if owned is not None and type(difficulty) is int and 1 <= difficulty <= len(RATES) else None)

    def fallback(reason):
        return _rule(optimizer, candidates, owned, context, weights, free, reason, direct, started + _DECISION_SECONDS)

    if direct is None or len(candidates) < 2:
        return fallback('无需比较战斗或库存不完整')
    models = forecast.battle.get('models')
    if models is None:
        return fallback('缺少完整战斗资料')
    node = _exam(forecast, owned)
    if node is None:
        return fallback('没有可核实的后续关键战斗')
    cases = _wallet_cases(forecast)
    if not cases:
        return fallback('当前余额无法核实')
    weight = getattr(optimizer, 'config', {}).get('playerWeight', 0)
    if weight == 1:
        return fallback('玩家评分权重 100%')
    ratings = {key: getattr(optimizer.profiles[key], 'rating', None) for key in candidates}
    if any(type(x) not in (int, float) or not isfinite(x) for x in ratings.values()):
        if weight:
            return fallback('候选评分不完整')
        ratings = dict.fromkeys(candidates, 0)
    from .battle_search import Unavailable
    try:
        facts = dict(difficulty=difficulty, relic_ids=tuple(forecast.battle['relic_ids']),
                     stacks=dict(forecast.battle['stacks']), revive_available=forecast.battle['revive_available'])
        deadline = started + (_PICKER_SECONDS if free and len(candidates) > 3 else _MODEL_SECONDS)
        samples = models.run_bounded(
            lambda: _compare(models, node, facts, owned, candidates, cases, deadline), deadline)
        uncertain = forecast.wallet is None or forecast.state.get('inventory_verified') is not True
        suffix = _suffix(forecast, node)
        rankings = [_rank(forecast, node, candidates, ratings, weight, direct, outcomes, suffix, uncertain)
                    for outcomes in samples]
        if monotonic() >= deadline:
            return fallback('模型比较超时')
    except Unavailable as error:
        return fallback('模型比较超时' if error.args == ('model_timeout',) else '模型暂不可用')
    except (KeyError, ValueError, TypeError, OverflowError):
        return fallback('角色或战斗资料不完整')
    if len({rows[0]['character_id'] for rows in rankings}) != 1:
        return fallback('不同余额下首选不一致')
    if any(len({(round(row['total_delta'], 6), round(row['seconds_after'], 6))
                for row in rows}) == 1 for rows in rankings):
        return fallback('各角色预期收益相同')
    original = fallback('模型优势不足，保留原推荐')
    if not original or not all(_improves(rows, original[0]['character_id']) for rows in rankings):
        return original
    return rankings[0]
