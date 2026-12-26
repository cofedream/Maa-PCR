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


def choose_shop(*, area, balance, offers, refresh_price=None, floor=None, final_shop=False):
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
