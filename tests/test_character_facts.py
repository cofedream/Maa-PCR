"""Unit facts read through pcr-data's public unit query."""
import sqlite3

import pytest
from pcr_data import DatabaseError as PcrDatabaseError

from pcr_maa.character import facts as character_facts

from helpers.master_builder import master


def test_nonfinite_and_unknown_unit_facts_do_not_invent_positions(tmp_path):
    path = tmp_path / 'facts.db'
    master(path)
    with sqlite3.connect(path) as connection:
        connection.execute('UPDATE unit_data SET atk_type=99, search_area_width=-1 WHERE unit_id=100101')
    facts = character_facts.read_unit_facts(path)
    assert '1001' not in facts
    assert facts['1003']['position'] == 250
    with pytest.raises(TypeError):
        facts['1003']['position'] = 10


def test_cancel_interrupts_before_returning_facts(tmp_path):
    path = tmp_path / 'source.db'
    master(path)
    with pytest.raises(PcrDatabaseError, match='database_update_cancelled'):
        character_facts.read_unit_facts(path, cancelled=lambda: True)


def test_missing_database_reports_pcr_data_database_error(tmp_path):
    with pytest.raises(PcrDatabaseError):
        character_facts.read_unit_facts(tmp_path / 'missing.db')
