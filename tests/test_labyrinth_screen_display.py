import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_display import discover_display, parse_display


PACKAGE = 'com.bilibili.priconne'
PHYSICAL = '4619827767814508545'
GAME = 'ActivityRecord{game1 u0 com.bilibili.priconne/.MainActivity t123}'
ACTIVITIES = f"""Display #2 (activities from top to bottom):
    topResumedActivity={GAME}
Display #0 (activities from top to bottom):
    topResumedActivity=ActivityRecord{{home u0 app.launcher/.Launcher t2}}
ActivityTaskSupervisor state:
"""
VIEWPORT = f'Viewport EXTERNAL: displayId=2, uniqueId=local:{PHYSICAL}, port=1, isActive=[1]'
INPUT = f"""    Viewport INTERNAL: displayId=0, uniqueId=local:4619827820427265280, port=0, isActive=[1]
    {VIEWPORT}
    {VIEWPORT}
  FocusedDisplayId: 2
  FocusedApplications:
    displayId=2, name='{GAME}', dispatchingTimeout=25000ms
    displayId=0, name='ActivityRecord{{home u0 app.launcher/.Launcher t2}}', dispatchingTimeout=25000ms
  FocusedWindows:
    displayId=2, name='window com.bilibili.priconne/com.bilibili.priconne.MainActivity'
  FocusRequests:
    displayId=0, name='old window' result='OK'
"""

VOID_ACTIVITIES = """Display #0 (activities from top to bottom):
    topResumedActivity=ActivityRecord{home u0 app.launcher/.Launcher t2}
ActivityTaskSupervisor state:
"""


def test_game_has_own_display_and_duplicated_consistent_viewport():
    assert parse_display(ACTIVITIES, INPUT, PACKAGE) == (2, PHYSICAL)


@pytest.mark.parametrize('old,new', [
    ('FocusedDisplayId: 2', 'FocusedDisplayId: 0'),
    ('window com.bilibili.priconne/', 'window app.launcher/'),
    ('window com.bilibili.priconne/com.bilibili.priconne.MainActivity', 'window com.bilibili.priconne/.Login'),
    ("name='ActivityRecord{game1", "name='ActivityRecord{old"),
    ('port=1, isActive=[1]', 'port=1, isActive=[0]'),
    ('4619827820427265280', PHYSICAL),
    (PHYSICAL, '18446744073709551616'),
])
def test_focus_or_viewport_mismatch_does_not_select_launcher(old, new):
    with pytest.raises(BatchStopped):
        parse_display(ACTIVITIES, INPUT.replace(old, new), PACKAGE)


def test_channel_identity_and_duplicate_activities_are_rejected():
    with pytest.raises(BatchStopped):
        parse_display(ACTIVITIES, INPUT, PACKAGE + '.mi')
    with pytest.raises(BatchStopped, match='^screen_display_activity_unknown$'):
        parse_display(ACTIVITIES.replace('app.launcher/.Launcher', PACKAGE + '/.MainActivity'), INPUT, PACKAGE)


def test_only_other_packages_resumed_confirms_game_is_not_foreground():
    with pytest.raises(BatchStopped, match='^screen_display_game_not_foreground$'):
        parse_display(VOID_ACTIVITIES, INPUT, PACKAGE)


def test_background_game_activity_is_not_confirmed_as_not_started():
    background = VOID_ACTIVITIES.replace('ActivityTaskSupervisor state:',
        '    ActivityRecord{game1 u0 com.bilibili.priconne/.MainActivity t123}\n'
        'ActivityTaskSupervisor state:')
    with pytest.raises(BatchStopped, match='^screen_display_activity_unknown$'):
        parse_display(background, INPUT, PACKAGE)


@pytest.mark.parametrize('activity', ['', 'dumpsys: unavailable\n', VOID_ACTIVITIES.replace(
    'topResumedActivity=ActivityRecord{home u0 app.launcher/.Launcher t2}', 'topResumedActivity=null')])
def test_unparseable_or_empty_activity_dump_is_not_confirmed_absence(activity):
    with pytest.raises(BatchStopped, match='^screen_display_activity_unknown$'):
        parse_display(activity, INPUT, PACKAGE)


def test_discovery_read_failure_is_not_confirmed_absence(monkeypatch):
    from subprocess import TimeoutExpired
    def timeout(*args, **options):
        raise TimeoutExpired('dumpsys', 5)
    monkeypatch.setattr('pcr_maa.labyrinth.screen_display.subprocess.run', timeout)
    with pytest.raises(BatchStopped, match='^screen_display_read_failed$'):
        discover_display({'adb_path': 'selected-adb', 'serial': 'device'}, 'cn-bilibili')


def test_discovery_uses_selected_transport_for_both_readbacks(monkeypatch):
    from subprocess import CompletedProcess, DEVNULL
    calls = []

    def run(args, **options):
        calls.append(args)
        assert options['timeout'] > 0
        assert options['stdin'] == DEVNULL
        assert options['check']
        output = ACTIVITIES + '__PCR_INPUT__\r\n' + INPUT
        return CompletedProcess(args, 0, output.encode(), b'')

    monkeypatch.setattr('pcr_maa.labyrinth.screen_display.subprocess.run', run)
    assert discover_display({'adb_path': 'selected-adb', 'serial': 'device'}, 'cn-bilibili') == (2, PHYSICAL)
    assert calls == [['selected-adb', '-s', 'device', 'shell',
                      'dumpsys activity activities && echo __PCR_INPUT__ && dumpsys input']]


@pytest.mark.parametrize('stdout, stderr', [
    (ACTIVITIES + INPUT, b''),
    (ACTIVITIES + '__PCR_INPUT__\n' + INPUT, b'dumpsys failed'),
])
def test_partial_display_read_cannot_confirm_focus(monkeypatch, stdout, stderr):
    from subprocess import CompletedProcess
    monkeypatch.setattr('pcr_maa.labyrinth.screen_display.subprocess.run',
                        lambda args, **kw: CompletedProcess(args, 0, stdout.encode(), stderr))
    with pytest.raises(BatchStopped, match='screen_display_read_failed'):
        discover_display({'adb_path': 'selected-adb', 'serial': 'device'}, 'cn-bilibili')
