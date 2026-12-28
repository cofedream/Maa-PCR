"""Bind the protocol client's fresh display after Android confirms the launch."""
import os
import subprocess
from time import monotonic, sleep

from .. import capture_backend, capture_performance, native, player_log
from ..device import SERIAL, fixed_config
from .batch import BatchStopped
from . import screen_display


def _identity(connection, extras, server, logical):
    from ..mumu_capture import capture_identity
    from .servers import get_server
    try:
        return capture_identity(connection, extras, get_server(server).package, logical)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        raise BatchStopped('capture_instance_unverified') from error


def prepare_direct_adb(request, checkpoint):
    """The animation and display probes run before Maa opens its first controller."""
    from ..mumu_capture import _process_start

    connection = request.connection
    adb, serial = connection['adb_path'], connection['serial']
    # Logical 0 is only a placeholder for checking the installation and unique
    # loopback instance. initial_plan still discovers and verifies the real display.
    try:
        *_, pid, started = _identity(connection, request.capture_extras, request.server, 0)
    finally:
        checkpoint()

    def check_process():
        checkpoint()
        try:
            if _process_start(pid) != started:
                raise BatchStopped('capture_instance_unverified')
        except (OSError, ValueError) as error:
            raise BatchStopped('capture_instance_unverified') from error

    def run(*args):
        check_process()
        try:
            result = subprocess.run([adb, *args], stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=3, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired:
            raise BatchStopped('controller_connection_timeout') from None
        except (OSError, subprocess.SubprocessError):
            raise BatchStopped('controller_connection_failed') from None
        finally:
            checkpoint()
        return result.returncode, result.stdout.strip(), result.stderr.strip().splitlines()

    def ready(*, allow_missing=False):
        status, output, errors = run('-s', serial, 'get-state')
        # A cold ADB daemon can announce its startup before the actual reply.
        if errors[:2] in ([b'* daemon not running; starting now at tcp:5037', b'* daemon started successfully'],
                          [b'* daemon not running. starting it now on port 5037 *', b'* daemon started successfully *']):
            errors = errors[2:]
        if status == 0 and output == b'device' and not errors:
            return True
        missing = f"device '{serial}' not found".encode('ascii')
        if (allow_missing and status == 1 and not output and len(errors) == 1
                and errors[0] in (b'error: ' + missing, b'adb.exe: ' + missing, b'adb: ' + missing,
                                  b'adb.exe: error: ' + missing, b'adb: error: ' + missing)):
            return False
        raise BatchStopped('controller_connection_failed')

    if not ready(allow_missing=True):
        status, output, errors = run('connect', serial)
        expected = f'connected to {serial}'.encode('ascii')
        if status or errors or output not in (expected, b'already ' + expected):
            raise BatchStopped('controller_connection_failed')
        ready()
    check_process()


def initial_plan(request, checkpoint):
    connection, server = request.connection, request.server
    protocol = request.access_mode == 'protocol'
    backend = getattr(request, 'capture_backend', capture_backend.DEFAULT)
    extras = getattr(request, 'capture_extras', None)
    direct = backend == 'emulator-extras'
    display = None
    if not protocol or direct or capture_backend.requires_default_display(backend):
        try:
            display = screen_display.discover_display(connection, server)
        except BatchStopped as error:
            if not protocol:
                player_log.text('未能核对游戏所在的屏幕。请将所选国服游戏切到前台后重新开始。')
                raise
            if str(error) != 'screen_display_game_not_foreground':
                raise BatchStopped('capture_backend_display_unsupported') from error
            player_log.text('所选截图方案：游戏当前未在前台，按黎明界流程稍后启动后再截图。')
        if display is not None:
            if display[0] and capture_backend.requires_default_display(backend):
                raise BatchStopped('capture_backend_display_unsupported')
            if not protocol:
                player_log.text(f'黎明界游戏画面已绑定：输入屏 {display[0]}，截图屏 {display[1]}。')
        checkpoint()
    if protocol and direct:
        # A protocol login first stops and relaunches the client. Do not let
        # Maa cache a display for a package that is absent or about to restart.
        _identity(connection, extras, server, display[0] if display else 0)
        checkpoint()
        player_log.text('已核对 MuMu 实例。协议交回游戏后再连接原生截图。')
        return capture_plan(connection, server, None, checkpoint, protocol=True)
    return capture_plan(connection, server, None if protocol else display, checkpoint,
                        protocol=protocol, backend=backend, extras=extras)


def capture_plan(connection, server, display, checkpoint, *, protocol,
                 backend=capture_backend.DEFAULT, extras=None):
    # Keep Android 14's default-display warnings out of the binary frame.
    base = ['{ADB}', '-s', '{ADB_SERIAL}', 'exec-out']
    options = {'command': {
        'ScreencapEncode': base + ['screencap -p 2>/dev/null'],
        'ScreencapRawWithGzip': base + ['screencap 2>/dev/null | gzip -1']}}
    binding = dict(basis='default_screen_only', logical=0, physical=None)
    if backend != capture_backend.DEFAULT:
        binding['backend'] = backend
        options = capture_backend.with_extras(options, backend, extras)
        if backend == 'emulator-extras':
            if display is None:
                raise BatchStopped('capture_backend_display_unsupported')
            binding.update(verify_mumu_display=True, server=server)
    elif protocol and server == 'cn-bilibili' and connection.get('serial') == SERIAL:
        from ..mumu_capture import local_adb
        if local_adb(connection):
            binding['local_protocol_raw'] = True
    if display is None:
        return options, binding
    logical, physical = display
    if logical and capture_backend.requires_default_display(backend):
        raise BatchStopped('capture_backend_display_unsupported')
    binding.update(basis='foreground_game_display', logical=logical, physical=physical)
    if physical != '0' or backend == 'emulator-extras':
        commands = fixed_config(logical, physical, preset_list=True)['command']
        if protocol:
            # The SDK's protocol commands remain available between launches.
            commands = {key: commands[key] for key in
                        ('Click', 'Swipe', 'ScreencapEncode', 'ScreencapRawWithGzip')}
        options['command'] = commands
    if backend in (capture_backend.DEFAULT, 'raw-gzip-only') and os.environ.get('PCR_MUMU_CAPTURE') == '1':
        from ..mumu_capture import prepare
        command = prepare(connection, server, logical, physical)
        checkpoint()
        current = (launched_display(connection, server, checkpoint) if protocol
                   else screen_display.discover_display(connection, server))
        if current != display:
            raise BatchStopped('screen_display_viewport_unknown')
        if command:
            options['command']['ScreencapRawWithGzip'] = command
            binding['raw_provider'] = 'MuMuExternalRenderer'
        else:
            player_log.text('MuMu 只读截图未通过预检，本次使用 ADB 截图。')
    return options, binding


def connect(root, run_id, trace, connection, plan, *, launch_checkpoint=None):
    from maa.define import MaaAdbScreencapMethodEnum as Cap

    options, binding = plan
    if binding.get('verify_mumu_display'):
        return _connect_direct(root, run_id, trace, connection, options, binding,
                               launch_checkpoint=launch_checkpoint)
    if 'backend' in binding:
        mask = capture_backend.screencap_mask(binding['backend'])
        controller, connected = _connect(root, run_id, trace, connection, options, binding, mask)
        if not connected:
            raise BatchStopped('controller_connection_failed')
        return controller
    if binding.get('local_protocol_raw'):
        controller, connected = _connect(root, run_id, trace, connection, options, binding, Cap.RawWithGzip)
        if connected:
            return controller
        if connected is not False:
            raise BatchStopped('controller_connection_failed')
        # Only a completed controller failure can fall back. No task, launch
        # or input is replayed. Never race a timed-out controller.
        control = native.RUN_CONTROL.get()
        if control is not None:
            control.checkpoint()
            if control():
                raise BatchStopped('stopped')
        binding = dict(binding)
        binding.pop('local_protocol_raw')
        if binding.pop('raw_provider', None) is not None:
            adb = fixed_config(binding['logical'], binding['physical'], preset_list=True)['command']
            options = {'command': {**options['command'], 'ScreencapRawWithGzip': adb['ScreencapRawWithGzip']}}
        player_log.text('首选截图连接失败，正在重新测试两种 ADB 截图方式。')
    controller, connected = _connect(root, run_id, trace, connection, options, binding, Cap.Encode | Cap.RawWithGzip)
    if not connected:
        raise BatchStopped('controller_connection_failed')
    return controller


def _connect_direct(root, run_id, trace, connection, options, binding, *, readonly=False,
                    launch_checkpoint=None):
    from .guarded_capture import CheckedCapture, DisplayWatch

    identity = _identity(connection, options['extras'], binding['server'], binding['logical'])
    try:
        watch = DisplayWatch(identity)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise BatchStopped('capture_instance_unverified') from error
    try:
        transport, connected = _connect(root, run_id, trace, connection, options, binding,
                                        capture_backend.screencap_mask('emulator-extras'), readonly=readonly)
        if not connected or not watch.matches():
            raise BatchStopped('capture_instance_unverified')
        def focused():
            return screen_display.discover_display(connection, binding['server']) == (
                binding['logical'], binding['physical'])

        # Display 0 is shared with the launcher. A matching display id alone
        # cannot prove the game is still in the foreground on this screen.
        controller = CheckedCapture(transport, watch, readonly=readonly,
                                    confirm_focus=focused if binding['logical'] == 0 else None)
        if not controller.set_screenshot_target_short_side(720):
            raise BatchStopped('controller_configuration_failed')
        if not native.wait_job(controller.post_connection(), seconds=10).succeeded:
            raise BatchStopped('controller_connection_failed')
        # A protocol launch may change activities during Maa's speed test.
        # Wait for focus only here, before binding. Runtime checks stay strict.
        if launch_checkpoint is None:
            ready = focused()
        else:
            ready = launched_display(connection, binding['server'], launch_checkpoint) == (
                binding['logical'], binding['physical'])
        if not ready:
            raise BatchStopped('screen_display_viewport_unknown')
        if not watch.matches():
            raise BatchStopped('capture_instance_unverified')
        return controller
    except BaseException:
        watch.close()
        raise


def _connect(root, run_id, trace, connection, options, binding, mask, *, readonly=False):
    from maa.controller import AdbController
    from maa.define import MaaAdbInputMethodEnum as Input

    inputs = Input.Null if readonly else Input.AdbShell
    report = capture_performance.begin_capture_report(
        root, run_id, trace, options=options, serial=connection['serial'], display_binding=binding,
        requested=int(mask), input_methods=int(inputs))
    controller = AdbController(connection['adb_path'], connection['serial'], mask, inputs, config=options)
    if not controller.set_screenshot_target_short_side(720):
        raise BatchStopped('controller_configuration_failed')
    try:
        connected = native.wait_job(controller.post_connection(), seconds=30).succeeded
    except TimeoutError:
        raise BatchStopped('controller_connection_timeout') from None
    finally:
        observed = capture_performance.finish_capture_report(report) or {}
        method = observed.get('actual_backend')
        if binding.get('raw_provider') == 'MuMuExternalRenderer' and method == 'RawWithGzip':
            player_log.text('截图方式：MuMu 只读截图（RawWithGzip），输入仍使用 ADB。')
        elif method:
            player_log.text(f'Maa 选用的截图方式：{method}。')
    if binding.get('verify_mumu_display') and (
            method != 'MuMuPlayerExtras' or observed.get('native_display_confirmed') is not True):
        raise BatchStopped('capture_instance_unverified')
    return controller, connected


def launched_display(connection, server, checkpoint):
    """Launcher, splash and main activity can change focus even during speed tests."""
    deadline = monotonic() + 5
    for attempt in range(21):
        checkpoint()
        try:
            display = screen_display.discover_display(connection, server)
        except BatchStopped as error:
            if (str(error) not in ('screen_display_focus_unknown', 'screen_display_activity_unknown')
                    or attempt == 20 or monotonic() + .25 > deadline):
                raise
            sleep(.25)
        else:
            checkpoint()
            if attempt:
                player_log.text(f'游戏窗口已就绪，启动期间复查前台 {attempt} 次。')
            return display
