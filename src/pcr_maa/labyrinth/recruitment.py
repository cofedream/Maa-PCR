"""Value only the characters obtainable from the displayed imprint or guild choice."""
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, replace
from functools import lru_cache
from math import comb
from pathlib import Path
import sqlite3
from time import monotonic

from .event_outcomes import ROLE_CLASSES
from .route_planning import BOSS, EX, RATES, WIN_POINTS

ELEMENTS = ('火', '水', '风', '光', '暗')
_ATTRIBUTES = dict(zip(('FIRE', 'WATER', 'WIND', 'LIGHT', 'DARK'), ELEMENTS))
_CLASSES = ('攻击者', '破防者', '增益者', '减益者', '增幅者', '治疗者', '掩护者', '妨碍者')


@lru_cache(maxsize=2)
def _cn_units(path, version, digest):
    # The version and digest pin the active per-run database snapshot.
    with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        return tuple(db.execute(
            'SELECT n.unit_id, r.unit_role_id, t.talent_id FROM labyrinth_npc_unit_data n '
            'JOIN unit_role_data r USING (unit_id) JOIN unit_talent t USING (unit_id)'))


def _members(profiles, forecast):
    from ..database import DATABASE_SNAPSHOT
    models = forecast.battle.get('models') if forecast else None
    units = getattr(getattr(models, 'catalog', None), 'rows', {}).get('units', {})
    rows = [(uid, row.get('role_id'), row.get('talent_id')) for uid, row in units.items()]
    db = DATABASE_SNAPSHOT.get()
    if not rows and db and db.path:
        try:
            rows = _cn_units(db.path, db.version, db.sha256)
        except (sqlite3.Error, OSError):
            rows = ()
    if rows:
        for uid, role, talent in rows:
            key = str(int(uid) // 100)
            if key in profiles and role in range(1, 9) and talent in range(1, 6):
                yield key, _CLASSES[role - 1], ELEMENTS[talent - 1]
        return
    for key, profile in profiles.items():
        data = getattr(profile, 'data', {})
        role = data.get('roleClass')
        if role in ROLE_CLASSES:
            yield key, role, _ATTRIBUTES.get(data.get('attribute'))


def draws(size, collected, count):
    """Conservative distribution, owned members can be drawn, within-draw cards differ."""
    count = min(size, count)
    total = comb(size, count)
    missing = size - collected
    return {n: comb(missing, n) * comb(collected, count - n) / total
            for n in range(max(0, count - collected), min(count, missing) + 1)}


@dataclass(frozen=True, slots=True)
class Gain:
    added: float
    no_duplicates: int
    fit: float
    win: float = 0.
    seconds: float = 0.
    points: float = 0.
    modeled: bool = False

    def describe(self):
        text = f'预计新增 {self.added:.2f} 人，排除已持有角色时最多 {self.no_duplicates} 人'
        if self.modeled:
            text += f'，R3 样本胜率变化 {self.win:+.1%}，预计节省 {self.seconds:.1f} 秒'
        return text


class Roster:
    def __init__(self, profiles, owned, forecast=None):
        self.profiles, self.owned = profiles, frozenset(owned)
        self.groups, self.elements, self.roles = defaultdict(set), defaultdict(set), {}
        for uid, role, element in _members(profiles, forecast):
            self.groups[role].add(uid)
            if element:
                self.elements[element].add(uid)
            self.roles[uid] = role
        self.everyone = set(self.roles)

    def additions(self, branch):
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
            return {count: 1.}
        dist = {}
        for pool in pools:
            if mode.startswith('choose_'):
                draw = {min(count, len(pool - owned)): 1.}
            else:
                draw = draws(len(pool), len(owned & pool), count)
            for n, mass in draw.items():
                dist[n] = dist.get(n, 0.) + mass / len(pools)
        return dist

    def _representative(self, new):
        ordered = sorted(new, key=lambda key: (getattr(self.profiles[key], 'rating', 0) or 0, key))
        return ordered[len(ordered) // 2]

    def compare(self, pools, forecast):
        """Compare all pools on the same evidence. Never credit a draw to inventory."""
        if not pools or not all(pool for pool, _ in pools.values()):
            return {}
        present = {self.roles.get(key) for key in self.owned}
        representatives, rows = {}, {}
        for label, (pool, count) in pools.items():
            new = pool - self.owned
            added = min(count, len(pool)) * len(new) / len(pool)
            fit = sum(self.roles[key] not in present for key in new) / len(pool)
            rows[label] = Gain(added, min(count, len(new)), fit)
            if new:
                representatives[label] = self._representative(new)
        if not representatives or not forecast or not forecast.battle.get('models'):
            return rows
        gains = getattr(forecast, 'recruit_gains', {})
        if not all(key in gains for key in representatives.values()):
            gains = _battle_gains(forecast, tuple(sorted(self.owned)), tuple(representatives.values()))
        for label, key in representatives.items():
            if key in gains:
                row = rows[label]
                win, seconds, points = gains[key]
                # One sampled reinforcement, weighted by the chance of any new member.
                pool, count = pools[label]
                p = 1 - draws(len(pool), len(pool & self.owned), count).get(0, 0.)
                rows[label] = Gain(row.added, row.no_duplicates, row.fit, p*win, p*seconds, p*points, True)
        return rows


def prepare_recruits(profiles, forecast, link):
    """Only sample the pool representatives. Quantities come from the actual cards."""
    from .event_outcomes import ROLE_OPTIONS
    owned = tuple(sorted(forecast.battle['owned']))
    roster = Roster(profiles, owned, forecast)
    pools = roster.elements.values() if link else (roster.groups[r] for r in ROLE_OPTIONS.values())
    keys = {roster._representative(pool - roster.owned) for pool in pools if pool - roster.owned}
    return _battle_gains(forecast, owned, tuple(sorted(keys))) if keys else {}


def _battle_gains(forecast, owned, candidates):
    from .battle_search import Unavailable
    from .role_planning import _compare, _exam, _wallet_cases

    cases = _wallet_cases(forecast)
    first = _exam(forecast, owned)
    if not cases or first is None:
        return {}
    nodes = [first]
    # Hidden EX identifiers are the norm on CN. Add an area median as a
    # sensitivity check, never as the enemy for a real battle.
    upcoming = next((n for n in forecast.route.nodes[forecast.offset:] if n.block_type in (EX, BOSS)), first)
    if upcoming.block_type == EX and not upcoming.quest_id:
        from .event_battle import _quest_sample
        quests = forecast.battle['models'].catalog.rows['quests']
        samples = _quest_sample(quests, upcoming.area, 2, None)
        if samples:
            nodes = [replace(upcoming, quest_id=samples[len(samples)//2][0]['quest_id'])]
    if nodes[0].block_type == EX and nodes[0].area <= 3:
        boss = next((n for n in forecast.route.nodes[forecast.offset:] if n.area == 3
                     and n.block_type == BOSS and n.quest_id), None)
        if boss:
            nodes.append(boss)
    data = forecast.battle
    models = data['models']
    deadline = monotonic() + .28

    def sample():
        facts = dict(difficulty=forecast.difficulty, relic_ids=tuple(data['relic_ids']),
                     stacks=dict(data['stacks']), revive_available=data['revive_available'])
        gains = {}
        for node in nodes:
            samples = _compare(models, node, facts, owned, candidates, cases, deadline)
            for key in candidates:
                win, seconds = min((after[key][0] - before[0], after[key][1] - before[1])
                                   for before, after in samples)
                points = win * WIN_POINTS[node.block_type] * RATES[forecast.difficulty - 1] / 100
                # The same recruit cannot collect two simultaneous win bonuses.
                gains[key] = max(gains.get(key, (0., 0., 0.)), (win, seconds, points))
        return gains
    try:
        return models.run_bounded(sample, deadline)
    except (Unavailable, KeyError, ValueError, TypeError, OverflowError):
        return {}
