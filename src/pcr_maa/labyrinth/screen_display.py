"""Bind the visible PCR activity to the physical screenshot and logical input display."""
import re
import subprocess

from .batch import BatchStopped
from .servers import get_server


def _input_rows(report, section):
    found = re.findall(rf'^  {section}:\n((?:[ \t]{{4,}}[^\n]*\n?)*)', report, re.M)
    if len(found) != 1:
        return []
    return [line.strip() for line in found[0].splitlines() if line.strip()]


def parse_display(activity, input_report, package):
    """Use the same foreground activity, input focus and viewport evidence as the GUI."""
    activity = activity.replace('\r', '')
    input_report = input_report.replace('\r', '')
    component = re.escape(package) + r'/[\w.$]+'
    resumed = []
    seen_resumed = 0
    logical = None
    for line in activity.splitlines():
        if line.startswith('ActivityTaskSupervisor state:'):
            break
        header = re.match(r'^Display #(\d+) \(activities from top to bottom\):$', line)
        if header:
            logical = int(header[1])
        resumed_line = re.fullmatch(r'\s*topResumedActivity=(.*)', line)
        if resumed_line is None:
            continue
        match = re.fullmatch(r'(ActivityRecord\{\S+ u\d+ ([^\s/]+)/[\w.$]+ t\d+\})', resumed_line[1])
        if match is None or logical is None:
            raise BatchStopped('screen_display_activity_unknown')
        seen_resumed += 1
        if match[2] == package:
            resumed.append((logical, match[1]))
    if seen_resumed == 0:
        raise BatchStopped('screen_display_activity_unknown')
    if not resumed:
        # A game that is merely backgrounded (or otherwise present in the
        # activity dump) is not confirmed absent. Only a dump that mentions no
        # game activity at all and ends on another package's resumed activity
        # allows the Owner to bind the display later.
        if re.search(r'(?<![\w.])' + re.escape(package) + r'(?![\w.])', activity):
            raise BatchStopped('screen_display_activity_unknown')
        raise BatchStopped('screen_display_game_not_foreground')
    if len(resumed) != 1 or not 0 <= resumed[0][0] <= 255:
        raise BatchStopped('screen_display_activity_unknown')
    logical, record = resumed[0]

    focus = re.findall(r'^  FocusedDisplayId: (\d+)[ \t]*$', input_report, re.M)
    apps = [line for line in _input_rows(input_report, 'FocusedApplications')
            if line.startswith(f'displayId={logical},')]
    windows = _input_rows(input_report, 'FocusedWindows')
    window = re.fullmatch(rf"displayId={logical}, name='\S+ ({component})'", windows[0]) if len(windows) == 1 else None
    if (focus != [str(logical)] or not window or len(apps) != 1
            or not re.fullmatch(rf"displayId={logical}, name='{re.escape(record)}'(?:, .*)?", apps[0])):
        raise BatchStopped('screen_display_focus_unknown')
    # Android uses .MainActivity and fully-qualified names in different sections.
    def activity_class(name):
        cls = name.partition('/')[2]
        return package + cls if cls.startswith('.') else cls
    foreground_component = record.split()[2]
    if activity_class(window[1]) != activity_class(foreground_component):
        raise BatchStopped('screen_display_focus_unknown')

    bindings = []
    for line in input_report.splitlines():
        line = line.strip()
        if line.startswith(('Viewport INTERNAL:', 'Viewport EXTERNAL:')):
            match = re.fullmatch(r'Viewport (?:INTERNAL|EXTERNAL): displayId=(\d+), uniqueId=([^,]+),'
                                 r'.*isActive=\[([01])\]', line)
            if not match:
                raise BatchStopped('screen_display_viewport_unknown')
            bindings.append(match.groups())
    targets = {(physical, active) for display, physical, active in bindings if display == str(logical)}
    if len(targets) != 1:
        raise BatchStopped('screen_display_viewport_unknown')
    physical, active = targets.pop()
    match = re.fullmatch(r'local:(0|[1-9][0-9]{0,19})', physical)
    if (not match or active != '1' or int(match[1]) >= 2**64 or match[1] == '0' and logical != 0
            or any(other == physical and display != str(logical) for display, other, _ in bindings)):
        raise BatchStopped('screen_display_viewport_unknown')
    return logical, match[1]


def discover_display(connection, server):
    # Read fresh foreground and input state together, without a second ADB startup.
    command = 'dumpsys activity activities && echo __PCR_INPUT__ && dumpsys input'
    try:
        result = subprocess.run([connection['adb_path'], '-s', connection['serial'], 'shell', command],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=5, check=True,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError) as error:
        raise BatchStopped('screen_display_read_failed') from error
    activity, marker, inputs = result.stdout.decode('utf-8', errors='replace').partition('__PCR_INPUT__')
    if not marker or result.stderr.strip():
        raise BatchStopped('screen_display_read_failed')
    return parse_display(activity, inputs, get_server(server).package)
