import json
import sqlite3

import pytest

from pcr_maa.clan_calculator_inputs import battle_request


# CN D5 in November. The guide lists the party back to front.
IDS = [129001, 118101, 118201, 106701, 133101]


def execute(path, script):
    connection = sqlite3.connect(path)
    try:
        with connection:
            connection.executescript(script)
    finally:
        connection.close()


@pytest.fixture
def roster(tmp_path):
    path = tmp_path / 'roster.db'
    db = sqlite3.connect(path)
    try:
        db.execute('CREATE TABLE unit_data(unit_id INTEGER, unit_name TEXT, atk_type INTEGER, search_area_width INTEGER)')
        db.executemany('INSERT INTO unit_data VALUES (?,?,1,?)',
                       ((uid, f'unit{uid}', width) for uid, width in zip(IDS, [800, 782, 730, 727, 154])))
        db.execute('CREATE TABLE unit_promotion(unit_id INTEGER, promotion_level INTEGER, '
                   'equip_slot_1 INTEGER,equip_slot_2 INTEGER,equip_slot_3 INTEGER,'
                   'equip_slot_4 INTEGER,equip_slot_5 INTEGER,equip_slot_6 INTEGER)')
        db.executemany('INSERT INTO unit_promotion VALUES (?,39,999999,123,999999,234,999999,345)',
                       ((uid,) for uid in IDS))
        db.commit()
    finally:
        db.close()
    job = dict(unit_ids=IDS[:], stars=[5] * 5, auto=True, switches=[], support_mode='none',
               set_by_unit=dict(zip(map(str, IDS), [False, False, True, True, True])))
    unit = dict(level=371, rank=39, rarity=5, battle_rarity=5, equipment_count=3,
                skills={'ub': 366, 's1': 367, 's2': 368, 'ex': 369},
                unique_equipment=[{'slot': 1, 'is_equipped': True, 'level': 310}])
    snapshot = {'units': [dict(unit, unit_id=uid) for uid in IDS]}
    yield path, snapshot, job


def test_d5_toggles_follow_engine_position_and_inputs_are_allowlisted(roster):
    path, snapshot, job = roster
    snapshot['account_id'] = job['secret'] = 'must-stay-local'
    snapshot['units'][0]['ex_equipment'] = [{'slot':1, 'is_equipped':True, 'equipment_id':123}]
    before = json.dumps(snapshot)
    req, reason = battle_request(path, snapshot, job, 401811408)
    assert [p['unitId'] for p in req['PlayerList']] == list(reversed(IDS))
    assert req['SetToggles'] == [True, True, True, False, False]
    assert req['IsAutoMode'] and not req['IsSetMode'] and not req['ToMaxUnitAttr']
    for p in req['PlayerList']:
        assert p['skillLevel'] == [366, 367, 368, 369]
        assert p['equipLevel'] == [-1, 0, -1, 0, -1, 0]
        assert p['uniqueEqLv'] == 310 and p['uniqueEq2Lv'] == -1
        assert p['exEquip'] == [0, 0, 0]
    assert req['Settings']['RandomSeed'] == 666 and '属性' in reason
    assert req['GuildEnemyList'] == [401811408]
    assert 'must-stay-local' not in json.dumps(req)
    assert json.dumps(snapshot) == before


def test_same_distance_tie_breaks_by_unit_id(roster):
    path, snapshot, job = roster
    execute(path, 'UPDATE unit_data SET search_area_width=800;')
    req, _ = battle_request(path, snapshot, job, 7)
    assert [p['unitId'] for p in req['PlayerList']] == sorted(IDS)
    assert req['SetToggles'] == [job['set_by_unit'][str(uid)] for uid in sorted(IDS)]


def test_equipment_observations_and_missing_slots(roster):
    path, snapshot, job = roster
    u = snapshot['units'][0]
    u['equip_levels'] = [-1, 4, -1, None, -1, 5]
    req, reason = battle_request(path, snapshot, job, 7)
    assert req['PlayerList'][-1]['equipLevel'] == [-1, 4, -1, 0, -1, 5]
    assert '未知装备强化' in reason
    del u['equip_levels']
    u['equipment_count'] = 2
    req, reason = battle_request(path, snapshot, job, 7)
    assert req['PlayerList'][-1]['equipLevel'] == [-1] * 6 and '槽位未知' in reason


def test_dedicated_clan_ex_slots_use_national_enhancement_table(roster):
    path, snapshot, job = roster
    execute(path, '''
        CREATE TABLE ex_equipment_data(ex_equipment_id,rarity,clan_battle_equip_flag);
        CREATE TABLE ex_equipment_sub_status_group(group_id,ex_equipment_id);
        CREATE TABLE ex_equipment_enhance_data(rarity,enhance_level,rankup_level,total_point);
        INSERT INTO ex_equipment_data VALUES (4101351,3,1);
        INSERT INTO ex_equipment_enhance_data VALUES (3,1,0,800),(3,3,0,3000),(3,4,1,4400),(3,5,2,6000);
    ''')
    slots = [dict(slot=1, is_equipped=False), dict(slot=2, is_equipped=False),
             dict(slot=3, is_equipped=True, equipment_id=4101351, rank=1, enhancement_pt=4400)]
    for unit in snapshot['units']:
        unit['clan_ex_equipment'] = slots
    req, reason = battle_request(path, snapshot, job, 7)
    for p in req['PlayerList']:
        assert p['exEquip'] == [0,0,4101351] and p['exEquipLevel'] == [0,0,4]
        assert p['exEquipSubs'] == {}
    assert '公会战 EX' not in reason
    slots[-1]['rank'] = 0
    with pytest.raises(ValueError, match='突破'):
        battle_request(path, snapshot, job, 7)
    slots[-1]['rank'] = 1
    execute(path, 'INSERT INTO ex_equipment_sub_status_group VALUES (3,4101351);')
    with pytest.raises(ValueError, match='随机附加词条'):
        battle_request(path, snapshot, job, 7)


@pytest.mark.parametrize('case', ['missing_member', 'duplicate_member', 'missing_skill', 'unknown_star', 'wrong_star',
                                  'unknown_set', 'switches', 'support', 'closed_gear', 'bad_level', 'no_position'])
def test_unusable_inputs_never_produce_a_score(roster, case):
    path, snapshot, job = roster
    unit = snapshot['units'][0]
    if case == 'missing_member':
        snapshot['units'].pop()
    elif case == 'duplicate_member':
        snapshot['units'].append(dict(unit))
    elif case == 'missing_skill':
        unit['skills'] = {}
    elif case == 'unknown_star':
        unit['battle_rarity'] = None
    elif case == 'wrong_star':
        job['stars'][0] = 4
    elif case == 'unknown_set':
        job['set_by_unit'][str(IDS[0])] = 1
    elif case == 'switches':
        job['switches'] = [{'remaining_seconds': 30}]
    elif case == 'support':
        job['support_mode'] = 'specified'
    elif case == 'closed_gear':
        unit['equip_levels'] = [5, -1, -1, 2, -1, 5]
    elif case == 'bad_level':
        unit['level'] = True
    else:
        execute(path, f'DELETE FROM unit_data WHERE unit_id={IDS[0]};')
    with pytest.raises(ValueError):
        battle_request(path, snapshot, job, 7)
