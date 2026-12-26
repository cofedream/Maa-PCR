"""Pinned model deployment tests. No game state, public network or real weights."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from pcr_maa import database
from pcr_maa.labyrinth import battle_estimator, battle_search
from scripts import prepare_labyrinth_model as install


def digest(content):
    return hashlib.sha256(content).hexdigest()


@pytest.fixture
def data(tmp_path, monkeypatch):
    # Use tiny locked test artifacts with an authenticated manifest and two towers.
    upstream = tmp_path / 'upstream'
    root = tmp_path / '安装 目录'
    upstream.mkdir()
    root.mkdir()
    monkeypatch.setenv('PCR_DATA_DIR', str(tmp_path))
    files = {'tower_a.onnx': b'first', 'tower_b.onnx': b'second'}
    files['manifest.json'] = json.dumps({'files': {k: digest(v) for k, v in files.items()}}).encode()
    files.update({'feature_pack.json': b'features', 'golden_io.json': b'golden'})
    for name, raw in files.items():
        (upstream / name).write_bytes(raw)
    (upstream / 'not-a-model.py').write_text('raise RuntimeError()', encoding='utf-8')
    catalog = tmp_path / 'local.json'
    catalog.write_bytes(b'catalog')
    monkeypatch.setattr(install, '_JSON_DIGESTS', {k: digest(v) for k, v in files.items() if k.endswith('.json')})
    monkeypatch.setattr(install, 'CANDIDATE_SHA256', digest(catalog.read_bytes()))
    monkeypatch.setattr(install.urllib.request, 'build_opener', lambda *_: pytest.fail('unexpected network'))
    folder = root / 'models' / 'limingjie' / install.RELEASE
    bundled = root / 'assets' / 'labyrinth' / 'model' / install.RELEASE
    return SimpleNamespace(root=root, source=upstream, folder=folder, files=files, catalog=catalog, bundled=bundled,
                           local=['--root', str(root), '--source', str(upstream), '--catalog', str(catalog)],
                           base=['--root', str(root), '--source', str(upstream)],
                           online=['--root', str(root), '--download', '--catalog', str(catalog)],
                           verify=['--root', str(root), '--verify'])


def _bundle(data):
    data.bundled.mkdir(parents=True)
    for name, raw in data.files.items():
        (data.bundled / name).write_bytes(raw)


def test_builtin_model_is_read_only_and_precedes_private_files(data, capsys, monkeypatch):
    _bundle(data)
    monkeypatch.setattr(install, 'ROOT', data.root)
    monkeypatch.setattr(database, 'current_snapshot', lambda *_: pytest.fail('unexpected database access'))
    original = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in data.bundled.iterdir()}
    for args in (['--verify'], data.online, data.local):
        assert install.main(args) == 0
        result = json.loads(capsys.readouterr().out)
        assert (result['status'], result['model_source'], result['files']) == ('verified', 'bundled', 5)
        assert result['legacy_catalog_version'] is None
        assert not data.folder.parent.parent.exists()
    data.folder.mkdir(parents=True)
    (data.folder / 'manifest.json').write_bytes(b'damaged private file')
    assert install.main(data.verify) == 0
    assert json.loads(capsys.readouterr().out)['model_source'] == 'bundled'
    assert original == {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in data.bundled.iterdir()}


@pytest.mark.parametrize('damage', ['missing', 'digest', 'file', 'denied', 'reparse'])
def test_bad_builtin_never_uses_private_install_or_download(data, monkeypatch, capsys, damage):
    assert install.main(data.local) == 0
    assert json.loads(capsys.readouterr().out)['model_source'] == 'private'
    monkeypatch.setattr(database, 'current_snapshot', lambda *_: pytest.fail('validate the model first'))
    if damage == 'file':
        data.bundled.parent.mkdir(parents=True)
        data.bundled.write_bytes(b'not a directory')
    else:
        _bundle(data)
        tower = data.bundled / 'tower_a.onnx'
        if damage == 'missing':
            tower.unlink()
        elif damage == 'digest':
            tower.write_bytes(b'broken')
        else:
            lstat = Path.lstat

            def inaccessible(path):
                if path == data.bundled.parent:
                    if damage == 'denied':
                        raise PermissionError('private path')
                    return SimpleNamespace(st_mode=lstat(path).st_mode, st_file_attributes=0x400)
                return lstat(path)

            monkeypatch.setattr(Path, 'lstat', inaccessible)
    for args in (data.verify, data.online, [*data.base, '--check-database']):
        assert install.main(args) == 1
        result = json.loads(capsys.readouterr().err)
        assert result['reason'] == 'bundled_model_invalid' and '完整解压' in result['hint']
        assert 'private' not in str(result)


def test_builtin_database_check_never_reads_legacy_catalog(data, snapshot, monkeypatch, capsys):
    _bundle(data)
    (data.bundled / install.CATALOG).write_bytes(b'stale extra file')

    def pair(folder, *, snapshot):
        assert folder == data.bundled
        return SimpleNamespace(problem='', checks=dict(inference_verified=True, golden_cases=7,
            catalog_source='database', db_version=snapshot.version, static_only_ids=[]),
            catalog=SimpleNamespace(rows={'units': {100101: {}}}))

    monkeypatch.setattr(battle_search, 'ModelPair', pair)
    assert install.main([*data.online, '--check-database']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['model_source'] == 'bundled' and result['database_verified'] is True
    assert result['files'] == 5 and result['legacy_catalog_version'] is None
    assert (data.bundled / install.CATALOG).read_bytes() == b'stale extra file'


def test_explicit_root_inside_managed_assets_cannot_trigger_download(data, capsys):
    _bundle(data)
    assert install.main(['--root', str(data.bundled), '--download']) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'invalid_installation_root'
    assert not (data.bundled / 'models').exists()


def test_new_bundled_installation_cancels_private_publish(data, monkeypatch, capsys):
    verify = install._verify

    def concurrent(*args, **kwargs):
        result = verify(*args, **kwargs)
        _bundle(data)
        return result

    monkeypatch.setattr(install, '_verify', concurrent)
    assert install.main(data.base) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'model_destination_appeared'
    assert not data.folder.exists()
    assert {p.name: p.read_bytes() for p in data.bundled.iterdir()} == data.files


def test_local_install_verify_and_idempotence(data, capsys):
    assert install.main(data.local) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['status'] == 'installed' and result['golden_cases'] is None
    assert result['model_source'] == 'private'
    assert result['files'] == 6 and result['legacy_catalog_version'] == install.CANDIDATE_DB
    assert result['db_version'] is None and result['database_verified'] is False
    assert {f.name: f.read_bytes() for f in data.folder.iterdir()} == {
        **data.files, 'local-v2.json': b'catalog'}
    state = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in data.folder.iterdir()}
    for args in (data.verify, data.online):
        assert install.main(args) == 0
        assert json.loads(capsys.readouterr().out)['status'] == 'verified'
        assert state == {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in data.folder.iterdir()}


@pytest.mark.parametrize('download', [False, True])
def test_five_file_install_does_not_require_external_catalog_or_database(data, download, capsys, monkeypatch):
    calls = []

    def fetch(name):
        calls.append(name)
        return data.files[name]

    monkeypatch.setattr(install, '_download', fetch)
    monkeypatch.setattr(database, 'current_snapshot', lambda *_: pytest.fail('unexpected database access'))
    args = data.online[:-2] if download else data.base
    assert install.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['files'] == 5 and result['golden_cases'] is None
    assert result['db_version'] is None and result['database_verified'] is False
    assert result['legacy_catalog_version'] is None
    assert {p.name: p.read_bytes() for p in data.folder.iterdir()} == data.files
    state = {p: p.stat().st_mtime_ns for p in data.folder.iterdir()}
    for args in (data.verify, data.online):
        assert install.main(args) == 0
        verified = json.loads(capsys.readouterr().out)
        assert verified == {**result, 'status': 'verified'}
        assert state == {p: p.stat().st_mtime_ns for p in data.folder.iterdir()}
    assert sorted(calls) == (sorted(data.files) if download else [])


def test_core_runtime_check_uses_the_base_weights_only(data, capsys, monkeypatch):
    calls = []

    def estimator(folder):
        calls.append(folder)
        assert {p.name for p in folder.iterdir()} == set(data.files)
        return SimpleNamespace(checks={'inference_verified': True, 'golden_cases': 7})

    monkeypatch.setattr(battle_estimator, 'BattleEstimator', estimator)
    monkeypatch.setattr(database, 'current_snapshot', lambda *_: pytest.fail('unexpected database access'))
    monkeypatch.setattr(battle_search, 'ModelPair', lambda *_: pytest.fail('unexpected legacy catalog access'))
    for args in (data.base, data.verify):
        assert install.main([*args, '--check-runtime']) == 0
        result = json.loads(capsys.readouterr().out)
        assert result['files'] == 5 and result['golden_cases'] == 7
        assert result['db_version'] is None and result['database_verified'] is False
    assert len(calls) == 2 and calls[0] != data.folder and calls[1] == data.folder


@pytest.mark.parametrize('checks', [{'inference_verified': False, 'golden_cases': 7},
                                    {'inference_verified': True, 'golden_cases': 6}])
def test_incomplete_runtime_check_cannot_be_installed(data, capsys, monkeypatch, checks):
    monkeypatch.setattr(battle_estimator, 'BattleEstimator', lambda *_: SimpleNamespace(checks=checks))
    assert install.main([*data.base, '--check-runtime']) == 1
    assert 'model_unverified' in capsys.readouterr().err
    assert not data.folder.exists()


def test_five_file_runtime_error_is_bounded(data, capsys, monkeypatch):
    def missing(_):
        raise battle_estimator.EstimationError('onnxruntime_unavailable')

    monkeypatch.setattr(battle_estimator, 'BattleEstimator', missing)
    assert install.main([*data.base, '--check-runtime']) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'model_runtime_check_failed:onnxruntime_unavailable'
    assert not data.folder.exists()


@pytest.fixture
def snapshot(monkeypatch):
    db = database.DatabaseSnapshot('202712111840', 'c' * 64, {'1234': {}}, 'database.db')
    monkeypatch.setattr(database, 'current_snapshot', lambda *_: db)
    return db


@pytest.mark.parametrize('legacy', [False, True])
def test_database_check_pins_actual_snapshot_for_both_layouts(data, capsys, monkeypatch, snapshot, legacy):
    calls = []

    def pair(folder, **kwargs):
        assert kwargs == {'snapshot': snapshot}
        calls.append(folder)
        return SimpleNamespace(problem='', checks=dict(golden_cases=7, inference_verified=True,
            db_version=snapshot.version, static_only_ids=[136301], catalog_source='database'),
            catalog=SimpleNamespace(rows={'units': {100101: {}, 136301: {}}}))

    monkeypatch.setattr(battle_search, 'ModelPair', pair)
    for args in ((data.local if legacy else data.base), [*data.verify, '--check-runtime']):
        assert install.main([*args, '--check-database']) == 0
        result = json.loads(capsys.readouterr().out)
        assert (result['db_version'], result['database_verified']) == (snapshot.version, True)
        assert result['golden_cases'] == 7 and result['units'] == 2 and result['static_only_units'] == 1
        assert result['legacy_catalog_version'] == (install.CANDIDATE_DB if legacy else None)
        assert len(list(data.folder.iterdir())) == result['files'] == 5 + legacy
    assert len(calls) == 2 and calls[1] == data.folder


def test_missing_database_stops_before_network_or_install(data, monkeypatch, capsys):
    monkeypatch.setattr(database, 'current_snapshot', lambda *_: database.DatabaseSnapshot(facts={}))
    assert install.main([*data.online[:-2], '--check-database']) == 1
    error = json.loads(capsys.readouterr().err)
    assert error['reason'] == 'local_database_unavailable' and '初始化' in error['hint']
    assert not data.folder.parent.parent.exists()


def test_bad_database_read_never_prints_private_path_or_fetches_weights(data, monkeypatch, capsys):
    def unreadable(*_):
        raise sqlite3.DatabaseError('local database in private path')

    monkeypatch.setattr(database, 'current_snapshot', unreadable)
    assert install.main([*data.online[:-2], '--check-database']) == 1
    err = capsys.readouterr().err
    assert 'private' not in err and json.loads(err)['reason'] == 'local_database_unavailable'
    assert not data.folder.parent.parent.exists()


def test_database_verification_never_initializes_an_absent_cache(data, monkeypatch, capsys):
    missing = data.root / 'missing-database-cache'
    monkeypatch.setenv('PCR_DATA_DIR', str(missing))
    assert install.main(data.base) == 0
    assert install.main([*data.verify, '--check-database']) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'local_database_unavailable'
    assert not missing.exists()


@pytest.mark.parametrize('issue', ['catalog_incompatible', 'catalog_database_mismatch', 'catalog_unavailable'])
def test_incompatible_database_leaves_existing_model_untouched(data, monkeypatch, capsys, snapshot, issue):
    assert install.main(data.base) == 0
    monkeypatch.setattr(battle_search, 'ModelPair', lambda *a, **kw: SimpleNamespace(problem=issue))
    assert install.main([*data.verify, '--check-database']) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'model_runtime_check_failed:' + issue
    assert {p.name: p.read_bytes() for p in data.folder.iterdir()} == data.files


@pytest.mark.parametrize('bad', [{'catalog_source': 'legacy'}, {'db_version': '200001010000'}])
def test_legacy_or_wrong_report_cannot_claim_a_database_check(data, monkeypatch, capsys, snapshot, bad):
    checks = dict(inference_verified=True, golden_cases=7, catalog_source='database',
                  db_version=snapshot.version, static_only_ids=[])
    checks.update(bad)
    monkeypatch.setattr(battle_search, 'ModelPair', lambda *a, **kw: SimpleNamespace(problem='', checks=checks))
    assert install.main([*data.base, '--check-database']) == 1
    assert 'catalog_database_mismatch' in capsys.readouterr().err
    assert not data.folder.exists()


def test_existing_optional_catalog_must_still_be_verified(data, monkeypatch, capsys, snapshot):
    assert install.main(data.base) == 0
    path = data.folder / install.CATALOG
    path.write_bytes(b'wrong')
    monkeypatch.setattr(battle_search, 'ModelPair', lambda *a, **kw: pytest.fail('unverified catalog'))
    for args in (data.verify, [*data.verify, '--check-database']):
        assert install.main(args) == 1
        assert json.loads(capsys.readouterr().err)['reason'] == 'model_digest_mismatch:local-v2.json'
    assert path.read_bytes() == b'wrong'


@pytest.mark.parametrize('name', ['tower_a.onnx', 'tower_b.onnx', 'manifest.json', 'feature_pack.json',
                                  'golden_io.json', 'local-v2.json'])
def test_bad_input_never_installs(data, name, capsys):
    path = data.catalog if name == 'local-v2.json' else data.source / name
    path.write_bytes(b'untrusted')
    assert install.main(data.online if name == 'local-v2.json' else data.local) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'model_digest_mismatch:' + name
    assert not data.folder.parent.parent.exists()


def test_existing_model_read_permission_error_identifies_runtime_user(data, capsys, monkeypatch):
    assert install.main(data.base) == 0
    capsys.readouterr()
    original = Path.lstat

    def denied(path, *args, **kwargs):
        if path == data.folder / 'feature_pack.json':
            raise PermissionError('private account path')
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'lstat', denied)
    assert install.main(data.verify) == 1
    err = json.loads(capsys.readouterr().err)
    assert err['reason'] == 'model_file_unreadable:feature_pack.json'
    assert 'Windows' in err['hint'] and 'private' not in str(err)


def test_missing_and_damaged_destination_are_not_repaired_in_place(data, capsys):
    assert install.main(data.verify) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'model_not_installed'
    assert not data.folder.parent.parent.exists()
    data.folder.mkdir(parents=True)
    private = data.folder / 'unknown.bin'
    private.write_bytes(b'keep')
    assert install.main(data.online) == 1
    assert list(data.folder.iterdir()) == [private]
    assert private.read_bytes() == b'keep'
    assert str(data.folder) not in capsys.readouterr().err


def test_catalog_error_names_only_the_public_role(data, capsys):
    private_name = data.root / 'private-record.json'
    assert install.main([*data.online[:-1], str(private_name)]) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'model_file_unreadable:local-v2.json'


def test_verify_rehashes_installed_towers_and_never_replaces_them(data, capsys):
    assert install.main(data.local) == 0
    tower = data.folder / 'tower_b.onnx'
    tower.write_bytes(b'corrupt')
    for args in (data.verify, data.local, data.online):
        assert install.main(args) == 1
        assert json.loads(capsys.readouterr().err)['reason'] == 'model_digest_mismatch:tower_b.onnx'
        assert tower.read_bytes() == b'corrupt'


def test_no_external_catalog_or_auth_sent(data, monkeypatch):
    calls = []

    class Opener:
        def open(self, url, *, timeout):
            calls.append((url, timeout))
            name = url.rsplit('/', 1)[-1]
            result = BytesIO(data.files[name])
            result.status = 200
            result.geturl = lambda: url
            return result

    def build(handler):
        assert isinstance(handler, install._NoRedirect)
        return Opener()

    monkeypatch.setattr(install.urllib.request, 'build_opener', build)
    assert install.main(data.online) == 0
    prefix = ('https://raw.githubusercontent.com/Flysky701/LimingjieNN/'
              '2fd05e149e3619721eaf29cc2920f5f55e08cb13/models/r3_v3_a128_b128_dist4_s45/')
    assert len(calls) == 5 and set(calls) == {(prefix + name, 45) for name in data.files}


def test_refuse_redirect_and_bound_response(data, monkeypatch):
    with pytest.raises(ValueError, match='redirect_refused'):
        install._NoRedirect().redirect_request(None, None, 302, None, {}, 'https://other.invalid')
    payload = BytesIO(b'0' * 256)
    payload.geturl = lambda: install.ORIGIN + '/manifest.json'
    payload.status = 200
    opener = SimpleNamespace(open=lambda url, timeout: payload)
    monkeypatch.setattr(install.urllib.request, 'build_opener', lambda handler: opener)
    monkeypatch.setattr(install, 'MAX_FILE_SIZE', 64)
    assert len(install._download('manifest.json')) == 65
    with pytest.raises(ValueError, match='digest_mismatch'):
        install._verified('manifest.json', b'0' * 65, digest(b'0' * 65))


@pytest.mark.parametrize('error', [OSError, ValueError])
def test_network_failure_leaves_no_partial_or_private_message(data, monkeypatch, capsys, error):
    def fail(name):
        if name == 'tower_b.onnx':
            raise error('private proxy configuration')
        return data.files[name]

    monkeypatch.setattr(install, '_download', fail)
    assert install.main(data.online) == 1
    assert json.loads(capsys.readouterr().err) == {'status': 'failed', 'reason': error.__name__}
    assert not data.folder.exists()


def test_optional_runtime_failure_leaves_no_partial(data, monkeypatch, capsys):
    def unavailable(folder):
        assert folder != data.folder and len(list(folder.iterdir())) == 6
        return SimpleNamespace(problem='onnxruntime_unavailable')

    monkeypatch.setattr(battle_search, 'ModelPair', unavailable)
    assert install.main([*data.local, '--check-runtime']) == 1
    assert 'onnxruntime_unavailable' in capsys.readouterr().err
    assert not data.folder.exists() and not list(data.folder.parent.iterdir())
    monkeypatch.setattr(battle_search, 'ModelPair',
                        lambda folder: SimpleNamespace(problem='', checks={'golden_cases': 7, 'inference_verified': True}))
    assert install.main([*data.local, '--check-runtime']) == 0
    assert json.loads(capsys.readouterr().out)['golden_cases'] == 7


def test_no_replace_after_concurrent_creation(data, monkeypatch):
    verify = install._verify

    def concurrent(folder, check_runtime, **kwargs):
        result = verify(folder, check_runtime, **kwargs)
        data.folder.mkdir()
        (data.folder / 'other').write_bytes(b'keep')
        return result

    monkeypatch.setattr(install, '_verify', concurrent)
    assert install.main(data.local) == 1
    assert {p.name: p.read_bytes() for p in data.folder.iterdir()} == {'other': b'keep'}


@pytest.mark.parametrize('change', ['catalog_removed', 'unknown_file'])
def test_concurrent_staging_change_cannot_publish_a_different_file_set(data, monkeypatch, change, capsys):
    verify = install._verify

    def concurrent(folder, check_runtime, **kwargs):
        if change == 'catalog_removed':
            (folder / install.CATALOG).unlink()
        else:
            (folder / 'unrelated.bin').write_bytes(b'not a model')
        return verify(folder, check_runtime, **kwargs)

    monkeypatch.setattr(install, '_verify', concurrent)
    assert install.main(data.local) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'model_staging_changed'
    assert not data.folder.exists()


@pytest.mark.parametrize('kind', ['source', 'destination'])
def test_reparse_point_rejected_before_write(data, kind, monkeypatch):
    link = data.source / 'tower_a.onnx' if kind == 'source' else data.folder.parent.parent
    if kind == 'destination':
        link.mkdir()
    lstat = Path.lstat

    def marked(path):
        info = lstat(path)
        if path == link:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
        return info

    monkeypatch.setattr(Path, 'lstat', marked)
    assert install.main(data.local) == 1
    assert not data.folder.exists()


@pytest.mark.parametrize('args', [[], ['--verify', '--catalog', 'x'], ['--check-database'],
                                  ['--download', '--source', 'x', '--catalog', 'x']])
def test_require_explicit_mode(args):
    with pytest.raises(SystemExit) as exc:
        install.main(args)
    assert exc.value.code == 2
