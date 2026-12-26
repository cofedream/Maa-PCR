"""Ported opening and event helpers (upstream CC BY-NC-SA 4.0) and free rewards.

Only recognized identities enter decisions. Selection and purchase confirmation
remain the responsibility of the Maa adapter, using a new frame after input.
"""
from dataclasses import dataclass

# Every departure guild's opening trio, shared by MaaOpening.invite() and the
# legacy opening helpers below.  Guilds 1..5 keep the picks sampled before the
# 2026-11-13 game update; 6..10 come from the upstream 2026-11-13 commit
# a9ac22e67d3b6dc4ff4a90cd1d40089bdaef90a6 ("新增5个公会与开局角色配置",
# SatenRuiko10032/limingjie-assistant sync/10087-batches) and are recorded in
# LABYRINTH_GUILD_ROSTERS.md and LABYRINTH_UPSTREAM_PARITY.md.  A slot may hold
# priority candidates; ids never repeat across slots.
UPSTREAM_OPENING_SLOTS = {
 1: (('1075',),('1351',),('1059',)),
 2: (('1089',),('1088',),('1003','1801','1225')),
 3: (('1025',),('1308',),('1145',)),
 4: (('1242',),('1339',),('1136','1115','1236','1238')),
 5: (('1091',),('1171',),('1011',)),
 6: (('1348',),('1344',),('1054','1116')),
 7: (('1082',),('1117',),('1138',)),
 8: (('1038',),('1026',),('1128',)),
 9: (('1079',),('1168',),('1251',)),
 10: (('1056',),('1299',),('1051',))}
OPENING = UPSTREAM_OPENING_SLOTS  # historical name used by ported tests
GRANTED = {5: ('1068',)}
MARKS = ('加速','会心','守备','强化','弱体')
ALIASES = {'暴击':'会心','削弱':'弱体','崩弱':'弱体'}

def opening_roster(guild_id,available):
    if guild_id not in UPSTREAM_OPENING_SLOTS: raise ValueError('invalid_guild')
    result=tuple(next((c for c in slot if c in available),None) for slot in UPSTREAM_OPENING_SLOTS[guild_id])
    if None in result: return None
    if len(set(result)) != 3: raise ValueError('duplicate_opening_role')
    return result

def next_opening_role(guild_id,available,selected):
    if guild_id not in UPSTREAM_OPENING_SLOTS: raise ValueError('invalid_guild')
    for slot in UPSTREAM_OPENING_SLOTS[guild_id]:
        if not set(slot)&set(selected):
            candidate=next((c for c in slot if c in available and c not in selected),None)
            if candidate: return candidate
    return None

@dataclass(frozen=True)
class Relic:
    relic_id: str
    mark: str
    bonus: int
    recognized: bool = True
    def __post_init__(self):
        if not self.relic_id or type(self.bonus) is not int or self.bonus<=0 or type(self.recognized) is not bool:
            raise ValueError('invalid_relic')
        object.__setattr__(self,'mark',ALIASES.get(self.mark,self.mark))


def relic_focus(stacks,*,locked_focus=None,priority=(),debuff_pivot_minimum=12,debuff_pivot_tolerance=2):
    stacks={m:stacks.get(m,0) for m in MARKS}
    unfinished=[m for m in MARKS if stacks[m]<15]
    highest=max(unfinished,key=lambda m:stacks[m],default=None)
    pivot=stacks['弱体']>=debuff_pivot_minimum and (highest is None or stacks['弱体']+debuff_pivot_tolerance>=stacks[highest])
    retained=locked_focus if locked_focus in unfinished else None
    preferred=next((m for m in priority if m in unfinished),None)
    return ('弱体' if pivot else retained or preferred or highest or '弱体'),pivot


def choose_relic(offers, *, priority=()):
    """Rank free cards by catalog tier, then effective gain and player preference.

    A visible three-star card is a proven maximum even if another card's
    tier was unreadable. Otherwise do not silently favor a lower-tier card.
    """
    if len(set(priority)) != len(priority) or set(priority) - set(MARKS):
        raise ValueError('invalid_relic_priority')
    weights = {mark: len(priority) - index for index, mark in enumerate(priority)}
    best = key = None
    unknown = False
    for offer in offers:
        tier = offer.rarity
        if tier is None:
            unknown = True
            continue
        if (type(tier) is not int or not 1 <= tier <= 3 or offer.mark not in MARKS
                or type(offer.current) is not int or offer.current < 0
                or type(offer.bonus) is not int or offer.bonus <= 0):
            return None
        useful = min(offer.bonus, max(0, 15 - offer.current))
        rank = (tier, useful, weights.get(offer.mark, 0))
        if key is None or rank > key:
            best, key = offer, rank
    if unknown and (key is None or key[0] < 3):
        return None
    return best
