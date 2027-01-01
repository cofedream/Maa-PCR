"""Public event decision surface. Input authority stays with the Maa executor.

The branch model uses the CN data and the continuation design of
Flysky701/LimingjieDesktop 6271e88f (CC BY-NC-SA 4.0).
"""
from dataclasses import dataclass

from .event_forecast import EventForecast
from .event_outcomes import (BATTLES, CHAIN_DECISIONS, CHAIN_POLICIES, OPTIONS, PRINCIPAL,
                             ROLE_CLASSES, ROLE_OPTIONS, preferred)
from .event_planning import Evaluation, evaluate
from .strategies import MARKS


@dataclass(frozen=True)
class Choice:
    choice_id: int
    slot: int
    rect: tuple[int,int,int,int]
    enabled_confidence: float
    def __post_init__(self):
        if (type(self.choice_id) is not int or type(self.slot) is not int or self.slot<0
                or len(self.rect)!=4 or any(type(v) is not int or v<0 for v in self.rect)
                or self.rect[2]<=0 or self.rect[3]<=0 or not 0<=self.enabled_confidence<=1):
            raise ValueError('invalid_event_button')

@dataclass(frozen=True)
class Decision:
    choice: Choice
    utility: float
    action_safe: bool
    reason: str
    explanation: str = ''
    reaches: float = 0.
    seconds: float = 0.


class Planner:
    def __init__(self, optimizer, *, normal_win_rate=95, extreme_win_rate=70, chain_policy='auto',
                 event_choice_overrides=None, area=None, route_mode='value', locked_focus=None,
                 baseline_last_area=3, baseline_target=4, debuff_pivot_minimum=12,
                 debuff_pivot_tolerance=2, priority=()):
        # Legacy strategy kwargs remain readable. Stack thresholds and focus
        # preferences never create extra score or a cash conversion rate.
        if any(type(v) is not int or not 0 <= v <= 100 for v in (normal_win_rate, extreme_win_rate)):
            raise ValueError('invalid_event_win_rate')
        if type(chain_policy) is not str or chain_policy not in CHAIN_POLICIES:
            raise ValueError('invalid_event_chain_policy')
        try:
            overrides = {int(k): int(v) for k, v in dict(event_choice_overrides or {}).items()}
        except (TypeError, ValueError):
            raise ValueError('invalid_event_choice_overrides') from None
        self.optimizer = optimizer
        self.normal, self.extreme = normal_win_rate, extreme_win_rate
        self.area = area
        self.chain_policy = chain_policy
        self.event_choice_overrides = overrides
        self.route_mode = route_mode

    # Retained for standalone team analysis. It is never on the event click path.
    def margins(self,owned,context):
        from copy import deepcopy
        from functools import lru_cache
        from .roles import Profile
        optimizer=deepcopy(self.optimizer)
        # Each forced candidate is outside the owned pool. No team reappears
        # in another candidate's search, so don't evict reusable battle teams.
        optimizer.cache_teams = False
        # Reuse facts only inside this immutable search; live profiles remain uncached.
        for p in optimizer.profiles.values():
            if isinstance(p,Profile):
                for name in ('f','s','damage','universal','vanguard'):
                    setattr(p,name,lru_cache(maxsize=None)(getattr(p,name)))
        profiles=optimizer.profiles
        pool=tuple(p.id for p in sorted((profiles[x] for x in owned if x in profiles),
                    key=lambda p:(p.rating or 0)+p.damage('PHYSICAL',context.targets)+p.damage('MAGIC',context.targets)+p.f('reliableVanguard')*.5+p.f('physicalDefenseDown')*.3+p.f('magicDefenseDown')*.3,reverse=True)[:12])
        baseline=optimizer.best(pool,context);before=baseline.score if baseline else 0
        values={}
        for uid,p in profiles.items():
            if uid in owned or p.data.get('roleClass') not in ROLE_CLASSES:continue
            forced=optimizer.best(pool+(uid,),context,required=(uid,))
            # Existing size-five candidate teams either keep the baseline or contain uid.
            after=forced.score if forced else 0
            first=max(before,after) if len(pool)>=5 else after
            values[uid]=max(0,first+.35*after-1.35*before)
        return values

    def evaluations(self, ids, owned, *, forecast=None):
        forecast = forecast or EventForecast(area=self.area)
        return evaluate(tuple(ids), forecast, getattr(self.optimizer, 'profiles', {}), frozenset(owned),
                        self.event_choice_overrides, self.chain_policy, self.normal, self.extreme)

    def utilities(self, ids, owned, context, stacks, *, forecast=None):
        """Numeric view for offline comparisons. It cannot authorize a button."""
        return {k: result.score for k, result in self.evaluations(ids, owned, forecast=forecast).items()}

    def decide(self, event_id, choices, owned, context, stacks, *, trusted=False,
               rejected=frozenset(), forecast=None):
        if (event_id not in OPTIONS or not choices or len({c.choice_id for c in choices}) != len(choices)
                or any(c.choice_id not in OPTIONS[event_id] for c in choices)):
            return None
        if set(stacks) - set(MARKS) or any(type(v) is not int or v < 0 for v in stacks.values()):
            raise ValueError('invalid_relic_stacks')
        available = [c for c in choices if c.choice_id not in rejected]
        if not available:
            return None
        forecast = forecast or EventForecast(area=self.area)
        if trusted is not True:
            return Decision(available[0], 0., False, 'event_unstable')
        enabled = [c for c in available if c.enabled_confidence >= .35]
        if not enabled:
            return Decision(available[0], 0., False, 'button_disabled')
        eligible = {c.choice_id: c for c in enabled
                    if PRINCIPAL.get(c.choice_id, 0) <= forecast.spendable}
        if not eligible:
            return Decision(enabled[0], 0., False, 'event_funds_unknown')
        manual = self.event_choice_overrides.get(event_id)
        uid = preferred(event_id, eligible, self.event_choice_overrides, self.chain_policy)
        if uid is not None:
            why = '按玩家指定选项' if manual == uid else '按玩家连续事件策略'
        elif len(eligible) == 1:
            uid = next(iter(eligible))
            why = '仅此选项可用'
        elif self.route_mode in ('stable', 'fast') and all(i in BATTLES for i in eligible):
            # These are explicit user modes; the score mode assesses both opponents.
            ordinary = (self.normal >= self.extreme if self.route_mode == 'stable'
                        else self.normal > 0 or self.extreme == 0)
            uid = next(i for i in eligible if BATTLES[i][0] == ordinary)
            why = '按稳妥路线的胜率设置' if self.route_mode == 'stable' else '按快速路线设置'
        elif all(i in BATTLES for i in eligible) and self.normal > 0:
            # Both victories award a recruit. Before we have a full team the
            # model cannot rate EX, so do not use its generic rate to chase a relic.
            area = forecast.area if forecast.area is not None else self.area
            owned = frozenset(owned)
            units = forecast.state.get('units')
            size = max(len(owned), units if type(units) is int else 0)
            if area == 1 and 0 < size < 5:
                uid = next(i for i in eligible if BATTLES[i][0])
                why = '第一区队伍不足 5 人，优先普通战，获胜后补充角色'
        result = Evaluation(0., 0., 0., '')
        if uid is None:
            rows = self.evaluations(eligible, owned, forecast=forecast)
            from .decision import DecisionPolicy, Decision as Proposal
            proposals = [Proposal(i, row.score, row.win_gain if i in ROLE_OPTIONS else row.clear,
                                  row.seconds, row.reaches, row.fit,
                                  PRINCIPAL.get(i, 0)) for i, row in sorted(rows.items())]
            uid = DecisionPolicy.decide(self.route_mode, proposals, 'event', forecast.spendable).action
            result = rows[uid]
            why = f'{result.source}，预计增益 {result.score:+.0f} 分'
        missing = (uid in ROLE_OPTIONS
                   and any(x not in getattr(self.optimizer, 'profiles', {}) for x in owned))
        return Decision(eligible[uid], result.score, not missing, 'owned_profile_missing' if missing else 'ready',
                        why, result.reaches, result.seconds)
