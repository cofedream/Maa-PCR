"""Plan one shelf choice at a time using confirmed run coins only.

The route supplies a count of later shops. Neither future income nor unknown
merchandise is credited to the current wallet. Only the execution adapter can
inspect a quote, buy an item, or refresh the shelf.
"""
from dataclasses import dataclass
from itertools import combinations
from typing import Literal

from .route_planning import RELIC_POINTS, ROLE_POINTS
from .strategies import MARKS, Relic, choose_relic


@dataclass(frozen=True)
class ShopDecision:
    action: Literal['buy', 'refresh', 'save', 'leave']
    reason: str
    offer: dict | None = None
    estimated_base_points: int | None = None


@dataclass(frozen=True)
class _Basket:
    items: tuple
    rank: tuple
    expense: int
    useful: int
    capped: frozenset
    relic_count: int

    def same_rewards(self, other):
        return (self.relic_count == other.relic_count and len(self.items) == len(other.items)
                and self.capped == other.capped)


def _last_shelf(baskets, best, budget, floor):
    """Save for a possible next item without displacing a completed mark.

    Pick the cheapest equivalent bundle first. An intermediate price can
    leave too little for a later item, so fall back directly to the original
    choice if the cheapest bundle costs more than one useful mark level.
    """
    same = (b for b in baskets if b.same_rewards(best))
    cheap = max(same, key=lambda b: (-b.expense, b.rank))
    if (cheap.expense < best.expense and budget - cheap.expense >= floor
            and cheap.useful >= best.useful - 1):
        return cheap
    return best


def area_shop_options(area, *, final_shop, refresh_shop, refresh_from_area):
    """Share the same area restrictions between the budget and the current shelf.

    Non-final area four shops are skipped when refresh is unavailable by policy.
    This only describes settings. Actual controls, balance and stock are read later.
    """
    allow_refresh = refresh_shop and area is not None and area >= refresh_from_area
    return area != 4 or final_shop or allow_refresh, allow_refresh


def _known_offer(item):
    if (item.get('verified') is not True or item.get('currency') != 'run_coins'
            or type(item.get('slot')) is not int or not 0 <= item['slot'] < 3
            or type(item.get('price')) is not int or item['price'] <= 0):
        return False
    if item.get('kind') == 'role_imprint':
        return (type(item.get('choice_imprint')) is bool
                and isinstance(item.get('item_id'), str) and bool(item['item_id']))
    relic = item.get('relic')
    return (item.get('kind') == 'relic' and isinstance(relic, Relic)
            and relic.recognized and relic.mark in MARKS)


def _identities(item):
    # A shop name can be recognized even if its icon was not. Keep both
    # identities so the same item cannot earn another estimate after a refresh.
    if item['kind'] == 'role_imprint':
        keys = {('imprint', item['item_id'])}
        if item.get('imprint_label'):
            keys.add(('imprint_label', item['imprint_label'], item['choice_imprint']))
        return keys
    keys = {('shelf_relic', item['relic'].relic_id)}
    if type(item.get('catalog_id')) is int and item['catalog_id'] > 0:
        keys.add(('catalog', item['catalog_id']))
    return keys


def _distinct_products(group):
    seen = set()
    for item in group:
        keys = _identities(item)
        if keys & seen:
            return False
        seen.update(keys)
    return True


def _base_points(group):
    # Only a subsequent joined-role read can prove the actual roster delta.
    return sum(RELIC_POINTS if i['kind'] == 'relic' else ROLE_POINTS for i in group)


class ShopBudget:
    """An equal share per reachable shop, fixed once on entry to this visit."""

    def __init__(self, balance, remaining_shops, *, score_mode=False, smart_score=False, owned_relic_ids=()):
        if (type(balance) is not int or balance < 0
                or type(remaining_shops) is not int or remaining_shops < 0):
            raise ValueError('invalid_shop_budget')
        self.remaining_shops = remaining_shops
        self.reserve = balance - balance // (remaining_shops + 1)
        self.lowest_quote = None
        self.smart_final = smart_score is True and remaining_shops == 0
        self.score_mode = self.smart_final or (score_mode is True and remaining_shops == 0)
        self.collected = {('catalog', rid) for rid in owned_relic_ids if type(rid) is int and rid > 0}

    def confirmed(self, offer):
        """Called only after the purchase result and new wallet have both settled."""
        if self.score_mode:
            self.collected.update(_identities(offer))

    def decide(self, *, balance, offers, stacks, owned, team_slots, refresh_price,
               no_more_refresh=False, **policy):
        """Compare every affordable subset of the three visible slots, then re-read.

        Offers have already passed the area's rarity and imprint control gates.
        The caller passes a refresh quote only when the control is enabled and
        the player's refresh limit, area and minimum balance all permit it.
        A temporarily hidden refresh price does not mean the last shelf.
        """
        if type(balance) is not int or balance < self.reserve:
            raise ValueError('invalid_shop_balance')
        known = [i for i in offers if _known_offer(i)]
        if len({i['slot'] for i in known}) != len(known):
            raise ValueError('duplicate_shop_slot')
        usable = balance - self.reserve
        available = [i for i in known if i.get('purchasable') is True and i['price'] <= usable]
        if self.score_mode:
            available = [i for i in available if not (_identities(i) & self.collected)]
        relics = [i for i in available if i['kind'] == 'relic'
                  and (not self.remaining_shops or stacks[i['relic'].mark] < 15)]
        imprints = [i for i in available if i['kind'] == 'role_imprint']
        members = len(set(owned))
        missing = max(0, team_slots - members)
        # A fresh invite is confirmed separately. A purchase is not proof that
        # a new role joined, so the next decision uses the actual roster again.
        eligible = relics + (imprints if missing or self.score_mode else [])
        # Never use a disabled or duplicate card alone to justify a smart
        # final-shop refresh. Preserve the quote history for existing modes.
        for item in (eligible if self.smart_final else known):
            if self.lowest_quote is None or item['price'] < self.lowest_quote:
                self.lowest_quote = item['price']
        if eligible:
            # A single-team opening can still fall back to three teams.
            save_for_next = (self.smart_final and no_more_refresh is True and refresh_price is None
                             and not policy.get('priority') and members >= max(15, team_slots))
            first = choose_relic(stacks, [i['relic'] for i in relics], **policy) if relics else None
            preferred = first.choice if first else None
            configured = bool(policy.get('priority') or policy.get('locked_focus'))
            priority_mark = next((mark for mark in policy.get('priority', ())
                                  if any(i['relic'].mark == mark for i in relics)), None)

            def evaluate(group):
                gains = {}
                recruits = 0
                for item in group:
                    if item['kind'] == 'role_imprint':
                        recruits += 1
                    else:
                        relic = item['relic']
                        gains[relic.mark] = gains.get(relic.mark, 0) + relic.bonus
                capped = {m for m, delta in gains.items() if stacks[m] < 15 <= stacks[m] + delta}
                useful = sum(min(max(0, 15 - stacks[m]), delta) for m, delta in gains.items())
                honors_pick = preferred is not None and any(i.get('relic') is preferred for i in group)
                # Never count excess stacks; preserve a player's chosen focus
                # before comparing equally safe alternatives by their price.
                # An automatic focus does not veto a better scoring bundle.
                # Explicit player priorities and missing team slots still do.
                objective = ((priority_mark in gains, min(missing, recruits), _base_points(group))
                             if self.score_mode else ())
                expense = sum(i['price'] for i in group)
                relic_count = len(group) - recruits
                rank = objective + (len(capped), configured and honors_pick, min(missing, recruits),
                                    useful, relic_count, honors_pick, -expense,
                                    sum(i.get('choice_imprint') is True for i in group))
                return _Basket(group, rank, expense, useful, frozenset(capped), relic_count)

            baskets = [evaluate(group) for n in range(1, len(eligible) + 1)
                       for group in combinations(eligible, n) if sum(i['price'] for i in group) <= usable
                       and (not self.score_mode or _distinct_products(group))]
            winner = max(baskets, key=lambda b: b.rank)
            if save_for_next:
                winner = _last_shelf(baskets, winner, usable, self.lowest_quote)
            best = winner.items
            points = _base_points(best) if self.score_mode else None
            picks = [i for i in best if i['kind'] == 'relic']
            if picks:
                selected = choose_relic(stacks, [i['relic'] for i in picks], **policy)
                item = next(i for i in picks if i['relic'] is selected.choice)
                return ShopDecision('buy', '培养遗物', item, points)
            reason = '补充编队人数' if missing else '末店补充角色'
            return ShopDecision('buy', reason, min(best, key=_imprint_order), points)

        # Refresh only if we could still afford at least one observed price
        # after paying. No assumption that the next shelf will offer that price.
        if (type(refresh_price) is int and refresh_price > 0 and self.lowest_quote is not None
                and usable - refresh_price >= self.lowest_quote):
            return ShopDecision('refresh', '刷新后仍有购货预算')
        if self.remaining_shops:
            return ShopDecision('save', '保留余额并离店')
        if imprints:
            return ShopDecision('buy', '末店补充角色', min(imprints, key=_imprint_order))
        return ShopDecision('leave', '本店没有预算内的合适商品')


def _imprint_order(item):
    return item['price'], not item['choice_imprint'], item['slot']
