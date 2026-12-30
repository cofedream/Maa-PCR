"""Isolated synthetic player updates: no real install, device or executable."""
import hashlib
import json
import os
from pathlib import Path
import zipfile

import pytest
from pcr_maa import player_maintenance as maintenance
from pcr_maa import player_update as updater


def test_system_proxy_resolves_redirects_and_keeps_proxy_auth_on_first_request(monkeypatch):
    from email.message import Message
    from io import BytesIO, StringIO
    from urllib.request import HTTPSHandler, ProxyHandler, build_opener
    from urllib.response import addinfourl

    queries = StringIO()
    monkeypatch.setattr(updater.sys, 'stderr', queries)
    monkeypatch.setattr(updater.sys, 'stdin', StringIO('http://test:pw@127.0.0.1:38124\nDIRECT\n'))
    redirect = 'https://release-assets.githubusercontent.com/test-asset'
    hops = []

    class SavedResponses(HTTPSHandler):
        def https_open(self, request):
            hops.append((request.host, request.get_header('Proxy-authorization')))
            headers = Message()
            if len(hops) == 1:
                headers['Location'] = redirect
            response = addinfourl(BytesIO(b'asset'), headers, request.full_url, 302 if len(hops) == 1 else 200)
            response.msg = 'offline'
            return response

    opener = build_opener(ProxyHandler({}), updater._SystemUpdateProxy(), SavedResponses())
    with updater._open(updater.INDEX_URL, opener.open) as response:
        assert response.read() == b'asset'
    assert hops == [('127.0.0.1:38124', 'Basic dGVzdDpwdw=='), ('release-assets.githubusercontent.com', None)]
    assert queries.getvalue().splitlines() == ['PCR_UPDATE_PROXY ' + url for url in (updater.INDEX_URL, redirect)]


@pytest.mark.parametrize('reply', ['', 'ERROR\n', 'socks5://localhost:7890\n'])
def test_failed_system_proxy_resolution_stops_before_connection(monkeypatch, reply):
    from io import StringIO
    from urllib.request import Request
    monkeypatch.setattr(updater.sys, 'stdin', StringIO(reply))
    with pytest.raises(ValueError, match='system_update_proxy_failed'):
        updater._SystemUpdateProxy().https_request(Request(updater.INDEX_URL))


def record(name, data):
    return {'path': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def manifest(payload, revision=None, *, layout='portable-offline-validation'):
    value = {'layout': layout, 'distribution_ready': False,
        'personal_settings_or_ledgers_included': False,
        'files': [record(name, data) for name, data in sorted(payload.items())]}
    if revision is not None:
        value['update'] = {'schema_version': 1, 'product': maintenance.PRODUCT,
            'revision': revision, 'version': 'r' + str(revision) + '-pilot-candidate'}
    return value


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def archive(path, payload, metadata):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as output:
        for name, data in payload.items():
            output.writestr(name, data)
        output.writestr(maintenance.MANIFEST, encode(metadata))
    return path


@pytest.fixture
def update_case(tmp_path):
    player = tmp_path / '玩家 中文 space'
    player.mkdir()
    old = {'MFAAvalonia.exe': b'synthetic GUI never execute',
        'MFAAvalonia.Core.dll': b'old synthetic core',
        'pcr-repository.txt': b'.', 'runtime/python/python.exe': b'not executable',
        'assets/resource/pipeline/old.json': b'old program can retire'}
    private = {'config/instances/player.json': b'private settings',
        'data/auth/synthetic.bin': b'encrypted synthetic sdk session',
        '.runtime/schedule-onekey-work/ledger/unknown.json': b'{"state":"in_flight"}',
        '.runtime/evidence/original.png': b'private evidence',
        'logs/old.log': b'private log', 'pcr-alpha-v1/journal/intent.json': b'unknown'}
    for name, data in {**old, **private}.items():
        path = player / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    old_bytes = encode(manifest(old, 7))
    (player / maintenance.MANIFEST).write_bytes(old_bytes)
    new = {**old, 'MFAAvalonia.Core.dll': b'new synthetic core',
        'src/pcr_maa/player_maintenance.py': b'# new offline tool',
        'scripts/player-maintenance.py': b'# new offline launcher',
        '资源/中文 空格.txt': '中文'.encode('utf-8')}
    del new['assets/resource/pipeline/old.json']
    packet = archive(tmp_path / '更新包 中文 space.zip', new, manifest(new, 8))
    return player, packet, old, new, private, old_bytes


def assert_private(case):
    for name, data in case[4].items():
        assert (case[0] / name).read_bytes() == data


@pytest.mark.parametrize('legacy_kind', ['unowned', 'declared', 'malformed'])
def test_update_quarantines_only_unowned_legacy_maafw_metadata(update_case, legacy_kind):
    player, packet, old, new, _, _ = update_case
    site = 'runtime/python/Lib/site-packages/'
    legacy = site + 'maafw-5.13.0.dist-info/METADATA'
    old_metadata = b'Name: MaaFw\nVersion: v5.13.0\n'
    if legacy_kind == 'malformed':
        old_metadata = b'Name: \xff\nVersion: v5.13.0\n'
    runtime = {
        site + 'maafw-5.16.1.dist-info/METADATA': b'Name: MaaFw\nVersion: v5.16.1\n',
        site + 'maa/bin/MaaFramework.dll': b'current synthetic DLL',
    }
    if legacy_kind == 'declared':
        runtime[legacy] = old_metadata
    for name, data in {**runtime, legacy: old_metadata}.items():
        path = player / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (player / maintenance.MANIFEST).write_bytes(encode(manifest({**old, **runtime}, 7)))
    archive(packet, {**new, **runtime}, manifest({**new, **runtime}, 8))

    result = maintenance.apply_update(player, packet, process_probe=lambda _: [])

    assert result['status'] == 'updated'
    quarantined = legacy_kind == 'unowned'
    assert (player / legacy).exists() is not quarantined
    backups = list((player / '.runtime/player-maintenance').glob('maafw-5.13.0-METADATA-*.bak'))
    assert [path.read_bytes() for path in backups] == ([old_metadata] if quarantined else [])
    for name, data in runtime.items():
        assert (player / name).read_bytes() == data
    assert_private(update_case)


def candidate_packet(case, *, old_revision=7, new_revision=7,
    old_status='release_staging', new_status='release_staging',
    old_distribution=False, new_distribution=False,
    old_layout='portable-offline-validation', new_layout='portable-offline-validation',
    old_version=None, new_version=None, new_fields=None):
    player, packet, old, new = case[:4]
    old_metadata = manifest(old, old_revision, layout=old_layout)
    new_metadata = manifest(new, new_revision, layout=new_layout)
    old_metadata['status'] = old_status
    new_metadata['status'] = new_status
    old_metadata['distribution_ready'] = old_distribution
    new_metadata['distribution_ready'] = new_distribution
    if old_version is not None:
        old_metadata['update']['version'] = old_version
    if new_version is not None:
        new_metadata['update']['version'] = new_version
    if new_fields is not None:
        new_metadata.update(new_fields)
    old_bytes = encode(old_metadata)
    new_bytes = encode(new_metadata)
    (player / maintenance.MANIFEST).write_bytes(old_bytes)
    packet.unlink()
    archive(packet, new, new_metadata)
    return (player, packet, old, new, case[4], old_bytes, new_bytes,
        (hashlib.sha256(old_bytes).hexdigest(), hashlib.sha256(new_bytes).hexdigest()))


def promoted_packet(case, **kwargs):
    fields = {'status': 'player_test_release', 'distribution_ready': True, 'blockers': [],
        'release_checks': [{'name': 'acceptance.json', 'sha256': 'c' * 64}]}
    fields.update(kwargs.pop('new_fields', {}))
    return candidate_packet(case, **{'old_version': 'v0.1.6-r7-candidate',
        'new_version': 'v0.1.6', **kwargs}, new_fields=fields)


@pytest.mark.parametrize('old_base,new_version', [
    ('v0.1.6', 'v0.1.6'), ('v0.1.6', 'v0.1.7'), ('v0.1.9', 'v0.1.10')])
def test_same_revision_candidate_promotes_only_exact_accepted_release(update_case,
    old_base, new_version):
    case = promoted_packet(update_case, old_version=f'{old_base}-r7-candidate',
        new_version=new_version)
    result = maintenance.apply_update(case[0], case[1], process_probe=lambda _: [],
        candidate_replacement=case[7])
    assert result['status'] == 'updated' and result['version'] == new_version
    assert (case[0] / maintenance.MANIFEST).read_bytes() == case[6]
    assert (Path(result['backup_path']) / maintenance.MANIFEST).read_bytes() == case[5]
    for name, data in case[3].items():
        assert (case[0] / name).read_bytes() == data
    assert_private(case)
    with pytest.raises(ValueError, match='candidate_replacement_manifest_mismatch'):
        maintenance.apply_update(case[0], case[1], process_probe=lambda _: [],
            candidate_replacement=case[7])


@pytest.mark.parametrize('kwargs', [
    {'old_status': 'player_test_release', 'old_distribution': True, 'old_version': 'v0.1.6'},
    {'old_version': 'v0.1.6-r8-candidate'}, {'old_version': 'v0.1.6-r07-candidate'},
    {'old_version': 'v0.1.6-candidate'}, {'new_version': 'v0.1.5'},
    {'old_version': 'v0.1.10-r7-candidate', 'new_version': 'v0.1.9'},
    {'new_version': 'v0.1.6-other'}, {'new_revision': 8},
    {'new_layout': 'bound-checkout'},
    {'new_fields': {'status': 'release_staging'}},
    {'new_fields': {'distribution_ready': False}}, {'new_fields': {'blockers': ['not accepted']}},
    {'new_fields': {'blockers': None}}, {'new_fields': {'release_checks': []}},
    {'new_fields': {'release_checks': None}},
    {'new_fields': {'release_checks': [{'name': 'acceptance.json', 'sha256': 'wrong'}]}},
    {'new_fields': {'release_checks': [{'name': '', 'sha256': 'c' * 64}]}},
    {'new_fields': {'release_checks': ['acceptance.json']}},
])
def test_candidate_promotion_rejects_wrong_versions_or_unaccepted_target(update_case, kwargs):
    case = promoted_packet(update_case, **kwargs)
    with pytest.raises(ValueError, match='candidate_replacement_not_allowed'):
        maintenance.apply_update(case[0], case[1], process_probe=lambda _: [],
            candidate_replacement=case[7])
    assert (case[0] / maintenance.MANIFEST).read_bytes() == case[5]
    assert_private(case)


@pytest.mark.parametrize('replacement', [None, ('a' * 64, 'b' * 64)])
def test_candidate_promotion_requires_explicit_exact_hashes(update_case, replacement):
    case = promoted_packet(update_case)
    with pytest.raises(ValueError, match='update_not_newer|candidate_replacement_manifest_mismatch'):
        maintenance.apply_update(case[0], case[1], process_probe=lambda _: [],
            candidate_replacement=replacement)
    assert (case[0] / maintenance.MANIFEST).read_bytes() == case[5]
    assert_private(case)


def test_same_revision_candidate_replacement_preserves_private_state(update_case):
    case = candidate_packet(update_case)
    result = maintenance.apply_update(case[0], case[1], process_probe=lambda _: [],
        candidate_replacement=case[7])
    assert result['status'] == 'updated' and result['revision'] == 7
    for name, data in case[3].items():
        assert (case[0] / name).read_bytes() == data
    assert_private(update_case)


@pytest.mark.parametrize('candidate_replacement', [None])
def test_same_revision_without_explicit_candidate_replacement_stays_rejected(update_case,
    candidate_replacement):
    case = candidate_packet(update_case)
    with pytest.raises(ValueError, match='update_not_newer'):
        maintenance.apply_update(case[0], case[1], process_probe=lambda _: [],
            candidate_replacement=candidate_replacement)
    assert (case[0] / maintenance.MANIFEST).read_bytes() == case[5]
    assert_private(update_case)


def test_same_revision_without_candidate_argument_stays_rejected(update_case):
    case = candidate_packet(update_case)
    with pytest.raises(ValueError, match='update_not_newer'):
        maintenance.apply_update(case[0], case[1], process_probe=lambda _: [])
    assert (case[0] / maintenance.MANIFEST).read_bytes() == case[5]
    assert_private(update_case)


@pytest.mark.parametrize('candidate_replacement', [
    ('a' * 64,), ['a' * 64, 'b' * 64], ('A' * 64, 'b' * 64),
    ('a' * 63, 'b' * 64), ('a' * 64, 'a' * 64),
    ('b' * 64, 'a' * 64), ('a' * 64, 'b' * 64)])
def test_candidate_replacement_requires_exact_old_and_new_hashes(update_case,
    candidate_replacement):
    case = candidate_packet(update_case)
    with pytest.raises(ValueError):
        maintenance.apply_update(case[0], case[1], process_probe=lambda _: [],
            candidate_replacement=candidate_replacement)
    assert (case[0] / maintenance.MANIFEST).read_bytes() == case[5]
    assert_private(update_case)


@pytest.mark.parametrize('kwargs', [
    {'old_status': 'release_ready'}, {'new_status': 'release_ready'},
    {'old_distribution': True}, {'new_distribution': True},
    {'new_layout': 'bound-checkout'}, {'new_revision': 8},
    {'new_version': 'r7-pilot-other'}, {'new_version': 'r7-pilot'}])
def test_candidate_replacement_requires_staging_same_revision_and_version(update_case, kwargs):
    case = candidate_packet(update_case, **kwargs)
    with pytest.raises(ValueError):
        maintenance.apply_update(case[0], case[1], process_probe=lambda _: [],
            candidate_replacement=case[7])
    assert (case[0] / maintenance.MANIFEST).read_bytes() == case[5]
    assert_private(update_case)


def test_online_validation_keeps_same_revision_candidate_rejected(update_case):
    case = candidate_packet(update_case)
    with pytest.raises(ValueError, match='update_not_newer'):
        updater.validate_archive(case[0], case[1])


@pytest.mark.parametrize('packet', [candidate_packet, promoted_packet])
def test_same_revision_candidate_mid_write_failure_rolls_back(update_case, monkeypatch, packet):
    case = packet(update_case)
    replace = maintenance._replace
    count = 0

    def fail_once(source, destination):
        nonlocal count
        count += 1
        if count == 3:
            raise OSError('synthetic interrupted candidate replace')
        return replace(source, destination)

    monkeypatch.setattr(maintenance, '_replace', fail_once)
    with pytest.raises(RuntimeError, match='update_failed_rolled_back'):
        maintenance.apply_update(case[0], case[1], process_probe=lambda _: [],
            candidate_replacement=case[7])
    assert (case[0] / maintenance.MANIFEST).read_bytes() == case[5]
    for name, data in case[2].items():
        assert (case[0] / name).read_bytes() == data
    assert_private(update_case)


def test_full_checks_unchanged_bytes_without_staging_them(update_case, monkeypatch):
    player, packet, old, new, _, _ = update_case
    # This historical notice fits in the install but exceeds MAX_PATH under staged/.
    name = ('third_party/materials/delivery-notices/originals/'
            'android-libjpeg-turbo-46be77d8b8287ea3687da6ab245032929363515b/'
            'jni/vendor/libjpeg-turbo/libjpeg-turbo-1.4.1/release/License.rtf')
    root = Path(r'D:\edge\Maa-PCR-v0.1.31-win-x64')
    assert len(str(root / name)) < 260
    assert len(str(root / '.runtime/player-maintenance' / ('update-' + 'a' * 32) / 'staged' / name)) == 283
    # Keep the actual fixture short even when CI uses a deeply nested temp directory.
    installed = 'third_party/License.rtf'
    old[installed] = new[installed] = b'original'
    (player / installed).parent.mkdir()
    (player / installed).write_bytes(old[installed])
    old_bytes = encode(manifest(old, 7))
    (player / maintenance.MANIFEST).write_bytes(old_bytes)
    archive(packet, {**new, installed: b'tampered'}, manifest(new, 12))
    with pytest.raises(ValueError, match='archive_hash_mismatch'):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert (player / maintenance.MANIFEST).read_bytes() == old_bytes
    assert not (player / '.runtime/player-maintenance/update-in-progress.json').exists()

    archive(packet, new, manifest(new, 12))
    original_open = Path.open

    def reject_unchanged_write(path, mode='r', *args, **kwargs):
        if 'staged' in path.parts and 'x' in mode and path.name == 'License.rtf':
            raise FileNotFoundError('simulated Windows path limit', name)
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', reject_unchanged_write)
    result = maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert result['archive_kind'] == 'full' and result['revision'] == 12
    assert (player / installed).read_bytes() == b'original'
    assert_private(update_case)


@pytest.mark.skipif(os.name != 'nt', reason='Windows extended paths')
def test_long_changed_member_uses_extended_paths_through_recovery(update_case, monkeypatch):
    player, packet, old, new, _, _ = update_case
    # Choose a depth that fits the final installation but crosses MAX_PATH in both trees.
    prefix = 'third_party/'
    name = prefix + 'x' * max(1, 211 - len(str(player / prefix))) + '/License.rtf'
    old[name], new[name] = b'old license', b'new license'
    (player / name).parent.mkdir(parents=True)
    (player / name).write_bytes(old[name])
    old_bytes = encode(manifest(old, 7))
    (player / maintenance.MANIFEST).write_bytes(old_bytes)
    archive(packet, new, manifest(new, 12))
    marker = player / '.runtime/player-maintenance/update-in-progress.json'
    unlink = Path.unlink
    seen = set()
    original_open = Path.open

    def check_io(path, *args, **kwargs):
        if path.name == 'License.rtf' and path != player / name:
            assert len(str(path)) >= 260 and str(path).startswith('\\\\?\\')
            seen.update({'staged', 'before'}.intersection(path.parts))
        return original_open(path, *args, **kwargs)

    def interrupt_after_commit(path, *args, **kwargs):
        if path == marker:
            raise PermissionError('synthetic interruption')
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', check_io)
    monkeypatch.setattr(Path, 'unlink', interrupt_after_commit)
    with pytest.raises(PermissionError, match='synthetic interruption'):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert seen == {'staged', 'before'} and (player / name).read_bytes() == new[name]
    monkeypatch.setattr(Path, 'unlink', unlink)
    seen.clear()
    assert maintenance.recover_update(player, process_probe=lambda _: [])['status'] == 'rolled_back'
    assert seen == {'before'} and (player / name).read_bytes() == old[name]
    assert (player / maintenance.MANIFEST).read_bytes() == old_bytes
    assert not marker.exists()
    assert_private(update_case)


def test_complete_unicode_update_preserves_settings_unknown_and_evidence(update_case):
    player, packet, old, new, _, _ = update_case
    calls = []
    result = maintenance.apply_update(player, packet, process_probe=lambda p: calls.append(p) or [])
    assert result['status'] == 'updated' and result['revision'] == 8
    assert result['gui_started'] is False and calls == [player, player, player]
    for name, data in new.items():
        assert (player / name).read_bytes() == data
    assert not (player / 'assets/resource/pipeline/old.json').exists()
    assert_private(update_case)
    backup = Path(result['backup_path'])
    assert (backup / 'MFAAvalonia.Core.dll').read_bytes() == old['MFAAvalonia.Core.dll']
    assert not list(backup.rglob('unknown.json'))
    assert not (backup.parent / 'staged').exists()
    assert json.loads((backup.parent / 'verification.json').read_text(encoding='utf-8')) == result
    assert not (player / '.runtime/player-maintenance/update-in-progress.json').exists()
    with pytest.raises(ValueError, match='update_not_newer'):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert_private(update_case)


@pytest.mark.parametrize('residual', ['unexpected', 'changed', 'locked_file', 'locked_directory'])
def test_successful_update_cleanup_preserves_unknown_or_busy_staging(update_case, monkeypatch, residual):
    player, packet, old, new, _, _ = update_case
    save, unlink, rmdir = maintenance._save, Path.unlink, Path.rmdir
    retained = None

    def save_receipt(path, value, **kwargs):
        nonlocal retained
        result = save(path, value, **kwargs)
        if path.name == 'verification.json':
            staged = maintenance._transaction_tree(path.parent / 'staged')
            retained = staged / ('unexpected/keep.txt' if residual == 'unexpected'
                else 'src/pcr_maa/player_maintenance.py' if residual in ('changed', 'locked_file')
                else 'src/pcr_maa')
            if residual == 'locked_file':
                retained.write_bytes(new['src/pcr_maa/player_maintenance.py'])
            elif residual in ('unexpected', 'changed'):
                retained.parent.mkdir(parents=True, exist_ok=True)
                retained.write_bytes(b'preserve concurrent content')
        return result

    def unlink_staged(path, *args, **kwargs):
        if residual == 'locked_file' and path == retained:
            raise PermissionError('synthetic busy staged file')
        return unlink(path, *args, **kwargs)

    def rmdir_staged(path, *args, **kwargs):
        if residual == 'locked_directory' and path == retained:
            raise PermissionError('synthetic busy staged directory')
        return rmdir(path, *args, **kwargs)

    monkeypatch.setattr(maintenance, '_save', save_receipt)
    monkeypatch.setattr(Path, 'unlink', unlink_staged)
    monkeypatch.setattr(Path, 'rmdir', rmdir_staged)
    result = maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert result['status'] == 'updated' and retained.exists()
    work = Path(result['backup_path']).parent
    assert json.loads((work / 'verification.json').read_text(encoding='utf-8')) == result
    assert not (work / 'failure.json').exists()
    assert not (work.parent / 'update-in-progress.json').exists()
    for name, data in new.items():
        assert (player / name).read_bytes() == data
    assert (work / 'before/MFAAvalonia.Core.dll').read_bytes() == old['MFAAvalonia.Core.dll']
    if residual in ('unexpected', 'changed'):
        assert retained.read_bytes() == b'preserve concurrent content'
    assert_private(update_case)


def test_mid_write_failure_restores_old_program_and_exact_manifest(update_case, monkeypatch):
    player, packet, old, new, _, old_bytes = update_case
    replace = maintenance._replace
    count = 0
    def fail_once(source, destination):
        nonlocal count
        count += 1
        if count == 3:
            raise OSError('synthetic interrupted replace')
        return replace(source, destination)
    monkeypatch.setattr(maintenance, '_replace', fail_once)
    with pytest.raises(RuntimeError, match='update_failed_rolled_back'):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert (player / maintenance.MANIFEST).read_bytes() == old_bytes
    for name, data in old.items():
        assert (player / name).read_bytes() == data
    for name in set(new).difference(old):
        assert not (player / name).exists()
    assert_private(update_case)
    receipt = next((player / '.runtime/player-maintenance').glob('update-*/failure.json'))
    assert json.loads(receipt.read_text(encoding='utf-8'))['status'] == 'rolled_back'


@pytest.mark.parametrize('reopen', [False, True])
def test_exact_player_running_or_reopened_refuses_all_program_writes(update_case, reopen):
    player, packet, old, _, _, old_bytes = update_case
    calls = 0
    def probe(_):
        nonlocal calls
        calls += 1
        return [123] if not reopen or calls == 2 else []
    with pytest.raises(ValueError, match='player_or_agent_running'):
        maintenance.apply_update(player, packet, process_probe=probe)
    assert (player / maintenance.MANIFEST).read_bytes() == old_bytes
    for name, data in old.items():
        assert (player / name).read_bytes() == data
    assert_private(update_case)


@pytest.mark.parametrize('fault', ['hash', 'size', 'older', 'product', 'schema', 'binding', 'layout', 'extra'])
def test_bad_update_packet_cannot_write_program_or_private_state(update_case, fault):
    player, packet, old, new, _, old_bytes = update_case
    metadata = manifest(new, 8)
    payload = dict(new)
    if fault == 'hash': payload['MFAAvalonia.Core.dll'] = b'bad synthetic core'
    if fault == 'size': metadata['files'][0]['size'] += 1
    if fault == 'older': metadata['update']['revision'] = 6
    if fault == 'product': metadata['update']['product'] = 'other-product'
    if fault == 'schema': metadata['update']['schema_version'] = 2
    if fault == 'binding':
        payload['pcr-repository.txt'] = b'C:/other-root'
        metadata = manifest(payload, 8)
    if fault == 'layout': metadata['layout'] = 'bound-checkout'
    if fault == 'extra': payload['not-in-manifest.txt'] = b'unknown'
    packet.unlink()
    archive(packet, payload, metadata)
    with pytest.raises(ValueError):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert (player / maintenance.MANIFEST).read_bytes() == old_bytes
    for name, data in old.items(): assert (player / name).read_bytes() == data
    assert_private(update_case)


@pytest.mark.parametrize('name', ['../outside.txt', r'C:\outside.txt', '.runtime/ledger/unknown.json',
    'CONFIG/private.json', 'assets/../private.json', 'assets/NUL.txt', 'assets/name.',
    'assets/runtime/ledger/unknown.json', 'assets/original/evidence/frame.png'])
def test_unsafe_or_private_payload_is_rejected(update_case, name):
    player, packet, _, new, _, old_bytes = update_case
    new[name] = b'must not install'
    packet.unlink()
    archive(packet, new, manifest(new, 8))
    with pytest.raises(ValueError):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert (player / maintenance.MANIFEST).read_bytes() == old_bytes
    assert_private(update_case)


def test_unowned_file_not_in_private_root_is_preserved(update_case):
    player, packet, _, _, _, old_bytes = update_case
    existing = player / 'scripts/player-maintenance.py'
    existing.parent.mkdir()
    existing.write_bytes(b'user-owned file must not be overwritten')
    with pytest.raises(ValueError, match='unowned_file_conflict'):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert existing.read_bytes() == b'user-owned file must not be overwritten'
    assert (player / maintenance.MANIFEST).read_bytes() == old_bytes


def test_legacy_manifest_can_upgrade_without_moving_bound_repository(update_case):
    player, packet, old, _, _, _ = update_case
    (player / maintenance.MANIFEST).write_bytes(encode(manifest(old)))
    assert maintenance.apply_update(player, packet, process_probe=lambda _: [])['revision'] == 8
    assert (player / 'pcr-repository.txt').read_bytes() == b'.'
    assert_private(update_case)


def test_previous_interrupted_update_blocks_new_update(update_case):
    player, packet, _, _, _, old_bytes = update_case
    marker = player / '.runtime/player-maintenance/update-in-progress.json'
    marker.parent.mkdir()
    marker.write_bytes(b'{"workspace":"existing-original"}')
    with pytest.raises(ValueError, match='previous_update_incomplete'):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert marker.read_bytes() == b'{"workspace":"existing-original"}'
    assert (player / maintenance.MANIFEST).read_bytes() == old_bytes
    assert_private(update_case)


def test_running_bundled_python_refuses_native_runtime_change_before_program_writes(update_case, monkeypatch):
    player, packet, old, new, _, old_bytes = update_case
    monkeypatch.setattr(maintenance.sys, 'executable', str(player / 'runtime/python/python.exe'))
    new['runtime/python/python.exe'] = b'changed native runtime; do not execute'
    packet.unlink()
    archive(packet, new, manifest(new, 8))
    with pytest.raises(ValueError, match='python_runtime_requires_external_offline_update'):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert (player / maintenance.MANIFEST).read_bytes() == old_bytes
    for name, data in old.items(): assert (player / name).read_bytes() == data
    assert not (player / '.runtime/player-maintenance').exists()
    assert_private(update_case)


def test_running_bundled_python_skips_identical_runtime_and_updates_program(update_case, monkeypatch):
    player, packet, _, _, _, _ = update_case
    monkeypatch.setattr(maintenance.sys, 'executable', str(player / 'runtime/python/python.exe'))
    assert maintenance.apply_update(player, packet, process_probe=lambda _: [])['status'] == 'updated'
    assert (player / 'runtime/python/python.exe').read_bytes() == b'not executable'
    assert_private(update_case)


def test_update_marker_is_flushed_and_synced_before_first_program_replace(update_case, monkeypatch):
    player, packet, _, _, _, _ = update_case
    synced = []
    fsync, replace = maintenance.os.fsync, maintenance._replace
    def check_sync(fd):
        marker = player / '.runtime/player-maintenance/update-in-progress.json'
        fsync(fd)
        if marker.exists():
            value = json.loads(marker.read_text(encoding='utf-8'))
            assert value['workspace'].startswith('update-')
            synced.append(value)
    def check_replace(source, destination):
        assert synced
        replace(source, destination)
    monkeypatch.setattr(maintenance.os, 'fsync', check_sync)
    monkeypatch.setattr(maintenance, '_replace', check_replace)
    assert maintenance.apply_update(player, packet, process_probe=lambda _: [])['status'] == 'updated'


def test_marker_sync_failure_cannot_write_any_program_file(update_case, monkeypatch):
    player, packet, old, _, _, old_bytes = update_case
    def fail_sync(_):
        raise OSError('synthetic sync failure')
    monkeypatch.setattr(maintenance.os, 'fsync', fail_sync)
    with pytest.raises(OSError, match='synthetic sync failure'):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert (player / maintenance.MANIFEST).read_bytes() == old_bytes
    for name, data in old.items(): assert (player / name).read_bytes() == data
    assert_private(update_case)


@pytest.mark.skipif(os.name != 'nt', reason='Windows UNC path semantics')
def test_unc_archive_is_rejected_before_any_share_resolution(update_case, monkeypatch):
    resolve = maintenance.Path.resolve
    def no_share_resolution(path, *args, **kwargs):
        if str(path).startswith('\\\\'):
            raise AssertionError('UNC must be rejected before filesystem resolution')
        return resolve(path, *args, **kwargs)
    monkeypatch.setattr(maintenance.Path, 'resolve', no_share_resolution)
    with pytest.raises(ValueError, match='unsafe_root'):
        maintenance.apply_update(update_case[0], r'\\unreachable-server\share\packet.zip', process_probe=lambda _: [])
    assert (update_case[0] / maintenance.MANIFEST).read_bytes() == update_case[5]
    assert_private(update_case)


def _shop_preview_case(case, target=4001, *, trial=4901):
    player, packet, old, new, _, _ = case
    previous = manifest(old, trial)
    previous['update']['version'] = f'v0.4.{trial - 4000}'
    previous.update(status='release_staging', preview_channel='labyrinth-shop-v1',
                    preview_base_sha256=maintenance.SHOP_PREVIEW_BASE)
    current = manifest(new, target)
    current['update']['version'] = f'v0.4.{target-4000}'
    current.update(status='player_test_release', distribution_ready=True, blockers=[],
                   release_checks=[dict(name='acceptance.json', sha256='a'*64)])
    return previous, current


@pytest.mark.parametrize('trial', [4901, 4902, 4903])
def test_grouptest_waiting_for_first_formal_release_still_identifies_the_trial(update_case, trial):
    preview, _ = _shop_preview_case(update_case, trial=trial)
    index = dict(schema_version=1, product=maintenance.PRODUCT, platform='win-x64',
        tag='v0.4.0', version='v0.4.0', revision=4000,
        target_manifest_sha256=maintenance.SHOP_PREVIEW_BASE, patches=[],
        full=dict(name='release.zip', sha256='a'*64, size=1))
    result = updater.validate_index(index, encode(preview))
    assert result['status'] == 'up_to_date' and result['preview_channel'] == maintenance.SHOP_PREVIEW
    del preview['preview_base_sha256']
    assert 'preview_channel' not in updater.validate_index(index, encode(preview))


@pytest.mark.parametrize('source,trial', [
    (4000, 4902), (4901, 4902), (4000, 4903), (4901, 4903), (4902, 4903),
])
def test_grouptest_full_package_can_replace_base_or_earlier_trial(update_case, source, trial):
    player, packet, _, new, _, _ = update_case
    old, target = _shop_preview_case(update_case, trial, trial=source)
    if source == 4000:
        for key in ('preview_channel', 'preview_base_sha256'):
            del old[key]
        old.update(status='player_test_release', distribution_ready=True)
    target.update(status='release_staging', distribution_ready=False, preview_channel=maintenance.SHOP_PREVIEW,
                  preview_base_sha256=maintenance.SHOP_PREVIEW_BASE, blockers=['offline_and_live_acceptance_pending'])
    del target['release_checks']
    (player / maintenance.MANIFEST).write_bytes(encode(old))
    archive(packet, new, target)
    result = updater.validate_archive(player, packet)
    assert (result['archive_kind'], result['current_revision'], result['revision']) == ('full', source, trial)
    assert maintenance.apply_update(player, packet, process_probe=lambda _: [])['revision'] == trial
    assert maintenance.is_shop_preview(json.loads((player / maintenance.MANIFEST).read_bytes()))
    assert_private(update_case)


@pytest.mark.parametrize('trial,tag', [(4901, 'v0.4.902'), (4902, 'v0.4.901'), (4903, 'v0.4.902')])
def test_preview_rejects_mismatched_version_pair(update_case, trial, tag):
    old, _ = _shop_preview_case(update_case, trial=trial)
    old['update']['version'] = tag
    with pytest.raises(ValueError, match='unsupported_update_version'):
        maintenance.shop_preview_return(old, 4001)


@pytest.mark.parametrize('trial', [4901, 4902, 4903])
@pytest.mark.parametrize('revision', [4001, 4002, 4900])
def test_preview_returns_only_via_full_accepted_release(update_case, revision, trial):
    player, packet, _, new, _, _ = update_case
    old, target = _shop_preview_case(update_case, revision, trial=trial)
    previous = encode(old)
    (player / maintenance.MANIFEST).write_bytes(previous)
    archive(packet, new, target)
    tag = target['update']['version']
    index = dict(schema_version=1, product=maintenance.PRODUCT, platform='win-x64',
        tag=tag, version=tag, revision=revision, target_manifest_sha256=hashlib.sha256(encode(target)).hexdigest(),
        full=dict(name='release.zip', sha256=maintenance._sha(packet), size=packet.stat().st_size),
        patches=[dict(name='delta.zip', sha256='c'*64, size=100,
                 base_revision=4000, base_manifest_sha256=maintenance.SHOP_PREVIEW_BASE)])
    result = updater.validate_index(index, previous)
    assert result['status'] == 'update_available' and result['asset']['kind'] == 'full'
    assert result['current_revision'] == trial and result['preview_channel'] == 'labyrinth-shop-v1'
    assert updater.validate_archive(player, packet, expected=result)['preview_channel'] == 'labyrinth-shop-v1'
    assert maintenance.apply_update(player, packet, process_probe=lambda _: [])['revision'] == revision
    assert_private(update_case)
    # A stable installation with the exact same numeric version has no special permission.
    del old['preview_channel']
    assert updater.validate_index(index, encode(old))['status'] == 'up_to_date'


@pytest.mark.parametrize('trial', [4901, 4902, 4903])
@pytest.mark.parametrize('fault', ['original', 'equal', 'not-preview', 'wrong-base', 'ordinary',
    'pending', 'checks', 'bad-hash', 'delta', 'blocked', 'staging', 'another-preview'])
def test_preview_does_not_enable_generic_downgrades(update_case, fault, trial):
    player, packet, _, new, _, _ = update_case
    old, target = _shop_preview_case(update_case, {'original':4000, 'equal':trial}.get(fault,4001), trial=trial)
    if fault == 'not-preview': del old['preview_channel']
    if fault == 'wrong-base': old['preview_base_sha256'] = 'a'*64
    if fault == 'ordinary': old['status'] = 'player_test_release'
    if fault == 'pending': target['distribution_ready'] = False
    if fault == 'checks': target['release_checks'] = []
    if fault == 'bad-hash': target['release_checks'][0]['sha256'] = 'a'
    if fault == 'delta': new[maintenance.PATCH] = b'{}'
    if fault == 'blocked': target['blockers'] = ['pending']
    if fault == 'staging': target['status'] = 'release_staging'
    if fault == 'another-preview': target['preview_channel'] = maintenance.SHOP_PREVIEW
    (player / maintenance.MANIFEST).write_bytes(encode(old))
    archive(packet, new, target)
    with pytest.raises(ValueError, match='update_not_newer'):
        updater.validate_archive(player, packet)
    with pytest.raises(ValueError, match='update_not_newer'):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert (player / maintenance.MANIFEST).read_bytes() == encode(old)
    assert_private(update_case)


@pytest.mark.parametrize(('trial', 'target'), [
    (4902, 4901), (4903, 4901), (4903, 4902), (4904, 4001), (4900, 4001),
])
def test_preview_transition_is_limited_to_registered_trials_and_release_range(update_case, trial, target):
    player, packet, _, new, _, _ = update_case
    old, replacement = _shop_preview_case(update_case, target, trial=trial)
    assert not maintenance.shop_preview_return(old, target)
    (player / maintenance.MANIFEST).write_bytes(encode(old))
    archive(packet, new, replacement)
    with pytest.raises(ValueError, match='update_not_newer'):
        updater.validate_archive(player, packet)
    with pytest.raises(ValueError, match='update_not_newer'):
        maintenance.apply_update(player, packet, process_probe=lambda _: [])
    assert_private(update_case)
