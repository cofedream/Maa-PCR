"""Conditional clear scenarios for one validated CN protocol path.

No random-event frequency or shelf distribution is supplied by the map. The
middle and favorable cases are explicit scenarios, not probability estimates.
Only a verified inventory at a reward-free tail can certify a score ceiling.
All prices in this module are planning inputs. Payment uses fresh shop quotes.
"""
from bisect import bisect_left
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache, partial
from math import floor
from operator import attrgetter
from typing import NamedTuple

from .event_outcomes import BATTLES, prize
from .event_pool import EventPool
from .route_planning import (
    AREA_POINTS, BOSS, EVENT, EX, LINK, MOVE_POINTS, NORMAL, RATES, RELIC,
    RELIC_POINTS, ROLE_POINTS, SHOP, START, WIN_POINTS,
)
from .routes import Route
from .shop_budget import FEES as _REFRESH_FEES, Stop, plan as shopping_plan, random_imprint_slots
from .shop_planning import area_shop_options, choose_shop, refresh_floor


# CN 202612111840. labyrinth_setting 100..102, labyrinth_relic.price,
# labyrinth_enter_reward, labyrinth_enhance_node/data and guild relics
# 40003, 40005, 40009, 50005. Imprint prices are consistent with the
# observed 900/2100 (-25%) and 780/1820 (-35%) shop receipts.
_RELIC_PRICES = (1800, 2800, 3800)
_RANDOM_PRICE = 1200
_CHOICE_PRICE = 2800
_ENHANCEMENTS = frozenset((11, 21, 31, 41))
# Root events by area. Arena EX gives one role and one relic, 11122 can
# award Jun and four invitations, and 1314 -> 2314 -> 3314 can add three
# relics. These are maxima for one whole draw, not for each continuation.
_EVENT_BASE = (0, 300, 300, 500, 600, 600)
_EVENT_MAX_UNITS = (0, 2, 2, 5, 5, 2)
_EVENT_MAX_RELICS = (0, 1, 1, 1, 3, 3)


def _count(value, limit):
    return value if type(value) is int and 0 <= value <= limit else None


@dataclass(frozen=True, eq=False)
class _Policy:
    refresh_limit: int
    refresh_min_balance: int
    team_slots: int
    events: EventPool
    has_discount_relic: bool
    adaptive: bool

    @classmethod
    def read(cls, strategy, guild=None, state=None):
        def read(key, default):
            if isinstance(strategy, dict):
                return strategy.get(key, default)
            return getattr(strategy, key, default)

        state = state or {}
        relics = state.get('owned_relic_ids')
        discount = isinstance(relics, (list, tuple, set, frozenset)) and any(
            type(uid) is int and uid == 40003 for uid in relics)
        return cls(read('shop_refresh_limit', 0) or len(_REFRESH_FEES),
                   read('refresh_min_balance', 0),
                   5 if read('boss_mode', 'multi') == 'single' else 15,
                   EventPool(read, guild, state.get('route_mode', 'smart_score')), discount,
                   read('shop_planning', 'legacy') == 'adaptive')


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


def _shelf(area, discount, favorable):
    """One hypothetical stock cycle, in reveal order. Never a live quote."""
    def price(base):
        return base * (100 - discount) // 100

    # A stock cycle includes the lower row of imprints. The special relics
    # in area four are not eligible at any price. Free rewards count once
    # irrespective of their tier, so never add extra points for choosing a
    # higher-grade free relic.
    tiers = () if area == 4 else (1, 1, 1) if favorable else (1, 1, 2)
    items = [dict(kind='relic', rarity=t, price=price(_RELIC_PRICES[t - 1])) for t in tiers]
    slots = random_imprint_slots(area)
    items.extend(dict(kind='role_imprint', choice_imprint=i >= slots,
                      price=price(_RANDOM_PRICE if i < slots else _CHOICE_PRICE))
                 for i in range(3))
    return items


@lru_cache(maxsize=4096)
def _basket(area, gold, discount, favorable, final_shop, fees, minimum):
    """Cache immutable results across paths reaching the same shop and wallet."""
    return _purchase(area, gold, discount, favorable, final_shop, fees, minimum)


def _purchase(area, gold, discount, favorable, final_shop, fees, minimum, limits=None):
    initial = gold
    prices = []
    relics = cycle = 0
    stock = _shelf(area, discount, favorable)
    # A sold-out shelf still has the same modeled discount.
    threshold = refresh_floor(stock)
    while True:
        fee = fees[cycle] if cycle < len(fees) else None
        if limits is not None:
            # While each item's affordability and refresh eligibility stay
            # unchanged, choose_shop makes the same choice. Intersect those
            # intervals across every purchase and refresh of this visit.
            steps = [item['price'] for item in stock]
            if fee is not None:
                steps.append(fee + max(minimum, threshold))
            for cost in steps:
                boundary = initial - gold + cost
                if cost <= gold:
                    limits[0] = max(limits[0], boundary)
                else:
                    limits[1] = min(limits[1], boundary)
        if fee is not None and gold - fee < minimum:
            fee = None
        plan = choose_shop(area=area, balance=gold, final_shop=final_shop,
                           offers=[item for item in stock if item['price'] <= gold],
                           refresh_price=fee, floor=threshold)
        if plan.action == 'buy':
            item = plan.offer
            stock.remove(item)
            prices.append(item['price'])
            gold -= item['price']
            relics += item['kind'] == 'relic'
        elif plan.action == 'refresh':
            gold -= fee
            cycle += 1
            stock = _shelf(area, discount, favorable)
        else:
            return gold, tuple(prices), relics, cycle


class _OpeningBaskets:
    """Reuse exact spending bands within one map, never a different wallet's change."""
    def __init__(self):
        self.tables = {}

    def __call__(self, area, gold, discount, favorable, final_shop, fees, minimum):
        table = self.tables.setdefault((area, discount, favorable, final_shop, fees, minimum), [])
        index = bisect_left(table, (gold + 1,))
        if index and gold < table[index - 1][1]:
            _, _, spent, prices, relics, cycles = table[index - 1]
            return gold - spent, prices, relics, cycles
        limits = [0, float('inf')]
        result = _purchase(area, gold, discount, favorable, final_shop, fees, minimum, limits)
        balance, prices, relics, cycles = result
        table.insert(index, (*limits, gold - balance, prices, relics, cycles))
        return result


def _visit(leg, gold, policy, discount, favorable, *, basket=_basket):
    fees = _REFRESH_FEES[:policy.refresh_limit] if leg.refresh else ()
    balance, prices, relics, cycles = basket(leg.shop_area, gold, discount, favorable,
                                            leg.remaining == 0, fees, policy.refresh_min_balance)
    return dict(area=leg.shop_area, initial=gold, reserved=0, balance=balance, prices=list(prices),
                units=len(prices)-relics, relics=relics, refresh_cost=sum(fees[:cycles]), refreshes=cycles)


def _event(area, policy, jun_owned, offered_jun, guild, normal, extreme):
    """One possible favorable outcome; choices on one card are exclusive."""
    pool = policy.events
    if area <= 2:
        arena = pool.choose(1105 if area == 1 else 1109, True)
        if not BATTLES[arena][0] and pool.extreme > 0:
            return dict(area=area, choice=arena, units=1, relics=1,
                        gold=extreme + prize(BATTLES[arena][1], guild))
        return dict(area=area, choice=pool.choose(1101, True), units=2, relics=0, gold=prize(200, guild))
    if area <= 4 and not offered_jun:
        if pool.choose(1112, True) == 11121:
            return dict(area=area, choice=11121, units=0, relics=0, gold=prize(2000, guild))
        return dict(area=area, choice=11122, units=4 + (not jun_owned), relics=0, gold=0,
                    includes_jun=not jun_owned)
    # Assume an arena clear. Only the collection and coins count; an arena
    # fight does not grant additional map win points or an EX for path filters.
    choice = pool.choose(1113 if area == 3 else 1117, True)
    standard, bonus = BATTLES[choice]
    if (pool.normal if standard else pool.extreme) <= 0:
        return dict(area=area, choice=choice, units=0, relics=0, gold=0)
    return dict(area=area, choice=choice, units=1, relics=int(not standard),
                gold=(normal if standard else extreme) + prize(bonus, guild))


def usable_pace(seconds):
    return type(seconds) is int and 15 <= seconds <= 75 and seconds != 45


def battle_payout(seconds, guild, enhancements, *, fixed=0):
    """Use the same rounding for the budget and the inverse wallet check."""
    amount = fixed + seconds * 10
    if 41 in enhancements:
        amount = amount * 3 // 2
    return amount * 7 // 10 if guild == 9 else amount


def _scenario(past, future, known, policy, guild, enhancements, favorable, jun_owned,
              *, faster=False, better_events=False, first_normal_seconds=None, first_ex_seconds=None,
              visit_shop=_visit, draw_event=_event, no_events=False, verified_event_gold=None, shop_pace=None):
    # Invitations and guild effects are part of the initial totals. A snapshot
    # replaces those totals, including the guild 9 grant, even when it reads 0.
    if enhancements is None:
        enhancements = _ENHANCEMENTS if favorable else ()
    discount = 10 * (guild == 3 or policy.has_discount_relic) + 25 * (21 in enhancements)
    units = 3 + (guild == 5)
    relics = 1 + (31 in enhancements) * (1 + (guild == 5))
    gold = 1000 + 3000 * (guild == 9) + 1000 * (11 in enhancements)

    # The map has no timer outcomes. Use half the 90 s clock in the reference
    # clear and a fast 75 s remaining in the favorable one. The first/second/
    # third team that clears a non-final Boss has a 2300/1400/0 fixed bonus.
    seconds = 75 if favorable or faster else 45
    team = 1 if favorable or faster or policy.team_slots == 5 else 2

    normal = battle_payout(seconds, guild, enhancements)
    extreme = battle_payout(seconds, guild, enhancements, fixed=300)
    boss = battle_payout(seconds, guild, enhancements, fixed=2300 if team == 1 else 1400)
    # The central case averages a single root per future event. Only a
    # current verified wallet may authorize a hypothetical paid first card.
    # Never carry expected gold into a subsequent card's eligibility check.
    event_cases = []
    event_gold = event_units = event_relics = 0
    shop_cost = shop_units = shop_relics = refresh_cost = 0
    offered_jun = False
    missing_jun = 0. if jun_owned else 1.
    for completed, legs in ((True, past), (False, future)):
        if not completed:
            units = known[0] if known[0] is not None else units
            relics = known[1] if known[1] is not None else relics
            gold = known[2] if known[2] is not None else gold
        # A live pace only changes projected income after this observation.
        # Do not apply it to the opening, the recorded wallet or a boss bonus.
        if not completed and shop_pace and policy.adaptive and not (favorable or faster):
            normal = battle_payout(shop_pace.get(NORMAL, seconds), guild, enhancements)
            extreme = battle_payout(shop_pace.get(EX, seconds), guild, enhancements, fixed=300)
        start_units, start_relics, start_gold = units, relics, gold
        shops = []
        schedule = []
        battle_gold = 0
        for leg in legs:
            payout = normal * leg.normal + extreme * leg.extreme + boss * leg.boss
            if not completed and not shops and not schedule:
                if first_normal_seconds is not None:
                    payout += leg.normal * (battle_payout(first_normal_seconds, guild, enhancements) - normal)
                if first_ex_seconds is not None:
                    payout += leg.extreme * (battle_payout(first_ex_seconds, guild, enhancements, fixed=300) - extreme)
            battle_gold += payout
            gold += payout
            units += leg.units
            relics += leg.relics
            if (favorable or better_events) and not completed:
                for area in leg.events:
                    event = draw_event(area, policy, jun_owned, offered_jun, guild, normal, extreme)
                    offered_jun |= event['choice'] in (11121, 11122)
                    event_cases.append(event)
                    gold += event['gold']
                    event_gold += event['gold']
                    event_units += event['units']
                    event_relics += event['relics']
            elif not no_events and leg.events and not completed:
                amount = 0.
                for area in leg.events:
                    draw = policy.events.draw(area, bool(leg.shop_area), normal, extreme, verified_event_gold)
                    verified_event_gold = None
                    added = missing_jun * draw.jun
                    missing_jun -= added
                    event_units += draw.units + added
                    event_relics += draw.relics
                    amount += draw.gold
                # Pass only whole mean coins to a projected shop. A shop still
                # uses the unchanged purchase, refresh and last-visit policy.
                net = floor(amount)
                gold += net
                event_gold += net
            if leg.shop_area:
                if completed:
                    # A different suffix cannot retroactively change an earlier
                    # purchase. If the wallet is lost, carry no assumed change
                    # across that shop. Never invent a past inventory addition.
                    gold = 0
                    continue
                if policy.adaptive:
                    fees = _REFRESH_FEES[:policy.refresh_limit] if leg.refresh else ()
                    schedule.append(Stop(leg.shop_area, gold, fees))
                    gold = 0
                    continue
                visit = visit_shop(leg, gold, policy, discount, favorable)
                shops.append(visit)
                shop_units += visit['units']
                shop_relics += visit['relics']
                shop_cost += sum(visit['prices'])
                refresh_cost += visit['refresh_cost']
                gold = visit['balance']
    if schedule:
        _, change, baskets = shopping_plan(tuple(schedule), 100 - discount, favorable, policy.refresh_min_balance)
        balance = 0
        for stop, basket in zip(schedule, baskets):
            initial = balance + stop.income
            balance = initial - basket.cost
            roles = len(basket.prices) - basket.relics
            fees = sum(stop.fees[:basket.cycles])
            shops.append(dict(area=stop.area, initial=initial, reserved=0, balance=balance,
                              prices=list(basket.prices), units=roles, relics=basket.relics,
                              refresh_cost=fees, refreshes=basket.cycles))
            shop_units += roles
            shop_relics += basket.relics
            shop_cost += basket.cost - fees
            refresh_cost += fees
        gold += change
    return dict(units=start_units, relics=start_relics, gold=start_gold,
                final_units=units + shop_units + event_units, final_relics=relics + shop_relics + event_relics,
                final_gold=gold,
                battle_gold=battle_gold, event_cases=event_cases,
                event_gold=event_gold, event_units=event_units, event_relics=event_relics,
                discount_percent=discount, remaining_seconds=seconds, boss_team=team,
                shop_units=shop_units, shop_relics=shop_relics, shop_cost=shop_cost,
                refresh_cost=refresh_cost, shops=shops)


def _inputs(state):
    guild = _count(state.get('guild_id'), 10)
    policy = _Policy.read(state.get('shop_strategy'), guild, state)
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
    return policy, guild, enhancements, known, verified


def _wallet_legs(leg):
    # Guaranteed drops have no effect on prices, payment or event choices.
    # Keep the order of every shop, including two adjacent visits.
    return (_Leg(leg.normal, leg.extreme, leg.boss, 0, 0, (), leg.shop_area, leg.remaining, leg.refresh),
            _Leg(leg.normal, leg.extreme, leg.boss, 0, 0, leg.events, leg.shop_area, leg.remaining, leg.refresh))


_KIND = attrgetter('block_type')
_SHOP_SEPARATOR = bytes((SHOP,))


class OpeningProjections(dict):
    """Pure estimates shared by one acquisition. No map IDs, players or receipts."""
    def __init__(self, state):
        super().__init__(state or {})
        self.inputs = _inputs(self)
        policy, guild, enhancements, known, _ = self.inputs
        jun = self.get('jun_owned') is True
        visit = lru_cache(maxsize=1024)(partial(_visit, basket=_OpeningBaskets()))
        event = lru_cache(maxsize=64)(_event)

        def simulate(legs, favorable=False, *, faster=False, better_events=False):
            return _scenario((), legs, known, policy, guild, enhancements, favorable, jun,
                             faster=faster, better_events=better_events, visit_shop=visit, draw_event=event)

        control = lru_cache(maxsize=256)(simulate)
        smart = self.get('smart_scenarios') is True

        @lru_cache(maxsize=4096)
        def bundle(legs, plain, has_shops, has_events):
            # All alternatives have the same guaranteed drops. Cache one
            # complete bundle per ordered wallet instead of looking it up
            # separately for each of the five scenarios on every candidate.
            central = simulate(legs)
            positive = simulate(legs, True)
            faster = simulate(legs, faster=True) if smart and has_shops else central
            lucky = simulate(legs, better_events=True) if smart and has_events else central
            return central, positive, faster, lucky, control(plain) if has_events else central

        # The display-only ceiling has no wallet dependencies. Count the
        # initial inventory once, then cache each leg's incremental points
        # alongside its wallet keys. Never reuse them across opening plans.
        base = _theoretical_collection((), (), known, policy, guild, enhancements)

        @lru_cache(maxsize=512)
        def count_leg(leg):
            plain, events = _wallet_legs(leg)
            score = _theoretical_collection((), (leg,), known, policy, guild, enhancements)
            return plain, events, score - base

        self.base = base
        self.legs = count_leg
        self.bundle = bundle
        self.pieces = {}
        self.estimates = OrderedDict()
        self.last_nodes = None
        self.last_kinds = b''

    def path(self, nodes, final_area):
        # The validated graph has exactly one START on each area transition.
        # From the starting area and the ordered block types within a section
        # we can therefore recover every event area, even across empty shops.
        kinds = bytes(map(_KIND, nodes))
        # Keep just the current path for the planner's independent EX count.
        self.last_nodes, self.last_kinds = nodes, kinds
        ex, events = kinds.count(EX), kinds.count(EVENT)
        direct = (final_area * AREA_POINTS + (len(nodes) - final_area) * MOVE_POINTS
                  + kinds.count(NORMAL) * WIN_POINTS[NORMAL] + ex * WIN_POINTS[EX]
                  + kinds.count(BOSS) * WIN_POINTS[BOSS])
        sections = kinds.split(_SHOP_SEPARATOR) if self.get('buy_relics', True) is True else (kinds,)
        shops = len(sections) - 1
        begin = 0
        future = []
        for i, types in enumerate(sections):
            end = begin + len(types) + (i < shops)
            if begin == end:
                break
            key = final_area, nodes[begin].area, types, shops - i
            legs = self.pieces.get(key)
            if legs is None:
                available = {}
                if i < shops:
                    allow, refresh = area_shop_options(nodes[end - 1].area,
                        refresh_shop=self.get('refresh_shop', True) is True)
                    if allow:
                        available[end - 1] = (shops - i - 1, refresh)
                legs = _legs(nodes, begin, end, final_area, available)
                if len(self.pieces) < 1024:
                    self.pieces[key] = legs
            future.extend(legs)
            begin = end
        return direct, ex, events, shops, future

    def scenarios(self, future, has_shops, has_events):
        # In an opening there is no observed prefix. Compute each distinct
        # wallet once, adding the guaranteed drops back only to the final
        # inventory. Only the explicit no-event control discards event areas.
        plain, events = [], []
        units = relics = 0
        theory = self.base
        for leg in future:
            units += leg.units
            relics += leg.relics
            a, b, points = self.legs(leg)
            theory += points
            plain.append(a)
            events.append(b)
        central, positive, combat, lucky, control = self.bundle(
            tuple(events), tuple(plain), has_shops, has_events)

        def scenario(favorable=False, *, faster=False, better_events=False, no_events=False):
            row = (positive if favorable else combat if faster else lucky if better_events
                   else control if no_events else central)
            # Add the fractional event mean last, in the same order as the
            # uncached ledger, so equal candidate scores remain exact ties.
            return dict(row, final_units=row['units'] + units + row['shop_units'] + row['event_units'],
                        final_relics=row['relics'] + relics + row['shop_relics'] + row['event_relics'])

        return scenario, theory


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
            # Even a favorable roll cannot make a fourth-area relic eligible.
            # Leave room for three random imprints without assuming that any
            # given price or choice imprint guarantees a new character.
            rounds = 1 + (min(policy.refresh_limit, len(_REFRESH_FEES)) if leg.refresh else 0)
            if include_units:
                units += leg.units + (3 * rounds if leg.shop_area else 0)
            if include_relics:
                per_shelf = 0 if leg.shop_area == 4 else 3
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
                  normal_preview: int | None = None, ex_preview: int | None = None) -> dict:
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
            or revived and any(type(uid) is not int or uid <= 0 for uid in revived)
            or revived and not set(revived) <= {n.block_id for n in nodes[:offset] if n.block_type in (NORMAL, EX)}):
        raise ValueError('invalid_score_revivals')
    if revived:
        revived = frozenset(revived)

    final_area = 3 if difficulty == 1 else 5
    rate = RATES[difficulty - 1]
    opening = not offset and isinstance(state, OpeningProjections)
    policy, guild, enhancements, known, verified = state.inputs if opening else _inputs(state)

    def scale(points):
        # Weighted event collections can be fractional. Round down only
        # after applying the difficulty multiplier to the aggregate.
        return floor(points * rate / 100)

    def collection(units, relics):
        return ROLE_POINTS * units + RELIC_POINTS * relics

    direct = cleared = ex = remaining_ex = events = uncertain = 0
    verified_event_gold = (known[2] if offset and offset < len(nodes) and nodes[offset].block_type == EVENT
                           and state.get('gold_verified') is True and not state.get('pending_rewards')
                           and not state.get('conflict') else None)
    if opening:
        direct, ex, events, shop_count, future = state.path(nodes, final_area)
        # Validated routes with identical legs have the same earning and spending
        # opportunities, even when they come from different ENTER responses.
        key = difficulty, direct, ex, events, tuple(future)
        cached = state.estimates.get(key)
        if cached is not None:
            state.estimates.move_to_end(key)
            return cached.copy()
        remaining_ex = ex
        past = []
        scenario, theory = state.scenarios(future, bool(shop_count), bool(events))
    else:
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
                allow, refresh = area_shop_options(nodes[i].area,
                    refresh_shop=state.get('refresh_shop', True) is True)
                if allow:
                    available[i] = (len(available), refresh)
        shop_count = len(available)
        past = _legs(nodes, 0, offset, final_area, available) if offset and None in known else []
        future = _legs(nodes, offset, len(nodes), final_area, available)
        baseline = _legs(nodes, 0, offset, final_area, available, revived) if revived and past else past

        def scenario(favorable=False, **flags):
            return _scenario(past if favorable else baseline, future, known, policy, guild, enhancements,
                             favorable, state.get('jun_owned') is True,
                             verified_event_gold=verified_event_gold,
                             shop_pace=state.get('shop_pace') if offset else None, **flags)
    central, positive = scenario(), scenario(True)
    if collection(positive['final_units'], positive['final_relics']) < collection(
            central['final_units'], central['final_relics']):
        positive = central
    assets = collection(known[0], known[1]) if verified else 0
    estimate = scale(direct + collection(central['final_units'], central['final_relics']))
    control = scenario(no_events=True) if events else central
    no_event_score = scale(direct + collection(control['final_units'], control['final_relics']))
    certified = (not revived and verified and known[0] >= 3 + (guild == 5) and known[1] >= 1
                 and state.get('pending_rewards', False) is False and state.get('conflict', False) is False
                 and _sealed_tail(route, offset, final_area, state.get('buy_relics') is False))
    upper = scale(direct + uncertain + collection(positive['final_units'], positive['final_relics']))
    # Isolate two independent sources of upside. A fast clear does not imply a
    # lucky event, nor does either imply a cheaper shelf. A discontinuity in a
    # shop budget can make a mixed case better than the combined one.
    cases = {}
    if normal_preview is not None and not (usable_pace(normal_preview) and future and future[0].normal):
        normal_preview = None
    if ex_preview is not None and not (usable_pace(ex_preview) and future and future[0].extreme and not future[0].events):
        ex_preview = None
    if ((normal_preview is not None or ex_preview is not None) and offset and verified
            and known[2] is not None and enhancements is not None and not revived and future[0].shop_area):
        # Adjust only battles before the next shop. The real balance and all
        # later segments retain their original values.
        paced = _scenario((), future, known, policy, guild, enhancements, False,
                          state.get('jun_owned') is True, first_normal_seconds=normal_preview,
                          first_ex_seconds=ex_preview, verified_event_gold=verified_event_gold)
        first = min(i for i in available if i >= offset)
        cases.update(next_shop_block_id=nodes[first].block_id, next_shop_gold=central['shops'][0]['initial'],
                     pace_shop_gold=paced['shops'][0]['initial'],
                     pace_score=scale(direct + collection(paced['final_units'], paced['final_relics'])))
    if state.get('smart_scenarios') is True and not revived:
        def alternate(**flags):
            variant = scenario(**flags)
            nonlocal upper, positive
            points = scale(direct + collection(variant['final_units'], variant['final_relics']))
            if points > upper:
                upper, positive = points, variant
            return points

        combat = alternate(faster=True) if shop_count and not certified else estimate
        random_event = alternate(better_events=True) if events else estimate
        cases.update(combat_score=combat, event_score=random_event)
    if not opening:
        theory = _theoretical_collection(past, future, known, policy, guild, enhancements)
    route_score = scale(direct)
    result = dict(confirmed_score=scale(cleared + assets),
                conservative_score=scale(direct + assets) if assets else route_score,
                expected_score=estimate, no_event_score=no_event_score,
                event_basis='equal_roots' if events and guild else 'none',
                upper_score=upper, upper_certified=certified,
                theoretical_score=upper if certified else max(upper, scale(direct + uncertain + theory)),
                revived_battles=len(revived), unconfirmed_win_score=scale(uncertain),
                ex_battles=ex, risk=remaining_ex + events, remaining_ex_battles=remaining_ex, remaining_events=events,
                remaining_shops=len(central['shops']), route_score=route_score,
                collection_score=estimate - route_score,
                shop_score=scale(collection(central['shop_units'], central['shop_relics'])),
                inventory_verified=verified, gold_verified=known[2] is not None,
                enhancements_known=enhancements is not None, economy=central, upper_economy=positive, **cases)
    if opening:
        state.estimates[key] = result.copy()
        if len(state.estimates) > 8192:
            state.estimates.popitem(last=False)
    return result
