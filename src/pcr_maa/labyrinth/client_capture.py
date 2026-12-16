"""Bind the protocol client's fresh display after Android confirms the launch."""
import os
from time import monotonic, sleep

from .. import capture_performance, native, player_log
from ..device import SERIAL, fixed_config
from .batch import BatchStopped
from . import screen_display


def capture_plan(connection, server, display, checkpoint, *, protocol):
    # Keep Android 14's default-display warnings out of the binary frame.
    base = ['{ADB}', '-s', '{ADB_SERIAL}', 'exec-out']
    options = {'command': {
        'ScreencapEncode': base + ['screencap -p 2>/dev/null'],
        'ScreencapRawWithGzip': base + ['screencap 2>/dev/null | gzip -1']}}
    binding = dict(basis='default_screen_only', logical=0, physical=None)
    if protocol and server == 'cn-bilibili' and connection.get('serial') == SERIAL:
        from ..mumu_capture import local_adb
        if local_adb(connection):
            binding['local_protocol_raw'] = True
    if display is None:
        return options, binding
    logical, physical = display
    binding.update(basis='foreground_game_display', logical=logical, physical=physical)
    if physical != '0':
        options = fixed_config(logical, physical, preset_list=True)
        if protocol:
            # Route only display-specific commands. Keep the SDK's original
            # transport and protocol commands for subsequent client launches.
            options = {'command': {key: options['command'][key] for key in
                                   ('Click', 'Swipe', 'ScreencapEncode', 'ScreencapRawWithGzip')}}
    if os.environ.get('PCR_MUMU_CAPTURE') == '1':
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


def connect(root, run_id, trace, connection, plan):
    from maa.define import MaaAdbScreencapMethodEnum as Cap

    options, binding = plan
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


def _connect(root, run_id, trace, connection, options, binding, mask):
    from maa.controller import AdbController
    from maa.define import MaaAdbInputMethodEnum as Input

    report = capture_performance.begin_capture_report(
        root, run_id, trace, options=options, serial=connection['serial'], display_binding=binding,
        requested=int(mask))
    controller = AdbController(connection['adb_path'], connection['serial'], mask, Input.AdbShell, config=options)
    if not controller.set_screenshot_target_short_side(720):
        raise BatchStopped('controller_configuration_failed')
    try:
        connected = native.wait_job(controller.post_connection(), seconds=30).succeeded
    except TimeoutError:
        raise BatchStopped('controller_connection_timeout') from None
    finally:
        method = (capture_performance.finish_capture_report(report) or {}).get('actual_backend')
        if binding.get('raw_provider') == 'MuMuExternalRenderer' and method == 'RawWithGzip':
            player_log.text('截图方式：MuMu 只读截图（RawWithGzip），输入仍使用 ADB。')
        elif method in ('Encode', 'RawWithGzip'):
            player_log.text(f'ADB 选用的截图方式：{method}。')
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

