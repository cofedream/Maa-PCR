"""Foreign capture jobs use the same-account Chinese trial gate for all formal GUI presets."""
from hashlib import sha256
import json

import pytest

from pcr_maa import clan_battle_batch as batch, clan_trial_proof
from test_clan_battle_batch import daily_request, rebind
from test_clan_capture_source import write_captured_job


def test_owner_stops_before_formal_calibration_without_game_proof(daily_request, tmp_path, monkeypatch):
    from pcr_maa import clan_battle_calibration, native
    job = daily_request['slot_plans']['1']
    job['reference_damage'] = 162000000
    write_captured_job(daily_request)
    rebind(daily_request)
    monkeypatch.setattr(native, 'ROOT', tmp_path)
    monkeypatch.setattr(clan_battle_calibration, 'load_calibration', lambda *_a, **_kw: pytest.fail('formal port reached'))
    result = batch.run_owned(None, {batch.OPERATION: daily_request}, tmp_path / 'out')['steps'][0]['result']
    assert result['outcome'] == 'stopped' and '本号本期' in result['error']
    assert result['consumption_sent'] is False and result['intents_created'] == 0


@pytest.mark.parametrize('damage,qualifies', [(113400000, False), (113400001, True)])
def test_author_threshold_rounds_up_and_uses_only_two_speed_proof(daily_request, tmp_path, monkeypatch, damage, qualifies):
    job = daily_request['slot_plans']['1']
    job['reference_damage'] = 162000001
    write_captured_job(daily_request)
    def read(repository, plans, battle_speed):
        assert repository == tmp_path and battle_speed == 2 and plans == {'1': job}
        return {'1': {'damage': damage}}
    monkeypatch.setattr(clan_trial_proof, 'read_trials', read)
    if qualifies:
        batch._require_foreign_capture_trials(daily_request, tmp_path)
    else:
        with pytest.raises(ValueError, match='113,400,001'):
            batch._require_foreign_capture_trials(daily_request, tmp_path)


@pytest.mark.parametrize('other_account,expected', [(False, 12345), (True, None)])
def test_personal_floor_requires_exact_gui_note_binding(daily_request, tmp_path, other_account, expected):
    plan = write_captured_job(daily_request)
    plan['source']['reference_damage'] = None
    ref = daily_request['daily_plan']['slots'][0]
    plan['snapshot']['path'] = str(tmp_path / 'guide-accounts' / plan['server'] / plan['account_id'] / 'snapshot.json')
    binding = {'server': plan['server'], 'account_id': plan['account_id'], 'bundle_sha256': ref['bundle_sha256'],
               'job_id': ref['job_id'], 'material_sha256': ref['material_sha256']}
    digest = sha256(json.dumps(binding, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    if other_account:
        binding['account_id'] = '999'
    note = dict(version=1, binding=binding, minimum_damage=12345, equipment=[])
    directory = tmp_path / 'clan-battle-recommendation-notes'
    directory.mkdir()
    (directory / (digest + '.json')).write_text(json.dumps(note), encoding='utf-8')
    if expected is None:
        with pytest.raises(ValueError, match='最低伤害'):
            batch._capture_damage_floor(plan, ref)
    else:
        assert batch._capture_damage_floor(plan, ref) == expected


def test_cn_and_original_video_skip_foreign_check(daily_request, tmp_path, monkeypatch):
    plan = write_captured_job(daily_request)
    plan['source']['region'] = 'CN'
    monkeypatch.setattr(clan_trial_proof, 'read_trials', lambda *_a, **_kw: pytest.fail('unnecessary trial scan'))
    batch._require_foreign_capture_trials(daily_request, tmp_path)
