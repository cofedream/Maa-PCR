"""Read-only inputs to the in-run reward and event planners.

offset includes the current node. A projected balance is never an observed
wallet and must not be used for checking a paid option on a new screen.
"""
from dataclasses import dataclass, field

from .route_planning import RATES, RELIC_POINTS, ROLE_POINTS, SHOP
from .routes import Route


@dataclass(frozen=True, slots=True)
class EventForecast:
    difficulty: int = 5
    area: int | None = None
    route: Route | None = None
    offset: int | None = None
    state: dict = field(default_factory=dict)
    target: int | None = None
    battle: dict = field(default_factory=dict)
    future_shop_areas: tuple[int, ...] | None = None
    recruit_gains: dict = field(default_factory=dict, compare=False)

    @property
    def wallet(self):
        gold = self.state.get('gold')
        if (type(gold) is int and 0 <= gold <= 9_999_999 and self.state.get('gold_verified') is True
                and not self.state.get('conflict') and not self.state.get('pending_rewards')):
            return gold
        return None

    @property
    def spendable(self):
        if self.wallet is not None:
            return self.wallet
        # A verified lower bound may permit the next displayed stake. It
        # never substitutes for actual gold in the projected shopping cart.
        floor = self.state.get('event_gold_floor')
        return floor if type(floor) is int and 0 <= floor <= 9_999_999 and not self.state.get('conflict') and not self.state.get('pending_rewards') else 0

    @property
    def shops(self):
        if self.state.get('buy_relics', True) is not True:
            return ()
        if self.route is not None and self.offset is not None:
            return tuple(n.area for n in self.route.nodes[self.offset:] if n.block_type == SHOP)
        return self.future_shop_areas


class Continuation:
    """Score only the change relative to clearing the same remaining route.

    Keep a per-decision cache. Reproject the suffix once per distinct wallet
    and named recruit, not once per random class/duplicate combination.
    """
    def __init__(self, forecast, roster=None):
        from .shop_budget import imprint_points
        self.unit_points = imprint_points(roster)
        self.forecast = forecast
        self.rate = RATES[forecast.difficulty - 1]
        self.shops = forecast.shops
        self.cache = {}
        self.full = (isinstance(forecast.route, Route) and type(forecast.offset) is int
                     and 0 < forecast.offset <= len(forecast.route.nodes))
        self.jun = forecast.state.get('jun_owned') is True
        self.baseline = self._score(forecast.wallet, self.jun)

    def _score(self, wallet, jun):
        key = (wallet, jun)
        if key in self.cache:
            return self.cache[key]
        f = self.forecast
        if self.full:
            from .score_economy import project_score
            # The state copy is a hypothetical start for the rest of this
            # route. The current event is behind the offset, never drawn again.
            state = dict(f.state, gold=wallet, gold_verified=wallet is not None,
                         jun_owned=jun, smart_scenarios=False, pending_rewards=True)
            report = project_score(f.route, f.difficulty, f.offset, state)
            result = report['expected_score']
            if wallet is not None and self.shops and state.get('route_mode') == 'smart_score':
                from .roles import strategy_value
                strategy = state.get('shop_strategy')
                if strategy_value(strategy, 'shop_planning') == 'adaptive':
                    from .shop_budget import shelf_points
                    from .shop_planning import future_stops
                    stops = future_stops(f, projection=report)
                    percent = 100 - report['economy']['discount_percent']
                    minimum = strategy_value(strategy, 'refresh_min_balance', 0)
                    # Replace, never add to, the reference basket already in the score.
                    result += round(shelf_points(stops, percent, minimum, self.unit_points) * self.rate / 100) - report['shop_score']
        elif self.shops and wallet is not None:
            result = self._known_shops(wallet)
        else:
            result = 0
        self.cache[key] = result
        return result

    def _known_shops(self, wallet):
        # Only when a caller can prove this future sequence. No inferred
        # income or assumed final shop on a partially recognized map.
        from .score_economy import _Policy, _REFRESH_FEES, _basket
        from .shop_planning import area_shop_options
        state = self.forecast.state
        policy = _Policy.read(state.get('shop_strategy'))
        discount = 10 * (state.get('guild_id') == 3 or 40003 in (state.get('owned_relic_ids') or ()))
        discount += 25 * (21 in (state.get('enhance_node_ids') or ()))
        if policy.adaptive:
            from .shop_budget import plan
            from .shop_planning import future_stops
            stops = future_stops(self.forecast)
            points, _, _ = plan((stops[0]._replace(income=wallet),) + stops[1:],
                                100 - discount, minimum=policy.refresh_min_balance)
            return points * self.rate // 100
        points = 0
        for i, area in enumerate(self.shops):
            allowed, refresh = area_shop_options(area, refresh_shop=state.get('refresh_shop', True))
            if not allowed:
                continue
            fees = _REFRESH_FEES[:policy.refresh_limit] if refresh else ()
            wallet, prices, relics, _ = _basket(area, wallet, discount, False,
                                                i + 1 == len(self.shops), fees, policy.refresh_min_balance)
            points += (len(prices) - relics) * ROLE_POINTS + relics * RELIC_POINTS
        return points * self.rate // 100

    def score(self, gold, units, relics, jun):
        direct = (units * ROLE_POINTS + relics * RELIC_POINTS) * self.rate // 100
        return self._score(gold if self.shops else self.forecast.wallet, jun) + direct
