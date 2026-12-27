"""CN 202612111840 event outcomes for observed choices and unknown map draws.

Independent implementation informed by Flysky701/LimingjieDesktop 6271e88f,
MarginalEval.kt and UnknownEventPool.kt (CC BY-NC-SA 4.0). The game catalogue
defines the buttons, conditions and awards. The equal root weights, the three
equally likely invitation counts and the 1/3 win rate for 1110 are estimates.
A branch never confirms a payment, acquisition or continuing event.
"""
from dataclasses import dataclass


ROLE_CLASSES = ('掩护者', '治疗者', '增幅者', '增益者', '减益者', '妨碍者', '攻击者', '破防者')
ROLE_OPTIONS = dict(zip((11011, 11012, 11021, 11022, 11031, 11032, 11041, 11042), ROLE_CLASSES))
BATTLES = {11051: (True, 200), 11052: (False, 300), 11091: (True, 300), 11092: (False, 450),
           11131: (True, 400), 11132: (False, 600), 11171: (True, 500), 11172: (False, 750)}

# 23161 has a dated, observed net debit. For 33161, deduct the displayed
# stake conservatively until both reward receipts and wallet deltas are known.
PRINCIPAL = {11071: 2000, 11072: 2000, 23161: 2000, 33161: 4000}
# Display order is important: a choice ID is not a button index.
OPTIONS = {
    1101: (11011, 11012), 1102: (11021, 11022), 1103: (11031, 11032), 1104: (11041, 11042),
    1105: (11051, 11052), 1107: (11073, 11072, 11071), 1108: (11082, 11081),
    1109: (11091, 11092), 1110: (11101, 11102, 11103), 1111: (11111, 11112),
    1112: (11121, 11122), 1113: (11131, 11132), 1117: (11171, 11172),
    1314: (13141,), 1315: (13151,), 1316: (13161,),
    2314: (23141,), 2315: (23152, 23151), 2316: (23162, 23161),
    3314: (33141,), 3315: (33152, 33151), 3316: (33162, 33161),
}
# Only for an unrevealed event on a route. A valid observed card always wins.
# CN award receipts also confirm 1105/1109/1113 one area later.
ROOTS = {
    1: (1101, 1102, 1103, 1104, 1105),
    2: (1101, 1102, 1103, 1104, 1105, 1107, 1108, 1109),
    3: (1107, 1108, 1109, 1110, 1111, 1112, 1113),
    4: (1110, 1111, 1112, 1113, 1314, 1315, 1316, 1117),
    5: (1314, 1315, 1316, 1117),
}


CHAIN_DECISIONS = {event: {'continue': (event * 10 + 1,), 'stop': (event * 10 + 2,)}
                   for event in (2315, 3315, 2316, 3316)}
CHAIN_POLICIES = ('auto', 'continue', 'stop')


def preferred(event_id, eligible, overrides, chain_policy):
    """Player order shared by the screen, protocol and projection paths."""
    if overrides:
        choice = overrides.get(str(event_id), overrides.get(event_id))
        if choice in eligible:
            return choice
    for choice in CHAIN_DECISIONS.get(event_id, {}).get(chain_policy, ()):
        if choice in eligible:
            return choice
    return None


@dataclass(frozen=True, slots=True)
class Outcome:
    probability: float = 1.
    gold: int = 0
    units: int = 0
    relics: int = 0
    jun: bool = False
    next_event: int | None = None
    selection: str = ''
    rarity: int | None = None


def prize(gold, guild_id):
    """Guild nine's penalty applies to the award, never to the stake."""
    return gold * 7 // 10 if guild_id == 9 else gold


# An arena success pays this prize plus the battle payout. Risk, revive and
# time are evaluated using the actual party when an event has been revealed.
_OUTCOMES = {
    **{uid: (Outcome(gold=200, units=2, selection=role),) for uid, role in ROLE_OPTIONS.items()},
    **{uid: (Outcome(gold=amount, units=1, relics=int(not normal), selection='battle'),)
       for uid, (normal, amount) in BATTLES.items()},
    11071: (Outcome(.5, relics=1, rarity=2), Outcome(.5, relics=1, rarity=3)),
    11072: (Outcome(.5, units=1, selection='choose_class'), Outcome(.5, units=1, selection='choose_any')),
    11073: (Outcome(.5, 1500), Outcome(.5, 2000)),
    11081: (Outcome(.5, relics=1, rarity=1), Outcome(.5, units=2, selection='random_class')),
    11082: (Outcome(gold=1000),),
    **{uid: (Outcome(1/3, 3000), Outcome(2/3, 1000)) for uid in OPTIONS[1110]},
    11111: (Outcome(gold=2000),),
    11112: (Outcome(relics=1),),
    11121: (Outcome(gold=2000),),
    11122: tuple(Outcome(1/3, units=n, jun=True, selection='random_any') for n in range(2, 5)),
    13141: (Outcome(.5, relics=1, rarity=1, next_event=2314), Outcome(.5, 500)),
    23141: (Outcome(.25, relics=1, rarity=2, next_event=3314), Outcome(.75, 500)),
    33141: (Outcome(.10, relics=1, rarity=3), Outcome(.90, 500)),
    13151: (Outcome(.5, next_event=2315), Outcome(.5, 500)),
    23151: (Outcome(.5, next_event=3315), Outcome(.5, 500)),
    23152: (Outcome(units=2, selection='random_class'),),
    33151: (Outcome(.5, units=2, selection='choose_any'), Outcome(.5, 500)),
    33152: (Outcome(units=2, selection='choose_class'),),
    13161: (Outcome(.5, 2000, next_event=2316), Outcome(.5, 500)),
    23161: (Outcome(.5, 4000, next_event=3316), Outcome(.5, 500)),
    33161: (Outcome(.5, 8000), Outcome(.5, 500)),
    23162: (Outcome(),),
    33162: (Outcome(),),
}


def outcomes(choice_id):
    return _OUTCOMES.get(choice_id, ())
