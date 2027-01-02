"""Client start: the resolved component, and the refusal that still ACKs."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa import native, recognition_metadata
from pcr_maa.labyrinth import app_version
from pcr_maa.labyrinth.batch import Batch, BatchStopped
from pcr_maa.labyrinth.game_port import MaaGamePort
from pcr_maa.labyrinth.game_session import MaaGameSession
from pcr_maa.labyrinth.snapshots import OpeningSnapshot
from pcr_maa.preset_execution import Journal
from test_labyrinth_restart_policy import Port, request as sample_request

PACKAGE = 'com.bilibili.priconne'
COMPONENT = PACKAGE + '/com.bilibili.permission.PermissionActivity'
BRIEF = ('priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false\n'
         + COMPONENT + '\n')
STARTED = ('Starting: Intent { cmp=' + COMPONENT + ' }\nStatus: ok\n'
           'LaunchState: COLD\nActivity: ' + COMPONENT + '\nTotalTime: 464\n'
           'WaitTime: 466\nComplete\n')
# The same component, run after it was uninstalled or renamed: adb still exits 0.
REFUSED = ('Starting: Intent { cmp=' + COMPONENT + ' }\nError type 3\n'
           'Error: Activity class {' + COMPONENT + '} does not exist.\n')
STOP_NODE = 'LabyGamePortStopClientOnce'
START_NODE = 'LabyGamePortStartClientOnce'
RECOVERY_NODE = 'LabyGameSessionRecoveryObserved'
LAUNCH_COMMAND = ('am start -W -a android.intent.action.MAIN -c android.intent.category.LAUNCHER '
                  '-f 0x10200000 -n ' + COMPONENT)
RESOLVE_COMMAND = ('cmd package resolve-activity --brief -a android.intent.action.MAIN '
                   '-c android.intent.category.LAUNCHER -p ' + PACKAGE)
DESKTOP_RETURN = STARTED.replace('Activity: ' + COMPONENT, 'Activity: com.android.launcher3/.Launcher')


def drive(monkeypatch, tmp_path, *, brief=BRIEF, output=STARTED):
    journal = Journal(tmp_path / 'ledger')
    binding = Port.binding
    port = Port(169)
    port.binding = binding
    batch = Batch(sample_request().settings, port, journal, binding)
    snapshot = OpeningSnapshot(binding.account_id, 169, 1, 1, ())
    nodes, calls = {}, []
    tasker = NS(stopping=False, controller=NS(),
        resource=NS(override_pipeline=lambda value: nodes.update(value) or True))
    shell = app_version.controller_shell
    monkeypatch.setattr(app_version, 'controller_shell',
        lambda controller, command, **kwargs: brief
            if command.startswith('cmd package resolve-activity')
            else shell(controller, command, **kwargs))

    def run(_, node, **kwargs):
        calls.append(node)
        if node == STOP_NODE:
            return dict(tasker_inited=True, task_id=1, native_ok=True, nodes=[dict(
                name=node, completed=True, action=dict(name=node, success=True,
                    raw=dict(package=PACKAGE)))])
        return dict(tasker_inited=True, task_id=2, native_ok=True, nodes=[dict(
            name=node, completed=True, action=dict(name=node, success=True,
                raw=dict(cmd=nodes[START_NODE]['cmd'], shell_timeout=20000,
                         success=True, output=output)))])

    monkeypatch.setattr(native, 'run', run)
    game = MaaGamePort(tasker, port.stamp)
    game._active_creation_oid = 'c' * 32
    game.session = NS(_entry=lambda batch, recovery, protocol_start: ('title', {'native': 1}))
    return game, batch, journal, nodes, calls, snapshot


def test_non_direct_display_switch_occurs_only_after_durable_start_before_title(monkeypatch, tmp_path):
    game, batch, journal, _, calls, snapshot = drive(monkeypatch, tmp_path)
    def bind_display():
        last = journal.last_event()
        assert last['state'] == 'settled' and last['operation'] == 'client_start_after_protocol'
        calls.append('bind')
        raise BatchStopped('screen_display_viewport_unknown')
    game.on_client_started = bind_display
    game.session._entry = lambda *a, **kw: pytest.fail('unbound title read')
    with journal.locked():
        with pytest.raises(BatchStopped, match='viewport_unknown'):
            game._restart_client(batch, snapshot)
        with pytest.raises(BatchStopped, match='already_attempted'):
            game._restart_client(batch, snapshot)
    assert calls == [STOP_NODE, START_NODE, 'bind']


def test_direct_display_switch_occurs_only_after_confirmed_page(monkeypatch, tmp_path):
    game, batch, journal, _, calls, snapshot = drive(monkeypatch, tmp_path)
    game.defer_client_start = True
    observed = []

    def entry(*args, **kwargs):
        assert kwargs == {'recovery': True, 'protocol_start': True}
        last = journal.last_event()
        assert last['state'] == 'settled' and last['operation'] == 'client_start_after_protocol'
        observed.append('page')
        return ('title', {'native': 1})

    game.session = NS(_entry=entry)

    def bind_display():
        assert observed == ['page']
        calls.append('bind')
    game.on_client_started = bind_display
    with journal.locked():
        result = game._restart_client(batch, snapshot)
    assert result['session_page'] == 'title'
    assert calls == [STOP_NODE, START_NODE, 'bind']


def test_direct_display_switch_is_not_attempted_before_a_game_page(monkeypatch, tmp_path):
    game, batch, journal, _, calls, snapshot = drive(monkeypatch, tmp_path)
    game.defer_client_start = True
    game.session = NS(_entry=lambda *a, **kw: ('unknown', {'native': 1}))
    bound = []
    game.on_client_started = lambda: bound.append('bind')
    with journal.locked():
        with pytest.raises(BatchStopped, match='^game_port_restart_unknown$'):
            game._restart_client(batch, snapshot)
        with pytest.raises(BatchStopped, match='already_attempted'):
            game._restart_client(batch, snapshot)
    assert calls == [STOP_NODE, START_NODE] and not bound


def test_start_launches_the_resolved_component_instead_of_monkey(monkeypatch, tmp_path):
    game, batch, journal, nodes, calls, snapshot = drive(monkeypatch, tmp_path)
    resolved = []
    def shell(controller, command, **kwargs):
        resolved.append(command)
        return BRIEF
    monkeypatch.setattr(app_version, 'controller_shell', shell)
    with journal.locked():
        result = game._restart_client(batch, snapshot)
    # Maa's default StartApp runs `monkey -p`, absent on recent emulator images.
    assert resolved == [RESOLVE_COMMAND]
    assert nodes[START_NODE]['action'] == 'Shell'
    assert nodes[START_NODE]['cmd'] == LAUNCH_COMMAND
    assert nodes[START_NODE]['pre_delay'] == 250
    assert 'package' not in nodes[START_NODE]
    assert nodes[STOP_NODE]['action'] == 'StopApp'
    assert calls == [STOP_NODE, START_NODE]
    assert result['component'] == COMPONENT
    assert result['client_ready_verified'] is True
    # The ledger names the component that was actually started.
    settled = [event for event in journal.events() if event['state'] == 'settled']
    assert [event['operation'] for event in settled] == [
        'client_stop_after_protocol', 'client_start_after_protocol']
    assert all(event['component'] == COMPONENT for event in settled)


def test_a_refused_launch_stops_with_its_intent_unsettled(monkeypatch, tmp_path):
    game, batch, journal, nodes, calls, snapshot = drive(monkeypatch, tmp_path, output=REFUSED)
    with journal.locked():
        with pytest.raises(BatchStopped, match='^game_port_restart_input_unknown$'):
            game._restart_client(batch, snapshot)
    # am ACKed the refusal: only the printed error keeps it from being evidence.
    assert calls == [STOP_NODE, START_NODE]
    assert journal.events()[-1]['operation'] == 'client_start_after_protocol'
    assert journal.events()[-1]['state'] == 'in_flight'


def test_an_unresolvable_launcher_stops_before_any_input(monkeypatch, tmp_path):
    game, batch, journal, nodes, calls, snapshot = drive(monkeypatch, tmp_path,
        brief='No activity found\n')
    with journal.locked():
        with pytest.raises(BatchStopped, match='^game_port_launch_component_unknown$'):
            game._restart_client(batch, snapshot)
    assert calls == [] and nodes == {} and journal.events() == []


@pytest.mark.parametrize('native_timeout', [False, True], ids=['completed-miss', 'host-deadline'])
def test_desktop_return_stops_at_readback_without_repeating_launch(monkeypatch, tmp_path, native_timeout):
    game, batch, journal, nodes, calls, snapshot = drive(monkeypatch, tmp_path, output=DESKTOP_RETURN)
    game.session = MaaGameSession(game.tasker, game.stamp)
    run_launch = native.run

    def run(tasker, node, **kwargs):
        if node != RECOVERY_NODE:
            return run_launch(tasker, node, **kwargs)
        calls.append(node)
        if native_timeout:
            raise RuntimeError('Native task exceeded 90 seconds or inspection deadline')
        return dict(tasker_inited=True, task_id=3, native_ok=False, nodes=[])

    monkeypatch.setattr(native, 'run', run)
    with journal.locked(), pytest.raises(BatchStopped, match='^game_session_readback_unknown$'):
        game._restart_client(batch, snapshot)
    assert calls == [STOP_NODE, START_NODE, RECOVERY_NODE]
    last = journal.events()[-1]
    assert last['operation'] == 'client_start_after_protocol' and last['state'] == 'settled'
    assert last['result']['client_ready_verified'] is False


@pytest.fixture(params=[(), ('5.13.0', '5.16.1')], ids=['missing', 'conflicting'])
def restart_with_sdk(monkeypatch, tmp_path, request):
    import numpy as np
    from pcr_maa.replay import SavedImages

    class Controller(SavedImages):
        def stop_app(self, package):
            calls.append(('stop', package))
            return package == PACKAGE

        def shell(self, command, timeout):
            if command.startswith('cmd package resolve-activity'):
                return BRIEF
            calls.append(('start', command))
            return STARTED if command == LAUNCH_COMMAND else None

    monkeypatch.setattr(recognition_metadata, 'distributions',
        lambda *, name: [NS(version=version) for version in request.param])
    recognition_metadata._api.cache_clear()
    calls = []
    journal = Journal(tmp_path / 'ledger')
    port = Port(169)
    batch = Batch(sample_request().settings, port, journal, port.binding)
    snapshot = OpeningSnapshot(port.binding.account_id, 169, 1, 1, ())
    controller = Controller([[np.zeros((720, 1280, 3), dtype=np.uint8)]])
    tasker = native.bind(native.load_resource(cpu_only=True), controller)
    game = MaaGamePort(tasker, port.stamp)
    game._active_creation_oid = 'c' * 32
    game.session = NS(_entry=lambda batch, recovery, protocol_start: ('title', {'native': 1}))
    try:
        yield game, batch, journal, snapshot, calls
    finally:
        recognition_metadata._api.cache_clear()
        assert native.stop_tasker(tasker)['idle']


def test_restart_reads_real_sdk_receipts_with_unusable_package_metadata(restart_with_sdk):
    game, batch, journal, snapshot, calls = restart_with_sdk
    with journal.locked():
        result = game._restart_client(batch, snapshot)
    assert calls == [('stop', PACKAGE), ('start', LAUNCH_COMMAND)]
    assert result['client_ready_verified'] is True
    assert [event['operation'] for event in journal.events() if event['state'] == 'settled'] == [
        'client_stop_after_protocol', 'client_start_after_protocol']


def test_restart_does_not_start_when_sdk_stop_action_receipt_is_missing(restart_with_sdk, monkeypatch):
    game, batch, journal, snapshot, calls = restart_with_sdk
    monkeypatch.setattr(type(game.tasker), 'get_action_detail', lambda tasker, action_id: None)
    with journal.locked():
        with pytest.raises(BatchStopped, match='^game_port_restart_input_unknown$'):
            game._restart_client(batch, snapshot)
    assert calls == [('stop', PACKAGE)]
    assert journal.events()[-1]['operation'] == 'client_stop_after_protocol'
    assert journal.events()[-1]['state'] == 'in_flight'


def _miss(task):
    return dict(tasker_inited=True, task_id=task, native_ok=False, nodes=[],
        native_evidence=dict(source='native_task_events', task_id=task, started=True, finished=True,
                             complete=True, recognition_failed=True, action_started=False))


@pytest.mark.parametrize('ready_at', [22, 42, None])
def test_protocol_cold_launch_waits_without_relaunch(monkeypatch, tmp_path, ready_at):
    import numpy as np
    import cv2
    from pcr_maa import player_log
    game, batch, journal, nodes, calls, snapshot = drive(monkeypatch, tmp_path)
    game.session = MaaGameSession(game.tasker, game.stamp)
    launch = native.run
    clock = [0]
    rows = []
    player_log.configure(tmp_path, 'a'*32, 'labyrinth', rows.append)
    monkeypatch.setattr(native, 'active_now', lambda: clock[0])

    def run(tasker, node, **kwargs):
        if node != RECOVERY_NODE:
            return launch(tasker, node, **kwargs)
        calls.append(node)
        assert native.RUN_DEADLINE.get() == 60
        assert nodes[node]['action'] == 'DoNothing'
        assert nodes[node]['timeout'] == 10000
        clock[0] += 10
        if ready_at is not None and clock[0] >= ready_at:
            clock[0] = ready_at
            return dict(tasker_inited=True, task_id=100, native_ok=True, nodes=[dict(
                name=node, completed=True, recognition=[
                    dict(algorithm='And', name='LabyDateChangedObserved', box=None),
                    dict(algorithm='And', name='LabyClientTitleObserved', box=[1,2,3,4])])])
        if clock[0] >= 60:
            raise RuntimeError('Native task exceeded 90 seconds or inspection deadline')
        tasker.controller.cached_image = np.full((720,1280,3), clock[0], np.uint8)
        return _miss(clock[0])

    monkeypatch.setattr(native, 'run', run)
    try:
        with journal.locked():
            if ready_at is not None:
                assert game._restart_client(batch, snapshot)['session_page'] == 'title'
            else:
                with pytest.raises(BatchStopped, match='^game_session_readback_unknown$'):
                    game._restart_client(batch, snapshot)
                player_log.capture(game.tasker, 'stopped')
        player_log.flush()
    finally:
        player_log.close()
    assert calls[:2] == [STOP_NODE, START_NODE]
    assert set(calls[2:]) == {RECOVERY_NODE}
    assert clock[0] == (ready_at or 60)
    pictures = [row for row in rows if row['event']=='image']
    expected = [] if ready_at==22 else [10,20,30,40] if ready_at==42 else [10,20,30,40,50]
    assert [row['task_id'] for row in pictures] == expected
    for row in pictures:
        assert row['role']=='reference' and row['at_ms']>0
        path = tmp_path / '.runtime/player-logs/labyrinth' / ('a'*32) / row['name']
        frame = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        assert frame.shape[1] < 1280 and np.all(frame==row['task_id'])


@pytest.mark.parametrize('ready_at', [22, None])
def test_protocol_cold_launch_continues_past_incomplete_readback(monkeypatch, tmp_path, ready_at):
    from pcr_maa import player_log
    game, batch, journal, nodes, calls, snapshot = drive(monkeypatch, tmp_path)
    game.session = MaaGameSession(game.tasker, game.stamp)
    launch = native.run
    clock = [0]
    rows = []
    player_log.configure(tmp_path, 'c'*32, 'labyrinth', rows.append)
    monkeypatch.setattr(native, 'active_now', lambda: clock[0])

    def run(tasker, node, **kwargs):
        if node != RECOVERY_NODE:
            return launch(tasker, node, **kwargs)
        calls.append(node)
        assert native.RUN_DEADLINE.get() == 60
        clock[0] += 10
        if ready_at is not None and clock[0] >= ready_at:
            clock[0] = ready_at
            return dict(tasker_inited=True, task_id=100, native_ok=True, nodes=[dict(
                name=node, completed=True, recognition=[
                    dict(algorithm='And', name='LabyDateChangedObserved', box=None),
                    dict(algorithm='And', name='LabyClientTitleObserved', box=[1,2,3,4])])])
        if clock[0] >= 60:
            raise RuntimeError('Native task exceeded 90 seconds or inspection deadline')
        damaged = _miss(clock[0])
        damaged['native_evidence']['complete'] = False
        return damaged

    monkeypatch.setattr(native, 'run', run)
    try:
        with journal.locked():
            if ready_at is not None:
                assert game._restart_client(batch, snapshot)['session_page'] == 'title'
            else:
                with pytest.raises(BatchStopped, match='^game_session_readback_unknown$'):
                    game._restart_client(batch, snapshot)
        player_log.flush()
    finally:
        player_log.close()
    assert calls[:2] == [STOP_NODE, START_NODE]
    assert calls[2:].count(RECOVERY_NODE) == (3 if ready_at == 22 else 6)
    assert clock[0] == (ready_at or 60)
    assert not any(row.get('event') == 'image' for row in rows)


@pytest.mark.parametrize('server, protocol_start, outer, expected', [
    ('cn-bilibili', False, 180, 30),
    ('cn-bilibili', True, 17, 17),
    ('cn-mumu', True, 180, 60),
    ('cn-vivo', True, 180, 120),
    ('cn-aligames', True, 38, 38),
])
def test_launch_deadlines_stay_scoped(monkeypatch, server, protocol_start, outer, expected):
    session = MaaGameSession(NS(stopping=False), lambda **k: k, server=server)
    batch = NS(checkpoint=lambda: None)
    clock = [10]
    monkeypatch.setattr(native, 'active_now', lambda: clock[0])
    seen = []

    def observe(_, node, **kwargs):
        seen.append((node, native.RUN_DEADLINE.get()-10))
        if session.server.channel:
            assert kwargs['seconds'] == expected
        damaged = _miss(7)
        damaged['native_evidence']['complete'] = False
        if not session.server.channel and protocol_start:
            # 不完整的只读回执会在启动预算内重试；让预算在此依次调用后到期。
            clock[0] = 10 + expected
        return damaged

    monkeypatch.setattr(native, 'run', observe)
    monkeypatch.setattr(session, '_channel_observe', observe)
    with native.bounded(outer):
        with pytest.raises(BatchStopped, match='^game_session_readback_unknown$'):
            session._entry(batch, recovery=True, protocol_start=protocol_start)
        assert native.RUN_DEADLINE.get() == 10 + outer
    assert seen == [(RECOVERY_NODE, expected)]


def test_launch_cache_unavailable_does_not_export_stale_screen(tmp_path):
    from pcr_maa import player_log
    import numpy as np
    rows = []
    player_log.configure(tmp_path, 'b'*32, 'labyrinth', rows.append)
    try:
        player_log.observe(dict(task_id=1, native_ok=True, nodes=[dict(name=START_NODE)]), START_NODE)
        samples = player_log.ClientStartupFrames(0, 60)
        samples.sample(NS(controller=NS()), 2, 12)
        samples.finish(False, 60)
        # Teardown may see a login screen unrelated to the last completed read.
        player_log.capture(NS(controller=NS(cached_image=np.zeros((720,1280,3),np.uint8))), 'stopped')
        player_log.flush()
    finally:
        player_log.close()
    assert not any(row['event']=='image' for row in rows)
    assert not list(tmp_path.rglob('*.png'))
