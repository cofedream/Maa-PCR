"""Bounded, read-only event planning for a revealed CN event.

See Flysky701/LimingjieDesktop 6271e88f, MarginalEval.kt and
OfficialRouteSolver.kt. This version prices the suffix with Maa-PCR's own
area rules. Battle failure earns no incremental collection or store return.
"""
from dataclasses import dataclass, replace
from functools import lru_cache
from math import comb
from time import monotonic

from .event_battle import estimate_event_battles
from .event_forecast import Continuation, EventForecast
from .event_outcomes import BATTLES, OPTIONS, PRINCIPAL, ROLE_CLASSES, outcomes, preferred, prize
from .route_planning import RATES, RELIC_POINTS, ROLE_POINTS
from .score_economy import battle_payout

MAX_STATES = 20_000
BUDGET_SECONDS = 1.5


@dataclass(frozen=True, slots=True)
class Evaluation:
    score: float
    reaches: float
    seconds: float
    source: str
    clear: float = 1.

    def rank(self, uid):
        return (-round(self.score, 8), -round(self.reaches, 8), round(self.seconds, 8), uid)


@dataclass(frozen=True, slots=True)
class _State:
    gold: int | None
    jun: bool
    floor: int = 0
    units: int = 0
    relics: int = 0


class _BudgetExceeded(Exception):
    pass


def _draws(size, collected, count):
    """Distribution of new recruits in a draw without replacement."""
    count = min(size, count)
    total = comb(size, count)
    missing = size - collected
    return {n: comb(missing, n) * comb(collected, count - n) / total
            for n in range(max(0, count - collected), min(count, missing) + 1)}


class _Roster:
    def __init__(self, profiles, owned):
        self.owned = frozenset(owned)
        self.groups = {}
        for uid, profile in profiles.items():
            role = getattr(profile, 'data', {}).get('roleClass')
            if role in ROLE_CLASSES:
                self.groups.setdefault(role, set()).add(uid)
        self.everyone = set().union(*self.groups.values())

    def additions(self, branch):
        """Use the actual class pool, including existing recruits, for random rolls."""
        count, mode = branch.units, branch.selection
        if not count or mode == 'battle':
            return {count: 1.}
        owned = self.owned | {'1047'} if branch.jun else self.owned
        if mode in ROLE_CLASSES:
            pools = [self.groups.get(mode, set())]
        elif mode in ('choose_class', 'random_class'):
            pools = list(self.groups.values())
        else:
            pools = [self.everyone]
        pools = [p for p in pools if p]
        if not pools:
            # No catalogue evidence is available to distinguish these options.
            return {count: 1.}
        dist = {}
        for pool in pools:
            if mode.startswith('choose_'):
                draw = {min(count, len(pool - owned)): 1.}
            else:
                draw = _draws(len(pool), len(owned & pool), count)
            for n, mass in draw.items():
                dist[n] = dist.get(n, 0.) + mass / len(pools)
        return dist


@lru_cache(maxsize=1)
def _regular_relics():
    import json
    from .roles import DATA
    rows = json.loads((DATA / 'labyrinth-relics.json').read_text(encoding='utf-8'))['relics']
    return {rarity: frozenset(r['id'] for r in rows if 10_000 <= r['id'] < 40_000
                              and rarity in (None, r['rarity'])) for rarity in (None, 1, 2, 3)}


def _relic_gain(branch, known):
    # A random relic has no known identity. Do not simulate a particular
    # mark, focus, discount or a guaranteed duplicate. An exhausted pool
    # cannot add a new collectible.
    if not branch.relics or not known:
        return branch.relics
    pool = _regular_relics()[branch.rarity]
    return branch.relics if not pool or pool - known else 0


def _risk_note(risk):
    if risk.source == 'settings':
        return '按设置胜率估算（模型超时）' if 'timeout' in risk.reason else '按设置胜率估算（模型或资料不足）'
    squad = '候选队' if 'candidate' in risk.source else '当前队'
    enemies = '同区敌人样本' if 'pool' in risk.source else '已知敌人'
    return f'模型比较{squad}与{enemies}'


class _Evaluator:
    def __init__(self, forecast, profiles, owned, overrides, chain, risks, deadline):
        self.f = forecast
        self.overrides, self.chain, self.risks = overrides, chain, risks
        self.roster = _Roster(profiles, owned)
        self.known_relics = frozenset(forecast.state.get('owned_relic_ids') or ())
        self.deadline, self.visited = deadline, 0
        self.guild = forecast.state.get('guild_id')
        self.enhancements = forecast.state.get('enhance_node_ids') or ()
        self.remaining = Continuation(forecast)
        self.start = _State(forecast.wallet, self.remaining.jun, forecast.spendable)
        self.note = ('按后续路线和商店估算' if self.remaining.full else
                     '只计已知后续商店和收集' if self.remaining.shops else '无完整后续路线，只计收集收益')
        if forecast.wallet is None:
            self.note += '，余额未确认，不预支金币'

    def check(self):
        self.visited += 1
        if self.visited > MAX_STATES or monotonic() >= self.deadline:
            raise _BudgetExceeded

    def _leaf(self, state):
        self.check()
        points = self.remaining.score(state.gold, state.units, state.relics, state.jun)
        hits = float(bool(self.remaining.full and self.f.target and points >= self.f.target))
        return Evaluation(points - self.remaining.baseline, hits, 0., self.note)

    def _continue(self, state, event, visiting):
        if not event:
            return self._leaf(state)
        if event in visiting:
            raise _BudgetExceeded
        options = [uid for uid in OPTIONS[event] if PRINCIPAL.get(uid, 0) <= state.floor]
        forced = preferred(event, options, self.overrides, self.chain)
        if forced is not None:
            return self.option(state, forced, visiting | {event})
        # Subsequent options depend on the branch that was actually drawn.
        candidates = [(uid, self.option(state, uid, visiting | {event})) for uid in options]
        return min(candidates, key=lambda v: v[1].rank(v[0]))[1] if candidates else self._leaf(state)

    def option(self, state, uid, visiting):
        self.check()
        risk = self.risks.get(uid)
        survival, elapsed, payout, note = 1., 0., 0, self.note
        if risk is not None:
            probability = risk.win_probability
            retry = (1. - probability) if self.f.battle.get('revive_available') is True else 0.
            survival = probability * (1 + retry)
            won = 45. if risk.win_seconds is None else min(90., max(0., risk.win_seconds))
            elapsed = (probability * won + (1 - probability) * 90) * (1 + retry)
            normal = BATTLES[uid][0]
            payout = battle_payout(int(90 - won), self.guild, self.enhancements, fixed=0 if normal else 300)
            note = f'{_risk_note(risk)}，单次胜率 {probability:.0%}'
        elif uid // 10 in (1314, 2314, 3314, 1315, 2315, 3315, 1316, 2316, 3316) and uid % 10 == 1:
            elapsed = 1.  # One more step of the displayed multi-stage game.
        gain = reaches = time = 0.
        for branch in outcomes(uid):
            delta = prize(branch.gold, self.guild) + payout - PRINCIPAL.get(uid, 0)
            wallet = None if state.gold is None else state.gold + delta
            # Do not spend a projected prize again in the same chain.
            floor = max(0, state.floor - PRINCIPAL.get(uid, 0))
            for count, chance in self.roster.additions(branch).items():
                p = branch.probability * chance
                after = _State(wallet, state.jun or branch.jun, floor,
                               state.units + count + int(branch.jun and not state.jun),
                               state.relics + _relic_gain(branch, self.known_relics))
                result = self._continue(after, branch.next_event, visiting)
                gain += p * result.score
                reaches += p * result.reaches
                time += p * result.seconds
        # Compare incremental earnings. Already collected score is never
        # risked again here. A failed fight grants no invented success loot.
        return Evaluation(gain * survival, reaches * survival, elapsed + time * survival, note, survival)


def _fallback(ids, note, normal, extreme, forecast):
    """Avoid speculative stakes when no suffix can be priced in time."""
    results = {}
    rate = RATES[forecast.difficulty - 1]
    missing = forecast.state.get('jun_owned') is not True
    prefer_free = any(uid not in PRINCIPAL for uid in ids)
    if prefer_free and any(uid in PRINCIPAL for uid in ids):
        note += '，优先免费选项'
    for uid in ids:
        points = sum(b.probability * ((b.units + int(b.jun and missing)) * ROLE_POINTS
                                       + b.relics * RELIC_POINTS) * rate / 100 for b in outcomes(uid))
        p = (normal if BATTLES[uid][0] else extreme) / 100 if uid in BATTLES else 1.
        # The player policy has already been applied. Do not automatically
        # choose a paid option when its opportunity cost could not be checked.
        safe = 0. if uid in PRINCIPAL and prefer_free else points * p
        results[uid] = Evaluation(safe, 0., float(uid in PRINCIPAL), note, p)
    return results


def evaluate(ids, forecast, profiles, owned, overrides, chain, normal, extreme):
    """Evaluate a complete eligible set or fall back for the whole set."""
    deadline = monotonic() + BUDGET_SECONDS
    if '1047' in owned and not forecast.state.get('jun_owned'):
        forecast = replace(forecast, state=dict(forecast.state, jun_owned=True))
    try:
        risks = {}
        if any(uid in BATTLES for uid in ids):
            inputs = dict(forecast.battle)
            inputs.setdefault('area', forecast.area)
            inputs.setdefault('difficulty', forecast.difficulty)
            inputs.setdefault('owned', tuple(sorted(owned)))
            risks = estimate_event_battles(ids, normal_win_rate=normal, extreme_win_rate=extreme,
                                           deadline=deadline, **inputs)
        evaluator = _Evaluator(forecast, profiles, owned, overrides, chain, risks, deadline)
        result = {uid: evaluator.option(evaluator.start, uid, {uid // 10}) for uid in ids}
        evaluator.check()
        return result
    except _BudgetExceeded:
        return _fallback(ids, '事件推演超时，按直接收集收益比较', normal, extreme, forecast)
    except (KeyError, ValueError, OSError, OverflowError):
        return _fallback(ids, '路线或资源资料不完整，按直接收集收益比较', normal, extreme, forecast)
