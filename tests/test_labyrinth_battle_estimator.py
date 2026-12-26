"""Synthetic tensors only. No user models, game data or ONNX dependency in CI."""
import hashlib
import json
import math
import os
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from pcr_maa.labyrinth import battle_estimator as model
from scripts import evaluate_labyrinth_battles as command
from test_labyrinth_battle_difficulty import boss_example


@pytest.fixture
def sample():
    return dict(db_version='synthetic', quest_id=123, area=3, difficulty=5,
                owned_unit_ids=[14, 12, 13, 11], team_unit_ids=[13, 12, 11],
                relic_ids=[101], mark_stacks=[4, 9, 15, 0, 1], alpha_rupee=12345,
                revive_available=False)


@pytest.fixture
def data():
    def unit(width, talent, role, attack):
        return dict(search_area_width=width, talent_id=talent, role_id=role, atk_type=attack,
                    panel_def=400, panel_magic_def=200, static_feats=[width] + [0] * 48)

    return dict(db_version='synthetic',
                units={11: unit(200, 1, 1, 1), 12: unit(200, 1, 1, 2),
                       13: unit(850, 2, 4, 1), 14: unit(100, 3, 4, 2)},
                enemies={25: dict(static_feats=[.25] * 14)},
                quests={123: dict(area=3, quest_type=3, is_difficulty5_boss=True,
                                  enemy_ids=[25], bucket='boss', limit_time=90)},
                relics={101: dict(front_pdef_to_atk_mult=.5, front_mdef_to_atk_mult=0,
                                  gold_scaling=True, owned_unit_scaling=False,
                                  element_bonus_amp=0, static_feats=[.1] * 24)})


def test_candidate_first_stable_slot_order_and_feature_layout(data, sample):
    first, second = model._Catalog(data).encode(sample)
    assert first['roster_unit_ids'].dtype == np.int64
    assert first['roster_unit_ids'].tolist() == [[1, 2, 3, 4] + [0] * 60]
    assert first['roster_unit_feats'].shape == (1, 64, 49)
    assert first['roster_unit_feats'][0, :, 0].tolist() == [200, 200, 850, 100] + [0] * 60
    assert first['enemy_mask'].tolist() == [[True, False, False, False, False]]
    assert first['relic_mask'].sum() == 1 and first['relic_feats'].shape == (1, 32, 24)
    assert first['global_feats'][0].tolist() == pytest.approx([
        4/15, 9/15, 1, 0, 1/15, 1, 1, 1, 0, 0, 0, 1, 1, 0, 0, 0, 0, 1, 0, 0,
        4/25, 4/60, .1, 0, 0, .1, 0, 0, 0, 0, .1, .05, .05, 0, 0, 1, 1, 1, .6, 0, 0])
    assert second['team_slot_mask'].dtype == np.bool_
    assert second['team_roster_pos'].tolist() == [[0, 1, 2, 0, 0]]
    assert second['team_pos_matrix'][0, 0, 2].tolist() == pytest.approx([.65, 0, 0])
    assert second['team_pos_matrix'][0, 2, 0].tolist() == pytest.approx([-.65, 0, 0])
    assert not second['team_pos_matrix'][0, 3:].any()
    assert second['team_synergy'].dtype == np.float32
    assert second['team_synergy'][0].tolist() == pytest.approx(
        [.6, .4, .2, 0, 0, 0, .4, .08, 0, 2/3, 1/3, 0, .2, 0, 1, 0, 0])


@pytest.mark.parametrize('change', [
    {'db_version': 'other'}, {'db_version': 202611131613}, {'area': 1}, {'area': True},
    {'difficulty': 4}, {'quest_id': 0}, {'quest_id': 123.0}, {'quest_id': []},
    {'owned_unit_ids': [11, 12, 12, 13]}, {'owned_unit_ids': [11, 12, 13, 99]},
    {'owned_unit_ids': list(range(1, 66))}, {'team_unit_ids': [11, 11]}, {'team_unit_ids': []},
    {'team_unit_ids': [True]}, {'team_unit_ids': [15]}, {'team_unit_ids': [11, 12, 13, 14, 15, 16]},
    {'relic_ids': [99]}, {'relic_ids': [101] * 33}, {'relic_ids': None}, {'alpha_rupee': None},
    {'alpha_rupee': -1}, {'alpha_rupee': False}, {'mark_stacks': [4, 9, 15, 0, 31]},
    {'mark_stacks': [1] * 4}, {'revive_available': 0}, {'account': 'forbidden'},
])
def test_no_unknown_or_unverified_data_in_user_samples(data, sample, change):
    with pytest.raises(model.EstimationError):
        model._Catalog(data).encode({**sample, **change})


def test_zero_coins_are_known_unknowns_only_in_pinned_fixtures(data, sample):
    catalog = model._Catalog(data)
    first, _ = catalog.encode(dict(sample, alpha_rupee=0, relic_ids=[]))
    assert first['global_feats'][0, -6:-4].tolist() == [0, 1]
    assert first['global_feats'][0, -2] == 1 and not first['relic_mask'].any()
    unknown, _ = catalog.encode(dict(sample, alpha_rupee=None, quest_id=0), golden=True)
    assert unknown['global_feats'][0, -6:-4].tolist() == [0, 0]
    assert not unknown['enemy_mask'].any() and unknown['quest_idx'].item() == 0
    for field in model.SAMPLE_FIELDS:
        with pytest.raises(model.EstimationError, match='missing_sample_fields'):
            catalog.encode({k: v for k, v in sample.items() if k != field})


def test_in_catalog_is_not_enough_if_training_excluded_the_difficulty(data, sample):
    data['quests'][123].update(quest_type=1, bucket='normal', is_difficulty5_boss=False)
    catalog = model._Catalog(data)
    row = dict(sample, difficulty=1)
    with pytest.raises(model.EstimationError, match='unsupported_training_difficulty'):
        catalog.encode(row)
    assert catalog.encode(row, golden=True)[0]['difficulty_idx'].item() == 1


@pytest.mark.parametrize('difficulty', range(1, 6))
def test_internal_selection_uses_real_difficulty_and_known_ex_features(data, sample, difficulty):
    data['quests'][123].update(quest_id=123, quest_type=2, bucket='other_ex', is_difficulty5_boss=False)
    catalog = model._Catalog(data)
    row = dict(sample, difficulty=difficulty)
    first, _ = catalog.encode(row, for_selection=True)
    assert first['difficulty_idx'].item() == difficulty
    assert first['global_feats'][0, -4] == pytest.approx(difficulty / 5)
    assert first['quest_idx'].item() > 0 and first['enemy_mask'].sum() == 1
    if difficulty != 5:
        with pytest.raises(model.EstimationError, match='unsupported_training_difficulty'):
            catalog.encode(row)
    with pytest.raises(model.EstimationError, match='unknown_quest'):
        catalog.encode(dict(row, quest_id=0), for_selection=True)


def test_unknown_or_cross_difficulty_boss_features_are_not_substituted(data, sample):
    quest = dict(boss_example(2, 5), limit_time=90)
    qid = quest['quest_id']
    data['quests'] = {qid: quest}
    data['enemies'] = {qid: data['enemies'][25]}
    catalog = model._Catalog(data)
    row = dict(sample, difficulty=2, area=5, quest_id=qid)
    assert catalog.encode(row, for_selection=True)[0]['difficulty_idx'].item() == 2
    with pytest.raises(model.EstimationError, match='invalid_area_or_difficulty'):
        catalog.encode(dict(row, difficulty=1), for_selection=True)
    for difficulty in (3, 4, 5):
        with pytest.raises(model.EstimationError, match='quest_context_mismatch'):
            catalog.encode(dict(row, difficulty=difficulty), for_selection=True)
    quest['wave_group_id'] += 1
    with pytest.raises(model.EstimationError, match='quest_context_mismatch'):
        catalog.encode(row, for_selection=True)


@pytest.fixture
def bundle(tmp_path, sample, data, monkeypatch):
    def write(name, payload):
        (tmp_path / name).write_bytes(payload)
        return hashlib.sha256(payload).hexdigest()

    first, second = model._Catalog(data).encode(sample)
    bridge = dict(roster_ctx=[[1.]], context_summary=[[2.]], env_tokens=[[3.]], env_mask=[[True]])
    results = dict(outcome_probs=[[.5, .375, .125]], damage_mean=[[.8]],
                   win_rem_time=[[.25]], p_win_epistemic_std=[[.1]])
    case = dict(sample=sample,
                tower_a=dict(inputs={k: v.tolist() for k, v in first.items()}, outputs=bridge),
                tower_b=dict(inputs={**bridge, **{k: v.tolist() for k, v in second.items()}}, outputs=results))
    calibration = dict(buckets={'boss': dict(temperature=1, bias=math.log(3))},
                       **{'global': dict(temperature=1, bias=0)})
    manifest = dict(files={name: write(name, name.encode()) for name in ('tower_a.onnx', 'tower_b.onnx')},
                    tower_a=dict(output_names=list(bridge)),
                    tower_b=dict(output_names=list(results), bucket_calibration=calibration))
    for name, payload in [('manifest.json', manifest), ('feature_pack.json', data),
                          ('golden_io.json', dict(cases=[case]))]:
        monkeypatch.setitem(model._JSON_DIGESTS, name, write(name, json.dumps(payload).encode()))

    class Session:
        def __init__(self, blob, options, providers):
            assert providers == ['CPUExecutionProvider']
            assert blob in (b'tower_a.onnx', b'tower_b.onnx')
            self.first = blob == b'tower_a.onnx'

        def run(self, names, tensors):
            if self.first:
                # Within the upstream output tolerance, but different from the recorded bridge.
                return [np.asarray([[1.00005]] if k == 'roster_ctx' else bridge[k]) for k in names]
            assert tensors['roster_ctx'].item() == 1.00005
            return [np.asarray(results[k]) for k in names]

    monkeypatch.setitem(sys.modules, 'onnxruntime',
                        SimpleNamespace(SessionOptions=SimpleNamespace, InferenceSession=Session,
                                        disable_telemetry_events=lambda: None))
    return tmp_path, results


def test_runtime_bridge_and_bucket_calibration(bundle, sample):
    folder, outputs = bundle
    estimator = model.BattleEstimator(folder)
    assert estimator.checks['inference_verified'] is True
    result = estimator.evaluate(sample)
    assert result.pop('bucket') == 'boss'
    assert result == pytest.approx(dict(p_win=.75, p_timeout=.1875, p_wipe=.0625,
                                        damage_ratio=.8, win_remaining_seconds=22.5,
                                        p_win_epistemic_std=.1))
    outputs['win_rem_time'] = [[1.01]]
    with pytest.raises(model.EstimationError, match='invalid_model_value'):
        estimator.evaluate(sample)
    with pytest.raises(model.EstimationError, match='golden_mismatch'):
        model.BattleEstimator(folder)
    outputs['win_rem_time'] = [[math.nan]]
    with pytest.raises(model.EstimationError, match='nonfinite_model_output'):
        estimator.evaluate(sample)


@pytest.mark.parametrize('prior', [None, '0', '1'])
def test_disable_telemetry_before_options_and_restore_environment(bundle, monkeypatch, prior):
    if prior is None:
        monkeypatch.delenv('ORT_DISABLE_TELEMETRY', raising=False)
    else:
        monkeypatch.setenv('ORT_DISABLE_TELEMETRY', prior)
    ordered = []
    ort = sys.modules['onnxruntime']

    def disable():
        assert os.environ['ORT_DISABLE_TELEMETRY'] == '1'
        ordered.append('disable')

    def options():
        ordered.append('options')
        return SimpleNamespace()

    monkeypatch.setattr(ort, 'disable_telemetry_events', disable)
    monkeypatch.setattr(ort, 'SessionOptions', options)
    model.BattleEstimator(bundle[0])
    assert ordered == ['disable', 'options']
    assert os.environ.get('ORT_DISABLE_TELEMETRY') == prior


@pytest.mark.parametrize('failure', ['absent', 'exception', 'rejected'])
def test_missing_telemetry_control_never_opens_session(bundle, monkeypatch, failure):
    ort = sys.modules['onnxruntime']
    monkeypatch.setenv('ORT_DISABLE_TELEMETRY', '0')
    monkeypatch.setattr(ort, 'SessionOptions', lambda: pytest.fail('unexpected runtime initialization'))
    if failure == 'absent':
        monkeypatch.delattr(ort, 'disable_telemetry_events')
    elif failure == 'exception':
        def fail():
            raise RuntimeError('sensitive detail')
        monkeypatch.setattr(ort, 'disable_telemetry_events', fail)
    else:
        monkeypatch.setattr(ort, 'disable_telemetry_events', lambda: False)
    with pytest.raises(model.EstimationError, match='^onnx_telemetry_disable_failed$'):
        model.BattleEstimator(bundle[0])
    assert os.environ['ORT_DISABLE_TELEMETRY'] == '0'


def test_expiration_while_loading_first_tower_prevents_second_session(bundle, monkeypatch):
    ort = sys.modules['onnxruntime']
    attempt = model.InferenceAttempt()
    blobs = []

    def load(blob, *args, **kwargs):
        blobs.append(blob)
        attempt.cancel()

    monkeypatch.delenv('ORT_DISABLE_TELEMETRY', raising=False)
    monkeypatch.setattr(ort, 'InferenceSession', load)
    with pytest.raises(model.EstimationError, match='model_timeout'):
        attempt.run(lambda: model.BattleEstimator(bundle[0]))
    assert blobs == [b'tower_a.onnx']
    assert 'ORT_DISABLE_TELEMETRY' not in os.environ and model._ACTIVE.get() is None


@pytest.mark.parametrize('probabilities,expected', [
    ([0, .3, .7], [0, .3, .7]), ([1, 0, 0], [1, 0, 0]), ([.8, .1, .1], [2/3, 1/6, 1/6])])
def test_bucket_calibration_preserves_failure_ratio(probabilities, expected):
    params = dict(temperature=2, bias=0)
    assert model._calibrate(probabilities, params) == pytest.approx(expected)
    with pytest.raises(model.EstimationError):
        model._calibrate([.8, .6, 0], params)


def test_pins_checked_before_onnx_and_features_only_never_loads_runtime(bundle, monkeypatch, sample):
    folder, _ = bundle
    monkeypatch.setitem(sys.modules, 'onnxruntime', None)
    with pytest.raises(model.EstimationError, match='onnxruntime_unavailable'):
        model.BattleEstimator(folder)
    (folder / 'tower_b.onnx').write_bytes(b'modified')
    with pytest.raises(model.EstimationError, match='wrong_digest:tower_b.onnx'):
        model.BattleEstimator(folder)
    estimator = model.BattleEstimator(folder, features_only=True)
    assert estimator.evaluate(sample) == {'features_verified': True}
    assert estimator.checks['inference_verified'] is False
    (folder / 'manifest.json').write_bytes(b'{}')
    with pytest.raises(model.EstimationError, match='wrong_digest:manifest.json'):
        model.BattleEstimator(folder, features_only=True)


def test_cli_checks_each_anonymous_row_without_echoing_inputs(bundle, sample, capsys):
    folder, _ = bundle
    path = folder / 'examples.jsonl'
    args = ['--bundle', str(folder), '--samples', str(path)]
    path.write_text(json.dumps(sample) + '\n', encoding='utf-8-sig')
    assert command.main(args) == 0
    header, value = map(json.loads, capsys.readouterr().out.splitlines())
    assert header['inference_verified'] and value['line'] == 1
    assert value['p_win'] == pytest.approx(.75)
    for invalid in ('{"x":"secret","x":2}', '{"account":"secret"}', 'secret', 's' * 16385):
        path.write_text(json.dumps(sample) + '\n' + invalid, encoding='utf-8')
        assert command.main(args + ['--features-only']) == 1
        output = capsys.readouterr()
        assert 'secret' not in output.out + output.err
        assert json.loads(output.err)['line'] == 2
