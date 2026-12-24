"""Small SQLite stand-ins for the CN master, shared by database and character tests.

The character tests exercise pcr-data verification and fact extraction; the
minimal master carries the unit fields plus the schema tables pcr-data expects.
"""
import sqlite3

from pcr_data.database import REQUIRED_DATABASE_SCHEMA


def master(path, *, position=200, attack=1):
    """Write a minimal, readable CN master that passes pcr-data verification."""
    with sqlite3.connect(path) as connection:
        schemas = {
            'unit_data': 'unit_id INTEGER PRIMARY KEY, unit_name TEXT, atk_type INTEGER, search_area_width INTEGER',
            'unit_skill_data': 'unit_id INTEGER PRIMARY KEY, union_burst_1 INTEGER, main_skill_1 INTEGER, ex_skill_1 INTEGER',
            'skill_data': 'skill_id INTEGER PRIMARY KEY, name TEXT, description TEXT, skill_action_1 INTEGER',
            'skill_action': 'action_id INTEGER PRIMARY KEY, action_type INTEGER, target_assignment INTEGER, action_detail_1 INTEGER',
        }
        for name, definition in schemas.items():
            connection.execute('CREATE TABLE ' + name + '(' + definition + ')')
        for table, columns in REQUIRED_DATABASE_SCHEMA.items():
            if table in schemas:
                continue
            definition = ', '.join('"' + column + '" INTEGER' for column in columns)
            connection.execute('CREATE TABLE "' + table + '" (' + definition + ')')
        connection.executemany('INSERT INTO unit_data VALUES (?, ?, ?, ?)',
            [(100101, '日和', attack, position), (100301, '怜', 1, 250), (100199, 'NPC', 1, 10)])
        connection.execute('INSERT INTO unit_skill_data VALUES (100101, 1001011, 1001012, 1001013)')
        connection.execute("INSERT INTO skill_data VALUES (1001011, 'skill', 'description', 100101101)")
        connection.execute('INSERT INTO skill_action VALUES (100101101, 1, 1, 0)')
        connection.execute('CREATE TABLE padding(content BLOB)')
        connection.execute('INSERT INTO padding VALUES(zeroblob(1000000))')
    return path.read_bytes()
