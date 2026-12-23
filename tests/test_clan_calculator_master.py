"""CN clan battle master queries through pcr-data plus business selection."""
import sqlite3

import pytest

from helpers.master_builder import master as build_master
from pcr_maa.clan_calculator_master import equipment_slots, open_master, resolve_target
from test_labyrinth_database_parity import installed


@pytest.fixture
def master(tmp_path):
    path = tmp_path / 'master.db'
    build_master(path)
    with sqlite3.connect(path) as db:
        db.executescript("""
            DELETE FROM clan_battle_period;
            DELETE FROM clan_battle_2_map_data;
            DELETE FROM clan_battle_2_boss_data;
            DELETE FROM wave_group_data;
            DELETE FROM enemy_parameter;
            DELETE FROM unit_enemy_data;
            INSERT INTO clan_battle_period VALUES (9, '2026/11/25 5:00:00', '2026/11/29 23:59:59');
            INSERT INTO clan_battle_2_map_data
                (id, clan_battle_id, difficulty, phase, lap_num_from, lap_num_to,
                 param_adjust_id, param_adjust_interval,
                 boss_id_1, boss_id_2, boss_id_3, boss_id_4, boss_id_5,
                 wave_group_id_1, wave_group_id_2, wave_group_id_3, wave_group_id_4, wave_group_id_5)
                VALUES (1, 9, 1, 3, 7, 22, 0, 0, 5,4,3,2,1, 11,12,13,14,15),
                       (2, 9, 1, 4, 23, -1, 0, 0, 5,4,3,2,1, 11,12,13,14,15);
            INSERT INTO unit_promotion
                (unit_id, promotion_level, equip_slot_1, equip_slot_2,
                 equip_slot_3, equip_slot_4, equip_slot_5, equip_slot_6)
                VALUES (100101, 39, 999999, 10010039, 0, 10028038, 999999, 10055038);
        """)
        for slot in range(1, 6):
            db.execute('INSERT INTO clan_battle_2_boss_data '
                       '(clan_battle_id, difficulty, order_num, boss_id) VALUES (9, 1, ?, ?)',
                       (slot, 6 - slot))
            db.execute('INSERT INTO wave_group_data VALUES (?, ?, 0,0,0,0)', (10 + slot, 20 + slot))
            db.execute('INSERT INTO enemy_parameter VALUES (?, ?, ?, ?)',
                       (20 + slot, 30 + slot, f'首领{slot}', 400 + slot))
            db.execute('INSERT INTO unit_enemy_data VALUES (?, ?)', (30 + slot, f'首领{slot}'))
    return path


D1 = dict(period='2026-11', phase='D', boss=1, round_min=23, round_max=None, boss_name='首领1')


def test_target_uses_period_phase_lap_and_slot(master):
    assert resolve_target(master, D1) == 21
    assert resolve_target(master, {**D1, 'boss': 3, 'boss_name': ''}) == 23
    assert resolve_target(master, {**D1, 'phase': 'BC', 'round_min': 15, 'round_max': 16}) == 21


@pytest.mark.parametrize('overrides', [
    {'period': '2026-10'}, {'period': '2026-13'}, {'phase': 'C'}, {'boss': True},
    {'round_min': 22, 'round_max': 22}, {'round_min': 0}, {'round_max': 22},
    {'boss_name': '上期首领'}, {'phase': ''},
])
def test_rejects_wrong_job_scope(master, overrides):
    with pytest.raises(ValueError):
        resolve_target(master, {**D1, **overrides})


def test_different_targets_across_laps_require_narrower_job(master):
    with sqlite3.connect(master) as db:
        db.execute('UPDATE clan_battle_2_map_data SET phase=4, wave_group_id_1=12 WHERE id=1')
    assert resolve_target(master, D1) == 21
    with pytest.raises(ValueError, match='不同敌人'):
        resolve_target(master, {**D1, 'round_min': 7, 'boss_name': ''})


@pytest.mark.parametrize('statement', [
    "UPDATE clan_battle_2_map_data SET param_adjust_id=1 WHERE id=2",
    "UPDATE clan_battle_2_map_data SET param_adjust_interval=2 WHERE id=2",
    "INSERT INTO clan_battle_2_map_data SELECT * FROM clan_battle_2_map_data WHERE id=2",
    'INSERT INTO clan_battle_period SELECT * FROM clan_battle_period',
    'UPDATE wave_group_data SET enemy_id_2=25 WHERE wave_group_id=11',
])
def test_ambiguous_adjusted_or_multi_enemy_target_is_not_estimated(master, statement):
    with sqlite3.connect(master) as db:
        db.execute(statement)
    with pytest.raises(ValueError):
        resolve_target(master, D1)


def test_equipment_uses_numbered_slots_and_requires_the_exact_rank(master):
    assert equipment_slots(master, 100101, 39) == [False, True, False, True, False, True]
    with pytest.raises(ValueError):
        equipment_slots(master, 100101, 38)
    with sqlite3.connect(master) as db:
        db.execute('UPDATE unit_promotion SET equip_slot_1=NULL')
    with pytest.raises(ValueError):
        equipment_slots(master, 100101, 39)


def test_account_can_use_either_verified_version_in_the_shared_cache(tmp_path):
    data_dir = installed(tmp_path)
    installed(tmp_path, version='202611131613', position=400)
    root = tmp_path / 'product'
    for version in ('202610141448', '202611131613'):
        with open_master(root, version, data_dir=data_dir) as info:
            assert info.path == data_dir / 'db' / f'{version}.db'
            assert str(info.version) == version


@pytest.mark.parametrize('version', [None, 202611131613, '000000000000', '202611131613.db'])
def test_invalid_account_version_does_not_select_the_newest_database(tmp_path, version):
    data_dir = installed(tmp_path)
    with pytest.raises(ValueError, match='有效的国服主库版本号'):
        with open_master(tmp_path / 'product', version, data_dir=data_dir):
            pytest.fail('invalid version selected a master')


@pytest.mark.parametrize('damaged', [False, True])
def test_unavailable_account_master_never_substitutes_another_valid_version(tmp_path, damaged):
    data_dir = installed(tmp_path)
    installed(tmp_path, version='202612111840', position=400)
    requested = '202611131613'
    target = data_dir / 'db' / f'{requested}.db'
    if damaged:
        target.write_bytes(b'broken')
    with pytest.raises(ValueError, match=f'{requested}.*缺失或校验失败'):
        with open_master(tmp_path / 'product', requested, data_dir=data_dir):
            pytest.fail('unverified account master was opened')
    assert target.exists() == damaged
    if damaged:
        assert target.read_bytes() == b'broken'
