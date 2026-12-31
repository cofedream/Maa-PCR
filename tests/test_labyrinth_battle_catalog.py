"""Small, generated SQLite masters only. No game assets, account or model weights."""
from contextlib import closing
from copy import deepcopy
import hashlib
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import battle_catalog as catalog
from pcr_maa.labyrinth.battle_estimator import EstimationError


def _master(db):
    action_columns = ', '.join(f'action_{i} INTEGER' for i in range(1, 11))
    actions = ('action_id INTEGER, action_type INTEGER, action_detail_1 INTEGER, '
               'target_assignment INTEGER, target_type INTEGER, target_range INTEGER, '
               'target_area INTEGER, description TEXT')
    panels = ', '.join(f'{key} REAL' for key in catalog.PANELS)
    growth = ', '.join(f'{key}_growth REAL' for key in catalog.PANELS)
    db.executescript(f'''
        CREATE TABLE labyrinth_npc_unit_data (unit_id INTEGER, enhance_id INTEGER);
        CREATE TABLE unit_data (unit_id INTEGER, unit_name TEXT, search_area_width INTEGER, atk_type INTEGER);
        CREATE TABLE unit_talent (unit_id INTEGER, talent_id INTEGER);
        CREATE TABLE unit_role_data (unit_id INTEGER, unit_role_id INTEGER);
        CREATE TABLE experience_unit (unit_level INTEGER);
        INSERT INTO experience_unit VALUES (9), (10);
        CREATE TABLE unit_rarity (unit_id INTEGER, rarity INTEGER, {panels}, {growth});
        CREATE TABLE unit_promotion_status (unit_id INTEGER, promotion_level INTEGER, {panels});
        CREATE TABLE unit_unique_equipment (unit_id INTEGER, equip_slot INTEGER, equip_id INTEGER);
        CREATE TABLE unit_unique_equip (unit_id INTEGER, equip_slot INTEGER, equip_id INTEGER);
        INSERT INTO unit_unique_equipment VALUES (100101, 1, 7);
        INSERT INTO unit_unique_equip VALUES (100101, 2, 8), (136301, 1, 0);
        CREATE TABLE unit_attack_pattern (unit_id INTEGER, pattern_id INTEGER, atk_pattern_1 INTEGER,
                                          atk_pattern_2 INTEGER, atk_pattern_3 INTEGER);
        CREATE TABLE unit_skill_data (unit_id INTEGER, main_skill_1 INTEGER, main_skill_evolution_1 INTEGER);
        CREATE TABLE unit_skill_data_rf (skill_id INTEGER, rf_skill_id INTEGER);
        INSERT INTO unit_skill_data_rf VALUES (1, 2);
        CREATE TABLE skill_data (skill_id INTEGER, {action_columns});
        INSERT INTO skill_data (skill_id, action_1) VALUES (1, 10), (2, 11), (3, 12), (4, 13);
        CREATE TABLE skill_action ({actions});
        CREATE TABLE labyrinth_skill_action_replace ({actions});
        INSERT INTO skill_action VALUES (10, 1, 0, 1, 1, 0, 2, ''),
            (11, 4, 0, 2, 1, 0, 1, ''), (12, 10, 21, 1, 1, 0, 1, ''),
            (13, 6, 0, 2, 1, 0, 1, '');
        INSERT INTO labyrinth_skill_action_replace VALUES (10, 16, 1, 2, 1, 0, 1, '');
        CREATE TABLE labyrinth_enemy_parameter (enemy_id INTEGER, hp INTEGER, resist_status_id INTEGER);
        INSERT INTO labyrinth_enemy_parameter VALUES (123, 1000, 2);
        CREATE TABLE resist_data (resist_status_id INTEGER, ailment_1 INTEGER);
        INSERT INTO resist_data VALUES (2, 1), (3, 1);
        CREATE TABLE ailment_data (ailment_id INTEGER, ailment_action INTEGER, ailment_detail_1 INTEGER);
        INSERT INTO ailment_data VALUES (1, 9, 1);
        CREATE TABLE labyrinth_relic_effect (effect_type INTEGER, effect_value_1 INTEGER);
        INSERT INTO labyrinth_relic_effect VALUES (1, 4);
        CREATE TABLE labyrinth_quest_data_display (quest_id INTEGER, quest_name TEXT);
        CREATE TABLE labyrinth_ex_quest_data_display (quest_id INTEGER, quest_name TEXT);
        INSERT INTO labyrinth_ex_quest_data_display VALUES (123, 'EX');
    ''')
    for table in catalog._TABLES:
        db.execute(f'CREATE TABLE IF NOT EXISTS {table} (value INTEGER)')
    for index, (uid, name) in enumerate({100101: '角色一', **catalog.KNOWN_ADDITIONS}.items()):
        db.execute('INSERT INTO labyrinth_npc_unit_data VALUES (?, 10)', (uid,))
        db.execute('INSERT INTO unit_data VALUES (?, ?, ?, ?)', (uid, name, 100 + index, 2 if index else 1))
        db.execute('INSERT INTO unit_talent VALUES (?, 2)', (uid,))
        db.execute('INSERT INTO unit_role_data VALUES (?, 3)', (uid,))
        for rarity in (1, 6):
            marks = ','.join('?' * 22)
            db.execute(f'INSERT INTO unit_rarity VALUES ({marks})',
                       (uid, rarity, 100 * rarity, *([1.] * 9), *([2.] * 10)))
        for rank in (1, 5):
            marks = ','.join('?' * 12)
            db.execute(f'INSERT INTO unit_promotion_status VALUES ({marks})',
                       (uid, rank, 10 * rank + index, *([3.] * 9)))
        db.execute('INSERT INTO unit_attack_pattern VALUES (?, 1, 1001, 0, 0)', (uid,))
        db.execute('INSERT INTO unit_skill_data VALUES (?, ?, 0)', (uid, 3 if index else 1))


def _snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        facts = {str(uid // 100): dict(position=position, damageType='MAGIC' if kind == 2 else 'PHYSICAL')
                 for uid, position, kind in db.execute('SELECT unit_id, search_area_width, atk_type FROM unit_data')}
    return SimpleNamespace(version=path.stem, path=str(path), facts=facts,
                           sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def _changed(snapshot, sql):
    path = Path(snapshot.path)
    with closing(sqlite3.connect(path)) as db:
        db.execute(sql)
        db.commit()
    return _snapshot(path)


@pytest.fixture
def master(tmp_path, monkeypatch):
    path = tmp_path.resolve() / '202612251010.db'
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        _master(db)
        db.commit()
        monkeypatch.setattr(catalog, '_ENVIRONMENT', catalog._environment(db))
    baseline = dict(db_version=catalog.SOURCE_DB, units={'100101': dict(name='角色一')},
                    unit_feat_names=[f'f{i}' for i in range(49)], quests={'123': dict(area=2)})
    return baseline, _snapshot(path)


def test_generated_units_keep_both_equipment_sources_and_current_skills(master):
    base, snapshot = master
    training = deepcopy(base)
    before = list(Path(snapshot.path).parent.iterdir())
    candidate = catalog.build_candidate(base, snapshot)
    assert base == training
    assert candidate['db_version'] == snapshot.version and candidate['db_sha256'] == snapshot.sha256
    assert candidate['catalog_sha256'] == hashlib.sha256(
        catalog._canonical(dict(candidate, catalog_sha256=''))).hexdigest()
    assert len(candidate['units']) == 3 and candidate['quests'] == base['quests']
    old, new = (candidate['units'][uid] for uid in ('100101', '136301'))
    assert old['panel_hp'] == 600 + 2 * (10 + 5) + 50
    assert old['panel_def'] == 1 + 2 * (10 + 5) + 3
    assert old['has_6star'] and old['has_ue1'] and old['has_ue2'] and old['has_labyrinth_replace']
    assert not new['has_ue1'] and not new['has_ue2'] and not new['has_labyrinth_replace']
    assert old['mech_flags']['f22'] and old['mech_flags']['f24'] and old['mech_flags']['f48']
    assert new['mech_flags']['f40'] and new['mech_flags']['f48']
    assert len(old['static_feats']) == 49 and old['static_feats'][7] < 0
    assert old['static_feats'][:3] == [.1, 1., 0.]
    assert new['static_feats'][:3] == [.101, 0., 1.]
    assert list(Path(snapshot.path).parent.iterdir()) == before
    assert hashlib.sha256(Path(snapshot.path).read_bytes()).hexdigest() == snapshot.sha256


def test_updates_do_not_mutate_pinned_catalog_or_leak_unrelated_data(master):
    base, snapshot = master
    original = catalog.build_candidate(base, snapshot)
    changed = _changed(snapshot, 'UPDATE unit_promotion_status SET hp=hp + 75 WHERE unit_id=100101')
    changed = _changed(changed, 'UPDATE skill_action SET action_type=6 WHERE action_id=11')
    changed = _changed(changed, 'UPDATE resist_data SET ailment_1=5 WHERE resist_status_id=3')
    current = catalog.build_candidate(base, changed)
    assert current['units']['100101']['panel_hp'] == original['units']['100101']['panel_hp'] + 75
    assert original['units']['100101']['mech_flags']['f24']
    assert not current['units']['100101']['mech_flags']['f24']
    assert current['units']['100101']['mech_flags']['f19']
    with pytest.raises(EstimationError, match='catalog_database_mismatch'):
        catalog.build_candidate(base, snapshot)


@pytest.mark.parametrize('sql', [
    'UPDATE labyrinth_enemy_parameter SET hp=2000',
    'UPDATE resist_data SET ailment_1=0 WHERE resist_status_id=2',
    'UPDATE ailment_data SET ailment_action=13',
    'INSERT INTO labyrinth_setting VALUES (221)',
    'INSERT INTO labyrinth_difficulty_data VALUES (4)',
    'INSERT INTO labyrinth_relic VALUES (7)',
    'UPDATE labyrinth_relic_effect SET effect_value_1=1',
    'UPDATE skill_data SET action_1=10 WHERE skill_id=4',
    'UPDATE skill_action SET action_type=1 WHERE action_id=13',
    "INSERT INTO labyrinth_skill_action_replace VALUES (13, 4, 1, 2, 1, 0, 1, '')",
    "UPDATE labyrinth_ex_quest_data_display SET quest_name='changed'",
    'DELETE FROM labyrinth_npc_unit_data WHERE unit_id=100101',
    'DELETE FROM labyrinth_npc_unit_data WHERE unit_id=136401',
    "UPDATE unit_data SET unit_name='其他角色' WHERE unit_id=100101",
    "UPDATE unit_data SET unit_name='其他角色' WHERE unit_id=136301",
    'UPDATE unit_role_data SET unit_role_id=9',
    'UPDATE unit_talent SET talent_id=0',
    'INSERT INTO unit_role_data VALUES (100101, 2)',
    'UPDATE unit_data SET search_area_width=-1',
    'DELETE FROM unit_attack_pattern',
])
def test_incompatible_or_incomplete_master_is_rejected(master, sql):
    base, snapshot = master
    with pytest.raises(EstimationError, match='catalog_incompatible'):
        catalog.build_candidate(base, _changed(snapshot, sql))


def test_single_equipment_table_preserves_both_slots(master):
    base, snapshot = master
    snapshot = _changed(snapshot, 'INSERT INTO unit_unique_equipment SELECT * FROM unit_unique_equip')
    snapshot = _changed(snapshot, 'DROP TABLE unit_unique_equip')
    units = catalog.build_candidate(base, snapshot)['units']
    assert units['100101']['has_ue1'] and units['100101']['has_ue2']
    assert not units['136301']['has_ue1']


@pytest.mark.parametrize('sql', [
    'DROP TABLE unit_unique_equipment',
    'ALTER TABLE unit_unique_equip RENAME COLUMN equip_slot TO broken',
    'DELETE FROM skill_action WHERE action_id=11', 'DELETE FROM skill_data WHERE skill_id=2',
    'DROP TABLE unit_skill_data_rf',
    'DELETE FROM unit_rarity WHERE unit_id=136301',
])
def test_missing_records_never_get_placeholder_features(master, sql):
    base, snapshot = master
    with pytest.raises(EstimationError, match='catalog_unavailable'):
        catalog.build_candidate(base, _changed(snapshot, sql))


@pytest.mark.parametrize('kind', ['hash', 'empty', 'version', 'facts', 'file', 'wal', 'journal'])
def test_snapshot_must_be_complete_consistent_and_immutable(master, kind):
    base, snapshot = master
    if kind == 'hash':
        snapshot.sha256 = '0' * 64
    elif kind == 'empty':
        snapshot.path = ''
    elif kind == 'version':
        snapshot.version = '202612251011'
    elif kind == 'facts':
        snapshot.facts['1001']['damageType'] = 'MAGIC'
    elif kind == 'file':
        snapshot.path = 'relative.db'
    else:
        Path(snapshot.path + '-' + kind).write_bytes(b'pending')
    with pytest.raises(EstimationError, match='catalog_(database_mismatch|unavailable)'):
        catalog.build_candidate(base, snapshot)


def test_recheck_identity_and_hash_after_reading(master, monkeypatch):
    base, snapshot = master
    read = catalog._units

    def changed_while_reading(*args):
        result = read(*args)
        snapshot.sha256 = 'a' * 64
        return result

    monkeypatch.setattr(catalog, '_units', changed_while_reading)
    with pytest.raises(EstimationError, match='catalog_database_mismatch'):
        catalog.build_candidate(base, snapshot)


def test_known_versions_check_unit_content_but_future_versions_allow_updated_stats(master, monkeypatch):
    base, snapshot = master
    rows = catalog.build_candidate(base, snapshot)['units']
    monkeypatch.setattr(catalog, '_CURRENT_UNITS', hashlib.sha256(catalog._canonical(rows)).hexdigest())
    training = dict(base, units=deepcopy(rows))
    catalog._check_identities(training, rows, catalog.SOURCE_DB)
    catalog._check_identities(base, rows, catalog.CANDIDATE_DB)
    rows['100101']['panel_hp'] += 1
    for version in (catalog.SOURCE_DB, catalog.CANDIDATE_DB):
        with pytest.raises(EstimationError, match='catalog_incompatible'):
            catalog._check_identities(training, rows, version)
    catalog._check_identities(training, rows, snapshot.version)
