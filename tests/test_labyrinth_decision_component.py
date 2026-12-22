import hashlib
import json
import os
import zipfile

import pytest

from pcr_maa.labyrinth import decision_component as component


def test_natural_run_removes_future_requirements_and_keeps_owned_server_local(tmp_path):
    template = {'model': {'use_gpu': True}, 'policies': {
        'opening': {'enabled': True, 'boss_unit_ids': {'3': [123]}, 'regions': {'1': {'ex': 2}}},
        'score_farm': {'enabled': True}, 'team': {'battle_retry': {'on_limit': 'restart'}},
        'shop': {'enabled': True}, 'path': {'enabled': True}}}
    (tmp_path / 'config').mkdir()
    original = tmp_path / 'config/labyrinth.json'
    original.write_text(json.dumps(template), encoding='utf-8')
    config = component.natural_run_config(tmp_path)
    assert config['policies']['opening'] == {'enabled': False, 'regions': {}, 'boss_unit_ids': {}}
    assert config['policies']['score_farm']['enabled'] is False
    assert config['policies']['team']['battle_retry']['on_limit'] == 'manual'
    assert config['policies']['team']['simulator']['enabled'] is False
    assert config['policies']['path']['enabled'] is True
    assert config['policies']['shop']['enabled'] is True
    assert json.loads(original.read_text(encoding='utf-8')) == template


def test_changed_package_is_never_extracted(tmp_path):
    archive = tmp_path / 'corrupt.zip'
    archive.write_bytes(b'not the official zip')
    with pytest.raises(component.DecisionComponentError, match='archive_checksum'):
        component.install_archive(tmp_path, archive)
    assert not component.component_directory(tmp_path).exists()


def test_installer_publishes_beside_legacy_using_parent_access(tmp_path, monkeypatch):
    name, body = 'model', b'fixture'
    archive = tmp_path / 'fixture.zip'
    with zipfile.ZipFile(archive, 'w') as package:
        package.writestr('windows-x64/' + name, body)
    digest = hashlib.sha256(body).hexdigest()
    monkeypatch.setattr(component, 'PAYLOAD_FILES', (name,))
    monkeypatch.setattr(component, 'ARCHIVE_SHA256', hashlib.sha256(archive.read_bytes()).hexdigest())
    monkeypatch.setattr(component, 'PAYLOAD_SHA256', hashlib.sha256(f'{name} {digest}\n'.encode()).hexdigest())
    expected = component.install_directory(tmp_path)
    legacy = expected.parent.parent / component.REVISION
    legacy.mkdir(parents=True)
    (legacy / name).write_bytes(body)
    assert component.component_directory(tmp_path) == legacy
    component.verify_payload(legacy)
    assert component.install_archive(tmp_path, archive) == expected
    assert component.component_directory(tmp_path) == expected
    assert (legacy / name).read_bytes() == (expected / name).read_bytes() == body
    assert list(expected.parent.iterdir()) == [expected]
    if os.name == 'nt':
        # SECURITY_DESCRIPTOR_CONTROL.SE_DACL_PROTECTED is set on Python 3.13
        # TemporaryDirectory, but must stay clear on the published directory.
        import ctypes
        from ctypes import wintypes
        advapi = ctypes.windll.advapi32
        needed = wintypes.DWORD()
        advapi.GetFileSecurityW(str(expected), 4, None, 0, ctypes.byref(needed))
        descriptor = ctypes.create_string_buffer(needed.value)
        assert advapi.GetFileSecurityW(str(expected), 4, descriptor, len(descriptor), ctypes.byref(needed))
        control, revision = wintypes.WORD(), wintypes.DWORD()
        assert advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision))
        assert not (control.value & 0x1000)


def test_component_requires_installed_signed_files_before_launch(tmp_path):
    run = tmp_path / 'run'
    with pytest.raises(component.DecisionComponentError, match='not_installed'):
        with component.DecisionComponent(tmp_path, run):
            pytest.fail('started without signed files')
    assert not run.exists()
    destination = component.component_directory(tmp_path)
    destination.mkdir(parents=True)
    (destination / 'labyrinth_server.exe').write_bytes(b'test')
    with pytest.raises(component.DecisionComponentError, match='file_set_changed'):
        with component.DecisionComponent(tmp_path, run):
            pytest.fail('started a changed executable')
    assert not run.exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_v10_keeps_its_own_checks_until_v11_is_installed(tmp_path, monkeypatch, legacy):
    current = component.install_directory(tmp_path)
    parent = current.parent.parent if legacy else current.parent
    old = parent / component.V10_REVISION
    old.mkdir(parents=True)
    name = "labyrinth_server.exe"
    (old / name).write_bytes(b"old")
    digest = hashlib.sha256(b"old").hexdigest()
    monkeypatch.setattr(component, "V10_PAYLOAD_FILES", (name,))
    monkeypatch.setattr(component, "V10_PAYLOAD_SHA256", hashlib.sha256(f"{name} {digest}\n".encode()).hexdigest())
    assert component.component_directory(tmp_path) == old
    component.verify_payload(old)
    (old / name).write_bytes(b"changed")
    with pytest.raises(component.DecisionComponentError, match="revision_mismatch"):
        component.verify_payload(old)
    (old / name).write_bytes(b"old")
    current.mkdir(parents=True)
    (current / name).write_bytes(b"old")
    assert component.component_directory(tmp_path) == current
    with pytest.raises(component.DecisionComponentError, match="file_set_changed"):
        component.verify_payload(current)
    component.verify_payload(old)


def test_pinned_onnx_files_and_sources_are_version_specific():
    from pathlib import Path
    folder = Path(__file__).resolve().parents[1] / "licenses/local-services"
    info = json.loads((folder / "SOURCES.json").read_bytes())["PCR_Labyrinth_Decision_System"]
    assert info["source"].endswith("/" + component.REVISION)
    assert info["release_archive_sha256"] == component.ARCHIVE_SHA256
    assert info["compatible_installations"][0]["source"].endswith("/" + component.V10_REVISION)
    assert set(component.PAYLOAD_FILES) - set(component.V10_PAYLOAD_FILES) == {"models/transformer.onnx"}
    assert set(component.V10_PAYLOAD_FILES) - set(component.PAYLOAD_FILES) == {
        "models/context.onnx", "models/decoder.onnx"}
