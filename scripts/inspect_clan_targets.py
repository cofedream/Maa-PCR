"""Inspect one CN clan battle lap through pcr-data's clan battle queries."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pcr_data import (
    DataError,
    read_clan_battle_boss,
    read_clan_battle_maps,
    read_clan_battle_periods,
)
from pcr_maa.clan_calculator_master import cached_master_identity as cached_master_identity


def _one(rows, label):
    if len(rows) != 1:
        raise ValueError(f'Expected one {label}, found {len(rows)}')
    return rows[0]


def _phase_number(value):
    if isinstance(value, str) and len(value) == 1 and 'A' <= value <= 'Z':
        return ord(value) - ord('A') + 1
    return value


def inspect(db_path, day, lap, *, include_levels=False):
    if lap < 1:
        raise ValueError('Lap must be positive')
    day_text = day.strftime('%Y/%m/%d')
    try:
        periods = read_clan_battle_periods(db_path)
    except DataError as error:
        raise ValueError(str(error)) from error
    period = _one([row for row in periods
                   if row.start_time[:10] <= day_text <= row.end_time[:10]],
                  'battle period for this CN calendar date')
    try:
        maps = read_clan_battle_maps(db_path, period.clan_battle_id)
    except DataError as error:
        raise ValueError(str(error)) from error
    selected = _one([row for row in maps if row.lap_num_from <= lap
                     and (row.lap_num_to is None or lap <= row.lap_num_to)], 'map for this lap')
    bosses = []
    for slot in range(1, 6):
        try:
            boss = read_clan_battle_boss(db_path, selected.map_id, slot)
        except DataError as error:
            raise ValueError(str(error)) from error
        row = dict(slot=boss.slot, boss_id=boss.boss_id, wave_group_id=boss.wave_group_id,
                   enemy_id=boss.enemy_id, unit_id=boss.unit_id, name=boss.name)
        if include_levels:
            row['level'] = boss.level
        bosses.append(row)
    return {
        'cn_calendar_date': day.isoformat(),
        'period': {'clan_battle_id': period.clan_battle_id, 'start_time': period.start_time,
                   'end_time': period.end_time},
        'lap': lap,
        'phase': _phase_number(selected.phase),
        'lap_ranges': [{'phase': _phase_number(row.phase), 'first': row.lap_num_from,
                        'last': row.lap_num_to} for row in maps],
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
        result = inspect(args.database, args.date, args.lap)
    except (KeyError, OSError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
    print(json.dumps({'database': identity, **result}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
