import json
import sqlite3

import pytest

from pcr_maa.clan_calculator_master import equipment_slots, open_master, resolve_target
from test_inspect_clan_targets import db as clan_db
from test_labyrinth_database_parity import installed


@pytest.fixture
def master(clan_db):
    clan_db.executescript("""
        ALTER TABLE clan_battle_2_map_data ADD COLUMN param_adjust_id INTEGER DEFAULT 0;
        ALTER TABLE clan_battle_2_map_data ADD COLUMN param_adjust_interval INTEGER DEFAULT 0;
        CREATE TABLE unit_promotion (unit_id, promotion_level, equip_slot_1, equip_slot_2,
            equip_slot_3, equip_slot_4, equip_slot_5, equip_slot_6);
        INSERT INTO unit_promotion VALUES (100101, 39, 999999, 10010039, 0, 10028038, 999999, 10055038);
    """)
    return clan_db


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
    master.execute('UPDATE clan_battle_2_map_data SET phase=4, wave_group_id_1=12 WHERE lap_num_from=7')
    assert resolve_target(master, D1) == 21
    with pytest.raises(ValueError, match='不同敌人'):
        resolve_target(master, {**D1, 'round_min': 7, 'boss_name': ''})


@pytest.mark.parametrize('statement', [
    'UPDATE clan_battle_2_map_data SET param_adjust_id=1 WHERE phase=4',
    'UPDATE clan_battle_2_map_data SET param_adjust_interval=2 WHERE phase=4',
    'INSERT INTO clan_battle_2_map_data SELECT * FROM clan_battle_2_map_data WHERE phase=4',
    'INSERT INTO clan_battle_period SELECT * FROM clan_battle_period',
    'UPDATE wave_group_data SET enemy_id_2=25 WHERE wave_group_id=11',
])
def test_ambiguous_adjusted_or_multi_enemy_target_is_not_estimated(master, statement):
    master.execute(statement)
    with pytest.raises(ValueError):
        resolve_target(master, D1)


def test_equipment_uses_numbered_slots_and_requires_the_exact_rank(master):
    assert equipment_slots(master, 100101, 39) == [False, True, False, True, False, True]
    with pytest.raises(ValueError):
        equipment_slots(master, 100101, 38)
    master.execute('UPDATE unit_promotion SET equip_slot_1=NULL')
    with pytest.raises(ValueError):
        equipment_slots(master, 100101, 39)


def test_open_only_the_verified_matching_current_master(tmp_path):
    cache, _ = installed(tmp_path)
    root = tmp_path / 'product'
    with open_master(root, '202610141448') as db:
        assert db.execute('SELECT COUNT(*) FROM skill_data').fetchone()[0] > 0
        with pytest.raises(sqlite3.OperationalError):
            db.execute('CREATE TABLE changed(id)')
    with pytest.raises(ValueError, match='不一致'):
        with open_master(root, '202611131613'):
            pass
    previous = json.loads(cache.metadata.read_bytes())
    cache.metadata.write_text(json.dumps({'version': '202611131613', 'sha256': '0' * 64, 'previous': previous}))
    with pytest.raises(ValueError, match='校验失败'):
        with open_master(root, '202610141448'):
            pass
