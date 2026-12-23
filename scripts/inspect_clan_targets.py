"""Inspect one CN clan battle lap in a restored master database for calibration review."""
import argparse
from contextlib import closing
from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pcr_maa.clan_calculator_master import cached_master_identity as cached_master_identity, read_boss


def _one(rows, label):
    if len(rows) != 1:
        raise ValueError(f'Expected one {label}, found {len(rows)}')
    return rows[0]


def inspect(db, day, lap, *, include_levels=False):
    if lap < 1:
        raise ValueError('Lap must be positive')
    db.row_factory = sqlite3.Row
    period = _one(db.execute("""
        SELECT clan_battle_id, start_time, end_time FROM clan_battle_period
        WHERE ? BETWEEN substr(start_time, 1, 10) AND substr(end_time, 1, 10)
    """, (day.strftime('%Y/%m/%d'),)).fetchall(), 'battle period for this CN calendar date')
    battle_id = period['clan_battle_id']
    maps = db.execute("""
        SELECT * FROM clan_battle_2_map_data WHERE clan_battle_id = ?
        AND lap_num_from > 0 ORDER BY lap_num_from
    """, (battle_id,)).fetchall()
    selected = _one([row for row in maps if row['lap_num_from'] <= lap
                     and (row['lap_num_to'] == -1 or lap <= row['lap_num_to'])], 'map for this lap')
    bosses = [read_boss(db, selected, slot, include_levels=include_levels) for slot in range(1, 6)]
    return {
        'cn_calendar_date': day.isoformat(), 'period': dict(period), 'lap': lap, 'phase': selected['phase'],
        'lap_ranges': [{'phase': row['phase'], 'first': row['lap_num_from'],
                        'last': None if row['lap_num_to'] == -1 else row['lap_num_to']} for row in maps],
        'bosses': bosses,
    }


def database_identity(path, manifest_path=None):
    with path.open('rb') as source:
        identity = {'sha256': hashlib.file_digest(source, 'sha256').hexdigest()}
    if manifest_path:
        manifest = json.loads(manifest_path.read_bytes())
        if (manifest['checksum_sha256'] != identity['sha256'] or manifest['size_bytes'] != path.stat().st_size):
            raise ValueError('Database does not match the supplied manifest')
        identity['content_version'] = manifest['db_version']
    return identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path, help='existing, restored CN master SQLite database')
    parser.add_argument('--date', required=True, type=date.fromisoformat, help='CN calendar date (YYYY-MM-DD)')
    parser.add_argument('--lap', required=True, type=int)
    parser.add_argument('--manifest', type=Path, help='optional release manifest to verify file size and digest')
    args = parser.parse_args()
    try:
        identity = database_identity(args.database, args.manifest)
        with closing(sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
            result = inspect(db, args.date, args.lap)
    except (KeyError, OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
    print(json.dumps({'database': identity, **result}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
