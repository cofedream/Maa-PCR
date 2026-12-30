from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sqlite3
from types import SimpleNamespace as NS

import numpy as np
import pytest
from pcr_data import DataError

from pcr_maa.labyrinth import screen_quest as quest
from pcr_maa.database import DatabaseSnapshot


@pytest.fixture
def catalog(tmp_path):
    path = tmp_path / 'fixture.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
          CREATE TABLE labyrinth_quest_data(quest_id INTEGER, quest_type INTEGER, wave_group_id INTEGER);
          CREATE TABLE labyrinth_wave_group_data(wave_group_id INTEGER, enemy_id_1 INTEGER,
              enemy_id_2 INTEGER, enemy_id_3 INTEGER, enemy_id_4 INTEGER, enemy_id_5 INTEGER);
          CREATE TABLE labyrinth_enemy_parameter(enemy_id INTEGER, name TEXT);
          INSERT INTO labyrinth_enemy_parameter VALUES (1,'幽灵领主'),(2,'好朋友X');
          INSERT INTO labyrinth_wave_group_data VALUES (101,1,0,0,0,0),(102,2,0,0,0,0),(103,1,2,0,0,0);
          INSERT INTO labyrinth_quest_data VALUES
              (770120101,2,101),(770120201,2,102),(770120301,2,102),
              (770220101,2,101),(770320101,2,103),(770320201,2,101),
              (770110101,1,101),(770330101,3,101);
        """)
    master = tmp_path / '202611131613.db'
    path.rename(master)
    snapshot = DatabaseSnapshot(version='202611131613',
                                sha256=sha256(master.read_bytes()).hexdigest(),
                                path=str(master))
    return tmp_path, snapshot


def test_single_enemy_index_scopes_region_and_kind_and_keeps_ambiguity(catalog):
    directory, snapshot = catalog
    assert quest._index(snapshot) == {
        (1, '幽灵领主'): {770120101}, (1, '好朋友X'): {770120201, 770120301},
        (2, '幽灵领主'): {770220101},
    }
    assert quest._index(DatabaseSnapshot(version='202610010000', sha256=snapshot.sha256,
                                         path=snapshot.path)) == {}
    assert quest._index(DatabaseSnapshot(version=snapshot.version, sha256=snapshot.sha256)) == {}
    port = NS(_single_ex_quests=quest._index(snapshot))
    assert quest.single_ex_guide(port, 1, 770120101).id == 'ghost_lord'
    assert quest.single_ex_guide(port, 1, 770120201) is None  # ambiguous name
    assert quest.single_ex_guide(port, 3, 770320201) is None  # also in a multi-enemy quest


def test_changed_same_version_database_is_rejected_before_ex_query(catalog, monkeypatch):
    _, snapshot = catalog
    with closing(sqlite3.connect(snapshot.path)) as db:
        db.execute("UPDATE labyrinth_enemy_parameter SET name='替换角色' WHERE enemy_id=1")
        db.commit()

    def unexpected_query(*args, **kwargs):
        pytest.fail('a different database was passed to the EX query')

    monkeypatch.setattr(quest, 'read_labyrinth_ex_quest_enemies', unexpected_query)
    assert quest._index(snapshot) is None


def test_ex_query_discards_rows_if_same_version_file_changes_during_read(catalog, monkeypatch):
    directory, snapshot = catalog
    master = Path(snapshot.path)
    replacement = directory / 'other.db'
    replacement.write_bytes(master.read_bytes())
    with closing(sqlite3.connect(replacement)) as db:
        db.execute('UPDATE labyrinth_quest_data SET quest_id=770120999 WHERE quest_id=770120101')
        db.commit()
    read = quest.read_labyrinth_ex_quest_enemies

    def swap_while_reading(path, **kwargs):
        # Windows may prevent replacement while the reader holds the file.
        replacement.replace(master)
        return read(path, **kwargs)

    monkeypatch.setattr(quest, 'read_labyrinth_ex_quest_enemies', swap_while_reading)
    assert quest._index(snapshot) is None


@pytest.mark.parametrize('unchanged_metadata', [False, True])
def test_ex_query_discards_in_place_change_during_read(catalog, monkeypatch, unchanged_metadata):
    _, snapshot = catalog
    if unchanged_metadata:
        # Equal-size writes in one clock tick may leave identical file metadata.
        first = Path(snapshot.path).stat()
        monkeypatch.setattr(quest, 'os', NS(path=quest.os.path, fstat=lambda fd: first))
    read = quest.read_labyrinth_ex_quest_enemies

    def edit_while_reading(path, **kwargs):
        with closing(sqlite3.connect(path)) as db:
            db.execute('UPDATE labyrinth_quest_data SET quest_id=770120999 WHERE quest_id=770120101')
            db.commit()
        return read(path, **kwargs)

    monkeypatch.setattr(quest, 'read_labyrinth_ex_quest_enemies', edit_while_reading)
    assert quest._index(snapshot) is None


def test_ex_query_rejects_unhashed_wal_rows(catalog):
    _, snapshot = catalog
    path = Path(snapshot.path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
        snapshot = replace(snapshot, sha256=sha256(path.read_bytes()).hexdigest())
        db.execute('UPDATE labyrinth_quest_data SET quest_id=770120999 WHERE quest_id=770120101')
        db.commit()
        assert sha256(path.read_bytes()).hexdigest() == snapshot.sha256
        assert any(row.quest_id == 770120999 for row in quest.read_labyrinth_ex_quest_enemies(path))
        assert quest._index(snapshot) is None


def test_empty_wal_from_an_open_reader_does_not_hide_the_index(catalog):
    _, snapshot = catalog
    path = Path(snapshot.path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
    snapshot = replace(snapshot, sha256=sha256(path.read_bytes()).hexdigest())
    reader = sqlite3.connect(path)
    try:
        reader.execute('SELECT count(*) FROM labyrinth_quest_data').fetchone()
        wal = path.with_suffix('.db-wal')
        assert wal.is_file() and wal.stat().st_size == 0
        assert quest._index(snapshot)[(1, '幽灵领主')] == {770120101}
    finally:
        reader.close()


def test_transient_index_failure_is_not_cached_for_the_run(catalog, monkeypatch):
    directory, snapshot = catalog
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    port = NS(tasker=NS(controller=NS(cached_image=image)))
    scene = NS(kind='ex_challenge', payload={
        'same_frame': True, 'frame_pixel_sha256': sha256(image.tobytes()).hexdigest()})
    read = quest.read_labyrinth_ex_quest_enemies
    failed = False

    def unavailable_once(path, **kwargs):
        nonlocal failed
        if not failed:
            failed = True
            raise DataError('temporary read failure')
        return read(path, **kwargs)

    monkeypatch.setattr(quest, 'read_labyrinth_ex_quest_enemies', unavailable_once)
    monkeypatch.setattr(quest, '_read_name', lambda *args: '幽灵领主')
    token = quest.DATABASE_SNAPSHOT.set(snapshot)
    try:
        assert quest.observe_quest_id(port, scene, 1) is None
        assert not hasattr(port, '_single_ex_quests')
        assert quest.observe_quest_id(port, scene, 1) == 770120101
    finally:
        quest.DATABASE_SNAPSHOT.reset(token)


def test_single_enemy_observation_uses_same_frame_and_exact_complete_name(catalog, monkeypatch):
    directory, snapshot = catalog
    image = np.zeros((720,1280,3), dtype=np.uint8)
    port = NS(master_directory=directory, tasker=NS(controller=NS(cached_image=image)))
    scene = NS(kind='ex_challenge', payload={'same_frame': True, 'frame_pixel_sha256': sha256(image.tobytes()).hexdigest()})
    calls = []

    def unreadable(*args):
        pytest.fail('unqualified challenge should not invoke OCR')

    with monkeypatch.context() as changes:
        changes.setattr(quest, '_read_name', unreadable)
        assert quest.observe_quest_id(port, NS(kind='boss_challenge'), 1) is None
        assert quest.observe_quest_id(port, scene, None) is None
        assert quest.observe_quest_id(port, scene, 1) is None  # No frozen database.
    del port._single_ex_quests
    token = quest.DATABASE_SNAPSHOT.set(snapshot)
    try:
        names = iter(['幽灵领主', '好朋友X', '幽灵'])
        def read(*args):
            calls.append(1)
            return next(names)
        monkeypatch.setattr(quest, '_read_name', read)
        assert quest.observe_quest_id(port, scene, 1) == 770120101
        monkeypatch.setattr(quest, '_index', lambda *_: pytest.fail('EX index should be cached'))
        assert quest.observe_quest_id(port, scene, 1) == 770120101
        assert len(calls) == 1
        # First pixel of the established SingleName ROI. The new image has to
        # match the scene classifier's frame before names may be read again.
        image[367,347,0] = 10
        assert quest.observe_quest_id(port, scene, 1) is None
        assert len(calls) == 1
        scene.payload['frame_pixel_sha256'] = sha256(image.tobytes()).hexdigest()
        assert quest.observe_quest_id(port, scene, 1) is None  # Two candidate quests.
        assert quest.observe_quest_id(port, scene, 2) is None  # Partial OCR name.
        assert len(calls) == 3
    finally:
        quest.DATABASE_SNAPSHOT.reset(token)
