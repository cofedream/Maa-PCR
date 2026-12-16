"""Labyrinth screenshot-scheme request validation and controller wiring."""
from pathlib import Path

import pytest

from pcr_maa import capture_backend
from pcr_maa.labyrinth.owned_runtime import ConfigurationError, parse_request


def request(tmp_path, server='cn-bilibili'):
    adb = tmp_path / 'adb.exe'
    adb.write_bytes(b'offline fixture, never executed')
    return dict(version=1, settings=dict(version=1, goals=[dict(guild_id=1, clears=1)],
        strategy=dict(auto_database_update=False, response_interval_ms=500)),
        account_id=123, server=server, connection=dict(adb_path=str(adb.resolve()), serial='127.0.0.1:65530'),
        credentials=dict(username='fixture-uid', password='fixture-access-key'))


def mumu_extras(tmp_path):
    root = tmp_path / 'MuMu Player 12'
    sdk = root / 'shell' / 'sdk'
    sdk.mkdir(parents=True, exist_ok=True)
    library = sdk / 'external_renderer_ipc.dll'
    library.write_bytes(b'offline fixture, never loaded')
    return {'mumu': {'enable': True, 'path': str(root), 'lib': str(library), 'index': 0,
                     'app_cloned_index': 0}}


def parse(value):
    parsed = parse_request(value)
    try:
        return parsed
    finally:
        parsed.clear()


def test_capture_fields_default_to_the_product_scheme(tmp_path):
    parsed = parse(request(tmp_path))
    assert parsed.capture_backend == capture_backend.DEFAULT == 'raw-gzip'
    assert parsed.capture_extras is None


@pytest.mark.parametrize('backend,mask', [
    ('raw-gzip', 6), ('encode', 2), ('raw-netcat', 8), ('minicap-stream', 32)])
def test_owner_accepts_every_known_capture_scheme(tmp_path, backend, mask):
    parsed = parse(request(tmp_path) | {'capture_backend': backend})
    assert parsed.capture_backend == backend
    assert capture_backend.requested_mask(parsed.capture_backend) == mask
    assert parsed.capture_extras is None


def test_owner_validates_the_backend_and_rejects_orphan_extras(tmp_path):
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {'capture_backend': 'bogus'})
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {'capture_backend': 4})
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {'capture_extras': mumu_extras(tmp_path)})
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {'capture_backend': 'emulator-extras'})
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {'capture_backend': 'encode', 'capture_extras': mumu_extras(tmp_path)})


def test_owner_binds_the_selected_server_package_into_emulator_extras(tmp_path):
    parsed = parse(request(tmp_path, 'cn-xiaomi') | {
        'capture_backend': 'emulator-extras', 'capture_extras': mumu_extras(tmp_path)})
    extras = parsed.capture_extras
    assert list(extras) == ['mumu']
    # The child always supplies the package; the Owner's request may not override it.
    assert extras['mumu']['app_package'] == 'com.bilibili.priconne.mi'
    assert extras['mumu']['index'] == 0 and extras['mumu']['app_cloned_index'] == 0
    assert extras['mumu']['enable'] is True


@pytest.mark.parametrize('mutate', [
    lambda extras: extras['mumu'].update(app_package='com.bilibili.priconne'),
    lambda extras: extras['mumu'].update(enable='true'),
    lambda extras: extras['mumu'].update(index=-1),
    lambda extras: extras['mumu'].update(index=256),
    lambda extras: extras['mumu'].update(app_cloned_index=True),
    lambda extras: extras['mumu'].pop('lib'),
    lambda extras: extras.update(unknown={}),
    lambda extras: extras.update(mumu=[]),
])
def test_owner_rejects_malformed_emulator_extras(tmp_path, mutate):
    extras = mumu_extras(tmp_path)
    mutate(extras)
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {'capture_backend': 'emulator-extras', 'capture_extras': extras})


def test_owner_rechecks_the_vendor_library_name(tmp_path):
    extras = mumu_extras(tmp_path)
    wrong = Path(extras['mumu']['lib']).with_name('other.dll')
    wrong.write_bytes(b'offline fixture, never loaded')
    extras['mumu']['lib'] = str(wrong)
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {'capture_backend': 'emulator-extras', 'capture_extras': extras})


def test_owner_rejects_missing_extras_paths(tmp_path):
    extras = mumu_extras(tmp_path)
    extras['mumu']['path'] = str(tmp_path / 'missing-root')
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {'capture_backend': 'emulator-extras', 'capture_extras': extras})


def test_owner_rejects_relative_extras_paths(tmp_path):
    extras = mumu_extras(tmp_path)
    extras['mumu']['lib'] = 'external_renderer_ipc.dll'
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {'capture_backend': 'emulator-extras', 'capture_extras': extras})


def test_owner_rejects_androws_and_ldplayer_vendor_shapes(tmp_path):
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {
            'capture_backend': 'emulator-extras', 'capture_extras': {'androws': {'enable': True}}})
    root = tmp_path / 'LDPlayer'
    root.mkdir()
    library = root / 'ldopengl64.dll'
    library.write_bytes(b'offline fixture, never loaded')
    with pytest.raises(ConfigurationError):
        parse(request(tmp_path) | {
            'capture_backend': 'emulator-extras',
            'capture_extras': {'ldplayer': {'enable': True, 'path': str(root), 'lib': str(library),
                                            'index': 0, 'pid': 4321}}})


# --- runtime wiring -------------------------------------------------------

DEFAULT_CONFIG = {'command': {
    'ScreencapEncode': ['{ADB}', '-s', '{ADB_SERIAL}', 'exec-out', 'screencap -p 2>/dev/null'],
    'ScreencapRawWithGzip': ['{ADB}', '-s', '{ADB_SERIAL}', 'exec-out', 'screencap 2>/dev/null | gzip -1']}}


def runtime_case(tmp_path, monkeypatch, **kwargs):
    from test_labyrinth_owned_startup import runtime
    return runtime(tmp_path, monkeypatch, **kwargs)


@pytest.mark.parametrize('backend,mask', [('encode', 2), ('raw-netcat', 8), ('minicap-stream', 32)])
def test_runtime_requests_only_the_selected_adb_method(tmp_path, monkeypatch, backend, mask):
    owned, events, calls = runtime_case(tmp_path, monkeypatch, capture_backend=backend, expected_mask=mask,
                                        display=(0, '0'))
    assert owned.run() == dict(outcome='stopped', batch_complete=False)
    assert calls.count('controller') == 1
    assert [value['stage'] for value in events].index('connecting') < len(events)


@pytest.mark.parametrize('backend,mask', [('minicap-stream', 32), ('raw-netcat', 8)])
def test_runtime_rejects_a_non_default_display_for_single_display_schemes(tmp_path, monkeypatch, backend, mask):
    owned, _, calls = runtime_case(tmp_path, monkeypatch, capture_backend=backend, expected_mask=mask)
    assert owned.request.access_mode == 'protocol'
    from pcr_maa.labyrinth import screen_display
    monkeypatch.setattr(screen_display, 'discover_display', lambda *args: (1, '42'))
    assert owned.run() == dict(outcome='capture_backend_display_unsupported', batch_complete=False)
    assert 'controller' not in calls


def test_runtime_screen_mode_rejects_a_non_default_display_for_single_display_schemes(tmp_path, monkeypatch):
    owned, _, calls = runtime_case(tmp_path, monkeypatch, capture_backend='minicap-stream', expected_mask=32)
    owned.request.access_mode = 'screen'
    from pcr_maa.labyrinth import screen_display
    monkeypatch.setattr(screen_display, 'discover_display', lambda *args: (1, '42'))
    assert owned.run() == dict(outcome='capture_backend_display_unsupported', batch_complete=False)
    assert 'controller' not in calls


def runtime_extras(tmp_path):
    sdk = tmp_path / 'sdk'
    sdk.mkdir(exist_ok=True)
    library = sdk / 'external_renderer_ipc.dll'
    library.write_bytes(b'offline fixture, never loaded')
    return {'mumu': {'enable': True, 'path': str(tmp_path), 'lib': str(library), 'index': 0,
                     'app_cloned_index': 0, 'app_package': 'com.bilibili.priconne'}}


def test_runtime_starts_extras_before_the_game_is_launched(tmp_path, monkeypatch):
    # The flow launches the game itself; extras capture also works before the
    # game runs (Maa falls back to the instance's default display), so Start must
    # not stop just because the game is not foreground yet.
    extras = runtime_extras(tmp_path)
    expected = {'command': DEFAULT_CONFIG['command'], 'extras': extras}
    owned, _, calls = runtime_case(tmp_path, monkeypatch, capture_backend='emulator-extras',
        capture_extras=extras, expected_mask=64, expected_config=expected)
    from pcr_maa.labyrinth import screen_display
    from pcr_maa.labyrinth.batch import BatchStopped

    def not_foreground(*args):
        raise BatchStopped('screen_display_game_not_foreground')
    monkeypatch.setattr(screen_display, 'discover_display', not_foreground)
    logs = []
    from pcr_maa import player_log
    monkeypatch.setattr(player_log, 'text', logs.append)
    assert owned.run() == dict(outcome='stopped', batch_complete=False)
    assert calls.count('controller') == 1
    assert '所选截图方案：游戏当前未在前台，按黎明界流程稍后启动后再截图。' in logs


@pytest.mark.parametrize('code', ['screen_display_read_failed', 'screen_display_activity_unknown'])
def test_runtime_rejects_extras_when_display_state_cannot_be_confirmed(tmp_path, monkeypatch, code):
    extras = runtime_extras(tmp_path)
    expected = {'command': DEFAULT_CONFIG['command'], 'extras': extras}
    owned, _, calls = runtime_case(tmp_path, monkeypatch, capture_backend='emulator-extras',
        capture_extras=extras, expected_mask=64, expected_config=expected)
    from pcr_maa.labyrinth import screen_display
    from pcr_maa.labyrinth.batch import BatchStopped

    def unreadable(*args):
        raise BatchStopped(code)
    monkeypatch.setattr(screen_display, 'discover_display', unreadable)
    assert owned.run() == dict(outcome='capture_backend_display_unsupported', batch_complete=False)
    assert 'controller' not in calls


def test_runtime_rejects_extras_when_the_display_cannot_be_verified(tmp_path, monkeypatch):
    extras = runtime_extras(tmp_path)
    expected = {'command': DEFAULT_CONFIG['command'], 'extras': extras}
    owned, _, calls = runtime_case(tmp_path, monkeypatch, capture_backend='emulator-extras',
        capture_extras=extras, expected_mask=64, expected_config=expected)
    from pcr_maa.labyrinth import screen_display
    from pcr_maa.labyrinth.batch import BatchStopped

    def ambiguous(*args):
        raise BatchStopped('screen_display_focus_unknown')
    monkeypatch.setattr(screen_display, 'discover_display', ambiguous)
    assert owned.run() == dict(outcome='capture_backend_display_unsupported', batch_complete=False)
    assert 'controller' not in calls


def test_runtime_rejects_extras_on_a_non_default_logical_display(tmp_path, monkeypatch):
    extras = runtime_extras(tmp_path)
    owned, _, calls = runtime_case(tmp_path, monkeypatch, capture_backend='emulator-extras',
        capture_extras=extras, expected_mask=64)
    from pcr_maa.labyrinth import screen_display
    monkeypatch.setattr(screen_display, 'discover_display', lambda *args: (1, '42'))
    assert owned.run() == dict(outcome='capture_backend_display_unsupported', batch_complete=False)
    assert 'controller' not in calls


def test_runtime_merges_validated_extras_into_the_controller_options(tmp_path, monkeypatch):
    extras = runtime_extras(tmp_path)
    expected = {'command': DEFAULT_CONFIG['command'], 'extras': extras}
    # Newer MuMu/Android reports a large physical viewport uniqueId for display 0;
    # only the logical display decides whether this is the default screen.
    owned, events, calls = runtime_case(tmp_path, monkeypatch, capture_backend='emulator-extras',
        capture_extras=extras, expected_mask=64, expected_config=expected,
        display=(0, '4619827820427265280'))
    logs = []
    from pcr_maa import player_log
    monkeypatch.setattr(player_log, 'text', logs.append)
    assert owned.run() == dict(outcome='stopped', batch_complete=False)
    assert calls.count('controller') == 1
    assert '截图方案：emulator-extras（Maa 控制器截图后端）。' in logs
    assert 'Maa 选用的截图方式：MuMuPlayerExtras。' not in logs  # simulated capture report stays unobserved
