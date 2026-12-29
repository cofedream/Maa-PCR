"""Only the offline tool may refresh the first v0.4.1 install."""
import json
from pathlib import Path

import pytest

from pcr_maa import player_maintenance as m, player_update
from scripts import repair_update_041 as tool
from test_player_delta_update import assert_original, assert_private, delta_case, sha, write_delta
from test_player_maintenance_recovery import interrupted
from test_player_update import encode, manifest, update_case


@pytest.fixture
def refresh(delta_case, monkeypatch, tmp_path):
    case = delta_case
    bundle = tmp_path / 'repair'
    bundle.mkdir()
    case['packet'] = bundle / 'from-041.zip'
    case['new']['src/pcr_maa/player_maintenance.py'] = Path(m.__file__).read_bytes()

    def sealed(files):
        data = manifest(files, 4001)
        data['update']['version'] = 'v0.4.1'
        data.update(status='player_test_release', distribution_ready=True, blockers=[],
                    release_checks=[{'name': 'acceptance.json', 'sha256': 'a' * 64}])
        return data

    case['old_bytes'] = encode(sealed(case['old']))
    (case['player'] / m.MANIFEST).write_bytes(case['old_bytes'])
    monkeypatch.setattr(m, 'FIRST_041_MANIFEST', sha(case['old_bytes']))
    _, target, _ = write_delta(case, target=sealed(case['new']))
    (bundle / 'repair-041.json').write_bytes(encode({
        'target': sha(target), 'from-041.zip': m._sha(case['packet'])}))
    return case, bundle, target


def test_refresh_only_through_pinned_offline_tool(refresh):
    case, bundle, target = refresh
    player = case['player']
    with pytest.raises(ValueError, match='update_not_newer'):
        player_update.validate_archive(player, case['packet'])
    with pytest.raises(ValueError, match='update_not_newer'):
        m.apply_update(player, case['packet'], process_probe=lambda _: [])
    with pytest.raises(ValueError, match='invalid_v041_repair'):
        m.apply_update(player, case['packet'], repair_041='b' * 64, process_probe=lambda _: [])
    assert tool.repair(player, bundle, check=True, process_probe=lambda _: [])['status'] == 'ready'
    assert_original(case)
    result = tool.repair(player, bundle, process_probe=lambda _: [])
    assert result['status'] == 'updated' and result['base_revision'] == result['revision'] == 4001
    assert (player / m.MANIFEST).read_bytes() == target
    assert tool.repair(player, bundle, process_probe=lambda _: [])['status'] == 'up_to_date'
    assert_private(case)


@pytest.mark.parametrize('fault', ['other_base', 'archive_changed', 'running', 'other_target'])
def test_refresh_refuses_unsafe_inputs(refresh, fault):
    case, bundle, _ = refresh
    if fault == 'other_base':
        case['old_bytes'] += b'\n'
        (case['player'] / m.MANIFEST).write_bytes(case['old_bytes'])
    elif fault == 'archive_changed':
        case['packet'].write_bytes(b'changed')
    elif fault == 'other_target':
        record = bundle / 'repair-041.json'
        record.write_bytes(encode(dict(json.loads(record.read_bytes()), target='0' * 64)))
    with pytest.raises(ValueError):
        tool.repair(case['player'], bundle, process_probe=lambda _: [123] if fault == 'running' else [])
    assert_original(case)


@pytest.mark.parametrize('complete', [False, True])
def test_interrupted_refresh_recovers_without_reinstalling(refresh, complete):
    case, bundle, target = refresh
    _, _, marker = interrupted(case['player'], case['old'], case['new'], case['old_bytes'], target,
                               complete=complete)
    with pytest.raises(ValueError, match='invalid_recovery_versions'):
        m.recover_update(case['player'], process_probe=lambda _: [])
    assert tool.repair(case['player'], bundle, process_probe=lambda _: [])['status'] == 'rolled_back'
    assert not marker.exists()
    assert_original(case)


def test_wrong_folder_is_not_modified(tmp_path):
    wrong = tmp_path / 'unrelated'
    wrong.mkdir()
    with pytest.raises(ValueError, match='payload_missing'):
        tool.repair(wrong, tmp_path, process_probe=lambda _: [])
    assert not list(wrong.iterdir())
