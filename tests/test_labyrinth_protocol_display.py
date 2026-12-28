"""A client launch may replace the Android display. No network or emulator."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa import mumu_capture
from pcr_maa.labyrinth import client_capture, screen_display
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.owned_runtime import OwnedRuntime
from pcr_maa.labyrinth.timing import NativeTimings


SERVER = 'cn-bilibili'
CONNECTION = dict(adb_path='adb.exe', serial='127.0.0.1:5555')


class Sink:
    def __init__(self):
        self.live = {}
        self.running = self.stopping = False
        self.inited = True
        self.targets = []

    def add_sink(self, sink):
        key = len(self.live) + 1
        self.live[key] = sink
        return key

    def remove_sink(self, key):
        del self.live[key]

    add_context_sink = add_sink
    remove_context_sink = remove_sink

    def bind(self, resource, controller):
        assert resource is DATA
        self.targets.append(controller)
        return self.inited


DATA = object()


@pytest.fixture
def owner(monkeypatch, tmp_path):
    monkeypatch.setattr(mumu_capture, 'local_adb', lambda connection: connection is CONNECTION)
    monkeypatch.delenv('PCR_MUMU_CAPTURE', raising=False)
    instance = OwnedRuntime(NS(connection=CONNECTION, server=SERVER), lambda: False, lambda _: None, root=tmp_path)
    instance.tasker, instance.controller = Sink(), Sink()
    instance.native_timings = NativeTimings(instance.tasker, instance.controller, instance.timings)
    yield instance
    instance.native_timings.close()
    assert not instance.tasker.live and not instance.controller.live


@pytest.mark.parametrize('backend', ['raw-gzip', 'raw-gzip-only'])
@pytest.mark.parametrize('fast', [True, False, None])
def test_fresh_window_preserves_protocol_shell_and_requires_same_input_display(owner, monkeypatch, fast, backend):
    owner.request.capture_backend = backend
    display = [3, '778']
    plans = []
    monkeypatch.setattr(screen_display, 'discover_display', lambda *_: tuple(display))
    if fast is not None:
        monkeypatch.setenv('PCR_MUMU_CAPTURE', '1')
    def prepare(connection, server, logical, physical):
        assert fast is not None and [logical, physical] == display and server == SERVER
        return ['validated-reader', str(logical)] if fast else None
    monkeypatch.setattr(mumu_capture, 'prepare', prepare)
    monkeypatch.setattr(client_capture, 'connect', lambda *a, launch_checkpoint: plans.append(a[-1]) or Sink())
    initial = owner.controller
    for logical, physical in [(3, '778'), (3, '778'), (4, '789')]:
        display[:] = [logical, physical]
        owner._bind_launched_client(DATA)
        options, binding = plans[-1]
        commands = options['command']
        assert set(commands) == {'Click', 'Swipe', 'ScreencapEncode', 'ScreencapRawWithGzip'}
        assert ' -d ' + str(logical) + ' tap ' in commands['Click'][-1]
        assert ' -d ' + str(logical) + ' swipe ' in commands['Swipe'][-1]
        assert commands['ScreencapEncode'][-1].endswith(' -d ' + physical)
        if fast:
            assert commands['ScreencapRawWithGzip'] == ['validated-reader', str(logical)]
            assert binding['raw_provider'] == 'MuMuExternalRenderer'
        else:
            assert ' -d ' + physical + ' ' in commands['ScreencapRawWithGzip'][-1]
            assert 'raw_provider' not in binding
        assert owner.native_timings.controller is owner.controller
        assert len(owner.controller.live) == 1
    assert not initial.live and not owner.tasker.targets[0].live
    assert len(plans) == len(owner.tasker.targets) == 2
    assert owner.timings.stats['client_display_binding'][0] == 3


@pytest.mark.parametrize('failure', ['moved', 'stop', 'callback', 'bind', 'running', 'stopping'])
def test_rejects_bad_handoff_before_any_page_task(owner, monkeypatch, failure):
    old = owner.controller
    current = Sink()
    displays = iter([(4, '789'), (5, '790') if failure == 'moved' else (4, '789')])
    monkeypatch.setattr(screen_display, 'discover_display', lambda *_: next(displays))
    if failure == 'callback':
        current.add_sink = lambda _: None
    if failure in ('running','stopping'):
        setattr(owner.tasker, failure, True)
    if failure == 'bind':
        owner.tasker.inited = False
    def connect(*_, launch_checkpoint):
        if failure == 'stop':
            owner.stop = lambda: True
        return current
    monkeypatch.setattr(client_capture, 'connect', connect)
    with pytest.raises(BatchStopped):
        owner._bind_launched_client(DATA)
    assert owner.controller is old and owner.native_timings.controller is old and len(old.live) == 1
    assert current.live == {} and len(owner.tasker.targets) == int(failure == 'bind')
    if failure == 'bind':
        assert owner.tasker._failed_binding == (old, current)


def test_primary_display_and_other_servers_do_not_reconnect(owner, monkeypatch):
    monkeypatch.setattr(client_capture, 'connect', lambda *_: pytest.fail('unexpected reconnect'))
    monkeypatch.setattr(screen_display, 'discover_display', lambda *_: (0, '0'))
    owner._bind_launched_client(DATA)
    monkeypatch.setattr(screen_display, 'discover_display', lambda *_: pytest.fail('not MuMu Bilibili'))
    owner.request.server = 'cn-4399'
    owner._bind_launched_client(DATA)
    owner.request.server = SERVER
    owner.request.connection = {}
    owner._bind_launched_client(DATA)
    assert not owner.tasker.targets


def test_cold_focus_may_settle_but_viewport_conflicts_stop(monkeypatch):
    errors = iter(['screen_display_activity_unknown', 'screen_display_focus_unknown', None,
                   'screen_display_viewport_unknown'])
    def discover(*_):
        if reason := next(errors):
            raise BatchStopped(reason)
        return (4,'789')
    monkeypatch.setattr(screen_display, 'discover_display', discover)
    waits = []
    monkeypatch.setattr(client_capture, 'sleep', waits.append)
    assert client_capture.launched_display(CONNECTION, SERVER, lambda: None) == (4, '789')
    with pytest.raises(BatchStopped, match='viewport_unknown'):
        client_capture.launched_display(CONNECTION, SERVER, lambda: None)
    assert waits == [.25, .25]


@pytest.mark.parametrize('fast', [False, True])
@pytest.mark.parametrize('outcome', ['returns', 'changed', 'viewport', 'stop', 'lost'])
def test_launch_focus_can_settle_after_connection_without_relaunch(owner, monkeypatch, fast, outcome):
    old = owner.controller
    slot = (6, '779')
    prepared, connected, waits = [], [], []
    if fast:
        monkeypatch.setenv('PCR_MUMU_CAPTURE', '1')
    def prepare(*args):
        prepared.append(1)
        return ['validated-reader', '6']
    def connect(*args, launch_checkpoint):
        connected.append(1)
        return Sink()
    def discover(*args):
        if not connected:
            return slot
        if outcome == 'viewport':
            raise BatchStopped('screen_display_viewport_unknown')
        if outcome == 'lost' or len(waits) < 5:
            raise BatchStopped('screen_display_focus_unknown')
        return (7, '780') if outcome == 'changed' else slot
    def pause(delay):
        waits.append(delay)
        if outcome == 'stop':
            owner.stop = lambda: True
    monkeypatch.setattr(mumu_capture, 'prepare', prepare)
    monkeypatch.setattr(client_capture, 'connect', connect)
    monkeypatch.setattr(client_capture, 'sleep', pause)
    monkeypatch.setattr(screen_display, 'discover_display', discover)
    if outcome == 'returns':
        owner._bind_launched_client(DATA)
        assert len(waits) == 5 and len(owner.tasker.targets) == 1 and owner.controller is not old
    else:
        reason = {'changed':'viewport_unknown', 'viewport':'viewport_unknown',
                  'stop':'stopped', 'lost':'focus_unknown'}[outcome]
        with pytest.raises(BatchStopped, match=reason):
            owner._bind_launched_client(DATA)
        assert not owner.tasker.targets and owner.controller is old
        if outcome == 'viewport':
            assert not waits
        if outcome == 'stop':
            assert len(waits) == 1
    assert connected == [1] and len(prepared) == int(fast) and sum(waits) <= 5


def test_mumu_precheck_retries_only_protocol_focus_and_never_switches_screen(monkeypatch):
    monkeypatch.setenv('PCR_MUMU_CAPTURE', '1')
    monkeypatch.setattr(mumu_capture, 'prepare', lambda *_: ['validated-reader', '6'])
    waits = []
    monkeypatch.setattr(client_capture, 'sleep', waits.append)
    def focus(*_):
        if len(waits) == 0:
            raise BatchStopped('screen_display_activity_unknown')
        return (6, '779')
    monkeypatch.setattr(screen_display, 'discover_display', focus)
    with pytest.raises(BatchStopped, match='activity_unknown'):
        client_capture.capture_plan(CONNECTION, SERVER, (6, '779'), lambda: None, protocol=False)
    assert not waits
    _, binding = client_capture.capture_plan(CONNECTION, SERVER, (6, '779'), lambda: None, protocol=True)
    assert binding['logical'] == 6 and waits == [.25]


@pytest.mark.parametrize('outcome', ['returns', 'changed', 'viewport', 'stop', 'lost', 'watch_lost'])
def test_direct_connection_waits_for_launch_focus_before_binding(owner, monkeypatch, outcome):
    """The splash screen can drop focus while Maa is benchmarking MuMu."""
    from pcr_maa import native
    from pcr_maa.labyrinth import guarded_capture

    owner.request.capture_backend = 'emulator-extras'
    owner.request.capture_extras = {'mumu': {'index': 2, 'app_package': 'com.bilibili.priconne'}}
    initial = owner.controller
    display = (12, '781')
    waits, opened, closed = [], [], []

    def discover(*_):
        if not opened:
            return display
        if outcome == 'viewport':
            raise BatchStopped('screen_display_viewport_unknown')
        if outcome == 'lost' or len(waits) < 3:
            raise BatchStopped('screen_display_focus_unknown')
        return (13, '782') if outcome == 'changed' else display

    def pause(seconds):
        waits.append(seconds)
        if outcome == 'stop':
            owner.stop = lambda: True

    def open_transport(*args, **kwargs):
        opened.append(1)
        return Sink(), True

    class Controller(Sink):
        def __init__(self, transport, watch, **kwargs):
            super().__init__()
            self.close = watch.close

        def set_screenshot_target_short_side(self, size):
            return size == 720

        def post_connection(self):
            return NS(succeeded=True)

    watch = NS(close=lambda: closed.append(1),
               matches=lambda: outcome != 'watch_lost' or len(waits) < 3)
    monkeypatch.setattr(guarded_capture, 'DisplayWatch', lambda _: watch)
    monkeypatch.setattr(guarded_capture, 'CheckedCapture', Controller)
    monkeypatch.setattr(native, 'wait_job', lambda job, **_: job)
    monkeypatch.setattr(client_capture, '_identity', lambda *_: object())
    monkeypatch.setattr(client_capture, '_connect', open_transport)
    monkeypatch.setattr(client_capture, 'sleep', pause)
    monkeypatch.setattr(screen_display, 'discover_display', discover)
    if outcome == 'returns':
        owner._bind_launched_client(DATA)
        assert len(waits) == 3 and len(owner.tasker.targets) == 1
        assert owner.controller is not initial and not closed
        owner._before_client_restart(DATA)
    else:
        reason = {'changed': 'viewport_unknown', 'viewport': 'viewport_unknown',
                  'stop': 'stopped', 'lost': 'focus_unknown', 'watch_lost': 'instance_unverified'}
        with pytest.raises(BatchStopped, match=reason[outcome]):
            owner._bind_launched_client(DATA)
        assert not owner.tasker.targets and owner.controller is initial
        if outcome == 'viewport':
            assert not waits
        if outcome == 'stop':
            assert waits == [.25]
    assert opened == closed == [1] and sum(waits) <= 5


def test_direct_restart_returns_to_adb_then_binds_new_instance_screen(owner, monkeypatch):
    owner.request.capture_backend = 'emulator-extras'
    owner.request.capture_extras = {'mumu': {'index': 2, 'app_package': 'com.bilibili.priconne'}}
    initial, closed = owner.controller, []
    display = (7, '771')
    def connect(*args, launch_checkpoint):
        assert launch_checkpoint == owner._checkpoint
        assert args[-1][1]['logical'] == display[0] and args[-1][1]['verify_mumu_display']
        item = Sink()
        item.close = lambda: closed.append(item)
        return item
    monkeypatch.setattr(screen_display, 'discover_display', lambda *_: display)
    monkeypatch.setattr(client_capture, 'connect', connect)
    for logical in (7, 7, 8, 0):
        display = (logical, str(770 + logical))
        owner._bind_launched_client(DATA)
        current = owner.controller
        assert current is not initial and owner.native_timings.controller is current
        assert owner._startup_controller is initial and not initial.live
        owner._before_client_restart(DATA)
        owner._before_client_restart(DATA)
        assert owner.controller is owner.native_timings.controller is initial
        assert not current.live and initial.live and closed[-1] is current
    assert len(closed) == 4 and len(owner.tasker.targets) == 8
