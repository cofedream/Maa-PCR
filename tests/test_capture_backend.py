"""Shared screenshot backend configuration: names, default, UI order, mask mapping."""
import pytest

from pcr_maa import capture_backend as backend


def test_default_is_the_first_ui_backend_and_ui_is_a_subset():
    assert backend.DEFAULT in backend.ALL
    assert backend.UI[0] == backend.DEFAULT
    assert len(backend.UI) == 4
    assert set(backend.UI).issubset(set(backend.ALL))
    # raw-netcat is protocol-only: accepted but not offered in the settings UI.
    assert 'raw-netcat' in backend.ALL and 'raw-netcat' not in backend.UI
    # emulator-extras is one backend; the Owner auto-detects the vendor and only
    # the MuMu 12 route has device evidence.
    assert backend.TESTED_EMULATOR_EXTRAS_KIND == 'mumu'
    assert backend.EMULATOR_EXTRAS_KINDS == ('mumu', 'ldplayer', 'androws')


def test_screencap_masks_are_distinct_maafw_single_methods():
    masks = {name: backend.screencap_mask(name) for name in backend.ALL}
    assert masks == backend.SCREENCAP_METHODS
    assert set(masks.values()) == {2, 4, 8, 32, 64}
    assert backend.screencap_mask('emulator-extras') == 64
    assert len(backend.EXPECTED_LOG_NAMES['emulator-extras']) == 3
    assert len({name for value in backend.EXPECTED_LOG_NAMES.values()
                for name in (value if isinstance(value, tuple) else (value,))}) == 7


@pytest.mark.parametrize('value', ['', 'bogus', None, 1, ['raw-gzip']])
def test_validate_rejects_unknown_backends(value):
    with pytest.raises(ValueError, match='capture_backend_invalid'):
        backend.validate(value)


def test_validate_passes_known_backends():
    for name in backend.ALL:
        assert backend.validate(name) == name


def test_requested_mask_keeps_the_lossless_pair_only_for_the_default_scheme():
    assert backend.requested_mask('raw-gzip') == 6
    for name in ('encode', 'raw-netcat', 'minicap-stream', 'emulator-extras'):
        assert backend.requested_mask(name) == backend.screencap_mask(name)
    assert backend.LOSSLESS_PAIR_MASK == 6


@pytest.mark.parametrize('name', ['raw-netcat', 'minicap-stream', 'emulator-extras'])
def test_single_method_and_native_schemes_require_the_default_display(name):
    assert backend.requires_default_display(name)
    assert backend.expected_log_names(name)


def test_lossless_adb_schemes_still_bind_an_explicit_display():
    assert not backend.requires_default_display('raw-gzip')
    assert not backend.requires_default_display('encode')


def extras(tmp_path, vendor='mumu'):
    root = tmp_path / 'MuMu Player 12'
    library = root / 'shell' / 'sdk' / 'external_renderer_ipc.dll'
    library.parent.mkdir(parents=True, exist_ok=True)
    library.write_bytes(b'offline fixture, never loaded')
    if vendor == 'mumu':
        return {'mumu': {'enable': True, 'path': str(root), 'lib': str(library), 'index': 0,
                         'app_cloned_index': 0}}
    ld = tmp_path / 'LDPlayer'
    ld.mkdir(exist_ok=True)
    ld_library = ld / 'ldopengl64.dll'
    ld_library.write_bytes(b'offline fixture, never loaded')
    return {'ldplayer': {'enable': True, 'path': str(ld), 'lib': str(ld_library), 'index': 1, 'pid': 4321}}


def test_extras_are_accepted_only_for_emulator_extras_and_bind_the_game_package(tmp_path):
    assert backend.validate_extras('encode', None, package='com.bilibili.priconne') is None
    value = backend.validate_extras('emulator-extras', extras(tmp_path), package='com.bilibili.priconne')
    assert value['mumu']['app_package'] == 'com.bilibili.priconne'
    assert value['mumu']['path'] == str(tmp_path / 'MuMu Player 12')
    ld = backend.validate_extras('emulator-extras', extras(tmp_path, 'ldplayer'),
                                 package='com.bilibili.priconne')
    assert ld == extras(tmp_path, 'ldplayer')  # LDPlayer resolves its own window; no package needed
    androws = backend.validate_extras('emulator-extras', {'androws': {'enable': True}},
                                      package='com.bilibili.priconne.mi')
    assert androws == {'androws': {'enable': True, 'app_package': 'com.bilibili.priconne.mi'}}


@pytest.mark.parametrize('package', ['', 'bogus', 'example..pkg', None, 1])
def test_extras_reject_an_invalid_game_package(tmp_path, package):
    with pytest.raises(ValueError, match='capture_extras_invalid'):
        backend.validate_extras('emulator-extras', extras(tmp_path), package=package)


@pytest.mark.parametrize('value', [
    None, {}, {'androws': {'enable': True}, 'mumu': {'enable': True}},
    {'mumu': {}}, {'mumu': []}, {'unknown': {'enable': True}},
])
def test_extras_reject_missing_or_ambiguous_vendors(tmp_path, value):
    with pytest.raises(ValueError, match='capture_extras'):
        backend.validate_extras('emulator-extras', value, package='com.bilibili.priconne')


def test_extras_must_not_be_supplied_for_other_backends(tmp_path):
    with pytest.raises(ValueError, match='capture_extras_unexpected'):
        backend.validate_extras('minicap-stream', extras(tmp_path), package='com.bilibili.priconne')


def test_controller_options_merge_extras_without_mutating_the_input():
    options = {'command': {'ScreencapRawWithGzip': ['{ADB}']}}
    merged = backend.with_extras(options, 'emulator-extras', {'androws': {'enable': True}})
    assert merged == {'command': {'ScreencapRawWithGzip': ['{ADB}']},
                      'extras': {'androws': {'enable': True}}}
    assert 'extras' not in options
    assert backend.with_extras(options, 'raw-gzip', None) == options
    with pytest.raises(ValueError, match='capture_extras_required'):
        backend.with_extras(options, 'emulator-extras', None)
    with pytest.raises(ValueError, match='capture_extras_unexpected'):
        backend.with_extras(options, 'encode', {'mumu': {'enable': True}})
