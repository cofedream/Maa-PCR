"""Regression fixtures for formal result, return and frozen request provenance."""
from copy import deepcopy
import json

import pytest

from pcr_maa.clan_formal_trial_proof import _formal_trial, _native_detail, iter_formal_trials


def receipt(node, page, task, **values):
    detail = dict(page=page, evidence=dict(page=page, calibration_id='sample', frame_pixel_sha256='a' * 64), **values)
    return dict(native_ok=True, tasker_inited=True, task_id=task, nodes=[dict(name=node, completed=True,
                action=dict(success=True), recognition=dict(best=dict(detail=detail)))])


@pytest.fixture
def measurement(tmp_path):
    from pcr_maa.labyrinth.profile import PROFILE_NODE, _LABELS

    job = dict(period='2026-11', account_id='123456789')
    action = dict(kind='regular', phase='D', boss=1, round=24, instance_id='sample-boss')
    identity = {k: v for k, v in action.items() if k != 'kind'}
    observed = dict(**identity, formal=True, period=job['period'])
    target = receipt('CBPage_target', 'target', 1, **observed, health=700, health_max=1000, alive=True, remaining_count=3)
    damage = receipt('CBPage_result', 'result', 10, **observed, damage=605)
    lobby = receipt('CBPage_lobby', 'lobby', 11, period=job['period'], remaining_count=2, cp=900)
    formation = dict(**observed, battle_kind='regular', member_count=5, unit_ids=[1, 2, 3, 4, 5], stars=[5] * 5,
                     evidence=dict(calibration_id='sample', frame_pixel_sha256='c' * 64))
    labels = []
    for (label, (roi, _)), text in zip(_LABELS.items(), ['简介', '生成简介', '变更角色', '玩家ID', job['account_id'], 'ID复制']):
        word = dict(text=text, score=1, box=roi)
        labels.append(dict(name=label, algorithm='OCR', box=roi, detail=dict(all=[word], filtered=[word], best=word)))
    account = dict(native_ok=True, tasker_inited=True, task_id=13, nodes=[dict(name=PROFILE_NODE, completed=True,
                   recognition=labels, action=dict(name=PROFILE_NODE, success=True, raw={}))])
    ready = dict(mode='formal', calibration_id='sample', target=target, formation=formation, account=account)
    result = dict(damage=605, ready=dict(evidence=ready, unit_ids=formation['unit_ids'], stars=formation['stars']),
                  result_evidence=damage, return_verified=True,
                  settings_evidence=dict(observation=dict(source='maa', same_frame=True,
                      frame_pixel_sha256='d' * 64), battle_speed=2),
                  after=dict(cp_evidence=lobby, cp=900, remaining_count=2, observed_at='2026-11-28T02:00:00+08:00'))
    event = dict(operation='clan_battle_regular', action=action, result=result, intent_id='d' * 64,
                 before=dict(remaining_count=3))
    folder = tmp_path / ('run-' + 'e' * 32)
    folder.mkdir()
    source = folder / ('result-' + event['intent_id'] + '.json')
    original = dict(intent_id=event['intent_id'], damage=605, result_evidence=damage,
                    settings_evidence=result['settings_evidence'], start=dict(native_ok=True, tasker_inited=True,
                    task_id=2, nodes=[dict(name='CBStart', completed=True, action=dict(success=True))]))
    source.write_text(json.dumps(original), encoding='utf-8')
    return job, event, source


def test_full_native_measurement_uses_real_target_damage_and_opening(tmp_path, measurement):
    job, event, _ = measurement
    result = _formal_trial(tmp_path, job, event)
    assert (result['actual_phase'], result['target_hp_before'], result['target_hp_max'], result['damage'],
            result['opening_speed']) == ('D', 700, 1000, 605, 2)
    assert result['return_verified'] and result['kind'] == 'formal'
    assert result['observed_at'] == 1795802400


@pytest.mark.parametrize(('maximum', 'expected'), [(605, 605), (1000, 1000), (None, None),
                                                   (200, None), (True, None)])
def test_health_cap_provenance_for_lethal_attacks(tmp_path, measurement, maximum, expected):
    job, event, _ = measurement
    target = event['result']['ready']['evidence']['target']['nodes'][-1]['recognition']['best']['detail']
    target['health'] = 605
    if maximum is None:
        del target['health_max']
    else:
        target['health_max'] = maximum
    trial = _formal_trial(tmp_path, job, event)
    assert trial['target_hp_before'] == trial['damage'] == 605
    assert trial['target_hp_max'] == expected


def test_settled_is_insufficient_without_its_pre_return_file(tmp_path, measurement):
    job, event, source = measurement
    source.unlink()
    assert _formal_trial(tmp_path, job, event) is None


def test_account_comes_from_the_native_profile_frame(tmp_path, measurement):
    job, event, _ = measurement
    assert _formal_trial(tmp_path, dict(job, account_id='987654321'), event) is None


@pytest.mark.parametrize('fault', ['late_start', 'different_result', 'different_settings', 'not_sent'])
def test_independent_owner_receipt_must_belong_to_that_fight(tmp_path, measurement, fault):
    job, event, source = measurement
    raw = json.loads(source.read_text(encoding='utf-8'))
    if fault == 'late_start':
        raw['start']['task_id'] = 12
    elif fault == 'different_result':
        raw['damage'] += 1
    elif fault == 'different_settings':
        raw['settings_evidence']['battle_speed'] = 4
    else:
        raw['start']['nodes'][0]['action']['success'] = False
    source.write_text(json.dumps(raw), encoding='utf-8')
    assert _formal_trial(tmp_path, job, event) is None


def test_manual_room_observation_is_not_a_native_lobby_read():
    with pytest.raises((KeyError, ValueError)):
        _native_detail(dict(source='manual_visual_readback', frame_sha256='a' * 64), 'CBPage_lobby', 'lobby', 'sample')


def test_lobby_count_and_target_instance_must_be_observed(tmp_path, measurement):
    job, event, _ = measurement
    wrong = deepcopy(event)
    wrong['result']['after']['remaining_count'] = 3
    assert _formal_trial(tmp_path, job, wrong) is None
    event['result']['ready']['evidence']['formation']['instance_id'] = 'different-instance'
    assert _formal_trial(tmp_path, job, event) is None


def test_query_is_read_only_for_empty_install(tmp_path):
    assert list(iter_formal_trials(tmp_path, '123456789', '2026-11')) == []
    assert list(tmp_path.iterdir()) == []
