"""Only files reachable from the reviewed clan index belong in the player."""
from hashlib import sha256
import json
import shutil

import pytest

from scripts import build_release as build
from scripts import sync_clan_calibration_index as pins


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = data if isinstance(data, bytes) else json.dumps(data).encode()
    path.write_bytes(content)
    return sha256(content).hexdigest()


@pytest.fixture
def payload(tmp_path, monkeypatch):
    root = (tmp_path / 'source').resolve()
    monkeypatch.setattr(build, 'ROOT', root)
    folder = root / pins.CALIBRATION_DIR

    def binding(name, data):
        path = folder / name
        return dict(path=path.relative_to(root).as_posix(), sha256=put(path, data))

    shared = dict(page='opening', **binding('retired/shared.png', b'shared'))
    sample = dict(page='lobby', **binding('active/lobby.png', b'lobby'))
    clock = binding('active/timings.json', {'duration': 10})
    template = root / 'assets/resource/image/label.png'
    label = dict(recognition='TemplateMatch', template='label.png', sha256=put(template, b'label'))
    profile = dict(version=2, calibration_id='synthetic', server='cn-bilibili', frame_size=[1280, 720],
                   evidence_kind='device_saved_frame', battle_hud='test', pages={'label': label},
                   actions={}, formation={}, support={}, samples=[sample], timing_measurements=clock,
                   daily=dict(samples=[sample], execution=dict(samples=[sample],
                       opening=dict(samples=[sample], inheritance=dict(samples=[shared])))))
    entry = dict(server=profile['server'], frame_size=profile['frame_size'], calibration_id='synthetic',
                 content_version='202612111840', capabilities=['simulation', 'timed'])

    def save():
        file = binding('active/profile.json', profile)
        entry.update(profile_path=file['path'], profile_sha256=file['sha256'])
        put(root / pins.INDEX_PATH, dict(version=2, entries=[entry]))

    save()
    for name in (pins.GUI_PIN, pins.PYTHON_PIN):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
    pins.sync(root, write=True)
    put(folder / 'retired/profile.json', {'archived': True})
    put(folder / 'retired/replay.png', b'only needed for source replay')
    put(folder / 'active/unused.png', b'unreferenced')
    put(root / 'assets/resource/sibling.png', b'independent')
    return root, profile, entry, save


def stage(root):
    files = set()
    digest = build.check_clan_calibration_pins(root, files=files)
    player = root.parent / 'player'
    copied = build.copy_tree(root / 'assets', player / 'assets', clan_files=files)
    (player / pins.PYTHON_PIN).parent.mkdir(parents=True)
    shutil.copyfile(root / pins.PYTHON_PIN, player / pins.PYTHON_PIN)
    pins.check_packaged_index(player, root, digest)
    return player, digest, files, copied


def test_copy_keeps_nested_shared_samples_timing_and_templates_without_archives(payload):
    root, *_ = payload
    player, digest, files, copied = stage(root)
    folder = root / pins.CALIBRATION_DIR
    expected = {folder / name for name in ('index.json', 'active/profile.json', 'active/lobby.png',
                                           'active/timings.json', 'retired/shared.png')}
    expected.add(root / 'assets/resource/image/label.png')
    assert files == expected
    assert {root / 'assets' / name for name in copied} == expected | {root / 'assets/resource/sibling.png'}
    assert all((player / 'assets' / name).read_bytes() == (root / 'assets' / name).read_bytes() for name in copied)
    assert (folder / 'retired/replay.png').read_bytes() == b'only needed for source replay'
    put(player / pins.CALIBRATION_DIR / 'retired/replay.png', b'stray')
    with pytest.raises(ValueError, match='unreferenced packaged calibration'):
        pins.check_packaged_index(player, root, digest)


def test_timing_file_leaves_player_when_timed_capability_is_removed(payload):
    root, _, entry, save = payload
    entry['capabilities'] = ['simulation']
    save()
    with pytest.raises(ValueError, match='pins out of date'):
        stage(root)
    pins.sync(root, write=True)
    player, *_ = stage(root)
    assert (root / pins.CALIBRATION_DIR / 'active/timings.json').is_file()
    assert not (player / pins.CALIBRATION_DIR / 'active/timings.json').exists()


@pytest.mark.parametrize('failure', ['missing', 'changed', 'unsafe'])
def test_bad_shared_dependency_rejected_before_copy(payload, failure):
    root, profile, _, save = payload
    sample = profile['daily']['execution']['opening']['inheritance']['samples'][0]
    if failure == 'unsafe':
        sample['path'] = '../outside.png'
        save()
    elif failure == 'missing':
        (root / sample['path']).unlink()
    else:
        (root / sample['path']).write_bytes(b'modified')
    with pytest.raises(ValueError, match='calibration_(file|path)_'):
        stage(root)
    assert not (root.parent / 'player').exists()


def test_staged_shared_dependency_must_still_match_after_copy(payload):
    root, *_ = payload
    player, digest, *_ = stage(root)
    (player / pins.CALIBRATION_DIR / 'retired/shared.png').write_bytes(b'changed')
    with pytest.raises(ValueError, match='calibration_file_changed'):
        pins.check_packaged_index(player, root, digest)
