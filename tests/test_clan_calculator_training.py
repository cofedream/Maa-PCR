import sqlite3

import pytest

from pcr_maa.clan_calculator_training import team_training


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'training.db'
    conn = sqlite3.connect(path)
    levels = ','.join(f'enhance_level_id_{n} INTEGER' for n in range(1, 6))
    conn.executescript(f'''
        CREATE TABLE experience_talent_level(talent_level INTEGER, total_point INTEGER,
            total_enhance_value INTEGER);
        INSERT INTO experience_talent_level VALUES (1,0,0),(2,10,0),(3,30,0);
        CREATE TABLE talent_skill_node(node_id INTEGER, page_num INTEGER,{levels});
        INSERT INTO talent_skill_node VALUES(1,1,101,102,103,0,0),(2,2,201,0,0,0,0);
        CREATE TABLE team_skill_node(node_id INTEGER,pre_node_id INTEGER,{levels});
        INSERT INTO team_skill_node VALUES(7,0,701,0,0,0,0),(8,7,801,802,803,0,0);
        CREATE TABLE unit_role_mastery_id(unit_role_id INTEGER,slot_id INTEGER,mastery_id INTEGER);
        INSERT INTO unit_role_mastery_id VALUES(7,3,31415),(7,4,31419);
        CREATE TABLE unit_role_mastery_enhance_data(mastery_id INTEGER,slot_level INTEGER,enhance_level INTEGER);
        INSERT INTO unit_role_mastery_enhance_data VALUES(31415,2,4);
    ''')
    conn.commit()
    conn.close()
    return path


def test_old_summary_preserves_observed_and_marks_unknown(db):
    req, notes = team_training(db, {
        'attribute_skill': {'page': 2, 'completed_merge': 1},
        'master_skill': {'node': 7},
        'attribute_levels': [{'talent_id': 5, 'level': 2}],
        'unit_roles': [{'role_id': 7, 'slots': [
            {'slot': 3, 'slot_level': 2, 'enhance_level': 4}, {'slot': 4, 'slot_level': 0, 'enhance_level': 0}]}],
    })
    assert req == dict(TalentSkillLevels={'1': 0, '2': 0, '3': 0, '4': 0, '5': 2},
                       TalentSkillNodeLevels={}, MasterSkillNodeLevels={'7': 1},
                       RoleMastery={'31415': [2, 4], '31419': [0, 0]})
    assert any('属性技能节点未知' in note for note in notes)
    assert not any('大师' in note for note in notes)


def test_exact_data_uses_official_keys_and_only_last_observed_page(db):
    row, notes = team_training(db, {'calculator_progress': {
        'attribute_points': {str(i): 15 for i in range(1, 6)},
        'attribute_nodes': {'2': 1}, 'master_node': {'id': 8, 'level': 2},
        'role_slots': [{'role_id': 7, 'slots': [{'slot': 3, 'slot_level': 2, 'enhance_level': 4}]}],
    }})
    assert row == {'TalentSkillLevels': {str(i): 2 for i in range(1, 6)},
                   'TalentSkillNodeLevels': {'2': 1}, 'MasterSkillNodeLevels': {'8': 2},
                   'RoleMastery': {'31415': [2, 4]}}
    assert len(notes) == 1 and '职能' in notes[0]


def test_known_unleveled_nodes_are_not_unknown(db):
    _, known = team_training(db, {'calculator_progress': {'attribute_nodes': {}, 'master_node': {'id': 0, 'level': 0}}})
    _, absent = team_training(db, {})
    assert all('技能节点未知' not in note for note in known)
    assert len(absent) == len(known) + 2


def test_next_master_node_at_zero_retains_completed_predecessor(db):
    row, _ = team_training(db, {'calculator_progress': {'master_node': {'id': 8, 'level': 0}}})
    assert row['MasterSkillNodeLevels'] == {'7': 1}


@pytest.mark.parametrize('progress', [
    {'attribute_nodes': {'1': 4}}, {'attribute_nodes': {'1': 1, '2': 1}},
    {'attribute_nodes': {'9': 1}}, {'master_node': {'id': 8, 'level': 4}},
    {'master_node': {'id': 0, 'level': 1}},
    {'role_slots': [{'role_id': 7, 'slots': [{'slot': 3, 'slot_level': 2, 'enhance_level': 5}]}]},
])
def test_invalid_snapshot_progress_is_rejected(db, progress):
    with pytest.raises(ValueError):
        team_training(db, {'calculator_progress': progress})
