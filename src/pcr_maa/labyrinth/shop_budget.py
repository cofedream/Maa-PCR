"""Plan collection spending. Every value here is hypothetical until a live receipt."""
from bisect import bisect_right
from functools import lru_cache
from typing import NamedTuple

from .route_planning import RELIC_POINTS, ROLE_POINTS

FEES = (300, 600)


class Stop(NamedTuple):
    area: int
    income: int  # first wallet or additional income since the previous shop
    fees: tuple[int, ...] = ()


class Basket(NamedTuple):
    points: int
    cost: int
    needed: int  # refresh may require more cash on hand than the actual spend
    prices: tuple[int, ...]
    relics: int
    cycles: int


_EMPTY = Basket(0, 0, 0, (), 0, 0)


def _one_shelf(area, percent, stock):
    # Area four has special relics and only the two eligible random imprints.
    relics = () if area == 4 else stock
    for count in range(len(relics), -1, -1):
        for units in (2, 1, 0):
            prices = tuple(p * percent for p in relics[:count] + (12,) * units)
            yield count * RELIC_POINTS + units * ROLE_POINTS, prices, count


@lru_cache(maxsize=256)
def _menu(area, percent, stock, fees, minimum):
    """Keep only baskets that improve the score or lower its cost at a given wallet."""
    shelf = tuple(_one_shelf(area, percent, stock))
    options, previous = [], [_EMPTY]
    for cycle, fee in enumerate((0,) + fees):
        best = {}
        for before in previous:
            paid = before.cost + fee
            reserve = paid + max(minimum, 12 * percent) if fee else 0
            for added, prices, count in shelf:
                if fee and not prices:
                    continue
                spent = paid + sum(prices)
                need = max(before.needed, spent, reserve)
                points = before.points + added
                key = points, need
                if key not in best or best[key].cost > spent:
                    best[key] = Basket(points, spent, need, before.prices + prices,
                                       before.relics + count, cycle)
        options.extend(best.values())
        previous = best.values()
    # An expensive earlier refresh with a lighter reserve can be the only
    # feasible variant. Keep both unless dominated in score, cost AND need.
    frontier = []
    for item in sorted(options, key=lambda b: (b.needed, -b.points, b.cost, b.cycles)):
        if not any(b.points >= item.points and b.cost <= item.cost for b in frontier):
            frontier.append(item)
    return tuple(frontier)


@lru_cache(maxsize=8192)
def _prefix(stops, percent, stock, minimum):
    """For each attainable score carry forward the largest remaining wallet."""
    if not stops:
        return ((0, 0, ()),)
    last = stops[-1]
    menu = _menu(last.area, percent, stock, last.fees, minimum)
    by_score = {}
    for points, wallet, visits in _prefix(stops[:-1], percent, stock, minimum):
        cash = wallet + last.income
        for basket in menu:
            if basket.needed > cash:
                break
            earned = points + basket.points
            left = cash - basket.cost
            if earned not in by_score or by_score[earned][1] < left:
                by_score[earned] = earned, left, visits + (basket,)
    # Earlier purchases win identical ties. If a higher score also leaves
    # at least as much money there is no reason to carry the weaker state.
    result = []
    for key in sorted(by_score, reverse=True):
        row = by_score[key]
        if not result or row[1] > result[-1][1]:
            result.append(row)
    return tuple(result)


@lru_cache(maxsize=256)
def _last(area, percent, stock, fees, minimum):
    thresholds, picks = [], []
    for item in _menu(area, percent, stock, fees, minimum):
        if not picks or (item.points, -item.cost) > (picks[-1].points, -picks[-1].cost):
            thresholds.append(item.needed)
            picks.append(item)
    return thresholds, picks


@lru_cache(maxsize=16384)
def _plan(stops, percent, stock, minimum):
    """Maximize estimated base points, then unspent coins. No future borrowing."""
    last = stops[-1]
    costs, picks = _last(last.area, percent, stock, last.fees, minimum)
    best = (-1, 0, ())
    for points, wallet, visits in _prefix(stops[:-1], percent, stock, minimum):
        cash = wallet + last.income
        basket = picks[bisect_right(costs, cash) - 1]
        total = points + basket.points
        left = cash - basket.cost
        if total > best[0] or total == best[0] and left > best[1]:
            best = total, left, visits + (basket,)
    return best


_STANDARD = (18, 18, 28)
_CHEAP = (18, 18, 18)
_SCARCE = (18, 28, 28)


def plan(stops, percent, favorable=False, minimum=0):
    """Reference and favorable scenarios keep their own explicit assumptions."""
    return _plan(stops, percent, _CHEAP if favorable else _STANDARD, minimum)


@lru_cache(maxsize=16384)
def shelf_points(stops, percent, minimum):
    """Reveal one shelf at a time. These weights are scenarios, not drop rates."""
    here = stops[0]
    cash, fees = here.income, here.fees
    later = stops[1:]

    def value(stock):
        best = 0
        for basket in _menu(here.area, percent, stock, (), 0):
            if basket.cost > cash:
                break
            left = cash - basket.cost
            extra = 0
            if later:
                onward = (later[0]._replace(income=later[0].income + left),) + later[1:]
                extra = shelf_points(onward, percent, minimum)
            if fees and left - fees[0] >= max(minimum, 12 * percent):
                again = Stop(here.area, left - fees[0], fees[1:])
                extra = max(extra, shelf_points((again,) + later, percent, minimum))
            best = max(best, basket.points + extra)
        return best

    if here.area == 4:
        return value(())
    expensive = (28, 28, 38) if here.area == 5 else (28, 28)
    return (value(_CHEAP) + 2 * value(_STANDARD) + 2 * value(_SCARCE) + value(expensive)) / 6
