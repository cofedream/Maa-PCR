"""Non-authoritative capture evidence from this connection's native log window."""
import hashlib
import json
import os
from pathlib import Path
import re

from . import capture_backend


_FAMILY = re.compile(r'maafw(?:\.bak\.\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2}\.\d{1,3})?\.log\Z')
# Derive the log names and masks from the shared backend contract so adding a
# scheme cannot leave the connection report behind.
_METHODS = {name: capture_backend.SCREENCAP_METHODS[backend]
            for backend in capture_backend.ALL
            for name in capture_backend.expected_log_names(backend)}
_SELECTED = re.compile(r'\[MaaNS::CtrlUnitNs::ScreencapAgent::speed_test\] The fastest method is ('
                       + '|'.join(re.escape(name) for name in _METHODS)
                       + r') \[cost=\d+ms\]')
# (requested mask, input methods) pairs this connection may legitimately create.
# Labyrinth and other owners run input; the read-only A/B probe runs input=None.
_SCOPES = {(capture_backend.requested_mask(backend), 1) for backend in capture_backend.ALL} | {
    (capture_backend.SCREENCAP_METHODS[method], inputs)
    for method in ('encode', 'raw-gzip') for inputs in (0, 1)} | {(capture_backend.SCREENCAP_METHODS['emulator-extras'], 0)}


class CaptureTransfer:
    """Pair Maa 5.16's private capture pipes. Duration excludes image decoding."""
    _header = re.compile(r'^\[[\d-]+ [\d:.]+\]\[DBG\]\[Px(\d+)\]\[Tx(\d+)\]')
    _started = re.compile(r'\[MaaNS::ChildPipeIOStream::ChildPipeIOStream\] '
                          r'\[exec_=(.+?)\] \[args_=(\[.*\])\] \[child_\.id\(\)=\d+\]\s*$')
    _finished = re.compile(r'\[MaaNS::CtrlUnitNs::UnitBase::startup_and_read_pipe\] '
                           r'\[output\.size\(\)=(\d{1,10})\] \[duration=(\d{1,9})ms\]\s*$')

    def __init__(self):
        self.pending = set()

    @staticmethod
    def _capture(exe, encoded):
        try:
            args = json.loads(encoded)
        except (ValueError, RecursionError):
            return False
        if type(args) is not list or not all(type(arg) is str for arg in args):
            return False
        path = exe.replace('\\', '/').lower()
        name = path.rsplit('/', 1)[-1]
        if path.endswith('/runtime/capture/pcrmumuframe.exe'):
            return len(args) == 3 and all(re.fullmatch(r'[1-9][0-9]{0,19}', x) for x in args)
        if name in ('adb.exe', 'hd-adb.exe'):
            return (len(args) == 4 and args[0] == '-s' and args[2] == 'exec-out'
                    and re.fullmatch(r'screencap (?:-p )?(?:-d \d{1,20}|2>/dev/null)(?: \| gzip -1)?',
                                     args[3]) is not None)
        return (name == 'python.exe' and len(args) == 7 and args[:3] == ['-I', '-S', '-B']
                and args[3].replace('\\', '/').endswith(('/src/pcr_maa/mumu_capture.py',
                                                        '/src/pcr_maa/labyrinth/mumu_capture.py'))
                and all(x.isascii() and x.isdecimal() for x in args[4:]))

    def read(self, line):
        opening = 'ChildPipeIOStream::ChildPipeIOStream]' in line
        if not opening and 'UnitBase::startup_and_read_pipe]' not in line:
            return None
        header = self._header.match(line)
        if not header:
            return None
        key = header.groups()
        waiting = key in self.pending
        self.pending.discard(key)
        if opening:
            started = self._started.search(line)
            if started and self._capture(*started.groups()):
                self.pending.add(key)
        elif waiting:
            finished = self._finished.search(line)
            if finished and int(finished[1]) > 0:
                return int(finished[2])
        return None


def _files(directory):
    return sorted(path for path in directory.iterdir() if _FAMILY.fullmatch(path.name) and path.is_file())


def _identity(stat):
    if not stat.st_ino:
        raise ValueError('log_identity_unavailable')
    return stat.st_dev, stat.st_ino


def selected_method(lines, *, requested, input_methods, serial):
    """Return (screencap mask, Maa method name) selected by the speed test."""
    if (type(requested) is not int or type(input_methods) is not int
            or (requested, input_methods) not in _SCOPES):
        raise ValueError('unsupported_measurement_scope')
    creates, selections, pids = [], [], set()
    for index, line in enumerate(lines):
        pid = re.search(r'\[Px([0-9]+)\]', line)
        if pid:
            pids.add(pid[1])
        if '[MaaAdbControllerCreate]' in line and '| enter' in line:
            if (pid is None or f'[address={serial}]' not in line
                    or f'[screencap_methods={requested}]' not in line
                    or f'[input_methods={input_methods}]' not in line):
                raise ValueError('connection_binding_mismatch')
            creates.append((index, pid[1]))
        if 'The fastest method is ' in line:
            match = _SELECTED.search(line)
            if pid is None or match is None:
                raise ValueError('selection_unrecognized')
            selections.append((index, pid[1], _METHODS[match[1]], match[1]))
    if len(creates) != 1 or len(selections) != 1 or pids != {creates[0][1]}:
        raise ValueError('connection_window_ambiguous')
    index, pid, method, name = selections[0]
    if index <= creates[0][0] or pid != creates[0][1] or not requested & method:
        raise ValueError('selected_backend_mismatch')
    return method, name


def selected_backend(lines, *, requested, input_methods, serial):
    """A request mask never substitutes for the selected speed-test result."""
    return selected_method(lines, requested=requested, input_methods=input_methods, serial=serial)[0]


def observed_mumu_display(lines, config, logical):
    """The SDK caches a package display and may silently return display 0 on error."""
    packages, instances, displays = [], [], []
    for line in lines:
        if '[MuMuPlayerExtras.cpp]' not in line:
            continue
        if '::set_app_package]' in line:
            packages.append(line.partition('::set_app_package]')[2].strip())
        elif '::parse]' in line:
            instances.append(line.rpartition('[mumu_index_=')[2].strip())
        elif '::get_display_id]' in line:
            displays.append(line.partition('::get_display_id]')[2].strip())
    return (packages == [f"[package={config['app_package']}] [cloned_index=0]"]
            and instances == [f"{config['index']}]"]
            and displays == [f'[display_id={logical}]'])


class CapturePerformance:
    """Collect once just after connection; never revisit the full business log."""
    def __init__(self, root, run_id, trace_path, *, options, serial, display_binding,
                 requested=6, input_methods=1):
        self.root, self.run_id, self.trace_path = Path(root), run_id, Path(trace_path)
        self.serial, self.requested, self.input_methods = serial, requested, input_methods
        self.options = json.dumps(options, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        self.display_binding = dict(display_binding)
        self.offsets = {}
        if self.trace_path.parent.exists():
            for path in _files(self.trace_path.parent):
                stat = path.stat()
                self.offsets[_identity(stat)] = stat.st_size

    def finish(self):
        report = dict(evidence_version=2, purpose='capture_performance_only', run_id=self.run_id,
            scope='formal' if self.input_methods == 1 else 'read_only_ab',
            observation_window='connection_only', requested_screencap_methods=self.requested,
            actual_screencap_method=None, actual_backend=None,
            input_methods=self.input_methods, options_sha256=hashlib.sha256(self.options).hexdigest(),
            options_encoding='sorted_compact_utf8_json', display_binding_basis=self.display_binding['basis'],
            logical_input_display=self.display_binding['logical'],
            physical_screenshot_display=self.display_binding['physical'],
            source_manifest_sha256=None, native_log_segments=[], observation='unknown')
        try:
            manifest = self.root / 'package-manifest.json'
            if manifest.is_file():
                report['source_manifest_sha256'] = hashlib.sha256(manifest.read_bytes()).hexdigest()
            lines, seen, total = [], set(), 0
            for path in _files(self.trace_path.parent):
                with path.open('rb') as stream:
                    stat = os.fstat(stream.fileno())
                    identity = _identity(stat)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    start = self.offsets.get(identity, 0)
                    if stat.st_size < start:
                        raise ValueError('log_truncated')
                    total += stat.st_size - start
                    if total > 32 * 1024 * 1024:
                        raise ValueError('connection_window_too_large')
                    stream.seek(start)
                    data = stream.read(stat.st_size - start)
                    # Only complete native lines belong to this observation.
                    end = data.rfind(b'\n') + 1
                    if end != len(data):
                        raise ValueError('log_line_incomplete')
                    if not data:
                        continue
                    report['native_log_segments'].append(dict(file=path.name, file_identity=list(identity),
                        start_offset=start, end_offset=start + end, sha256=hashlib.sha256(data).hexdigest()))
                    lines.extend(data.decode('utf-8').splitlines())
            report['actual_screencap_method'], report['actual_backend'] = selected_method(
                lines, requested=self.requested, input_methods=self.input_methods, serial=self.serial)
            if self.display_binding.get('raw_provider') == 'MuMuExternalRenderer':
                report['capture_provider'] = ('MuMuExternalRenderer' if report['actual_backend'] == 'RawWithGzip'
                                              else 'ADB')
            elif report['actual_backend'] == 'MuMuPlayerExtras':
                report['capture_provider'] = 'MuMuPlayerExtras'
                if self.display_binding.get('verify_mumu_display'):
                    config = json.loads(self.options)['extras']['mumu']
                    report['native_display_confirmed'] = observed_mumu_display(
                        lines, config, self.display_binding['logical'])
            report['observation'] = 'observed'
        except Exception:
            report['observation'] = 'unknown'
            report['actual_screencap_method'] = report['actual_backend'] = None
        destination = self.trace_path.parent.parent / 'capture-performance-v2.json'
        temporary = destination.with_suffix('.tmp')
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temporary.replace(destination)
        return report


def begin_capture_report(*args, **kwargs):
    try:
        return CapturePerformance(*args, **kwargs)
    except Exception:
        return None


def finish_capture_report(report):
    if report is not None:
        try:
            return report.finish()
        except Exception:
            pass
    return None
