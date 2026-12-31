"""Build just the R3 unit features from the account owner's verified CN database.

R3 feature order is specified by the pinned feature_pack.json (schema 2).
All learned IDs and all non-unit tensors belong to that release. A new CN
database can replace only the unit data and only after the other inputs match.
No cache file, module discovery, database update, or model download happens here.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
from statistics import fmean, pstdev
from time import monotonic

from .battle_estimator import EstimationError

# The training release carries all the original IDs and names. These are the
# two additional identities in the separately verified CN compatibility pack.
SOURCE_DB = '202611131613'
CANDIDATE_DB = '202612111840'
KNOWN_ADDITIONS = {136301: '美空（圣诞节）', 136401: '优衣（圣诞节）'}
_CURRENT_UNITS = '15814999279a296acb36727d4f889f146efd8b15bc05e1d515b9c90387c3baf5'

# Fingerprint of the projections below for the reviewed CN 202612111840
# database. Its non-unit catalog is identical to that of the signed-off R3
# feature pack. SQL row order and column layout are deliberately irrelevant.
_ENVIRONMENT = '7971cda40368a8a0b3581a5d4783bc2c3914b3a175ea84e1e4c3e4c33c1c8506'
_TABLES = (
    'labyrinth_enemy_parameter', 'labyrinth_difficulty_enemy_data', 'labyrinth_wave_group_data',
    'labyrinth_quest_data', 'labyrinth_relic', 'labyrinth_relic_effect', 'labyrinth_relic_effect_group',
    'labyrinth_relic_mark_series', 'labyrinth_relic_mark_effect', 'labyrinth_relic_restrict_group',
    'labyrinth_setting', 'labyrinth_enter_guild', 'labyrinth_difficulty_data', 'labyrinth_enhance_node',
    'labyrinth_enhance_data', 'labyrinth_difficulty_effect',
)
# Select only dependent records in shared tables. Updating a playable unit's
# skill must not invalidate the frozen relic catalog.
_RELIC_SKILLS = 'SELECT effect_value_1 FROM labyrinth_relic_effect WHERE effect_type = 1'
_ACTIONS = ','.join(f'action_{i}' for i in range(1, 11))
_ROSTER = 'SELECT unit_id FROM labyrinth_npc_unit_data'
PANELS = ('hp', 'atk', 'magic_str', 'def', 'magic_def', 'dodge', 'life_steal',
          'hp_recovery_rate', 'energy_recovery_rate', 'energy_reduce_rate')


def _require(ok, reason='catalog_incompatible'):
    if not ok:
        raise EstimationError(reason)


def _canonical(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()


def _environment(db):
    """Include dependencies of the passive skills as well as the visible relic data."""
    digest = hashlib.sha256()

    def include(name, query, params=()):
        rows = []
        total = 0
        for record in db.execute(query, params):
            row = _canonical(dict(record))
            total += len(row)
            _require(len(rows) < 20000 and total <= 16 * 1024 * 1024)
            rows.append(row)
        digest.update(_canonical([name, len(rows)]))
        for row in sorted(rows):
            digest.update(row)

    for table in _TABLES:
        include(table, f'SELECT * FROM {table}')
    for table in ('labyrinth_quest_data_display', 'labyrinth_ex_quest_data_display'):
        include(table, f'SELECT quest_id, quest_name FROM {table}')
    include('ailments', 'SELECT ailment_id, ailment_action, ailment_detail_1 FROM ailment_data')
    include('resists', 'SELECT * FROM resist_data WHERE resist_status_id IN '
                       '(SELECT resist_status_id FROM labyrinth_enemy_parameter)')
    sql = f'SELECT skill_id, {_ACTIONS} FROM skill_data WHERE skill_id IN ({_RELIC_SKILLS})'
    include('relic_skills', sql)
    actions = sorted({a for row in db.execute(sql) for a in row[1:] if a})
    for table in ('skill_action', 'labyrinth_skill_action_replace'):
        include(table, f'SELECT action_id, action_type, action_detail_1 FROM {table} '
                       f'WHERE action_id IN ({",".join("?" for _ in actions)})', actions)
    return digest.hexdigest()


def _records(db, sql, *, first=False):
    records = {}
    for row in db.execute(sql):
        key = row[0]
        _require(type(key) is int and key > 0 and len(records) < 200000)
        if key in records:
            _require(first)
        else:
            records[key] = row
    return records


def _mechanisms(row):
    """Convert CN action categories into schema-2 flags in trained tensor order."""
    kind, style, side, target, spread, area, description = row
    _require(all(type(v) is int for v in row[:6]) and isinstance(description, str))
    ally = side == 2 and target != 3
    stat = style if kind == 10 else None
    charge = (kind == 16 and style != 2) or kind in (48, 96)
    text = (description or '').upper()
    drain = bool(re.search('减少|降低|削减', text) and re.search('技能值|TP', text)
                 and not re.search('降低量|降低效果量', text))
    return (
        kind in (9, 79, 110, 128, 129), kind in (11, 12, 13, 61, 62, 69, 116),
        kind in (6, 73), kind in (20, 116), kind in (2, 3, 52, 55),
        charge, (kind == 16 and style == 2) or drain, kind in (4, 37, 48),
        kind in (49, 58), kind in (1, 36) and (spread > 0 or area >= 2),
        stat == 21 and side == 1, stat == 41 and side == 1,
        (kind, style, side) == (8, 2, 2), stat == 10 and ally, stat == 30 and ally,
        stat in (60, 70, 140, 141), kind == 78 or (stat == 141 and side == 1), charge and ally,
    )


def _unit_skills(db, roster):
    # Variant patterns are ordered explicitly. The main pattern's first three
    # steps determine opening behaviour, independently of later abilities.
    patterns = _records(db, 'SELECT unit_id, atk_pattern_1, atk_pattern_2, atk_pattern_3 '
                            f'FROM unit_attack_pattern WHERE unit_id IN ({_ROSTER}) ORDER BY pattern_id',
                        first=True)
    slots = {}
    for row in db.execute(f'SELECT * FROM unit_skill_data WHERE unit_id IN ({_ROSTER})'):
        uid = row['unit_id']
        _require(uid not in slots)
        slots[uid] = dict(row)
    _require(slots.keys() == patterns.keys() == roster.keys())
    alternate = defaultdict(set)
    for skill, other in db.execute('SELECT skill_id, rf_skill_id FROM unit_skill_data_rf'):
        if skill and other:
            alternate[skill].add(other)
    linked = _records(db, f'SELECT skill_id, {_ACTIONS} FROM skill_data')
    projection = ('SELECT action_id, action_type, action_detail_1, target_assignment, target_type, '
                  'target_range, target_area, description FROM ')
    actions = _records(db, projection + 'skill_action')
    replacements = _records(db, projection + 'labyrinth_skill_action_replace')
    actions.update(replacements)
    flags = {}

    def expand(ids):
        all_ids = set(ids)
        for skill_id in ids:
            all_ids.update(alternate.get(skill_id, ()))
        return {a for sid in all_ids for a in linked[sid][1:] if a}

    result = {}
    for uid, skills in slots.items():
        ids = {v for k, v in skills.items() if k != 'unit_id' and v}
        _require(ids and all(type(i) is int and i > 0 for i in ids))
        all_actions = expand(ids)
        _require(all_actions)
        for aid in all_actions:
            if aid not in flags:
                flags[aid] = _mechanisms(actions[aid][1:])
        initial = {skills[key] for step in patterns[uid][1:] if step in (1001, 1002)
                   for key in (f'main_skill_{step - 1000}', f'main_skill_evolution_{step - 1000}')
                   if skills[key]}
        quick = any(flags[aid][5] or any(flags[aid][10:13]) for aid in expand(initial))
        effects = tuple(map(any, zip(*(flags[a] for a in all_actions), strict=True)))
        result[uid] = (not all_actions.isdisjoint(replacements), (*effects, quick))
    return result


def _units(db, baseline, facts):
    roster = _records(db, 'SELECT n.unit_id, n.enhance_id, d.unit_name, d.search_area_width, '
                          'd.atk_type, t.talent_id, r.unit_role_id FROM labyrinth_npc_unit_data n '
                          'LEFT JOIN unit_data d ON d.unit_id=n.unit_id '
                          'LEFT JOIN unit_talent t ON t.unit_id=n.unit_id '
                          'LEFT JOIN unit_role_data r ON r.unit_id=n.unit_id ORDER BY n.unit_id')
    _require(set(map(int, baseline['units'])) <= roster.keys() and 1 <= len(roster) <= 1024)
    level, = db.execute('SELECT MAX(unit_level) FROM experience_unit').fetchone()
    _require(type(level) is int and 0 < level <= 9999)
    max_forms = _records(db, f'SELECT unit_id, * FROM unit_rarity WHERE unit_id IN ({_ROSTER}) '
                             'ORDER BY rarity DESC', first=True)
    ranks = _records(db, f'SELECT unit_id, * FROM unit_promotion_status WHERE unit_id IN ({_ROSTER}) '
                         'ORDER BY promotion_level DESC', first=True)
    equipment = defaultdict(set)
    # The CN master dropped the supplemental table in December 2026.
    tables = ['unit_unique_equipment']
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='unit_unique_equip'").fetchone():
        tables.append('unit_unique_equip')
    for table in tables:
        sql = f'SELECT unit_id, equip_slot FROM {table} WHERE equip_id>0 AND unit_id IN ({_ROSTER})'
        for uid, slot in db.execute(sql):
            _require(slot in (1, 2))
            equipment[uid].add(slot)
    flags = _unit_skills(db, roster)
    names = baseline['unit_feat_names']
    _require(len(names) == 49)
    labels = names[17:27] + names[40:]
    result = {}
    features = {}
    for uid, row in roster.items():
        _, upgrade, name, distance, kind, talent, role = row
        _require(100001 <= uid <= 999901 and uid % 100 == 1
                 and type(name) is str and name.strip()
                 and all(type(v) is int for v in (upgrade, distance, kind, talent, role))
                 and upgrade > 0 and 0 < distance <= 9999 and kind in (1, 2)
                 and 1 <= talent <= 5 and 1 <= role <= 8)
        fact = facts.get(str(uid // 100))
        _require(fact and fact.get('position') == distance
                 and fact.get('damageType') == ('PHYSICAL' if kind == 1 else 'MAGIC'), 'catalog_database_mismatch')
        form, rank = max_forms[uid], ranks[uid]
        _require(1 <= form['rarity'] <= 6 and rank['promotion_level'] > 0)
        growth = level + rank['promotion_level']
        panel = [float(form[key]) + float(form[key + '_growth']) * growth + float(rank[key])
                 for key in PANELS]
        _require(all(math.isfinite(v) and abs(v) < 1e10 for v in panel) and panel[0] > 0)
        replaced, skills = flags[uid]
        traits = (form['rarity'] == 6, 1 in equipment[uid], 2 in equipment[uid], replaced)
        result[str(uid)] = dict(unit_id=uid, name=name, search_area_width=distance, atk_type=kind,
                                talent_id=talent, role_id=role, npc_enhance_id=upgrade,
                                has_6star=traits[0], has_ue1=traits[1], has_ue2=traits[2],
                                has_labyrinth_replace=replaced,
                                **dict(zip(('panel_' + k for k in PANELS), panel, strict=True)),
                                mech_flags=dict(zip(labels, skills, strict=True)))
        features[uid] = ([distance / 1000, kind == 1, kind == 2, *traits],
                         [*(math.log1p(max(0., v)) for v in panel[:3]), *panel[3:]],
                         [*skills[:10], *(i == talent for i in range(1, 6)),
                          *(i == role for i in range(1, 9)), *skills[10:]])
    stats = [(fmean(values), pstdev(values)) for values in
             zip(*(panel for _, panel, _ in features.values()), strict=True)]
    for uid, (prefix, panel, suffix) in features.items():
        scaled = [(value - avg) / sd if sd else 0. for value, (avg, sd) in zip(panel, stats, strict=True)]
        result[str(uid)]['static_feats'] = list(map(float, (*prefix, *scaled, *suffix)))
    return result


def _check_identities(baseline, rows, version):
    """Keep the learned index tied to the same CN character across revisions."""
    old = baseline['units']
    _require(baseline['db_version'] == SOURCE_DB and version >= SOURCE_DB)
    _require(all(uid in rows and rows[uid]['name'] == data['name'] for uid, data in old.items()))
    if version == SOURCE_DB:
        _require(rows == old)
    if version >= CANDIDATE_DB:
        _require(all(rows.get(str(uid), {}).get('name') == name for uid, name in KNOWN_ADDITIONS.items()))
    if version == CANDIDATE_DB:
        # Masters restored by other supported SQLite versions can have a
        # different binary layout. Compare normalized unit content only.
        _require(hashlib.sha256(_canonical(rows)).hexdigest() == _CURRENT_UNITS)


def _identity(path):
    info = path.stat()
    _require(path.is_file() and not path.is_symlink() and path.resolve(strict=True) == path
             and 0 < info.st_size <= 512 * 1024 * 1024
             and all(not Path(str(path) + suffix).exists() for suffix in ('-wal', '-journal')),
             'catalog_database_mismatch')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _verify(path, expected):
    with path.open('rb') as stream:
        _require(hashlib.file_digest(stream, 'sha256').hexdigest() == expected, 'catalog_database_mismatch')


def build_candidate(baseline, snapshot):
    """In-memory only. No database reopening by latest version during a run."""
    try:
        version = snapshot.version
        _require(type(version) is str and re.fullmatch('[1-9][0-9]{11}', version)
                 and type(snapshot.sha256) is str and re.fullmatch('[a-f0-9]{64}', snapshot.sha256)
                 and snapshot.path and snapshot.facts, 'catalog_unavailable')
        path = Path(snapshot.path)
        _require(path.is_absolute() and path.name == version + '.db'
                 and not path.as_posix().startswith('//'), 'catalog_database_mismatch')
        before = _identity(path)
        _verify(path, snapshot.sha256)
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True, timeout=0)) as db:
            db.row_factory = sqlite3.Row
            deadline = monotonic() + 8
            db.set_progress_handler(lambda: int(monotonic() > deadline), 10000)
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
            db.execute('PRAGMA query_only=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA temp_store=MEMORY')
            _require(_environment(db) == _ENVIRONMENT)
            rows = _units(db, baseline, snapshot.facts)
            _check_identities(baseline, rows, version)
        _verify(path, snapshot.sha256)
        _require(_identity(path) == before, 'catalog_database_mismatch')
        candidate = dict(baseline, db_version=version, db_sha256=snapshot.sha256,
                         catalog_sha256='', units=rows)
        candidate['catalog_sha256'] = hashlib.sha256(_canonical(candidate)).hexdigest()
        return candidate
    except EstimationError:
        raise
    except sqlite3.OperationalError as exc:
        if getattr(exc, 'sqlite_errorcode', None) == sqlite3.SQLITE_INTERRUPT:
            raise EstimationError('model_timeout') from exc
        raise EstimationError('catalog_unavailable') from exc
    except (OSError, sqlite3.Error, AttributeError, TypeError, LookupError, ValueError, OverflowError) as exc:
        raise EstimationError('catalog_unavailable') from exc
