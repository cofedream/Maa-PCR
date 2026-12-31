"""Generated catalogs and tensor stubs. No installed model, DB, runtime or device required."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest

from pcr_maa.labyrinth import battle_inference as inference
from pcr_maa.labyrinth import battle_estimator as base

UNITS = [100101, 100201, 100301, 160101, 136301, 136401]
BOSS_ID = 770531601
CONTEXT = dict(db_version=inference.CANDIDATE_DB, difficulty=5, area=5, quest_id=BOSS_ID,
               owned_unit_ids=UNITS, relic_ids=[401], mark_stacks=[0, 2, 0, 0, 0],
               alpha_rupee=0, revive_available=False)
TEAMS = [UNITS[:5], UNITS[1:]]


def catalogs():
    def unit(uid):
        return dict(unit_id=uid, search_area_width=uid, role_id=1, talent_id=2, atk_type=1,
                    static_feats=[1.] + [0.] * 48, **{'panel_' + key: 1 for key in inference.PANELS})

    def relic(mark, count):
        return dict(relic_mark_id=mark, relic_mark_count=count, static_feats=[0.] * 24,
                    front_pdef_to_atk_mult=0, front_mdef_to_atk_mult=0, gold_scaling=False,
                    owned_unit_scaling=False, element_bonus_amp=0)

    ids = [100101 + i * 100 for i in range(307)] + [160101]
    old = dict(db_version=inference.SOURCE_DB, schema_version=2, units={i: unit(i) for i in ids},
               enemies={BOSS_ID: dict(static_feats=[0.] * 14)},
               quests={BOSS_ID: dict(area=5, quest_type=3, is_difficulty5_boss=True,
                                     quest_id=BOSS_ID, wave_group_id=BOSS_ID, reward_id=553,
                                     enemy_ids=[BOSS_ID], bucket='boss_5f_d5', limit_time=90)},
               relics={401: relic(2, 2), 50002: relic(0, 0)})
    new = deepcopy(old)
    new['db_version'] = inference.CANDIDATE_DB
    new['units'][160101]['static_feats'][0] = .25
    for uid in inference.STATIC_ONLY:
        new['units'][uid] = unit(uid)
        new['units'][uid]['static_feats'][7] = .75
    return old, new


def model():
    return SimpleNamespace(checks=dict(inference_verified=True, golden_cases=7),
                           _calibration={'global': dict(temperature=1, bias=0), 'buckets': {}},
                           _sessions=('first', 'second'), _names=((), ()))


@pytest.fixture(scope='module')
def view():
    return inference._View(model(), inference._CatalogView(*catalogs(), 'append'), 'append')


@pytest.mark.parametrize('prefix', ['src', ''])
def test_default_location_follows_package_root_and_is_checked_at_load_time(tmp_path, monkeypatch, prefix):
    root = tmp_path / 'app'
    source = root / prefix / 'pcr_maa' / 'labyrinth' / 'battle_inference.py'
    assert inference._model_root(source) == root
    monkeypatch.setattr(inference, 'DEFAULT_ROOT', root)
    monkeypatch.chdir(tmp_path)
    private = root / 'models' / 'limingjie' / base.RELEASE
    assert inference.model_location() == (private, None)
    private.mkdir(parents=True)
    assert inference.model_location() == (private, 'private')
    bundled = root / 'assets' / 'labyrinth' / 'model' / base.RELEASE
    bundled.mkdir(parents=True)
    assert inference.model_location() == (bundled, 'bundled')
    calls = []

    def probe(folder, name, expected):
        calls.append((folder, name))
        raise base.EstimationError('missing_regular_file:' + name)

    monkeypatch.setattr(base, '_read_verified', probe)
    with pytest.raises(base.EstimationError, match='missing_regular_file'):
        inference.load_views(snapshot=object())
    assert calls == [(bundled, 'feature_pack.json')]


def test_a_valid_size_prefix_cannot_hide_trailing_bytes(tmp_path):
    data = b'a' * (8 * 1024 * 1024)
    file = tmp_path / 'fixture.bin'
    file.write_bytes(data + b'!')
    with pytest.raises(base.EstimationError, match='wrong_digest'):
        base._read_verified(tmp_path, file.name, hashlib.sha256(data).hexdigest())


def test_one_checked_runtime_two_views_fixed_original_embedding_rows(monkeypatch, tmp_path):
    old, new = catalogs()

    def write(name, payload):
        data = json.dumps(payload).encode()
        (tmp_path / name).write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    monkeypatch.setitem(base._JSON_DIGESTS, 'feature_pack.json', write('feature_pack.json', old))
    monkeypatch.setattr(inference, 'CANDIDATE_SHA256', write('local-v2.json', new))
    loads = []
    monkeypatch.setattr(base, 'BattleEstimator', lambda path: loads.append(path) or model())
    append, refresh = inference.load_views(tmp_path)
    assert loads == [tmp_path] and append._model is refresh._model
    for mode in (append, refresh):
        assert not mode.checks['weights_updated']
        assert mode.checks['calibration_db_version'] == inference.SOURCE_DB
        assert mode._catalog.indices['units'][160101] == 308
        assert all(mode._catalog.indices['units'][i] == 0 for i in inference.STATIC_ONLY)
        assert len(mode._catalog.rows['units']) == 310
    assert append._catalog.rows['units'][160101]['static_feats'][0] == 1
    assert refresh._catalog.rows['units'][160101]['static_feats'][0] == .25
    assert append._catalog.rows['units'][136301]['static_feats'][7] == 0
    assert refresh._catalog.rows['units'][136301]['static_feats'][7] == .75
    bad = model()
    bad.checks['golden_cases'] = 6
    monkeypatch.setattr(base, 'BattleEstimator', lambda _: bad)
    with pytest.raises(base.EstimationError, match='model_unverified'):
        inference.load_views(tmp_path)


def _future_pack(tmp_path, monkeypatch):
    old, new = catalogs()
    old.update(db_sha256='1' * 64, catalog_sha256='2' * 64)
    snapshot = SimpleNamespace(version='202612251111', sha256='3' * 64)
    new.update(db_version=snapshot.version, db_sha256=snapshot.sha256, catalog_sha256='4' * 64)
    new['units'][136501] = dict(new['units'][136401], unit_id=136501, search_area_width=136501)
    data = json.dumps(old).encode()
    (tmp_path / 'feature_pack.json').write_bytes(data)
    monkeypatch.setitem(base._JSON_DIGESTS, 'feature_pack.json', hashlib.sha256(data).hexdigest())

    def build(verified, pinned):
        assert verified == json.loads(data) and pinned is snapshot
        return json.loads(json.dumps(new))

    monkeypatch.setattr(inference.battle_catalog, 'build_candidate', build)
    return snapshot, new


@pytest.mark.parametrize('stale_file', [False, True])
def test_account_run_only_uses_pinned_master_and_preserves_old_indices(monkeypatch, tmp_path, stale_file):
    snapshot, _ = _future_pack(tmp_path, monkeypatch)
    path = tmp_path / 'local-v2.json'
    if stale_file:
        path.write_bytes(b'not an installed catalog')
    monkeypatch.setattr(base, 'BattleEstimator', lambda _: model())
    append, refresh = inference.load_views(tmp_path, snapshot=snapshot)
    assert append._model is refresh._model
    for view in (append, refresh):
        assert view.checks['catalog_source'] == 'database'
        assert view.checks['training_db_version'] == inference.SOURCE_DB
        assert view.checks['calibration_db_version'] == inference.SOURCE_DB
        assert view.checks['db_version'] == snapshot.version
        assert view.checks['static_only_ids'] == [136301, 136401, 136501]
        assert not view.checks['weights_updated']
        context = dict(CONTEXT, db_version=snapshot.version, owned_unit_ids=[*UNITS, 136501])
        first, _ = view._encode_batch(context, [[*UNITS[:4], 136501]])
        assert first['roster_unit_ids'][0, :7].tolist() == [1, 2, 3, 0, 308, 0, 0]
        assert first['roster_mask'][0, :8].tolist() == [True] * 7 + [False]
        assert first['roster_unit_feats'][0, 3, 0] == 1
        with pytest.raises(base.EstimationError, match='database_version_mismatch'):
            view._encode_batch(CONTEXT, TEAMS)
        with pytest.raises(base.EstimationError, match='invalid_roster_or_team'):
            view._encode_batch(dict(context, owned_unit_ids=[*UNITS, 136601]), TEAMS)
    if stale_file:
        assert path.read_bytes() == b'not an installed catalog'
    else:
        assert not path.exists()
    with pytest.raises(base.EstimationError, match='catalog_database_mismatch'):
        inference.load_views(tmp_path, path, snapshot=snapshot)


@pytest.mark.parametrize('change', ['db_version', 'db_sha256', 'non_unit'])
def test_account_catalog_mismatch_prevents_loading_onnx(monkeypatch, tmp_path, change):
    snapshot, new = _future_pack(tmp_path, monkeypatch)
    if change == 'non_unit':
        new['enemies'][BOSS_ID]['static_feats'][3] = .1
    else:
        new[change] = 'stale'
    monkeypatch.setattr(base, 'BattleEstimator', lambda _: pytest.fail('unexpected ORT session'))
    with pytest.raises(base.EstimationError, match='incompatible_feature_pack'):
        inference.load_views(tmp_path, snapshot=snapshot)


def test_invalid_training_pack_is_rejected_before_opening_master(monkeypatch, tmp_path):
    snapshot, _ = _future_pack(tmp_path, monkeypatch)
    (tmp_path / 'feature_pack.json').write_bytes(b'{}')
    monkeypatch.setattr(inference.battle_catalog, 'build_candidate', lambda *_: pytest.fail('database read'))
    with pytest.raises(base.EstimationError, match='wrong_digest'):
        inference.load_views(tmp_path, snapshot=snapshot)


@pytest.mark.parametrize('failure', ['unknown', 'missing', 'schema', 'enemy', 'nan', 'version', 'scale'])
def test_drift_cannot_silently_relabel_weights(failure):
    old, new = catalogs()
    if failure == 'unknown':
        new['units'][600001] = new['units'][100101]
    if failure == 'missing':
        del new['units'][136301]
    if failure == 'schema':
        new['schema_version'] = 3
    if failure == 'enemy':
        new['enemies'][BOSS_ID]['static_feats'][0] = .1
    if failure == 'nan':
        new['units'][136301]['static_feats'][0] = float('nan')
    if failure == 'version':
        new['db_version'] = inference.SOURCE_DB
    if failure == 'scale':
        old['units'][160101]['static_feats'][7] = .1
    with pytest.raises(base.EstimationError):
        inference._CatalogView(old, new, 'append')


@pytest.mark.parametrize('mode', ['append', 'refresh'])
def test_shared_relic_effects_preserve_each_teams_front_unit_and_reset_per_batch(mode):
    catalog = inference._CatalogView(*catalogs(), mode)
    view = inference._View(model(), catalog, mode)
    catalog.rows['units'][UNITS[0]].update(panel_def=400, panel_magic_def=200)
    catalog.rows['units'][UNITS[1]].update(panel_def=800, panel_magic_def=600)
    catalog.rows['relics'][401].update(front_pdef_to_atk_mult=.25, gold_scaling=True)
    catalog.rows['relics'][50002].update(front_pdef_to_atk_mult=.25, front_mdef_to_atk_mult=.5,
                                       owned_unit_scaling=True, element_bonus_amp=.3)
    context = dict(CONTEXT, relic_ids=[401, 50002], alpha_rupee=3500)
    with patch.object(base, '_relic_effects', wraps=base._relic_effects) as aggregate:
        first, batch = view._encode_batch(context, TEAMS * 32)
        aggregate.assert_called_once()
    for i, team in enumerate(TEAMS):
        single, features = catalog.encode(dict(context, team_unit_ids=team), for_selection=True)
        if i == 0:
            for key in first:
                np.testing.assert_array_equal(first[key], single[key])
        for key in ('team_synergy', 'team_pos_matrix', 'team_slot_mask'):
            np.testing.assert_array_equal(batch[key][i::2], np.repeat(features[key], 32, axis=0))
    np.testing.assert_allclose(batch['team_synergy'][:2, -5:], [
        [.2, .1, .35, 6 / 25, .3], [.4, .3, .35, 6 / 25, .3]])
    _, empty = view._encode_batch(dict(context, relic_ids=[], mark_stacks=[0] * 5), TEAMS)
    assert not empty['team_synergy'][:, -5:].any()


def test_unknown_embeddings_stay_in_roster_and_batch_positions_follow_seed(view):
    first, second = view._encode_batch(CONTEXT, TEAMS)
    assert first['roster_unit_ids'][0, :7].tolist() == [1, 2, 3, 0, 308, 0, 0]
    assert first['roster_mask'][0, :7].tolist() == [True] * 6 + [False]
    assert first['roster_unit_feats'][0, :7, 0].tolist() == [1.] * 6 + [0.]
    assert second['team_roster_pos'].tolist() == [[0, 1, 2, 3, 4], [1, 2, 3, 5, 4]]
    assert second['team_pos_matrix'].shape == (2, 5, 5, 3)
    assert second['team_slot_mask'].all()
    assert view.mark_stacks_for_relics([401, 50002]) == [0, 2, 0, 0, 0]
    inputs, _ = view._encode_batch(dict(CONTEXT, relic_ids=[401, 50002], revive_available=True), TEAMS)
    assert inputs['global_feats'][0, -1] == 1


@pytest.mark.parametrize('change', [
    {'difficulty': 4}, {'area': 4}, {'quest_id': None}, {'db_version': inference.SOURCE_DB},
    {'alpha_rupee': None}, {'alpha_rupee': True}, {'owned_unit_ids': UNITS + [UNITS[-1]]},
    {'mark_stacks': [2, 0, 0, 0, 0]}, {'relic_ids': [401, 401]}, {'relic_ids': [998]},
    {'revive_available': True}, {'revive_available': 0}, {'extra': False},
])
def test_reject_inconsistent_context_before_inference(view, monkeypatch, change):
    monkeypatch.setattr(base, '_infer', lambda *_: pytest.fail('unexpected inference'))
    with pytest.raises(base.EstimationError):
        view.evaluate_batch(dict(CONTEXT, **change), TEAMS)


@pytest.mark.parametrize('teams', [[], TEAMS * 33, [TEAMS[0], UNITS[:4]], [TEAMS[0], [100101] * 5],
                                   [TEAMS[0], [*UNITS[:4], True]], [TEAMS[0], [*UNITS[:4], 200001]]])
def test_no_partial_batch_on_bad_last_team(view, teams, monkeypatch):
    monkeypatch.setattr(base, '_infer', lambda *_: pytest.fail('unexpected inference'))
    with pytest.raises(base.EstimationError):
        view.evaluate_batch(CONTEXT, teams)


@pytest.mark.parametrize('bad', [None, 'wrong_shape', 'bad_sum', 'negative', 'excess'])
def test_shared_bridge_and_batched_outputs_are_all_or_nothing(view, monkeypatch, bad):
    def infer(session, names, inputs):
        if session == 'first':
            return {k: np.ones((1, 3)) for k in base._BRIDGE}
        assert all(inputs[k].shape == (2, 3) for k in base._BRIDGE)
        values = dict(outcome_probs=np.asarray([[.5, .25, .25], [.75, .125, .125]]),
                      damage_mean=np.array([[.8], [.7]]), win_rem_time=np.array([[.2], [.5]]),
                      p_win_epistemic_std=np.array([[.1], [.15]]))
        if bad == 'wrong_shape':
            values['outcome_probs'] = values['outcome_probs'][:1]
        if bad == 'bad_sum':
            values['outcome_probs'][1][1] = .8
        if bad == 'negative':
            values['p_win_epistemic_std'][1, 0] = -.1
        if bad == 'excess':
            values['win_rem_time'][1, 0] = 1.1
        return values

    monkeypatch.setattr(base, '_infer', infer)
    if bad:
        with pytest.raises(base.EstimationError):
            view.evaluate_batch(CONTEXT, TEAMS)
    else:
        results = view.evaluate_batch(CONTEXT, TEAMS)
        assert [r['p_win'] for r in results] == pytest.approx([.5, .75])
        assert [r['win_remaining_seconds'] for r in results] == [18., 45.]
