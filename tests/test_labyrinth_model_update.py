"""Hermetic desktop release discovery, activation and rollback tests."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import battle_inference, battle_runtime, battle_search, battle_update as slots
from scripts import prepare_labyrinth_model as cli


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value).encode()


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / '安装 文件'
    base = root / battle_inference._BUNDLED
    base.mkdir(parents=True)
    db = NS(version='202612111840', sha256='d' * 64, path='database', facts=True)
    remote = NS(release='r4_v3_test', revision='a' * 40, problem='', calls=[], status='ahead')
    manifest = {
        'format': cli._PROTOCOL, 'opset_version': 17, 'catalog_sha256': 'c' * 64,
        'dimensions': {'unit_feat_dim': 49}, 'outcome_names': ['win', 'timeout', 'wipe'],
        'files': {}}
    original = {'feature_pack.json': b'training', 'golden_io.json': encode({'cases': [{}] * 7})}
    manifest['files']['golden_io.json'] = sha(original['golden_io.json'])
    for tower in ('tower_a', 'tower_b'):
        name = tower + '.onnx'
        original[name] = tower.encode()
        manifest['files'][name] = sha(original[name])
        manifest[tower] = dict(file=name, sha256=sha(original[name]), input_names=['x'],
                               output_names=['y'], inputs=[], outputs=[])
    manifest['tower_b']['bucket_calibration'] = dict(buckets={}, **{'global': dict(bias=0, temperature=1)})
    original['manifest.json'] = encode(manifest)
    for name, data in original.items():
        (base / name).write_bytes(data)
    monkeypatch.setattr(cli, '_JSON_DIGESTS', {k: sha(v) for k, v in original.items() if k.endswith('.json')})
    monkeypatch.setattr(slots, '_JSON_DIGESTS', cli._JSON_DIGESTS)
    remote.files = original.copy()
    remote.files['tower_a.onnx'] = b'new weights'
    manifest['files']['tower_a.onnx'] = manifest['tower_a']['sha256'] = sha(remote.files['tower_a.onnx'])
    remote.manifest = manifest

    def get(url, limit):
        remote.calls.append(url)
        if url.endswith('/commits/main.atom'):
            return (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>'
                    f'tag:github.com,2008:Grit::Commit/{remote.revision}</id></entry></feed>').encode()
        if url.startswith(cli._API + '/compare/'):
            old, new = url.split('/')[-1].split('...')[:2]
            assert new == remote.revision + '?per_page=1'
            return encode(dict(status=remote.status, merge_base_commit={'sha': old}))
        assert url.startswith(f'{cli._RAW}/{remote.revision}/')
        if url.endswith('/README.md'):
            return f'| **\x60{remote.release}\x60** | \x60{cli._PROTOCOL}\x60 | **桌面默认内置** | 1 |'.encode()
        assert '/models/' + remote.release + '/' in url
        name = url.rsplit('/', 1)[1]
        return encode(remote.manifest) if name == 'manifest.json' else remote.files[name]

    def pair(folder, *, snapshot, pin=None):
        assert snapshot is db
        ok = pin is None or (folder / 'tower_a.onnx').read_bytes() == b'new weights'
        return NS(search=lambda *_: ((), {'candidates': 64, 'roster_covered': 9}),
                  problem=(remote.problem if ok else 'model_unverified') if pin else '',
                  catalog=NS(version=db.version, rows={'units': {1: {}}}),
                  checks=dict(inference_verified=True, golden_cases=7, catalog_source='database',
                              db_version=db.version, static_only_ids=[]))

    monkeypatch.setattr(cli, '_get', get)
    monkeypatch.setattr(cli, '_local_database', lambda: db)
    monkeypatch.setattr(slots, '_dpapi', lambda b, **kw: b)
    monkeypatch.setattr(battle_search, 'ModelPair', pair)
    monkeypatch.setattr(battle_inference, 'DEFAULT_ROOT', root)
    monkeypatch.setattr(cli.urllib.request, 'build_opener', lambda *_: pytest.fail('unexpected network'))
    remote.root, remote.base, remote.original, remote.db = root, base, original, db
    remote.index = root / slots.UPDATES / 'active.bin'
    yield remote
    assert {p.name: p.read_bytes() for p in base.iterdir()} == original


def test_update_checks_then_uses_same_version_offline(env, monkeypatch, capsys):
    args = ['--root', str(env.root), '--check-database']
    assert cli.main(['--update', *args]) == 0
    result = json.loads(capsys.readouterr().out)
    assert (result['status'], result['model_source'], result['release'], result['revision']) == (
        'updated', 'updated', env.release, env.revision)
    assert result['database_verified'] and result['golden_cases'] == 7
    pin, = slots.read_index(env.root)
    assert (pin.folder(env.root) / 'tower_a.onnx').read_bytes() == b'new weights'
    env.calls.clear()
    env.revision = 'b' * 40  # A README-only change must not trigger a download.
    assert cli.update(env.root)[0] == 'current'
    assert len(env.calls) == 3 and slots.read_index(env.root) == (pin,)
    monkeypatch.setattr(cli, '_get', lambda *_: pytest.fail('offline'))
    assert cli.main(['--verify', *args]) == 0
    assert json.loads(capsys.readouterr().out)['revision'] == pin.revision
    token = battle_runtime.DATABASE_SNAPSHOT.set(env.db)
    try:
        support = battle_runtime._load()
        assert support.model_source == 'updated' and pin.revision in support.history_key
    finally:
        battle_runtime.DATABASE_SNAPSHOT.reset(token)


@pytest.mark.parametrize('fault', ['feature', 'tower', 'golden', 'runtime', 'input', 'opset', 'calibration',
                                   'rewind', 'protocol', 'downgrade', 'network', 'disk', 'database', 'replace'])
def test_failure_keeps_previous_index_and_weights(env, monkeypatch, fault):
    assert cli.update(env.root)[0] == 'updated'
    before = env.index.read_bytes()
    pin, = slots.read_index(env.root)
    env.revision = 'b' * 40
    env.manifest['revision'] = 2
    if fault == 'feature':
        env.files['feature_pack.json'] = b'changed vocabulary'
    if fault == 'tower':
        env.files['tower_b.onnx'] = b'broken'
    if fault == 'golden':
        env.files['golden_io.json'] = encode({'cases': []})
        env.manifest['files']['golden_io.json'] = sha(env.files['golden_io.json'])
    if fault == 'runtime':
        pair = battle_search.ModelPair

        def fail_new(folder, *, snapshot, pin=None):
            if pin and pin.revision == env.revision:
                return NS(problem='golden_mismatch')
            return pair(folder, snapshot=snapshot, pin=pin)
        monkeypatch.setattr(battle_search, 'ModelPair', fail_new)
    if fault == 'input':
        env.manifest['tower_a']['inputs'] = ['other']
    if fault == 'opset':
        env.manifest['opset_version'] += 1
    if fault == 'calibration':
        env.manifest['tower_b']['bucket_calibration']['global']['temperature'] = 0
    if fault == 'rewind':
        env.status = 'behind'
    if fault == 'protocol':
        env.release = 'r5_v4_other'
    if fault == 'downgrade':
        env.release = cli.RELEASE
    if fault == 'network':
        def offline(*_):
            raise cli._ModelError('model_update_unavailable')
        monkeypatch.setattr(cli, '_get', offline)
    if fault == 'database':
        snapshots = iter([env.db, NS(version='202612120000', sha256='f' * 64, path='new')])
        monkeypatch.setattr(cli, '_local_database', lambda: next(snapshots))
    if fault in ('disk', 'replace'):
        def fail(*_):
            raise OSError('private path')
        monkeypatch.setattr(slots.os, 'replace' if fault == 'replace' else 'fsync', fail)
    with pytest.raises(cli._ModelError):
        cli.update(env.root)
    assert env.index.read_bytes() == before
    assert (pin.folder(env.root) / 'tower_a.onnx').read_bytes() == b'new weights'


@pytest.mark.parametrize('in_task', [False, True])
def test_damaged_installs_roll_back_twice_without_network(env, monkeypatch, in_task):
    assert cli.update(env.root)[0] == 'updated'
    env.revision = 'b' * 40
    env.manifest['revision'] = 2
    assert cli.update(env.root)[0] == 'updated'
    second, first = slots.read_index(env.root)
    monkeypatch.setattr(cli, '_get', lambda *_: pytest.fail('no network during rollback'))
    token = battle_runtime.DATABASE_SNAPSHOT.set(env.db)
    try:
        for pin, source in [(second, 'updated'), (first, 'bundled')]:
            (pin.folder(env.root) / 'tower_a.onnx').write_bytes(b'corrupt')
            if in_task:
                support = battle_runtime._load()
                assert support.models and support.recovered and support.model_source == source
            else:
                status, details = cli.update(env.root)
                assert status == 'restored' and details['model_source'] == source
            assert slots.read_index(env.root) == ((first,) if pin == second else ())
    finally:
        battle_runtime.DATABASE_SNAPSHOT.reset(token)
    assert not env.index.exists()


def test_batch_readback_failure_blocks_promotion(env, monkeypatch):
    pair = battle_search.ModelPair
    tested = []

    def search(context, rejected, effective, budget, deadline):
        tested.append(context['difficulty'])
        assert budget == 64 and context['db_version'] == env.db.version
        if context['difficulty'] == 5:
            raise battle_search.Unavailable('prediction_readback_changed')
        return (), dict(candidates=64, roster_covered=9)

    def fake(*args, **kwargs):
        model = pair(*args, **kwargs)
        model.search = search
        return model
    monkeypatch.setattr(battle_search, 'ModelPair', fake)
    with pytest.raises(cli._ModelError, match='model_update_incompatible'):
        cli.update(env.root)
    assert tested == [1, 2, 3, 4, 5] and not env.index.exists()


def test_local_r3_without_new_release_does_not_create_update_files(env):
    env.release = cli.RELEASE
    env.manifest = json.loads(env.original['manifest.json'])
    status, result = cli.update(env.root)
    assert status == 'current' and result['model_source'] == 'bundled'
    assert len(env.calls) == 3 and not (env.root / 'models').exists()


def test_upstream_metadata_or_file_mismatch_never_changes_model(env, monkeypatch, capsys):
    env.manifest['tower_b']['sha256'] = '0' * 64
    assert cli.main(['--update', '--root', str(env.root)]) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'model_update_incompatible'
    assert not env.index.exists()
    monkeypatch.setattr(cli, '_get', lambda *_: b'<bad')
    assert cli.main(['--update', '--root', str(env.root)]) == 1
    assert json.loads(capsys.readouterr().err)['reason'] == 'model_update_catalog_invalid'
    assert not env.index.exists()


def test_locked_publisher_never_changes_active_version(env):
    assert cli.update(env.root)[0] == 'updated'
    before = env.index.read_bytes()
    with slots._writer(env.root):
        with pytest.raises(ValueError, match='model_update_conflict'):
            slots.publish(env.root, slots.read_index(env.root), ())
    assert env.index.read_bytes() == before


def test_update_parent_reparse_point_is_rejected(env, monkeypatch):
    env.index.parent.mkdir(parents=True)
    original = Path.lstat

    def lstat(path):
        if path == env.index.parent:
            return NS(st_mode=original(path).st_mode, st_file_attributes=0x400)
        return original(path)
    monkeypatch.setattr(Path, 'lstat', lstat)
    with pytest.raises(cli._ModelError, match='model_update_index_invalid'):
        cli.update(env.root)
    assert not env.calls and not env.index.exists()


def test_concurrent_attempt_cannot_overwrite_another_install(env):
    assert cli.update(env.root)[0] == 'updated'
    previous = env.index.read_bytes()
    with pytest.raises(ValueError, match='model_update_conflict'):
        slots.publish(env.root, (), ())
    assert env.index.read_bytes() == previous


def test_unreadable_index_falls_back_without_trusting_unprotected_files(env):
    env.index.parent.mkdir(parents=True)
    env.index.write_bytes(b'bad')
    with pytest.raises(cli._ModelError, match='model_update_index_invalid'):
        cli.update(env.root)
    token = battle_runtime.DATABASE_SNAPSHOT.set(env.db)
    try:
        support = battle_runtime._load()
        assert support.model_source == 'bundled' and support.recovered
    finally:
        battle_runtime.DATABASE_SNAPSHOT.reset(token)
    assert env.index.read_bytes() == b'bad' and not env.calls


@pytest.mark.parametrize('row', ['', '| invalid | v3 | 桌面默认内置 |', '| **\x60../x\x60** | v3 | 桌面默认内置 |',
                                  '| **\x60r3_v3_test\x60** | v3 | 桌面默认内置 |\n' * 2])
def test_no_guess_when_the_publication_table_changes(row):
    with pytest.raises(cli._ModelError):
        cli._default_release(row)
