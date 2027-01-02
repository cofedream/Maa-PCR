"""Single release version, immutable legacy manifests, and exact patch selection."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

from pcr_maa import player_maintenance as maintenance
from pcr_maa import player_update
from scripts import release_baselines as releases

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))


@pytest.mark.parametrize('tag,expected', [
    ('v0.3.0', 3000), ('v0.3.1', 3001), ('v0.3.999', 3999), ('v0.4.0', 4000),
    ('v0.999.999', 999999), ('v1.0.0', 1000000), ('v999.999.999', 999999999),
])
def test_stable_version_orders_wire_compatibility(tag, expected):
    assert maintenance.compatibility_revision(tag) == expected
    assert maintenance.valid_version_pair(tag, expected)
    for wrong in [112, True, expected - 1, expected + 1]:
        assert not maintenance.valid_version_pair(tag, wrong)


@pytest.mark.parametrize('bad', [
    None, 3000, 'v0.4.001', '0.3.0', 'v0.03.0', 'v0.3.00', 'v0.3.0 ', 'v0.3.0\n', 'v0.3.0-rc',
    'v0.3.0+build', 'v0.3.1000', 'v0.1000.0', 'v1000.0.0', 'v0.３.0', 'v0.2.24',
])
def test_reject_unordered_or_ambiguous_compatible_revisions(bad):
    with pytest.raises(ValueError):
        maintenance.compatibility_revision(bad)
    assert not maintenance.valid_version_pair(bad, 3000)


def test_release_without_manual_number_and_without_stale_heading(tmp_path):
    from assemble_release import require_acceptance
    from build_release import main
    receipt = dict(schema_version=1, status='passed', expected_version='v0.3.0',
                   offline_tests_passed=True, isolated_update_passed=True, gui_verified=True,
                   clean_build_verified=True, accepted_owned_payload_sha256='a' * 64)
    require_acceptance(receipt, 3000, version='v0.3.0')
    for value in (112, False, None, '3000', 3001):
        with pytest.raises(ValueError, match='release_acceptance_incomplete'):
            require_acceptance(dict(receipt, revision=value), 3000, version='v0.3.0')
    assert main(['--revision', '112', '--version', 'v0.3.0', '--output', str(tmp_path / 'unused')]) == 1
    assert not (tmp_path / 'unused').exists()
    (tmp_path / 'README.md').write_text('## v0.3.0\n', encoding='utf-8')
    (tmp_path / 'CHANGELOG.md').write_text('## v0.3.0\n\n说明。\n## v0.2.23 / R111\n\n旧版。\n',
                                           encoding='utf-8')
    assert releases.read_release_notes(version='v0.3.0', revision=3000, root=tmp_path) == '说明。\n'
    (tmp_path / 'README.md').write_text('## v0.3.0 / R3000\n', encoding='utf-8')
    with pytest.raises(ValueError, match='README'):
        releases.read_release_notes(version='v0.3.0', revision=3000, root=tmp_path)


def test_public_tags_match_original_manifests_and_next_update_has_a_real_base():
    for revision, digest in releases.BASELINE_HASHES.items():
        source = ROOT / releases.baseline_filename(revision)
        assert maintenance._sha(source) == digest
        assert maintenance._version(json.loads(source.read_bytes()))['revision'] == revision
    path = releases.check_release_baseline()
    if releases.RELEASE_VERSION == 'v0.3.0':
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.2.23'
    elif releases.RELEASE_VERSION == 'v0.3.1':
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.3.0'
    elif releases.RELEASE_VERSION == 'v0.3.2':
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.3.1'
    elif releases.RELEASE_VERSION == 'v0.3.3':
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.3.2'
    elif releases.RELEASE_VERSION == 'v0.3.4':
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.3.3'
    elif releases.RELEASE_VERSION == 'v0.4.0':
        assert releases.RELEASE_REVISION == 4000
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.3.4'
    elif releases.RELEASE_VERSION == 'v0.4.1':
        assert releases.RELEASE_REVISION == 4001
        assert releases.RELEASE_VERSION not in maintenance.SHOP_PREVIEW_VERSIONS
        assert maintenance._sha(path) == releases.PUBLISHED_MANIFESTS['v0.4.0']
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.4.0'
    elif releases.RELEASE_VERSION == 'v0.4.3':
        assert releases.RELEASE_REVISION == 4003
        assert maintenance._sha(path) == releases.PUBLISHED_MANIFESTS['v0.4.1']
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.4.1'
    elif releases.RELEASE_VERSION == 'v0.4.4':
        assert releases.RELEASE_REVISION == 4004
        assert maintenance._sha(path) == releases.PUBLISHED_MANIFESTS['v0.4.3']
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.4.3'
    elif releases.RELEASE_VERSION == 'v0.4.5':
        assert releases.RELEASE_REVISION == 4005
        assert maintenance._sha(path) == releases.PUBLISHED_MANIFESTS['v0.4.4']
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.4.4'
    elif releases.RELEASE_VERSION == 'v0.4.6':
        assert releases.RELEASE_REVISION == 4006
        assert maintenance._sha(path) == releases.PUBLISHED_MANIFESTS['v0.4.5']
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.4.5'
    elif releases.RELEASE_VERSION in ('v0.4.901', 'v0.4.902', 'v0.4.903'):
        assert releases.RELEASE_REVISION == {'v0.4.901': 4901, 'v0.4.902': 4902, 'v0.4.903': 4903}[releases.RELEASE_VERSION]
        assert releases.RELEASE_VERSION in maintenance.SHOP_PREVIEW_VERSIONS
        assert maintenance._sha(path) == maintenance.SHOP_PREVIEW_BASE
        assert json.loads(path.read_bytes())['update']['version'] == 'v0.4.0'


def test_minor_update_only_uses_a_patch_for_the_exact_published_manifest():
    raw = (ROOT / releases.baseline_filename(3004)).read_bytes()
    digest = 'c604bebeefc96e9d2ce985f63ab9dfaa87c4c38c4d78b44bc05a999c6d5481c7'
    assert hashlib.sha256(raw).hexdigest() == releases.PUBLISHED_MANIFESTS['v0.3.4'] == digest
    index = dict(schema_version=1, product=maintenance.PRODUCT, platform='win-x64',
                 tag='v0.4.0', version='v0.4.0', revision=4000, target_manifest_sha256='a' * 64,
                 full=dict(name='full.zip', sha256='b' * 64, size=500),
                 patches=[dict(name='patch.zip', sha256='c' * 64, size=100,
                               base_revision=3004, base_manifest_sha256=digest)])
    assert player_update.validate_index(index, raw)['asset']['name'] == 'patch.zip'
    assert player_update.validate_index(index, raw + b'\n')['asset']['name'] == 'full.zip'
    previous = (ROOT / releases.baseline_filename(3003)).read_bytes()
    assert player_update.validate_index(index, previous)['asset']['name'] == 'full.zip'


def test_update_index_and_manifest_reject_stale_or_inflated_compatibility():
    raw = (ROOT / releases.baseline_filename(111)).read_bytes()
    def asset(name):
        return dict(name=name, sha256='b' * 64, size=500)
    index = dict(schema_version=1, product=maintenance.PRODUCT, platform='win-x64',
                 tag='v0.3.0', version='v0.3.0', revision=3000, target_manifest_sha256='a' * 64,
                 full=asset('full.zip'), patches=[dict(asset('patch.zip'), base_revision=111,
                 base_manifest_sha256=hashlib.sha256(raw).hexdigest())])
    result = player_update.validate_index(index, raw)
    assert result['status'] == 'update_available' and result['asset']['name'] == 'patch.zip'
    assert player_update.validate_index(index, raw + b'\n')['asset']['name'] == 'full.zip'
    for wrong in (True, '3000', 112, 3001, 999999999):
        with pytest.raises(ValueError, match='invalid_update_index'):
            player_update.validate_index(dict(index, revision=wrong), raw)
        with pytest.raises(ValueError, match='unsupported_update_version'):
            maintenance._version({'update': dict(schema_version=1, product=maintenance.PRODUCT,
                                                 version='v0.3.0', revision=wrong)})


def test_offline_candidates_use_project_version_and_keep_old_manifest_support():
    from scripts.build_pcr_player_candidate import candidate_version
    assert candidate_version() == (releases.RELEASE_VERSION, releases.RELEASE_REVISION)
    assert candidate_version('v0.4.3') == ('v0.4.3', 4003)
    assert candidate_version('r8-pilot-candidate', 8) == ('r8-pilot-candidate', 8)
    for number in (True, 112, 3999, 4004):
        with pytest.raises(ValueError):
            candidate_version('v0.4.3', number)
