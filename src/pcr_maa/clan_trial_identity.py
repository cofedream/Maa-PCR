"""Match an authenticated local clan-battle trial to the same formation after a refresh."""
import hashlib
import json


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _battle(plan, battle_speed, actual_phase):
    phase = plan['phase'] if actual_phase is None else actual_phase
    allowed_phases = ('B', 'C') if plan['phase'] == 'BC' else (plan['phase'],)
    if phase not in ('B', 'C', 'D', 'E') or phase not in allowed_phases:
        raise ValueError('clan_trial_phase_unverified')
    if type(battle_speed) is not int or battle_speed not in (1, 2, 4):
        raise ValueError('clan_trial_speed_unverified')
    if (plan['auto'] is not True or plan['switches'] != []
            or plan['support_mode'] not in ('none', 'qsjs') or plan['support_unit_id'] is not None):
        raise ValueError('clan_trial_job_unsupported')
    ids, stars, sets = plan['unit_ids'], plan['stars'], plan['set_by_unit']
    if (len(ids) != 5 or len(set(ids)) != 5 or len(stars) != 5
            or set(sets) != {str(uid) for uid in ids}
            or any(type(uid) is not int or uid <= 0 for uid in ids)
            or any(type(star) is not int or not 1 <= star <= 6 for star in stars)
            or any(type(value) is not bool for value in sets.values())):
        raise ValueError('clan_trial_team_invalid')
    battle = {key: plan[key] for key in ('server', 'account_id', 'content_version', 'period', 'boss', 'auto')}
    battle.update(actual_phase=phase, speed=battle_speed,
                  team=sorted((uid, star, sets[str(uid)]) for uid, star in zip(ids, stars)))
    return battle


def trial_job_key(plan, *, battle_speed, actual_phase=None):
    """Identify one checked source, including its author-defined target range."""
    job = _battle(plan, battle_speed, actual_phase)
    source = plan['source']
    if source.get('kind') in ('web_capture', 'game_capture'):
        original = {key: value for key, value in source.items() if key != 'image_path'}
    elif 'kind' not in source:
        original = {key: source[key] for key in ('bvid', 'cid', 'page', 'at_seconds', 'image_sha256', 'job_id')}
    else:
        raise ValueError('clan_trial_source_unsupported')
    job.update(version=1, phase=plan['phase'], round_min=plan['round_min'],
               round_max=plan['round_max'], support_mode=plan['support_mode'], source=original)
    return _digest(job)


def trial_identity(plan, snapshot, *, battle_speed, actual_phase=None):
    """Fingerprint the five owned units and the available global growth data for a checked plan.

    Callers must verify the input plan, original image and snapshot bindings. Unknown fields
    stay unknown. A newly available value invalidates an old observation just like a change.
    """
    battle = _battle(plan, battle_speed, actual_phase)
    if (snapshot.get('schema_version') != 1
            or any(snapshot.get(key) != plan[key] for key in ('server', 'account_id', 'content_version'))):
        raise ValueError('clan_trial_snapshot_mismatch')
    ids = set(plan['unit_ids'])
    selected = {row['unit_id']: row for row in snapshot['units'] if row['unit_id'] in ids}
    if set(selected) != ids or any(selected[uid].get('battle_rarity') != star
                                    for uid, star in zip(plan['unit_ids'], plan['stars'])):
        raise ValueError('clan_trial_owned_team_mismatch')
    prefixes = ['account', *(f'units.{uid}' for uid in ids)]
    unknown = sorted({field for field in snapshot['unknown_fields']
                      if field == 'units' or any(field == key or field.startswith(key + '.') for key in prefixes)})
    # normalize() already orders equipment slots, attribute levels and role slots. Per-unit
    # records are taken whole so additional normalized equipment fields cannot be silently lost.
    return _digest(dict(version=2, battle=battle, team=[selected[uid] for uid in sorted(ids)],
                        account=snapshot.get('account'), unknown=unknown))
