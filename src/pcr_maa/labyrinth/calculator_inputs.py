"""Construct PCRCalculator labyrinth battles from the current CN database and login."""
from contextlib import closing
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
from pathlib import Path
import sqlite3

from ..clan_calculator_inputs import _equipment, _unique_levels
from ..clan_calculator_training import team_training
from ..guide_snapshot import normalize
from .battle_difficulty import boss_matches


@dataclass
class Training:
    version: str
    units: dict
    progress: dict
    notes: tuple
    love: dict = field(default_factory=dict)
    gear: tuple = ()

    @classmethod
    def capture(cls, load, account_id, database, version):
        if not database or not database.path or database.version != version:
            raise ValueError('database_version_mismatch')
        # normalize verifies the authenticated owner and discards all credentials.
        data = json.loads(load.json(by_alias=True)) if hasattr(load, 'json') else load
        profile = normalize(data, account_id, version)
        progress, notes = team_training(database.path, profile['account'])
        love = {row['chara_id']*100+1: row['love_level'] for row in data.get('user_chara_info') or ()
                if type(row.get('chara_id')) is int and type(row.get('love_level')) is int
                and 0 <= row['love_level'] <= 12}
        if not love:
            notes.append('缺少好感资料，未计剧情加成')
        inventory = {}
        for item in data.get('user_ex_equip') or ():
            serial, eid = item.get('serial_id'), item.get('ex_equipment_id')
            if (type(serial) is int and serial > 0 and type(eid) is int and eid > 0
                    and not item.get('is_alces_pending')):
                inventory[serial] = eid
        return cls(version, {unit['unit_id']: unit for unit in profile['units']}, progress, tuple(notes),
                   love, tuple(sorted(inventory.values())))


def _bonuses(path, training):
    # Only send the stories linked to each participating character. Different
    # costumes share their story bonuses but have separate love levels.
    stories = defaultdict(dict)
    slots, equipment = {}, {}
    with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        if training.love:
            columns = ','.join(f'chara_id_{i}' for i in range(1, 21))
            for owner, *linked in db.execute(f'SELECT DISTINCT story_id/1000,{columns} FROM chara_story_status'):
                uid = owner*100+1
                if uid in training.love:
                    for chara in linked:
                        if chara:
                            stories[chara*100+1][str(uid)] = training.love[uid]
        if training.gear:
            slots = {uid: (element, (one, two, three)) for uid, element, one, two, three in db.execute(
                'SELECT unit_id, talent_id, slot_category_1, slot_category_2, slot_category_3 '
                'FROM unit_ex_equipment_slot JOIN unit_talent USING(unit_id)')}
            stock = Counter(training.gear)
            equipment = {eid: (category, element, stock[eid]) for eid, category, element in db.execute(
                'SELECT ex_equipment_id, category, talent_id FROM ex_equipment_data '
                'WHERE rarity=5 AND restriction_id=0 AND clan_battle_equip_flag=0') if stock[eid]}
    return stories, slots, equipment


def _npc_units(path):
    # The older unit_unique_equip table omits second unique equipment.
    with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        unique = set(db.execute('SELECT unit_id,equip_slot FROM unit_unique_equipment WHERE equip_id>0'))
        rows = db.execute('''SELECT unit_id, unit_level, promotion_level, rarity,
            unique_equipment_level_1, unique_equipment_level_2,
            equipment_slot_1, equipment_slot_2, equipment_slot_3,
            equipment_slot_4, equipment_slot_5, equipment_slot_6
            FROM labyrinth_npc_unit_data JOIN labyrinth_npc_unit_enhance_data USING(enhance_id)''')
        return {uid: dict(unitId=uid, level=level, rank=rank, rarity=rarity,
                          uniqueEqLv=first if (uid, 1) in unique else 0,
                          uniqueEq2Lv=second if (uid, 2) in unique else -1,
                          skillLevel=[level]*4, equipLevel=[0 if e else -1 for e in equipment])
                for uid, level, rank, rarity, first, second, *equipment in rows}


def _unit(db_path, uid, owned, npc):
    if owned is None:
        if npc is None:
            raise ValueError('missing_character_data')
        return npc, 'borrowed'
    level, rank = owned['level'], owned['rank']
    if not level or not rank:
        raise ValueError('incomplete_training')
    if npc and (level < npc['level'] or rank < npc['rank']):
        return npc, 'borrowed'
    gaps = set()
    first, second = _unique_levels(owned, uid, gaps)
    if gaps:
        # Omission of an inapplicable slot is normal. Never infer that an
        # applicable missing slot means either equipped or unequipped.
        slots = {e['slot'] for e in owned['unique_equipment'] if not e['is_equipped']
                 or e.get('level') is not None}
        if not npc or (npc['uniqueEqLv'] and 1 not in slots) or (npc['uniqueEq2Lv'] >= 0 and 2 not in slots):
            raise ValueError('unknown_unique_equipment')
    if npc and (first < npc['uniqueEqLv'] or second < npc['uniqueEq2Lv']):
        return npc, 'borrowed'
    skills = [owned['skills'].get(k) for k in ('ub', 's1', 's2', 'ex')]
    if not owned['battle_rarity'] or None in skills:
        raise ValueError('incomplete_training')
    gaps.clear()
    equipment = _equipment(db_path, owned, uid, rank, gaps)
    if gaps:
        raise ValueError('incomplete_equipment')
    return dict(unitId=uid, level=level, rank=rank, rarity=owned['battle_rarity'], skillLevel=skills,
                equipLevel=equipment, uniqueEqLv=first, uniqueEq2Lv=second), 'owned'


class Inputs:
    """Bound to one login. No mutable server response, session or account ID is retained."""
    def __init__(self, database, training):
        if database.version != training.version:
            raise ValueError('database_version_mismatch')
        self.training = training
        self.npc = _npc_units(database.path)
        self.stories, self.slots, self.equipment = _bonuses(database.path, training)
        self.path = database.path
        self.players = {}

    def player(self, uid):
        if uid in self.players:
            return self.players[uid]
        unit, source = _unit(self.path, uid, self.training.units.get(uid), self.npc.get(uid))
        self.players[uid] = dict(unit, exEquip=[0]*3, exEquipLevel=[0]*3, exEquipSubs={},
                                 playLoveDic=self.stories.get(uid, {})), source
        return self.players[uid]

    def lineup(self, team, equip):
        players = [self.player(uid)[0] for uid in team]
        if not equip or not self.equipment:
            return players
        # Estimate auto-equip only for owned units. The same physical item
        # cannot benefit two units in a party. A matching element has priority.
        remaining = {eid: n for eid, (_, _, n) in self.equipment.items()}
        output = []
        for player in players:
            uid = player['unitId']
            if uid not in self.slots or self.player(uid)[1] == 'borrowed':
                output.append(player)
                continue
            element, categories = self.slots[uid]
            chosen = []
            for category in categories:
                legal = (eid for eid, (kind, talent, _) in self.equipment.items()
                         if remaining[eid] and kind == category and talent in (0, element))
                eid = min(legal, key=lambda key: (self.equipment[key][1] != element, key), default=0)
                chosen.append(eid)
                if eid:
                    remaining[eid] -= 1
            # Five-star gear has no enhancement levels. -1 disables an unknown
            # substat; 0 would be interpreted as an actual first-tier bonus.
            output.append(dict(player, exEquip=chosen, exEquipSubs={str(i): [-1]*8
                                                                    for i, eid in enumerate(chosen) if eid}))
        return output

    def battle(self, quest, context, team, enhancements, seed, *, equip=False):
        roster = context['owned_unit_ids']
        relics = context['relic_ids']
        if context['db_version'] != self.training.version:
            raise ValueError('database_version_mismatch')
        if (quest['quest_id'] != context['quest_id'] or quest['area'] != context['area']
                or not quest['enemy_ids'] or quest['quest_type'] == 3 and not boss_matches(quest, context['difficulty'])):
            raise ValueError('quest_context_mismatch')
        if not 1 <= len(team) <= 5 or len(set(team)) != len(team) or not set(team) <= set(roster):
            raise ValueError('invalid_roster_or_team')
        if enhancements is None:
            raise ValueError('unknown_enhancements')
        return dict(PlayerList=self.lineup(team, equip), GuildEnemyList=quest['enemy_ids'],
                    WaveGroupId=quest['wave_group_id'], LabyrinthQuestId=quest['quest_id'],
                    LabyrinthDifficulty=context['difficulty'], LabyrinthEnhancedNodeIds=list(enhancements),
                    LabyrinthRelicIds=relics, LabyrinthOwnedUnitIds=roster, LabyrinthAlphaRupee=context['alpha_rupee'],
                    IsGuildBattle=True, ToMaxUnitAttr=False, BattleTime=quest['limit_time'],
                    IsAutoMode=True, IsSetMode=True, SetToggles=[True]*5, IsSkipping=True,
                    CalcStats=1, NeedOnceResult=True, **self.training.progress,
                    Settings=dict(UseFixedRandomSeed=True, RandomSeed=seed, randomSpecialDatas=[]))
