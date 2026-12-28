"""One shared decision per confirmed shelf for execution and score estimates.

The caller validates identities, the wallet and the transaction limits. Future
income never authorizes spending. Only the execution adapter can commit a quote.
"""
from dataclasses import dataclass
from typing import Literal

from .route_planning import RELIC_POINTS, ROLE_POINTS


@dataclass(frozen=True)
class ShopDecision:
    action: Literal['buy', 'refresh', 'leave']
    reason: str
    offer: dict | None = None
    estimated_base_points: int | None = None


def area_shop_options(area, *, final_shop=False, refresh_shop=True, refresh_from_area=None):
    """Old saves contain a start area. The new policy uses two separate areas."""
    valid = type(area) is int and 1 <= area <= 5
    return valid, valid and refresh_shop is True and area in (3, 5)


def offer_tier(item):
    """The same price can buy a two-star relic or a choice imprint."""
    rarity = item.get('rarity')
    if item.get('kind') == 'relic' and type(rarity) is int and 1 <= rarity <= 3:
        return rarity
    return None


def refresh_floor(items):
    """Estimate one random imprint at this shop's discount, never a payment quote.

    Only use a price compatible with an integral percentage of the CN list
    price. Ignore specials and unreadable cards. Without a usable observation
    budget for the full 1,200. Re-read actual prices after every refresh.
    """
    floors = []
    for item in items:
        price = item.get('price')
        if type(price) is not int or price <= 0 or item.get('verified') is False:
            continue
        tier = offer_tier(item)
        if tier:
            base = (1800, 2800, 3800)[tier - 1]
        elif item.get('kind') == 'role_imprint' and type(item.get('choice_imprint')) is bool:
            base = 2800 if item['choice_imprint'] else 1200
        else:
            continue
        percent, remainder = divmod(price * 100, base)
        if not remainder and 0 < percent <= 100:
            floors.append(12 * percent)
    return max(floors, default=1200)


def closing_need(score, forecast, block_id):
    """Base points still needed at the last shop. Never a clearance decision."""
    from .route_planning import BOSS, RATES, SHOP, WIN_POINTS

    if not score or not forecast or not forecast.route:
        return 0
    report = score.report or {}
    # The shop can secure the requested score even when clearing takes priority.
    target = score.policy.settlement_min_score or score.policy.target_score
    nodes = forecast.route.nodes
    if (not target or forecast.offset != len(nodes) - 1 or len(nodes) < 2
            or nodes[-2].block_type != SHOP or nodes[-2].block_id != block_id or nodes[-1].block_type != BOSS
            or report.get('offset') != len(nodes) - 2 or not report.get('complete')
            or not report.get('inventory_verified') or report.get('revived_battles')
            or score.won_blocks != {n.block_id for n in nodes[:-2] if n.block_type in WIN_POINTS}):
        return 0
    # The conservative projection includes the map wins and existing inventory,
    # but none of the merchandise being considered.
    missing = max(0, target - report['conservative_score'])
    rate = RATES[forecast.difficulty - 1]
    return (missing * 100 + rate - 1) // rate


def choose_shop(*, area, balance, offers, refresh_price=None, floor=None, final_shop=False, need=0,
                adaptive=False, future=(), minimum=0, later_fees=(), roster=None, mode='smart_score', focus=None):
    """Choose among verified visible items. A roster cap never stops recruitment.

    Within a class use the cheapest quote and stable display order. An imprint
    represents one possible recruit, not a confirmed character. Only spend on
    a three-star relic after ordinary items and useful refreshes run out.
    """
    if type(balance) is not int or balance < 0:
        raise ValueError('invalid_shop_balance')
    allowed, can_refresh = area_shop_options(area)
    if not allowed:
        return ShopDecision('leave', '区域未确认，保留金币')
    ranked = []
    for item in offers:
        price = item.get('price')
        if (type(price) is not int or not 0 < price <= balance
                or item.get('currency', 'run_coins') != 'run_coins'
                or item.get('verified', True) is not True or item.get('purchasable', True) is not True):
            continue
        tier = offer_tier(item)
        if item.get('kind') == 'role_imprint' and item.get('choice_imprint') is False:
            rank = 3
        elif area != 4 and tier in (1, 2):
            rank = tier
        elif tier == 3 and area == 5 and final_shop is True:
            rank = 4
        else:
            continue
        ranked.append((rank, price, item))
    if adaptive and len(ranked) <= 6:
        fee = refresh_price if can_refresh and type(refresh_price) is int and refresh_price > 0 else None
        return _compare_stock(ranked, area, balance, fee, floor or refresh_floor(offers), future,
                              minimum, later_fees, roster, mode, focus, need if final_shop else 0)
    best = min(ranked, key=lambda row: row[:2], default=None)
    if best is None or best[0] == 4:
        if floor is None:
            floor = refresh_floor(offers)
        if (can_refresh and type(refresh_price) is int and refresh_price > 0
                and type(floor) is int and floor > 0 and balance - refresh_price >= floor):
            return ShopDecision('refresh', '刷新后仍有购买随机印记的预算')
    if best is None:
        return ShopDecision('leave', '没有合适的可购商品，保留余额')
    rank, _, item = best
    reason = ('购买一星遗物', '购买二星遗物', '购买随机角色印记', '末店余款购买三星遗物')[rank - 1]
    return ShopDecision('buy', reason, item, ROLE_POINTS if rank == 3 else RELIC_POINTS)


def future_stops(forecast, *, projection=None):
    """Use future income only, or the supplied projection with its opening wallet included once."""
    from .score_economy import project_score
    from .shop_budget import FEES, Stop

    if not forecast or not forecast.shops:
        return ()
    state = forecast.state
    strategy = state.get('shop_strategy')
    from .roles import strategy_value
    limit = strategy_value(strategy, 'shop_refresh_limit', 0) or len(FEES)
    gains = [0] * len(forecast.shops)
    if forecast.route is not None and forecast.offset is not None:
        report = projection or project_score(forecast.route, forecast.difficulty, forecast.offset,
                                             dict(state, gold=0, gold_verified=True, pending_rewards=True))
        change = 0
        for index, visit in enumerate(report['economy']['shops']):
            gains[index] = visit['initial'] - change
            change = visit['balance']
    return tuple(Stop(area, income, FEES[:limit] if area_shop_options(
        area, refresh_shop=state.get('refresh_shop', True))[1] else ())
        for area, income in zip(forecast.shops, gains))


def _recruit_gain(cards, roster):
    """Count each missing unit at most once, even across overlapping pools."""
    if roster is None:
        return float(len(cards)), 0
    chances, unknown, missing = {}, 0, set()
    present = {roster.roles.get(key) for key in roster.owned}
    for item in cards:
        role = item.get('role_class')
        pool = roster.groups.get(role) if role else roster.everyone
        if not pool:
            unknown += 1
            continue
        if role and role not in present and pool - roster.owned:
            missing.add(role)
        for uid in pool - roster.owned:
            chances[uid] = chances.get(uid, 1.) * (1 - 1 / len(pool))
    return unknown + sum(1 - chance for chance in chances.values()), len(missing)


def _compare_stock(ranked, area, cash, fee, floor, future, minimum, later_fees, roster, mode, focus, need):
    """At most six visible cards. Enumerate once, optimize projected suffixes by DP."""
    from itertools import combinations
    from .decision import Decision, DecisionPolicy
    from .shop_budget import Stop, imprint_points, plan, shelf_points
    from .relic_planning import mark_gain

    percent = floor // 12
    unit_points = imprint_points(roster) if mode == 'smart_score' else ROLE_POINTS
    # Highest priority first within a basket. A subsequent transaction always
    # starts from fresh quotes, never from an earlier position or drawing.
    stock = [row[2] for row in sorted(ranked, key=lambda row: row[:2])]
    rows = []
    secured = []
    for count in range(len(stock) + 1):
        for items in combinations(stock, count):
            spent = sum(item['price'] for item in items)
            if spent > cash:
                continue
            relics = [item for item in items if item['kind'] == 'relic']
            if len({item['relic'].relic_id for item in relics}) != len(relics):
                continue
            imprints = [item for item in items if item['kind'] == 'role_imprint']
            added, fit = _recruit_gain(imprints, roster)
            now = RELIC_POINTS * len(relics) + ROLE_POINTS * added
            if count and not now:
                continue
            stacks = {}
            for item in relics:
                relic = item['relic']
                current = stacks.get(relic.mark, item.get('current_stacks', 0))
                trigger, useful = mark_gain(current, relic.bonus)
                stacks[relic.mark] = current + useful
                fit += bool(trigger) + useful + (useful > 0 and relic.mark == focus)
            for refresh in (False, True):
                balance = cash - spent
                if refresh:
                    if not fee or balance - fee < max(minimum, floor):
                        continue
                    balance -= fee
                    suffix = (Stop(area, balance, later_fees),) + future
                elif future:
                    first = future[0]
                    suffix = (first._replace(income=first.income + balance),) + future[1:]
                else:
                    suffix = ()
                projected, change, visits = plan(suffix, percent, False, minimum) if suffix else (0, balance, ())
                if refresh and not visits[0].prices:
                    continue
                if suffix and mode == 'smart_score':
                    projected = shelf_points(suffix, percent, minimum, unit_points)
                total = now + projected
                if mode == 'fast' and total == 0:
                    continue
                effort = count + int(refresh) + sum(len(b.prices) + b.cycles for b in visits)
                # Break exact ties by avoiding a speculative refresh and keeping
                # more change. The units below are actions, not simulator timings.
                action = items[0] if items else 'refresh' if refresh else 'leave'
                # Only the visible, distinct relics can cover a shortfall with
                # certainty. A random imprint or an unseen refresh cannot.
                secure = mode == 'smart_score' and 0 < need <= len(relics) * RELIC_POINTS
                options = secured if secure else rows
                options.append((refresh, -change, -now, Decision(
                    action, points=total, fit=fit, cost=cash - balance, seconds=effort,
                    reason=f'本店和后续商店合计预计 {total:.0f} 基础分')))
    rows = secured or rows
    rows.sort(key=lambda row: row[:3])
    best = DecisionPolicy.decide(mode, (row[3] for row in rows), 'shop', cash)
    if best is None:
        return ShopDecision('leave', '没有合适的可购商品，保留余额')
    if best.action == 'leave':
        reason = '留钱到后续商店，' + best.reason if future and best.points else '没有合适的可购商品，保留余额'
        return ShopDecision('leave', reason)
    if best.action == 'refresh':
        return ShopDecision('refresh', '按当前报价刷新，' + best.reason)
    item = best.action
    if item['kind'] == 'relic':
        description = ('一星', '二星', '三星')[offer_tier(item)-1] + '遗物'
        points = RELIC_POINTS
    else:
        description = '随机角色印记'
        points = round(ROLE_POINTS * _recruit_gain([item], roster)[0])
    why = '现货可补足结算分差，' if secured else ''
    return ShopDecision('buy', f'购买{description}，' + why + best.reason, item, points)
