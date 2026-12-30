"""Per-plan forecasts for *unrevealed* map events.

Flysky701/LimingjieDesktop 6271e88f, UnknownEventPool.kt and MarginalEval.kt
(CC BY-NC-SA 4.0) inform the area lists and equal-root assumption. CN supplies
neither the draw frequencies nor a no-repeat rule. Resolve the entire chain
once, conditional on clearing, without claiming an observation or a payment.
"""
from typing import NamedTuple

from .event_outcomes import BATTLES, OPTIONS, PRINCIPAL, ROOTS, outcomes, preferred, prize
from .route_planning import RELIC_POINTS, ROLE_POINTS


class Draw(NamedTuple):
    units: float = 0
    relics: float = 0
    gold: float = 0
    jun: float = 0  # Probability of the named invitation, excluded from units.


class EventPool:
    """Only the current plan can reuse this strategy and its projected draws."""

    def __init__(self, read, guild, mode):
        self.guild = guild
        self.mode = mode
        self.overrides = dict(read('event_choice_overrides', {}) or {})
        self.chain = read('event_chain_policy', 'auto')
        self.normal = read('normal_win_rate', 95)
        self.extreme = read('extreme_win_rate', 70)
        self._cache = {}

    def choose(self, event, shop, wallet=None):
        """A speculative earlier reward never enables a paid button."""
        def eligible(choice):
            stake = PRINCIPAL.get(choice, 0)
            return not stake or type(wallet) is int and wallet >= stake

        allowed = tuple(c for c in OPTIONS.get(event, ()) if eligible(c))
        if not allowed:
            return None
        pick = preferred(event, allowed, self.overrides, self.chain)
        if pick is not None:
            return pick
        if allowed[0] in BATTLES:
            if self.mode == 'stable':
                normal = self.normal >= self.extreme
            elif self.mode == 'fast':
                normal = self.normal > 0 or self.extreme == 0
            else:
                # Use the player's rates only to choose a fight. This forecast
                # is conditional on clearing, so never discount the win twice.
                normal = self.normal * ROLE_POINTS >= self.extreme * (ROLE_POINTS + RELIC_POINTS)
            return allowed[0 if normal else 1]
        if event == 1108:
            return 11081
        if event == 1111:
            return 11111 if shop else 11112
        if event == 1112:
            return 11122
        # Display order supplies the free choice for 1107, the invitations
        # for food, and the stop button for both paid slot continuations.
        return allowed[0]

    def _draw(self, area, shop, normal, extreme, wallet):
        roots = ROOTS.get(area, ())
        if not roots or self.guild not in range(1, 11):
            return Draw()
        units = relics = gold = jun = 0.

        def walk(event, weight, balance):
            nonlocal units, relics, gold, jun
            choice = self.choose(event, shop, balance)
            battle = BATTLES.get(choice)
            battle_gold = 0
            if battle:
                ordinary = battle[0]
                if (self.normal if ordinary else self.extreme) <= 0:
                    return
                # This is an arena payout, never another map victory or EX.
                battle_gold = normal if ordinary else extreme
            for result in outcomes(choice):
                p = weight * result.probability
                units += p * result.units
                relics += p * result.relics
                jun += p * result.jun
                gold += p * (prize(result.gold, self.guild) + battle_gold - PRINCIPAL.get(choice, 0))
                if result.next_event is not None:
                    # The original verified balance, less stakes already paid,
                    # remains a lower bound on this node. A projected jackpot
                    # can never prove the next button affordable.
                    remaining = balance - PRINCIPAL.get(choice, 0) if type(balance) is int else None
                    walk(result.next_event, p, remaining)

        for root in roots:
            walk(root, 1., wallet)
        n = len(roots)
        return Draw(units / n, relics / n, gold / n, jun / n)

    def draw(self, area, shop, normal, extreme, wallet=None):
        # 1107 or the first slot continuation requires 2,000. Taking both
        # continuations from the same original wallet requires 6,000.
        funds = wallet if type(wallet) is int else 0
        key = area, shop, normal, extreme, funds >= PRINCIPAL[11071], funds >= PRINCIPAL[23161] + PRINCIPAL[33161]
        cached = self._cache.get(key)
        if cached is None:
            cached = self._cache[key] = self._draw(area, shop, normal, extreme, wallet)
        return cached
