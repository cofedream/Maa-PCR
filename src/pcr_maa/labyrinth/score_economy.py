"""Conditional clear scenarios for one validated CN protocol path.

No random-event frequency or shelf distribution is supplied by the map. The
middle and favorable cases are explicit scenarios, not probability estimates.
Only a verified inventory at a reward-free tail can certify a score ceiling.
All prices in this module are planning inputs. Payment uses fresh shop quotes.
"""
from dataclasses import dataclass
from functools import lru_cache
from typing import NamedTuple

from .route_planning import (
    AREA_POINTS, BOSS, EVENT, EX, LINK, MOVE_POINTS, NORMAL, RATES, RELIC,
    RELIC_POINTS, ROLE_POINTS, SHOP, START, WIN_POINTS,
)
from .routes import Route
from .shop_planning import ShopBudget, area_shop_options


# CN 202612111840. labyrinth_setting 100..102, labyrinth_relic.price,
# labyrinth_enter_reward, labyrinth_enhance_node/data and guild relics
# 40003, 40005, 40009, 50005. Imprint prices are consistent with the
# observed 900/2100 (-25%) and 780/1820 (-35%) shop receipts.
_REFRESH_FEES = (300, 600)
_RELIC_PRICES = (1800, 2800, 3800)
_IMPRINT_PRICES = (1200, 1200, 2800)
_ENHANCEMENTS = frozenset((11, 21, 31, 41))
# Root events by area. Arena EX gives one role and one relic, 11122 can
# award Jun and four invitations, and 1314 -> 2314 -> 3314 can add three
# relics. These are maxima for one whole draw, not for each continuation.
_EVENT_BASE = (0, 300, 300, 500, 600, 600)
_EVENT_MAX_UNITS = (0, 2, 2, 5, 5, 2)
_EVENT_MAX_RELICS = (0, 1, 1, 1, 3, 3)


def _count(value, limit):
    return value if type(value) is int and 0 <= value <= limit else None


@dataclass(frozen=True)
class _Policy:
    adaptive: bool
    refresh_from: int
    refresh_limit: int
    refresh_min_balance: int
    area3_rarity: int
    team_slots: int
    recruitment_choice: int
    jun_for_gold: bool
    normal_arena: tuple[bool, bool]

    @classmethod
    def read(cls, strategy):
        def read(key, default):
            if isinstance(strategy, dict):
                return strategy.get(key, default)
            if isinstance(strategy, str) and key == 'shop_planning':
                return strategy
            return getattr(strategy, key, default)

        choices = read('event_choice_overrides', {}) or {}

        def override(event):
            return choices.get(str(event), choices.get(event))

        return cls(read('shop_planning', 'legacy') == 'adaptive',
                   read('refresh_from_area', 5), read('shop_refresh_limit', 0) or len(_REFRESH_FEES),
                   read('refresh_min_balance', 0), read('area3_shop_min_relic_rarity', 0),
                   5 if read('boss_mode', 'multi') == 'single' else 15,
                   11012 if override(1101) == 11012 else 11011, override(1112) == 11121,
                   (override(1113) == 11131, override(1117) == 11171))


class _Leg(NamedTuple):
    """Same-area counts may commute between shops, never across a wallet read."""
    normal: int
    extreme: int
    boss: int
    units: int
    relics: int
    events: tuple[int, ...]
    shop_area: int
    remaining: int
    refresh: bool


def _legs(nodes, begin, end, final_area, shops, revived=()):
    legs = []
    normal = extreme = boss = units = relics = 0
    events = []
    for index in range(begin, end):
        node = nodes[index]
        if node.block_id in revived:
            continue
        kind = node.block_type
        if kind == NORMAL:
            normal += 1
            units += 1
        elif kind == EX:
            extreme += 1
            units += 1
            relics += 1
        elif kind == BOSS and node.area != final_area:
            boss += 1
            units += 2
            relics += 1
        elif kind == LINK:
            units += 3
        elif kind == RELIC:
            relics += 1
        elif kind == EVENT:
            events.append(node.area)
        elif index in shops:
            later, refresh = shops[index]
            legs.append(_Leg(normal, extreme, boss, units, relics, tuple(events), node.area, later, refresh))
            normal = extreme = boss = units = relics = 0
            events = []
    if units or relics or events:
        legs.append(_Leg(normal, extreme, boss, units, relics, tuple(events), 0, 0, False))
    return legs


@lru_cache(maxsize=256)
def _shelf(area, minimum, discount, favorable):
    # Two low-tier relics, one mid-tier, then two random and one choice
    # imprint are a reference basket, not a promised assortment. Area four
    # has a different pool. Do not budget the 9,999-coin special items.
    if area == 4:
        tiers = (3, 3, 3) if favorable else (3,)
    elif favorable:
        tiers = (max(1, minimum),) * 3
    else:
        tiers = (1, 1, 2)
    relics = tuple(_RELIC_PRICES[t - 1] * (100 - discount) // 100 for t in tiers if t >= minimum)
    imprints = tuple(p * (100 - discount) // 100 for p in _IMPRINT_PRICES)
    return relics, imprints


def _visit(leg, gold, units, policy, discount, favorable):
    reserve = ShopBudget(gold, leg.remaining).reserve if policy.adaptive else 0
    minimum = policy.area3_rarity if leg.shop_area == 3 else 0
    relics, imprints = _shelf(leg.shop_area, minimum, discount, favorable)
    fees = _REFRESH_FEES[:policy.refresh_limit] if leg.refresh else ()
    prices = []
    earned = recruited = fee_total = 0
    before = gold
    for cycle in range(len(fees) + 1):
        # A refresh replaces the current assortment. Never spend the same
        # coins on both the current and the next shelf.
        available_relic = False
        for price in relics:
            if gold - reserve < price:
                available_relic = price <= gold
                break
            gold -= price
            prices.append(price)
            earned += 1
        # Reservation alone does not exhaust the stock. The execution adapter
        # cannot refresh a shelf that still has an affordable eligible relic.
        fee = fees[cycle] if cycle < len(fees) and not available_relic else None
        if policy.adaptive or fee is None or gold - fee < policy.refresh_min_balance:
            for price in imprints:
                if policy.adaptive and leg.remaining and units + recruited >= policy.team_slots:
                    break
                if gold - reserve < price:
                    break
                gold -= price
                prices.append(price)
                recruited += 1
        if fee is None or gold - fee < policy.refresh_min_balance:
            break
        if policy.adaptive and gold - reserve - fee < min(relics + imprints):
            break
        gold -= fee
        fee_total += fee
    return dict(area=leg.shop_area, initial=before, reserved=reserve, balance=gold, prices=prices,
                units=recruited, relics=earned, refresh_cost=fee_total, refreshes=cycle)


def _event(area, policy, jun_owned, offered_jun, guild, normal, extreme):
    """One possible favorable outcome; choices on one card are exclusive."""
    def gift(coins):
        return coins * 7 // 10 if guild == 9 else coins

    if area <= 2:
        return dict(area=area, choice=policy.recruitment_choice, units=2, relics=0, gold=gift(200))
    if area <= 4 and not offered_jun:
        if policy.jun_for_gold:
            return dict(area=area, choice=11121, units=0, relics=0, gold=gift(2000))
        return dict(area=area, choice=11122, units=4 + (not jun_owned), relics=0, gold=0,
                    includes_jun=not jun_owned)
    # Assume an arena clear. Only the collection and coins count; an arena
    # fight does not grant additional map win points or an EX for path filters.
    standard = policy.normal_arena[0 if area == 3 else 1]
    if standard:
        return dict(area=area, choice=11131 if area == 3 else 11171, units=1, relics=0,
                    gold=normal + gift(400 if area == 3 else 500))
    return dict(area=area, choice=11132 if area == 3 else 11172, units=1, relics=1,
                gold=extreme + gift(600 if area == 3 else 750))


def battle_payout(seconds, guild, enhancements, *, fixed=0):
    """Use the same rounding for the budget and the inverse wallet check."""
    amount = fixed + seconds * 10
    if 41 in enhancements:
        amount = amount * 3 // 2
    return amount * 7 // 10 if guild == 9 else amount


def _scenario(past, future, known, policy, guild, enhancements, favorable, jun_owned,
              *, faster=False, better_events=False, first_normal_seconds=None):
    # Invitations and guild effects are part of the initial totals. A snapshot
    # replaces those totals, including the guild 9 grant, even when it reads 0.
    if enhancements is None:
        enhancements = _ENHANCEMENTS if favorable else ()
    discount = 10 * (guild == 3) + 25 * (21 in enhancements)
    units = 3 + (guild == 5)
    relics = 1 + (31 in enhancements) * (1 + (guild == 5))
    gold = 1000 + 3000 * (guild == 9) + 1000 * (11 in enhancements)

    # The map has no timer outcomes. Use half the 90 s clock in the reference
    # clear and a fast 75 s remaining in the favorable one. The first/second/
    # third team that clears a non-final Boss has a 2300/1400/0 fixed bonus.
    seconds = 75 if favorable or faster else 45
    team = 1 if favorable or faster or policy.team_slots == 5 else 2

    normal, extreme, boss = (battle_payout(seconds, guild, enhancements, fixed=value)
                             for value in (0, 300, (2300, 1400, 0)[team - 1]))
    # Event selection weights are absent. Do not front-load event rewards in
    # the reference clear. Allow the named recruit opportunity just once.
    event_cases = []
    offered_jun = False
    for completed, legs in ((True, past), (False, future)):
        if not completed:
            units = known[0] if known[0] is not None else units
            relics = known[1] if known[1] is not None else relics
            gold = known[2] if known[2] is not None else gold
        start_units, start_relics, start_gold = units, relics, gold
        shops = []
        battle_gold = 0
        for leg in legs:
            payout = normal * leg.normal + extreme * leg.extreme + boss * leg.boss
            if not completed and not shops and first_normal_seconds is not None:
                payout += leg.normal * (battle_payout(first_normal_seconds, guild, enhancements) - normal)
            battle_gold += payout
            gold += payout
            units += leg.units
            relics += leg.relics
            if (favorable or better_events) and not completed:
                for area in leg.events:
                    event = _event(area, policy, jun_owned, offered_jun, guild, normal, extreme)
                    offered_jun |= event['choice'] in (11121, 11122)
                    event_cases.append(event)
                    gold += event['gold']
                    units += event['units']
                    relics += event['relics']
            if leg.shop_area:
                if completed:
                    # A different suffix cannot retroactively change an earlier
                    # purchase. If the wallet is lost, carry no assumed change
                    # across that shop. Never invent a past inventory addition.
                    gold = 0
                    continue
                visit = _visit(leg, gold, units, policy, discount, favorable)
                shops.append(visit)
                units += visit['units']
                relics += visit['relics']
                gold = visit['balance']
    return dict(units=start_units, relics=start_relics, gold=start_gold,
                final_units=units, final_relics=relics, final_gold=gold,
                battle_gold=battle_gold, event_cases=event_cases,
                event_gold=sum(v['gold'] for v in event_cases),
                event_units=sum(v['units'] for v in event_cases),
                event_relics=sum(v['relics'] for v in event_cases),
                discount_percent=discount, remaining_seconds=seconds, boss_team=team,
                shop_units=sum(v['units'] for v in shops), shop_relics=sum(v['relics'] for v in shops),
                shop_cost=sum(sum(v['prices']) for v in shops),
                refresh_cost=sum(v['refresh_cost'] for v in shops), shops=shops)


def _theoretical_collection(past, future, known, policy, guild, enhancements):
    """Relax wallet constraints, but never add a grant to an inclusive total.

    The refresh support is the current two-fee model. Rewards, shelf sizes
    and event eligibility can change, so this number is for display only.
    """
    bonus = guild in (None, 0, 5)
    extra = enhancements is None or 31 in enhancements
    units = 3 + bonus if known[0] is None else known[0]
    relics = 1 + (1 + bonus) * extra if known[1] is None else known[1]
    event_base = 0
    for legs, include_units, include_relics in (
            (past, known[0] is None, known[1] is None), (future, True, True)):
        if not include_units and not include_relics:
            continue
        for leg in legs:
            # Area four can carry six relics in its special assortment.
            rounds = 1 + (min(policy.refresh_limit, len(_REFRESH_FEES)) if leg.refresh else 0)
            if include_units:
                units += leg.units + (3 * rounds if leg.shop_area else 0)
            if include_relics:
                per_shelf = 6 if leg.shop_area == 4 else 3
                relics += leg.relics + (per_shelf * rounds if leg.shop_area else 0)
            for area in leg.events:
                if include_units and include_relics:
                    event_base += _EVENT_BASE[area]
                elif include_units:
                    units += _EVENT_MAX_UNITS[area]
                else:
                    relics += _EVENT_MAX_RELICS[area]
    return units * ROLE_POINTS + relics * RELIC_POINTS + event_base


def _sealed_tail(route, offset, final_area, buying_disabled):
    nodes = route.nodes
    if route.source != 'protocol':
        return False
    last = nodes[-1]
    # The executor skips every purchase, imprint and refresh when buying is
    # explicitly disabled. A low wallet alone is never sufficient proof.
    return (last.area == final_area and last.block_type == BOSS and not last.next_ids
            and all(buying_disabled and n.block_type == SHOP for n in nodes[offset:-1])
            and [n.area for n in nodes if n.block_type == START] == list(range(1, final_area + 1)))


def project_score(route: Route, difficulty: int, offset: int, state: dict | None, *,
                  normal_preview: int | None = None) -> dict:
    """Project a complete path. Offset counts completed nodes including starts.

    Units, relics and gold are inclusive totals at that boundary. Missing
    totals can be modeled by replaying the prefix but can never certify it.
    Callers must validate the full protocol map and the completed prefix.
    The optional first-shop preview never replaces the reference or bounds.
    """
    if type(difficulty) is not int or not 1 <= difficulty <= len(RATES):
        raise ValueError('invalid_difficulty')
    nodes = route.nodes
    if not nodes or type(offset) is not int or not 0 <= offset <= len(nodes):
        raise ValueError('invalid_score_offset')
    if state is None:
        state = {}
    if not isinstance(state, dict):
        raise ValueError('invalid_score_state')
    revived = state.get('revived_blocks', ())
    if (type(revived) not in (tuple, list, set, frozenset)
            or any(type(uid) is not int or uid <= 0 for uid in revived)
            or revived and not set(revived) <= {n.block_id for n in nodes[:offset] if n.block_type in (NORMAL, EX)}):
        raise ValueError('invalid_score_revivals')
    revived = frozenset(revived)

    final_area = 3 if difficulty == 1 else 5
    rate = RATES[difficulty - 1]
    policy = _Policy.read(state.get('shop_strategy'))
    guild = _count(state.get('guild_id'), 10)
    enhancements = state.get('enhance_node_ids')
    if (not isinstance(enhancements, (list, tuple, set, frozenset))
            or any(type(i) is not int or i <= 0 for i in enhancements)):
        enhancements = None
    else:
        enhancements = _ENHANCEMENTS.intersection(enhancements)
    # Use the same limits as score_assets.consensus. An invalid HUD number
    # may not become an enormous score just because it cannot certify a cap.
    known = (_count(state.get('units'), 999), _count(state.get('relics'), 999),
             _count(state.get('gold'), 9_999_999) if state.get('gold_verified', True) is True else None)
    verified = state.get('inventory_verified') is True and None not in known[:2]

    def scale(points):
        return points * rate // 100

    def collection(units, relics):
        return ROLE_POINTS * units + RELIC_POINTS * relics

    direct = cleared = ex = remaining_ex = events = uncertain = 0
    shop_indices = []
    for i, node in enumerate(nodes):
        kind = node.block_type
        points = (kind != START) * MOVE_POINTS + WIN_POINTS.get(kind, 0)
        if node.block_id in revived:
            # Advancing to the reward proves traversal, not a scored victory.
            uncertain += WIN_POINTS[kind]
            points -= WIN_POINTS[kind]
        if i + 1 == len(nodes) or nodes[i + 1].area != node.area:
            points += AREA_POINTS
        direct += points
        if i < offset:
            cleared += points
        elif kind == EVENT:
            events += 1
        if kind == EX:
            ex += 1
            remaining_ex += i >= offset
        if kind == SHOP:
            shop_indices.append(i)

    available = {}
    if state.get('buy_relics', True) is True:
        for i in reversed(shop_indices):
            allow, refresh = area_shop_options(nodes[i].area, final_shop=not available,
                refresh_shop=state.get('refresh_shop', True) is True, refresh_from_area=policy.refresh_from)
            if allow:
                available[i] = (len(available), refresh)
    past_shops = {i: (0, state.get('refresh_shop', True) is True and nodes[i].area >= policy.refresh_from)
                  for i in shop_indices if i < offset and state.get('buy_relics', True) is True}
    past = _legs(nodes, 0, offset, final_area, past_shops) if None in known else []
    future = _legs(nodes, offset, len(nodes), final_area, available)
    baseline = _legs(nodes, 0, offset, final_area, past_shops, revived) if revived and past else past
    central, positive = (_scenario(legs, future, known, policy, guild, enhancements, favorable,
                                   state.get('jun_owned') is True)
                         for legs, favorable in ((baseline, False), (past, True)))
    if collection(positive['final_units'], positive['final_relics']) < collection(
            central['final_units'], central['final_relics']):
        positive = central
    assets = collection(known[0], known[1]) if verified else 0
    estimate = scale(direct + collection(central['final_units'], central['final_relics']))
    certified = (not revived and verified and known[0] >= 3 + (guild == 5) and known[1] >= 1
                 and state.get('pending_rewards', False) is False and state.get('conflict', False) is False
                 and _sealed_tail(route, offset, final_area, state.get('buy_relics') is False))
    upper = scale(direct + uncertain + collection(positive['final_units'], positive['final_relics']))
    # Isolate two independent sources of upside. A fast clear does not imply a
    # lucky event, nor does either imply a cheaper shelf. A discontinuity in a
    # shop budget can make a mixed case better than the combined one.
    cases = {}
    if (type(normal_preview) is int and 15 <= normal_preview <= 75 and normal_preview != 45
            and offset and verified and known[2] is not None and enhancements is not None and not revived
            and future and future[0].shop_area and future[0].normal):
        # The live wallet is an absolute balance. Only the ordinary fights
        # before the next usable shop are varied. Later visits inherit the
        # simulated purchases and change, but use the normal reference rate.
        paced = _scenario((), future, known, policy, guild, enhancements, False,
                          state.get('jun_owned') is True, first_normal_seconds=normal_preview)
        first = min(i for i in available if i >= offset)
        cases.update(next_shop_block_id=nodes[first].block_id, next_shop_gold=central['shops'][0]['initial'],
                     pace_shop_gold=paced['shops'][0]['initial'],
                     pace_score=scale(direct + collection(paced['final_units'], paced['final_relics'])))
    if state.get('smart_scenarios') is True and not revived:
        def alternate(**flags):
            variant = _scenario(baseline, future, known, policy, guild, enhancements, False,
                                state.get('jun_owned') is True, **flags)
            nonlocal upper, positive
            points = scale(direct + collection(variant['final_units'], variant['final_relics']))
            if points > upper:
                upper, positive = points, variant
            return points

        combat = alternate(faster=True) if available and not certified else estimate
        random_event = alternate(better_events=True) if events else estimate
        cases.update(combat_score=combat, event_score=random_event)
    theory = _theoretical_collection(past, future, known, policy, guild, enhancements)
    return dict(confirmed_score=scale(cleared + assets), conservative_score=scale(direct + assets),
                expected_score=estimate, upper_score=upper, upper_certified=certified,
                theoretical_score=upper if certified else max(upper, scale(direct + uncertain + theory)),
                revived_battles=len(revived), unconfirmed_win_score=scale(uncertain),
                ex_battles=ex, risk=remaining_ex + events, remaining_ex_battles=remaining_ex, remaining_events=events,
                remaining_shops=len(central['shops']), route_score=scale(direct),
                collection_score=estimate - scale(direct),
                shop_score=scale(collection(central['shop_units'], central['shop_relics'])),
                inventory_verified=verified, gold_verified=known[2] is not None,
                enhancements_known=enhancements is not None, economy=central, upper_economy=positive, **cases)
