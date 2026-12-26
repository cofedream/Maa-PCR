"""Offline startup of the selected MuMu transport before any client-side probe."""
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from pcr_maa import mumu_capture, ocr_diagnostics
from pcr_maa.labyrinth import animation_setting, screen_display
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_capture_backend import mumu_extras
from test_labyrinth_owned_startup import runtime


SERIAL = '127.0.0.1:65530'
STATE = ['-s', SERIAL, 'get-state']
CONNECT = ['connect', SERIAL]
ABSENT = (1, b'', f"error: device '{SERIAL}' not found\r\n".encode())
CONNECTED = (0, f'connected to {SERIAL}\r\n'.encode(), b'')
READY = (0, b'device\r\n', b'')
FAILED = 'controller_connection_failed'
UNVERIFIED = 'capture_instance_unverified'


@pytest.fixture
def direct(tmp_path, monkeypatch):
    # Exercise the normal installation, inventory, package and display checks.
    # No process or SDK is started, including for the synthetic MuMu manager.
    extras = mumu_extras(tmp_path)
    extras['mumu']['app_package'] = 'com.bilibili.priconne'
    shell = Path(extras['mumu']['path']) / 'shell'
    adb, manager = shell / 'adb.exe', shell / 'MuMuManager.exe'
    adb.write_bytes(b'fixture')
    manager.write_bytes(b'fixture')
    owned, events, calls = runtime(tmp_path, monkeypatch, capture_backend='emulator-extras',
                                   capture_extras=extras)
    owned.request.connection['adb_path'] = str(adb)
    row = dict(index='0', adb_host_ip='127.0.0.1', adb_port=65530, error_code=0,
               is_process_started=True, is_android_started=True, pid=12345)
    case = SimpleNamespace(owned=owned, events=events, calls=calls, commands=[], replies=[],
                           inventory={'0': row}, started=111, display=(3, '42'), after=lambda: None,
                           on_manager=lambda: None)

    def trusted(path, _):
        assert path in (Path(extras['mumu']['lib']), manager)
        return path

    def process_start(pid):
        assert pid == 12345
        return case.started

    def run(command, **kwargs):
        assert kwargs['stdin'] == subprocess.DEVNULL and kwargs['capture_output']
        assert kwargs['creationflags'] == subprocess.CREATE_NO_WINDOW
        assert not kwargs.get('shell') and 0 < kwargs['timeout'] <= 5
        if command == [str(manager), 'info', '--vmindex', 'all']:
            calls.append('identity')
            case.on_manager()
            return subprocess.CompletedProcess(command, 0, json.dumps(case.inventory).encode(), b'')
        assert command[0] == str(adb) and command[1:] in (STATE, CONNECT)
        case.commands.append(command[1:])
        calls.append(command[-1] if command[1:] == STATE else 'adb_connect')
        reply = case.replies.pop(0)
        case.after()
        if isinstance(reply, Exception):
            raise reply
        return subprocess.CompletedProcess(command, *reply)

    def discover(*args):
        calls.append('display')
        if isinstance(case.display, Exception):
            raise case.display
        return case.display

    monkeypatch.setattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000, raising=False)
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **k: pytest.fail('unexpected child process'))
    monkeypatch.setattr(subprocess, 'run', run)
    monkeypatch.setattr(mumu_capture, '_trusted_component', trusted)
    monkeypatch.setattr(mumu_capture, '_process_start', process_start)
    monkeypatch.setattr(ocr_diagnostics, 'FailureDiagnostics',
                        lambda *args: SimpleNamespace(attach=lambda tasker: None))
    monkeypatch.setattr(animation_setting, 'ensure_animation_off',
                        lambda *a, **k: calls.append('animation') or 'already_off')
    monkeypatch.setattr(screen_display, 'discover_display', discover)
    return case


def stopped(case, reason):
    assert case.owned.run() == dict(outcome=reason, batch_complete=False)
    assert case.owned.request.username == case.owned.request.password == ''
    assert not case.replies
    if reason != 'stopped' or 'batch' not in case.calls:
        assert 'client' not in case.calls and 'controller' not in case.calls


@pytest.mark.parametrize('banner', [
    b'',
    b'* daemon not running; starting now at tcp:5037\r\n* daemon started successfully\r\n',
])
def test_missing_selected_transport_is_connected_once_before_animation_and_display(direct, banner):
    direct.replies = [(1, b'', banner + ABSENT[2]), CONNECTED, READY]
    stopped(direct, 'stopped')
    assert direct.commands == [STATE, CONNECT, STATE]
    assert direct.calls[:5] == ['identity', 'get-state', 'adb_connect', 'get-state', 'animation']
    assert direct.calls.index('animation') < direct.calls.index('display') < direct.calls.index('controller')
    assert direct.calls.count('controller') == direct.calls.count('authenticate') == 1
    assert direct.calls.count('identity') == 2


def test_connected_target_does_not_reconnect(direct):
    direct.replies = [READY]
    stopped(direct, 'stopped')
    assert direct.commands == [STATE]
    assert 'animation' in direct.calls and 'batch' in direct.calls


def test_legacy_daemon_banner_and_simultaneous_connect_still_require_device_readback(direct):
    banner = b'* daemon not running. starting it now on port 5037 *\r\n* daemon started successfully *\r\n'
    direct.replies = [(1, b'', banner + b'adb.exe: ' + ABSENT[2]), (0, b'already ' + CONNECTED[1], b''), READY]
    direct.owned.request.skip_join_animation_setup = True
    stopped(direct, 'stopped')
    assert direct.commands == [STATE, CONNECT, STATE]
    assert 'animation' not in direct.calls and 'batch' in direct.calls


@pytest.mark.parametrize('reply, reason', [
    ((0, b'offline\n', b''), FAILED),
    ((0, b'unauthorized\n', b''), FAILED),
    ((1, b'', b'error: device unauthorized\n'), FAILED),
    ((1, b'', b'error: device offline\n'), FAILED),
    ((1, b'', b"error: device '127.0.0.1:65531' not found\n"), FAILED),
    ((1, b'', b'error: no devices/emulators found\n'), FAILED),
    ((1, b'', b'error: device unauthorized\n' + ABSENT[2]), FAILED),
    ((1, b'device\n', ABSENT[2]), FAILED),
    ((0, b'device\n', b'error: device offline\n'), FAILED),
    ((0, b'', ABSENT[2]), FAILED),
    (OSError('synthetic process error'), FAILED),
    (subprocess.TimeoutExpired(STATE, 3), 'controller_connection_timeout'),
])
def test_unknown_or_failed_state_never_connects(direct, reply, reason):
    direct.replies = [reply]
    stopped(direct, reason)
    assert direct.commands == [STATE] and 'animation' not in direct.calls


@pytest.mark.parametrize('replies, reason', [
    ([(1, b'', b'connection refused')], FAILED),
    ([(0, b'failed to connect', b'')], FAILED),
    ([(0, b'connected to 127.0.0.1:65531', b'')], FAILED),
    ([subprocess.TimeoutExpired(CONNECT, 3)], 'controller_connection_timeout'),
    ([CONNECTED, (0, b'unauthorized\n', b'')], FAILED),
    ([CONNECTED, ABSENT], FAILED),
    ([CONNECTED, subprocess.TimeoutExpired(STATE, 3)], 'controller_connection_timeout'),
])
def test_connect_and_readback_must_both_succeed_without_retry(direct, replies, reason):
    direct.replies = [ABSENT, *replies]
    stopped(direct, reason)
    assert direct.commands == [STATE, CONNECT, STATE][:1 + len(replies)]
    assert 'animation' not in direct.calls


@pytest.mark.parametrize('defect', ['remote', 'wrong_path', 'wrong_index', 'duplicate', 'not_ready', 'package'])
def test_unverified_instance_never_runs_adb(direct, defect):
    request = direct.owned.request
    if defect == 'remote':
        request.connection['serial'] = '192.168.0.1:65530'
    elif defect == 'wrong_path':
        request.capture_extras['mumu']['path'] += 'other'
    elif defect == 'wrong_index':
        direct.inventory['0']['index'] = '1'
    elif defect == 'duplicate':
        direct.inventory['1'] = dict(direct.inventory['0'], index='1')
    elif defect == 'not_ready':
        direct.inventory['0']['is_android_started'] = False
    else:
        request.capture_extras['mumu']['app_package'] = 'other'
    stopped(direct, UNVERIFIED)
    assert not direct.commands and 'animation' not in direct.calls


@pytest.mark.parametrize('step', [1, 2, 3])
def test_user_stop_during_adb_is_honored_before_any_followup(direct, step):
    direct.replies = [ABSENT, CONNECTED, READY][:step]
    direct.after = lambda: direct.owned.stop.request() if not direct.replies else None
    stopped(direct, 'stopped')
    assert direct.commands == [STATE, CONNECT, STATE][:step] and 'animation' not in direct.calls


@pytest.mark.parametrize('step', [1, 2, 3])
def test_reused_pid_is_rejected_before_the_next_command_or_animation(direct, step):
    direct.replies = [ABSENT, CONNECTED, READY][:step]
    direct.after = lambda: setattr(direct, 'started', 222) if not direct.replies else None
    stopped(direct, UNVERIFIED)
    assert direct.commands == [STATE, CONNECT, STATE][:step] and 'animation' not in direct.calls


def test_stop_during_failed_manager_check_takes_priority_and_runs_no_adb(direct):
    direct.on_manager = direct.owned.stop.request
    direct.inventory.clear()
    stopped(direct, 'stopped')
    assert not direct.commands and direct.calls == ['identity']


def test_stop_during_timed_out_state_check_takes_priority_and_never_connects(direct):
    direct.replies = [subprocess.TimeoutExpired(STATE, 3)]
    direct.after = direct.owned.stop.request
    stopped(direct, 'stopped')
    assert direct.commands == [STATE] and 'animation' not in direct.calls


def test_unknown_display_after_cold_connect_still_stops_before_login(direct):
    direct.replies = [ABSENT, CONNECTED, READY]
    direct.display = BatchStopped('screen_display_focus_unknown')
    stopped(direct, 'capture_backend_display_unsupported')
    assert direct.commands == [STATE, CONNECT, STATE] and 'display' in direct.calls


def test_pending_ledger_blocks_even_the_preflight(direct, tmp_path):
    from pcr_maa.preset_execution import Journal
    direct.owned.request.keep_old_run = True
    journal = Journal(tmp_path / '.runtime/labyrinth-work/ledger')
    with journal.locked():
        journal.append(dict(state='in_flight', operation='enter', operation_id='synthetic-unknown'))
    stopped(direct, 'blocked_in_flight')
    assert not direct.commands and not direct.calls


@pytest.mark.parametrize('mode, backend', [('screen', 'emulator-extras'), ('protocol', 'raw-gzip')])
def test_other_modes_never_prepare_direct_adb(direct, monkeypatch, mode, backend):
    direct.owned.request.access_mode = mode
    direct.owned.request.capture_backend = backend
    # Stop before allocating resources or reaching a screen-mode controller.
    monkeypatch.setattr(direct.owned, '_progress',
                        lambda event: direct.owned.stop.request() if event['stage'] == 'local_cache' else None)
    stopped(direct, 'stopped')
    assert not direct.commands and 'identity' not in direct.calls
