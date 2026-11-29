from copy import deepcopy

import pytest

from pcr_maa.clan_battle import load_snapshot, plan_hash, validate_plan
from pcr_maa.clan_trial_identity import trial_identity, trial_job_key
from test_clan_battle import plan


@pytest.fixture
def sample(plan):
    validated = validate_plan(plan)
    snapshot = load_snapshot(validated)
    snapshot['account'] = {'attribute_levels': [{'talent_id': 1, 'level': 50}]}
    snapshot['units'][0].update(level=250, rank=30, skills={'ub': 249},
        equipment_count=4, unique_equipment=[
            {'slot': 1, 'is_equipped': True, 'level': 200},
            {'slot': 2, 'is_equipped': False, 'level': 0}])
    return validated, snapshot


def key(plan, snapshot):
    return trial_identity(plan, snapshot, battle_speed=2, actual_phase='C')


def test_same_source_relocated_and_refreshed_observation_reuse_actual_trial(sample):
    job, snapshot = sample
    old = key(job, snapshot)
    snapshot.update(observed_at='2026-11-28T09:00:00+08:00', nickname='fresh local label')
    snapshot['units'].append({'unit_id': 987601, 'level': 370})
    snapshot['unknown_fields'].extend(['units.987601.skills', 'units.987601.unique_equipment'])
    snapshot['units'].reverse()
    job.update(reference_damage=1, team_label='display only')
    job['snapshot'] = {'path': 'new snapshot', 'sha256': '1' * 64}
    job['source']['image_path'] = 'same original, different path'
    job['stars'].reverse()
    job['unit_ids'].reverse()
    assert key(job, snapshot) == old


@pytest.mark.parametrize(('field', 'value'), [
    ('skills', {'ub': 250}), ('level', 251), ('rank', 31), ('equipment_count', 5),
    ('unique_equipment', [{'slot': 1, 'is_equipped': True, 'level': 201},
                          {'slot': 2, 'is_equipped': False, 'level': 0}]),
    ('unique_equipment', [{'slot': 1, 'is_equipped': True, 'level': 200},
                          {'slot': 2, 'is_equipped': True, 'level': 1}]),
    ('ex_equipment', [{'slot': 1, 'is_equipped': True, 'equipment_id': 1}]),
])
def test_a_change_in_one_of_the_five_invalidates_historical_trial(sample, field, value):
    job, snapshot = sample
    old = key(job, snapshot)
    snapshot['units'][0][field] = value
    assert key(job, snapshot) != old


def test_global_progress_or_change_in_known_fields_invalidates(sample):
    job, snapshot = sample
    old = key(job, snapshot)
    different = deepcopy(snapshot)
    different['account']['attribute_levels'][0]['level'] += 1
    assert key(job, different) != old
    different = deepcopy(snapshot)
    different['unknown_fields'].append(f'units.{job["unit_ids"][0]}.ex_equipment')
    assert key(job, different) != old


def test_different_valid_jobs_can_use_the_same_fight_and_apply_their_own_target(sample):
    first, snapshot = sample
    other = deepcopy(first)
    other.update(phase='C', round_min=7, round_max=None, support_mode='none', reference_damage=14000000)
    other['source'].update(bvid='BV1pBsT6oEnL', cid=112233, page=4, job_id='other-author-row',
                           url='https://www.bilibili.com/video/BV1pBsT6oEnL/?p=4')
    other['confirmed_for'] = plan_hash(other)
    validate_plan(other)
    assert trial_job_key(first, battle_speed=2, actual_phase='C') != trial_job_key(other, battle_speed=2)
    assert key(first, snapshot) == key(other, snapshot)


@pytest.mark.parametrize('field,value', [('boss', 4), ('period', '2026-10')])
def test_same_five_on_different_boss_or_event_cannot_share_damage(sample, field, value):
    job, snapshot = sample
    old = key(job, snapshot)
    job[field] = value
    assert key(job, snapshot) != old


def test_fixed_sets_target_phase_and_speed_bind_the_fight(sample):
    job, snapshot = sample
    old = key(job, snapshot)
    assert trial_identity(job, snapshot, battle_speed=2, actual_phase='B') != old
    assert trial_identity(job, snapshot, battle_speed=1, actual_phase='C') != old
    with pytest.raises(ValueError, match='phase_unverified'):
        trial_job_key(job, battle_speed=2)
    job['set_by_unit'][str(job['unit_ids'][0])] = False
    assert key(job, snapshot) != old
    job['auto'] = False
    with pytest.raises(ValueError, match='unsupported'):
        key(job, snapshot)


def test_wrong_account_or_incomplete_owned_five_cannot_reuse(sample):
    job, snapshot = sample
    wrong = dict(snapshot, account_id='432154')
    with pytest.raises(ValueError, match='snapshot_mismatch'):
        key(job, wrong)
    snapshot['units'].pop()
    with pytest.raises(ValueError, match='owned_team_mismatch'):
        key(job, snapshot)


@pytest.mark.parametrize('kind', ['web_capture', 'game_capture'])
def test_capture_source_uses_the_original_except_local_image_location(sample, kind):
    job, snapshot = sample
    original = dict(kind=kind, region='CN', job_id='sample-fifth-row',
                    image_path='first/location.png', image_sha256='a' * 64,
                    reference_damage=125000000, settings_origin='author')
    if kind == 'web_capture':
        original['url'] = 'https://example.org/clan/november'
    job['source'] = original
    previous_fight = key(job, snapshot)
    before = trial_job_key(job, battle_speed=2, actual_phase='C')
    job['source'] = dict(original, image_path='new/location.png')
    assert trial_job_key(job, battle_speed=2, actual_phase='C') == before
    changes = dict(region='JP', job_id='sample-sixth-row', image_sha256='b' * 64,
                   reference_damage=130000000, settings_origin='player_trial')
    if kind == 'web_capture':
        changes['url'] = 'https://example.org/clan/october'
    for name, value in changes.items():
        job['source'] = {**original, name: value}
        assert trial_job_key(job, battle_speed=2, actual_phase='C') != before, name
        assert key(job, snapshot) == previous_fight, name
    job['source'] = dict(original, kind='unsupported')
    with pytest.raises(ValueError, match='source_unsupported'):
        trial_job_key(job, battle_speed=2, actual_phase='C')
