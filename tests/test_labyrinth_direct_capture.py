"""A real controller may cache the wrong display. Use a live check even on screen 0."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa import capture_performance, mumu_capture as mm
from pcr_maa.labyrinth import client_capture, screen_display
from pcr_maa.labyrinth.batch import BatchStopped

PACKAGE = 'com.bilibili.priconne'
SERVER = 'cn-bilibili'
DEVICE = {'adb_path': 'adb.exe', 'serial': '127.0.0.1:16448'}
EXTRAS = {'mumu': {'enable': True, 'index': 2, 'app_package': PACKAGE, 'app_cloned_index': 0}}
ROW = dict(adb_port=16448, adb_host_ip='127.0.0.1', index='2', error_code=0, is_process_started=True,
           pid=70, is_android_started=True)


@pytest.mark.parametrize('layout', ['nx_main', 'shell', 'nx_device/12.0/shell'])
def test_installation_comes_from_the_selected_adb(tmp_path, layout):
    binary = tmp_path / layout / 'adb.exe'
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b'fixture')
    assert mm.installation(str(binary)) == tmp_path
    other = tmp_path / 'adb.exe'
    other.write_bytes(b'fixture')
    with pytest.raises(ValueError):
        mm.installation(str(other))


@pytest.mark.parametrize('change', [
    dict(adb_port=True), dict(adb_port='16448'), dict(adb_host_ip='192.0.2.1'), dict(error_code=True),
    dict(index='02'), dict(index='0x2'), dict(index=2), dict(index='256'), dict(pid=0), dict(pid=True),
    dict(is_android_started=False), dict(is_process_started=False),
])
def test_only_an_unambiguous_local_ready_instance_is_accepted(change):
    with pytest.raises(ValueError):
        mm.select_instance({'2': ROW | change}, DEVICE['serial'])


def test_choose_by_port_instead_of_assuming_instance_zero():
    inventory = {'2': ROW, '0': ROW | dict(index='0', adb_port=16384)}
    assert mm.select_instance(inventory, DEVICE['serial']) == (2, 70)
    assert mm.select_instance(ROW | dict(is_android_started=False, player_state='start_finished'),
                              DEVICE['serial']) == (2, 70)
    for serial in ['192.0.2.50:16448', '127.0.0.1:016448', '127.0.0.1:5555']:
        with pytest.raises(ValueError):
            mm.select_instance(inventory, serial)
    with pytest.raises(ValueError):
        mm.select_instance(inventory | {'3': ROW | dict(index='3')}, DEVICE['serial'])


@pytest.mark.parametrize('change', [dict(app_cloned_index=1), dict(app_package='another.game'), dict(enable=False)])
def test_guard_rejects_target_substitution_before_opening_library(change, monkeypatch):
    monkeypatch.setattr(mm, 'installation', lambda *_: pytest.fail('reached vendor code'))
    with pytest.raises(ValueError):
        mm.capture_identity(DEVICE, {'mumu': EXTRAS['mumu'] | change}, PACKAGE, 8)


@pytest.mark.parametrize('logical,physical', [(0, '0'), (0, '1700000000'), (17, '1700000001')])
def test_direct_scheme_and_input_always_agree(monkeypatch, logical, physical):
    monkeypatch.setenv('PCR_MUMU_CAPTURE', '1')
    monkeypatch.setattr(mm, 'prepare', lambda *_: pytest.fail('explicit scheme was replaced'))
    options, binding = client_capture.capture_plan(DEVICE, SERVER, (logical, physical), lambda: None,
        protocol=True, backend='emulator-extras', extras=EXTRAS)
    assert binding['verify_mumu_display'] and binding['logical'] == logical and binding['physical'] == physical
    assert options['extras'] == EXTRAS and options['extras'] is not EXTRAS
    assert 'local_protocol_raw' not in binding and 'raw_provider' not in binding
    for action in ('Click', 'Swipe'):
        assert f'input -d {logical} ' in options['command'][action][-1]
    assert 'StopApp' not in options['command']


@pytest.mark.parametrize('name', ['minicap-stream', 'raw-netcat'])
def test_unsupported_display_rejected_again_at_handoff(name):
    with pytest.raises(BatchStopped, match='capture_backend_display_unsupported'):
        client_capture.capture_plan(DEVICE, SERVER, (17, '17001'), lambda: None,
                                    protocol=True, backend=name)


def test_check_the_native_package_index_and_initial_cached_display():
    line = '[MuMuPlayerExtras.cpp][L88][MaaNS::CtrlUnitNs::MuMuPlayerExtras::'
    lines = [line + 'set_app_package] [package=com.bilibili.priconne] [cloned_index=0] ',
             line + 'parse] [mumu_path_=dir] [mumu_index_=2] ',
             line + 'get_display_id] [display_id=11] ']
    verify = lambda rows: capture_performance.observed_mumu_display(rows, EXTRAS['mumu'], 11)
    assert verify(lines)
    for missing in range(3):
        assert not verify(lines[:missing] + lines[missing + 1:])
        assert not verify(lines + lines[missing:missing + 1])
    for old, new in [('id=11', 'id=-1'), ('id=11', 'id=0'), ('index_=2', 'index_=0'),
                     ('cloned_index=0', 'cloned_index=1'), (PACKAGE, 'other.game')]:
        assert not verify([item.replace(old, new) for item in lines])


def test_wrong_or_unobserved_display_cannot_be_used_even_when_connected(monkeypatch):
    import maa.controller
    from pcr_maa import native
    controller = NS(set_screenshot_target_short_side=lambda n: n == 720,
                    post_connection=lambda: NS(succeeded=True))
    monkeypatch.setattr(maa.controller, 'AdbController', lambda *args, **kw: controller)
    monkeypatch.setattr(native, 'wait_job', lambda job, **kw: job)
    for report in (None, dict(actual_backend='MuMuPlayerExtras'),
                   dict(actual_backend='MuMuPlayerExtras', native_display_confirmed=False),
                   dict(actual_backend='Encode', native_display_confirmed=True)):
        monkeypatch.setattr(capture_performance, 'finish_capture_report', lambda *_: report)
        with pytest.raises(BatchStopped, match='capture_instance_unverified'):
            client_capture._connect(None, 'fixture', None, DEVICE, {}, dict(verify_mumu_display=True), 64)
