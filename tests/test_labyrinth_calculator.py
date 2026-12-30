"""Exercise the labyrinth adapter with a tiny CN fixture and no account or network."""
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
import sqlite3
from types import SimpleNamespace as NS
from urllib.error import URLError
import zipfile

import pytest

from pcr_maa import clan_calculator_runtime as runtime
from pcr_maa.labyrinth import calculator as calc, calculator_inputs as inputs, calculator_setup as setup

VERSION = '202612111840'
ROSTER = (100101, 100201, 100301, 100401, 100501, 100601)
QUEST = dict(quest_id=770110101, area=1, wave_group_id=771, enemy_ids=[171, 172], limit_time=90, quest_type=1)


@pytest.fixture
def database(tmp_path):
    path = tmp_path / 'snapshot.db'
    db = sqlite3.connect(path)
    try:
        slots = ','.join(f'equipment_slot_{n} INTEGER' for n in range(1, 7))
        story = ','.join(f'chara_id_{n} INTEGER' for n in range(1, 21))
        db.executescript(f'''
            CREATE TABLE unit_unique_equipment(unit_id, equip_slot, equip_id);
            INSERT INTO unit_unique_equipment VALUES (100101,1,111),(100301,2,333);
            CREATE TABLE labyrinth_npc_unit_data(unit_id, enhance_id);
            CREATE TABLE labyrinth_npc_unit_enhance_data(enhance_id,unit_level,promotion_level,rarity,
                unique_equipment_level_1,unique_equipment_level_2,{slots});
            INSERT INTO labyrinth_npc_unit_enhance_data VALUES(4,320,34,5,30,0,1,1,1,1,1,0);
            CREATE TABLE unit_promotion(unit_id,promotion_level,{slots.replace("equipment","equip")});
            CREATE TABLE chara_story_status(story_id,{story});
            INSERT INTO chara_story_status(story_id,chara_id_1,chara_id_2) VALUES (1001001,1001,1003);
            CREATE TABLE unit_ex_equipment_slot(unit_id,slot_category_1,slot_category_2,slot_category_3);
            CREATE TABLE unit_talent(unit_id,talent_id);
            CREATE TABLE ex_equipment_data(ex_equipment_id,category,talent_id,rarity,restriction_id,clan_battle_equip_flag);
            INSERT INTO ex_equipment_data VALUES(100,2,0,5,0,0),(200,2,1,5,0,0),(300,2,3,5,0,0),
                (10,2,1,4,0,0),(11,2,1,5,1,0),(12,2,1,5,0,1);
        ''')
        for uid in ROSTER:
            db.execute('INSERT INTO labyrinth_npc_unit_data VALUES(?,4)', (uid,))
            db.execute('INSERT INTO unit_promotion VALUES(?,39,1,2,3,4,5,999999)', (uid,))
            db.execute('INSERT INTO unit_ex_equipment_slot VALUES(?,2,3,4)', (uid,))
            db.execute('INSERT INTO unit_talent VALUES(?,1)', (uid,))
        db.commit()
    finally:
        db.close()
    return NS(path=str(path), version=VERSION)


def owned(uid):
    return dict(id=uid, unit_level=355, promotion_level=39, unit_rarity=6, battle_rarity=0,
                union_burst=[dict(skill_level=351)], main_skill=[dict(skill_level=352), dict(skill_level=353)],
                ex_skill=[dict(skill_level=350)], unique_equip_slot=[dict(is_slot=True, id=111, enhancement_level=240)],
                equip_slot=[dict(is_slot=True, id=1, enhancement_level=4)] * 5 + [dict(is_slot=False)])


@pytest.fixture
def training(database, monkeypatch):
    rows = [owned(i) for i in ROSTER[:3]]
    rows[2]['unit_level'] = 100
    data = dict(user_info=dict(viewer_id=1234, name='not-in-battle'), unit_list=rows,
                user_chara_info=[dict(chara_id=1001, love_level=12), dict(chara_id=1004, love_level=20)],
                token='private', user_ex_equip=[dict(serial_id=i+1010010, ex_equipment_id=eid)
                                              for i, eid in enumerate((10, 11, 12, 100, 200, 300))])
    monkeypatch.setattr(inputs, 'team_training', lambda *args: (dict(RoleMastery={}), []))
    with pytest.raises(ValueError, match='account_mismatch'):
        inputs.Training.capture(data, 4321, database, VERSION)
    with pytest.raises(ValueError, match='database_version'):
        inputs.Training.capture(data, 1234, database, '202612090055')
    return inputs.Training.capture(data, 1234, database, VERSION)


def context():
    return dict(db_version=VERSION, difficulty=5, area=1, quest_id=QUEST['quest_id'],
                owned_unit_ids=list(ROSTER), alpha_rupee=4270, relic_ids=[40005, 11001])


def test_training_uses_only_allowed_fields_and_reserves_a_piece_once_per_party(database, training):
    adapter = inputs.Inputs(database, training)
    raw = adapter.battle(QUEST, context(), ROSTER[:5], (1, 21, 41), 51, equip=True)
    a, b, c, d, e = raw['PlayerList']
    assert [adapter.player(uid)[1] for uid in ROSTER[:5]] == ['owned', 'owned', 'borrowed', 'borrowed', 'borrowed']
    assert a['skillLevel'] == [351, 352, 353, 350] and a['uniqueEqLv'] == 240
    assert a['equipLevel'] == [4]*5 + [-1] and a['rarity'] == 6
    assert a['exEquip'] == [200, 0, 0] and b['exEquip'] == [100, 0, 0] and c['exEquip'] == [0]*3
    assert a['exEquipSubs'] == {'0': [-1]*8}
    assert c['level'] == 320 and c['rank'] == 34 and c['uniqueEq2Lv'] == 0 and c['equipLevel'] == [0]*5 + [-1]
    assert a['playLoveDic'] == c['playLoveDic'] == {'100101': 12} and not d['playLoveDic']
    assert not any(any(p['exEquip']) for p in adapter.lineup(ROSTER[:5], False))
    assert raw['LabyrinthOwnedUnitIds'] == list(ROSTER) and raw['LabyrinthAlphaRupee'] == 4270
    assert raw['LabyrinthRelicIds'] == [40005, 11001] and raw['LabyrinthEnhancedNodeIds'] == [1, 21, 41]
    assert not raw['ToMaxUnitAttr'] and raw['Settings']['RandomSeed'] == 51
    assert not any(x in json.dumps(raw) for x in ('viewer_id', '1234', 'private', 'not-in-battle', 'serial_id'))


def test_unknown_unit_equipment_or_mismatched_quest_cannot_be_used(database, training):
    adapter = inputs.Inputs(database, training)
    ctx = context()
    for changes in (dict(db_version='old'), dict(area=2), dict(quest_id=123), dict(owned_unit_ids=[100501])):
        with pytest.raises(ValueError):
            adapter.battle(QUEST, dict(ctx, **changes), ROSTER[:5], (), 31)
    with pytest.raises(ValueError, match='enhancements'):
        adapter.battle(QUEST, ctx, ROSTER[:5], None, 31)
    with pytest.raises(ValueError, match='missing_character'):
        adapter.player(999901)
    training.units[100101]['unique_equipment'] = []
    with pytest.raises(ValueError, match='unique_equipment'):
        adapter.player(100101)
    training.units[100201]['equip_levels'][1] = None
    with pytest.raises(ValueError, match='incomplete_equipment'):
        adapter.player(100201)
    with pytest.raises(ValueError, match='database_version'):
        inputs.Inputs(database, replace(training, version='old'))


def reply(request, **changes):
    row = dict(Success=True, CurrentSeed=request['Settings']['RandomSeed'], Result=0, BattleFrames=1800,
               PlayerList=list(reversed(request['PlayerList'])),
               EnemyList=[dict(enemyid=i) for i in (*request['GuildEnemyList'], 770900501)])
    return dict(row, **changes)


def test_identical_seeds_per_candidate_and_actual_timer_distributions(tmp_path, database, training, monkeypatch):
    app = calc.Calculator(tmp_path, 'unused', database, training)
    app.inputs = inputs.Inputs(database, training)
    app.port, app.process = 9999, NS(poll=lambda: None)
    teams = [ROSTER[:5], ROSTER[1:]]
    def respond(port, payload, n, timeout):
        rows = json.loads(payload)
        assert n == len(rows) == 6 and timeout == 15 and port == 9999
        assert [r['Settings']['RandomSeed'] for r in rows] == list(calc.SEEDS)*2
        return [reply(row, Result=1 if i==1 else 0, BattleFrames=1800+60*i) for i, row in enumerate(rows)]
    monkeypatch.setattr(runtime, '_post', respond)
    before, after = app.compare(QUEST, context(), teams, (41,), 5)
    assert before.team == teams[0] and before.wins == 2 and before.samples == 3
    assert before.remaining == 59 and before.deviation == 1 and before.coins == 590
    assert after.wins == 3 and after.remaining == 56 and after.coins == 840
    with pytest.raises(ValueError, match='batch_size'):
        app.compare(QUEST, context(), teams, (41,), 5, seeds=(11, 11))


@pytest.mark.parametrize('bad', [
    {'Success': False}, {'BattleFrames': 0}, {'BattleFrames': 5401}, {'Result': True},
    {'Result': 3}, {'CurrentSeed': 111}, {'PlayerList': []}, {'EnemyList': []}, {'EnemyList': None}, {'PlayerList': None},
])
def test_bad_simulation_never_counts_as_a_win(bad, database, training):
    req = inputs.Inputs(database, training).battle(QUEST, context(), ROSTER[:5], (), 31)
    with pytest.raises(ValueError):
        calc.summarize(QUEST, [req], [reply(req, **bad)], 5)
    assert calc.summarize(dict(QUEST, quest_type=3, area=5), [req], [reply(req)], 5)[0].coins == 0
    assert calc.summarize(dict(QUEST, quest_type=3, area=3), [req], [reply(req)], 5)[0].coins == 2900


def test_failed_start_releases_clan_cache_and_cleans_up(tmp_path, database, training, monkeypatch):
    closed = []
    @contextmanager
    def start(*args):
        try:
            yield NS(poll=lambda: 0), object()
        finally:
            closed.append(True)
    def fail(*args):
        raise runtime.CalculatorError('timeout')
    monkeypatch.setattr(runtime, 'server_process', start)
    monkeypatch.setattr(runtime, '_await_port', fail)
    for i in (1, 2):
        app = calc.Calculator(tmp_path, 'unused', database, training)
        with pytest.raises(runtime.CalculatorError, match='timeout'):
            app.open()
        assert app.stopped.is_set() and len(closed) == i
    with runtime._quota_lock(app.cache / '.maa-simulation.lock'):
        with pytest.raises(runtime.CacheBusy):
            calc.Calculator(tmp_path, 'unused', database, training).open()


def test_verified_offline_import_selects_server_only_and_damage_preserves_local_copy(tmp_path, monkeypatch):
    archive = tmp_path / setup.PACKAGE
    prefix = setup.VERSION + '/'
    with zipfile.ZipFile(archive, 'w') as fp:
        fp.writestr(prefix+'server/'+runtime._SERVER, b'server')
        fp.writestr(prefix+'server/Data/core', b'asset')
        fp.writestr(prefix+'server/Models/weight', b'weights')
        fp.writestr(prefix+'server/notes.txt', b'ignored')
        fp.writestr(prefix+'PCRGuildCalculator_Data/StreamingAssets/Datas/rainbow.json', b'dictionary')
    monkeypatch.setattr(setup, 'PACKAGE_SIZE', archive.stat().st_size)
    monkeypatch.setattr(setup, 'PACKAGE_SHA256', hashlib.sha256(archive.read_bytes()).hexdigest())
    def check(exe):
        assert exe.read_bytes() == b'server'
        assert (exe.parent / runtime._DICTIONARY).read_bytes() == b'dictionary'
        assert (exe.parent / 'Models/weight').read_bytes() == b'weights'
        assert not (exe.parent / 'notes.txt').exists()
    monkeypatch.setattr(runtime, 'verify_install', check)
    monkeypatch.setattr(setup, 'urlopen', lambda *a, **k: pytest.fail('unexpected network'))
    exe = setup.install(tmp_path, archive)
    assert setup.install(tmp_path) == exe
    archive.write_bytes(b'X' * setup.PACKAGE_SIZE)
    with pytest.raises(runtime.CalculatorError, match='校验'):
        setup.install(tmp_path, archive)
    check(exe)


def test_explicit_missing_and_offline_states(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert setup.prepare(tmp_path, 'trial') == 'missing'
    def offline(*args, **kwargs):
        raise URLError('offline')
    monkeypatch.setattr(setup, 'urlopen', offline)
    assert setup.main(['download']) == 1
    assert json.loads(capsys.readouterr().out)['status'] == 'network'
    assert not setup.location(tmp_path).exists()


def test_normal_pools_fit_one_mixed_batch_with_identical_samples(tmp_path, database, training, monkeypatch):
    app = calc.Calculator(tmp_path, 'unused', database, training)
    app.inputs = inputs.Inputs(database, training)
    app.port, app.process = 9999, NS(poll=lambda: None)
    teams = [ROSTER[:5], ROSTER[1:], ROSTER[:4] + (ROSTER[-1],)]
    pool = tuple(dict(QUEST, quest_id=QUEST['quest_id'] + i, enemy_ids=[172+i]) for i in range(3))
    def respond(port, payload, n, timeout):
        rows = json.loads(payload)
        assert n == len(rows) == 27
        assert [r['Settings']['RandomSeed'] for r in rows] == list(calc.SEEDS)*9
        return [reply(r, Result=int(i<9), BattleFrames=60*(25 + i//9)) for i,r in enumerate(rows)]
    monkeypatch.setattr(runtime, '_post', respond)
    result = app.compare(pool, context(), teams, (41,), 5)
    assert len(result) == 3
    assert all(t.wins == 6 and t.samples == 9 and t.remaining == 63.5 and t.coins == 635 for t in result)
    with pytest.raises(ValueError, match='quest_context'):
        app.compare((*pool[:2], dict(QUEST, quest_type=3)), context(), teams, (), 5)


def test_preparation_covers_borrowed_roster_and_does_not_need_an_account():
    roles = {i: {} for i in range(26)}
    quests = {i: dict(QUEST, quest_id=i, wave_total_hp=100*i) for i in range(1, 4)}
    quests[7] = dict(QUEST, quest_id=7, quest_type=2)
    models = NS(catalog=NS(version=VERSION, rows=dict(units=roles, quests=quests)))
    seen, battles, status = set(), [], []
    def compare(quest, ctx, teams, enhancements, guild, *, timeout, seeds):
        assert ctx['difficulty'] == 5 and len(seeds) == len(teams) == 1
        assert list(teams[0]) == ctx['owned_unit_ids']
        assert quest['quest_id'] == ctx['quest_id']
        battles.append(ctx['quest_id'])
        seen.update(teams[0])
    app = NS(inputs=NS(npc=roles), compare=compare)
    setup.prepare_assets(app, models, lambda i, total: status.append((i, total)))
    assert seen == roles.keys() and battles == [1, 2, 3, 7, 1, 2]
    assert status == [(i+1, 6) for i in range(6)]


def test_optional_relic_effect_actor_does_not_hide_wrong_or_missing_enemies(database, training):
    req = inputs.Inputs(database, training).battle(QUEST, context(), ROSTER[:5], (), 31)
    row = reply(req)
    row['EnemyList'].insert(1, dict(enemyid=770999901))
    assert calc.summarize(QUEST, [req], [row], 5)[0].wins == 1
    for changed in (row['EnemyList'][1:], row['EnemyList'][:-1], row['EnemyList'] + [dict(enemyid=770999901)],
                    row['EnemyList'] + [dict(enemyid=770999999)]):
        with pytest.raises(ValueError, match='invalid_result'):
            calc.summarize(QUEST, [req], [dict(row, EnemyList=changed)], 5)
