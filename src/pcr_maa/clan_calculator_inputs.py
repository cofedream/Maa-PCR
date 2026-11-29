"""Translate one owned clan guide to the PCRCalculator v2.11.0 battle API."""
from .clan_calculator_master import equipment_slots
from .clan_calculator_training import team_training


def _number(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{label}缺失或无效')
    return value


def _equipment(db, unit, uid, rank, gaps):
    available = equipment_slots(db, uid, rank)
    levels = unit.get('equip_levels')
    count = unit.get('equipment_count')
    if count is not None:
        _number(count, 0, sum(available), f'{uid} 的装备件数')
    if levels is not None:
        if type(levels) is not list or len(levels) != 6:
            raise ValueError(f'{uid} 的装备槽资料无效')
        if any(not open_slot and level != -1 for open_slot, level in zip(available, levels)):
            raise ValueError(f'{uid} 的装备槽与本期主库不符')
        if count is not None and sum(level != -1 for level in levels) != count:
            raise ValueError(f'{uid} 的装备槽与穿戴件数不符')
        if None in levels:
            gaps.add('未知装备强化按 0 级')
        return [0 if level is None else _number(level, -1, 5, f'{uid} 的装备强化') for level in levels]
    if count == 0:
        return [-1] * 6
    if count == sum(available):
        gaps.add('未知装备强化按 0 级')
        return [0 if slot else -1 for slot in available]
    gaps.add('穿戴槽位未知的角色未计入本阶装备')
    return [-1] * 6


def _unique_levels(unit, uid, gaps):
    result = [0, -1]
    seen = set()
    for row in unit.get('unique_equipment') or []:
        slot = _number(row.get('slot'), 1, 2, f'{uid} 的专武槽')
        if slot in seen or type(row.get('is_equipped')) is not bool:
            raise ValueError(f'{uid} 的专武记录无效')
        seen.add(slot)
        if row['is_equipped']:
            if row.get('level') is None:
                gaps.add('未知专武未计入')
            else:
                result[slot - 1] = _number(row['level'], 0, 100_000, f'{uid} 的专武等级')
    if len(seen) < 2:
        gaps.add('未知专武未计入')
    return result


def _clan_ex(unit, db, uid, gaps):
    items, levels = [0, 0, 0], [0, 0, 0]
    slots = set()
    for row in unit.get('clan_ex_equipment') or []:
        slot = _number(row.get('slot'), 1, 3, f'{uid} 的公会战 EX 装备槽')
        if slot in slots or type(row.get('is_equipped')) is not bool:
            raise ValueError(f'{uid} 的公会战 EX 槽位记录无效')
        slots.add(slot)
        if not row['is_equipped']:
            continue
        item = _number(row.get('equipment_id'), 1, 2**31 - 1, f'{uid} 的公会战 EX 装备编号')
        meta = db.execute(
            'SELECT e.rarity, g.group_id FROM ex_equipment_data e LEFT JOIN ex_equipment_sub_status_group g '
            'ON g.ex_equipment_id=e.ex_equipment_id WHERE e.ex_equipment_id=? AND e.clan_battle_equip_flag=1',
            (item,)).fetchone()
        if meta is None:
            raise ValueError(f'{uid} 的公会战 EX 装备与国服主库不符')
        items[slot - 1] = item
        if meta[1] is not None:
            # On this engine an absent substatus array can zero the entire unit's stats.
            raise ValueError(f'{uid} 的公会战 EX 装备需要随机附加词条，请先用游戏内模拟核对')
        if row.get('enhancement_pt') is None or row.get('rank') is None:
            gaps.add('未知公会战 EX 强化按 0 级')
            continue
        points = _number(row['enhancement_pt'], 0, 100_000_000, '公会战 EX 强化点数')
        rank = _number(row['rank'], 0, 100, '公会战 EX 突破等级')
        progression = db.execute(
            'SELECT enhance_level,rankup_level,total_point FROM ex_equipment_enhance_data '
            'WHERE rarity=? ORDER BY enhance_level', (meta[0],)).fetchall()
        if not progression:
            raise ValueError('国服主库缺少公会战 EX 强化表')
        for level, required_rank, minimum in progression:
            if minimum <= points:
                if rank < required_rank:
                    raise ValueError('公会战 EX 突破等级与强化点数不符')
                levels[slot - 1] = level
    if len(slots) < 3:
        gaps.add('未知公会战 EX 槽位未计入')
    return items, levels


def _player(db, unit, uid, requested_star, gaps):
    owned_star = _number(unit.get('battle_rarity'), 1, 6, f'{uid} 的当前战斗星级')
    if requested_star is not None and _number(requested_star, 1, 6, '作业星级') != owned_star:
        raise ValueError(f'{uid} 的作业星级与本号战斗星级不符')
    level = _number(unit.get('level'), 1, 100_000, f'{uid} 的等级')
    rank = _number(unit.get('rank'), 1, 100_000, f'{uid} 的 Rank')
    skills = unit.get('skills')
    if not isinstance(skills, dict):
        raise ValueError(f'{uid} 的技能等级缺失')
    skill_levels = [_number(skills.get(key), 0, 100_000, f'{uid} 的 {key} 技能等级')
                    for key in ('ub', 's1', 's2', 'ex')]
    first, second = _unique_levels(unit, uid, gaps)
    ex_equipment, ex_levels = _clan_ex(unit, db, uid, gaps)
    return {
        'unitId': uid, 'level': level, 'rank': rank, 'rarity': owned_star,
        'skillLevel': skill_levels, 'equipLevel': _equipment(db, unit, uid, rank, gaps),
        'uniqueEqLv': first, 'uniqueEq2Lv': second,
        'exEquip': ex_equipment, 'exEquipLevel': ex_levels, 'exEquipSubs': {}, 'playLoveDic': {},
    }


def battle_request(db, snapshot, job, enemy_id):
    _number(enemy_id, 1, 2_147_483_647, 'Boss 编号')
    members, stars = job.get('unit_ids'), job.get('stars')
    if (type(members) is not list or len(members) != 5
            or not all(type(uid) is int and 0 < uid < 2**31 for uid in members)
            or len(set(members)) != 5 or type(stars) is not list or len(stars) != 5):
        raise ValueError('请先核对五个不同角色及战斗星级')
    if job.get('support_mode') not in ('none', 'qsjs') or job.get('switches') != []:
        raise ValueError('本地估算需要五名自有角色及无轴作业')
    sets = job.get('set_by_unit')
    if (type(job.get('auto')) is not bool or not isinstance(sets, dict)
            or set(sets) != {str(uid) for uid in members} or not all(type(v) is bool for v in sets.values())):
        raise ValueError('开场 AUTO 或五人的 SET 尚未核对')
    units = snapshot.get('units')
    if type(units) is not list or any(not isinstance(u, dict) or type(u.get('unit_id')) is not int for u in units):
        raise ValueError('账号角色列表无效')
    owned = {u['unit_id']: u for u in units}
    if len(owned) != len(units):
        raise ValueError('账号资料中的角色形态重复')
    if not all(uid in owned for uid in members):
        raise ValueError('账号资料中缺少作业所需的角色或形态')
    # The engine sorts players here but applies SetToggles by index *after* that sort.
    position = db.execute(
        'SELECT unit_id FROM unit_data WHERE unit_id IN (?,?,?,?,?) AND search_area_width IS NOT NULL '
        'ORDER BY search_area_width, unit_id', members).fetchall()
    if len(position) != 5:
        raise ValueError('本期主库缺少角色站位，无法核对 SET 对应角色')
    gaps = {'未计入好感与连结强化'}
    players = {uid: _player(db, owned[uid], uid, star, gaps) for uid, star in zip(members, stars)}
    toggles = [sets[str(row[0])] for row in position]
    training, training_gaps = team_training(db, snapshot.get('account') or {})
    request = {
        'PlayerList': [players[row[0]] for row in position], 'GuildEnemyList': [enemy_id],
        'IsGuildBattle': True, 'ToMaxUnitAttr': False, 'BattleTime': 90, 'IsSkipping': True,
        'CalcStats': 1, 'NeedOnceResult': True, 'IsAutoMode': job['auto'],
        'IsSetMode': all(toggles), 'SetToggles': toggles, **training,
        'Settings': {'UseFixedRandomSeed': True, 'RandomSeed': 666,
                     'ForceNoCritical_player': False, 'ForceNoCritical_enemy': False,
                     'ForceIgnoreDodge_player': False, 'ForceIgnoreDodge_enemy': False,
                     'ForceCritical_player': False, 'randomSpecialDatas': []},
    }
    return request, '；'.join([*training_gaps, *sorted(gaps)])
