"""Bounded session timings and same-frame analysis cache; no image retention.

Categories overlap: page_wait measures a guarded native task's whole elapsed
wait, while sinks measure its screenshot, recognition and controller input.
They must not be added together as an end-to-end duration. Swipe is a subset
of input; business phases include protocol and native work. None means that
no collector observed a category; an observed zero-event category has count 0.
"""
import asyncio
import hashlib
import json
import math
import os
import re
import statistics
from collections import defaultdict,deque
from contextlib import contextmanager
from threading import RLock
from time import perf_counter, sleep

class Timings:
    # RunRecord persists this exact key set. Additional monitoring belongs
    # only in the independent, optional performance summary.
    categories=frozenset(('screenshot','recognition','strategy','input','swipe','page_wait','protocol_request','business_phase'))
    _all_categories=categories | {'screen_poll_wait', 'capture_transfer', 'requested_node_delay',
                                      'client_display_binding', 'poll_wait', 'human_verification'}
    labels={
        'protocol_request':frozenset(('authentication','sdk_login','labyrinth/top','labyrinth/enter','labyrinth/resume','labyrinth/retire')),
        'business_phase':frozenset(('dependencies','ledger','adapters','token_probe','animation_probe','animation_apply','local_cache',
            'resources','connecting','ocr_warmup','ocr_ready','authenticating','ready','opening','handoff','playing',
            'cleared','moving','battle','shop','reward','team','recovering','retiring','retrying')),
    }
    def __init__(self):
        self.samples=defaultdict(lambda:deque(maxlen=256));self.stats={};self.lock=RLock()
        self.label_stats={};self.outcomes=defaultdict(lambda:defaultdict(int));self.phase=None
        self.diagnostics=None
    def attach_diagnostics(self,diagnostics):
        with self.lock:self.diagnostics=diagnostics
    def observe(self,category):
        if category not in self.categories:raise ValueError('unknown_timing_category')
        with self.lock:
            self.stats.setdefault(category,(0,0,0))
    def record(self,category,elapsed_ms,*,label=None,outcome=None):
        if category not in self._all_categories:raise ValueError('unknown_timing_category')
        if type(elapsed_ms) not in (int,float) or not math.isfinite(elapsed_ms) or elapsed_ms<0:raise ValueError('invalid_elapsed_time')
        if label is not None and label not in self.labels.get(category,()):raise ValueError('unknown_timing_label')
        if outcome not in (None,'succeeded','failed','unknown'):raise ValueError('unknown_timing_outcome')
        with self.lock:
            count,total,maximum=self.stats.get(category,(0,0,0))
            self.stats[category]=(count+1,total+elapsed_ms,max(maximum,elapsed_ms))
            self.samples[category].append(elapsed_ms)
            key=(category,label)
            if label is not None:
                count,total,maximum=self.label_stats.get(key,(0,0,0))
                self.label_stats[key]=(count+1,total+elapsed_ms,max(maximum,elapsed_ms))
            if outcome is not None:self.outcomes[key][outcome]+=1
            diagnostics=self.diagnostics
        if diagnostics is not None:
            try:diagnostics.record_timing(category,elapsed_ms,outcome=outcome)
            except Exception:pass
    @contextmanager
    def measure(self,category,*,label=None):
        if category not in self._all_categories:raise ValueError('unknown_timing_category')
        if label is not None and label not in self.labels.get(category,()):raise ValueError('unknown_timing_label')
        start=perf_counter();sample={}
        try:
            yield sample
            outcome=sample.get('outcome','succeeded')
        except BaseException as error:
            outcome=sample.get('outcome','unknown' if isinstance(error,(asyncio.CancelledError,TimeoutError,KeyboardInterrupt)) else 'failed')
            raise
        finally:self.record(category,(perf_counter()-start)*1000,label=label,outcome=outcome)
    def transition(self,phase):
        if phase is not None and phase not in self.labels['business_phase']:raise ValueError('unknown_timing_label')
        with self.lock:
            now=perf_counter()
            if self.phase is not None:
                previous,start=self.phase
                self.record('business_phase',(now-start)*1000,label=previous)
            self.phase=(phase,now) if phase is not None else None
    def screen_wait(self, seconds):
        """Measure the existing polling sleep separately from guarded task time."""
        with self.measure('screen_poll_wait'):
            sleep(seconds)

    def payload(self, *, diagnostics=False):
        def summary(values):
            n,t,m=values
            return dict(count=n,total_ms=t,max_ms=m,mean_ms=t/n if n else 0)
        with self.lock:
            fields = self._all_categories if diagnostics else self.categories
            result={k:summary(self.stats[k]) if k in self.stats else None for k in sorted(fields)}
            for category in result:
                if result[category] is not None and (category,None) in self.outcomes:
                    result[category]['outcomes']=dict(self.outcomes[(category,None)])
            for category in self.labels:
                if result[category] is not None:
                    result[category]['labels']={label:summary(values) for (kind,label),values in self.label_stats.items() if kind==category}
                    for label,values in result[category]['labels'].items():
                        if (category,label) in self.outcomes:values['outcomes']=dict(self.outcomes[(category,label)])
            return result

class FrameCache:
    def __init__(self):self.frame_id=None;self.results={}
    def analyze(self,frame_id,key,calculate):
        if frame_id!=self.frame_id:self.frame_id=frame_id;self.results.clear()
        if key not in self.results:self.results[key]=calculate()
        return self.results[key]

class NativeTimingTrace:
    """Read only scalar samples appended to the current run's native logs."""
    capture_pattern = re.compile(r'ControlUnitMgr::screencap\]\s*\|\s*leave,\s*(\d+)ms(?:\s|$)')
    delay_pattern = re.compile(r'\[MaaNS::TaskNS::TaskBase::sleep\]\s+(\d{1,9})ms\s*$')
    recognition_pattern = re.compile(r'VisionNS::(?:OCRer|TemplateMatcher|ColorMatcher|FeatureMatcher|NeuralNetworkClassifier|NeuralNetworkDetector)::analyze\].*\[cost=(\d+)ms\]')

    def __init__(self, timings, trace_path):
        from ..capture_performance import CaptureTransfer
        self.capture_transfer = CaptureTransfer()
        self.timings = timings
        self.lock = RLock()
        self.ocr_count = self.ocr_ms = 0
        self.trace_path=trace_path
        self.trace_positions={};self.trace_issues=set();self.trace_read=set();self.trace_collected=False
        self._active_prefix = None
        self._snapshot_native_trace()

    def _record_trace_line(self, line):
        if 'TaskBase::sleep]' in line and (delay := self.delay_pattern.search(line)):
            self.timings.record('requested_node_delay', int(delay[1]))
        transfer = self.capture_transfer.read(line)
        if transfer is not None:
            self.timings.record('capture_transfer', transfer)
        capture = self.capture_pattern.search(line)
        if capture:
            self.timings.record("screenshot", int(capture[1]))
        recognition = self.recognition_pattern.search(line)
        if recognition:
            self.timings.record("recognition", int(recognition[1]))
            if 'VisionNS::OCRer::analyze]' in line:
                self.ocr_count += 1
                self.ocr_ms += int(recognition[1])

    def finish_native_trace(self):
        # Maa 5.13's pipeline-internal captures bypass Controller.Action events.
        # Read only the Owner's new private trace tail, extracting scalar native
        # capture durations. Never add another screenshot merely for profiling.
        if not self.trace_path:return
        with self.lock:
            present=set()
            paths = self._native_trace_files()
            try:
                self._follow_copied_trace(paths)
            except OSError:
                self.trace_issues.add('trace_read_failed')
            for path in paths:
                try:
                    with path.open('rb') as handle:
                        identity=self._native_trace_identity(handle)
                        if identity is None:continue
                        if identity in present:continue
                        present.add(identity)
                        offset,length,fingerprint=self.trace_positions.get(identity,(0,0,hashlib.sha256(b'').digest()))
                        size=os.fstat(handle.fileno()).st_size
                        handle.seek(max(0,offset-length))
                        if size<offset or hashlib.sha256(handle.read(length)).digest()!=fingerprint:
                            # Rewritten bytes cannot be safely distinguished from already counted samples.
                            self.trace_issues.add('trace_truncated_or_rewritten')
                            self.trace_positions[identity]=self._native_trace_position(handle,size)
                            continue
                        handle.seek(offset)
                        # Binary reads give us an exact byte offset. Fingerprint only
                        # the last consumed line, even if the next read fails.
                        tail = None
                        try:
                            while offset < size:
                                line = handle.readline()
                                if offset + len(line) > size or not line.endswith(b'\n'):
                                    break
                                self._record_trace_line(line.decode('utf-8', errors='replace'))
                                offset += len(line)
                                tail = line
                        finally:
                            if tail is not None:
                                length = min(len(tail), 64)
                                fingerprint = hashlib.sha256(tail[-length:]).digest()
                            self.trace_positions[identity] = (offset, length, fingerprint)
                            if path == self.trace_path:
                                self._active_prefix = identity, self._prefix_digest(handle, offset)
                        self.trace_read.add(identity)
                except OSError:self.trace_issues.add('trace_read_failed')
            if self.trace_positions.keys()-present:self.trace_issues.add('trace_file_missing')
            self.trace_collected=True
            if self.trace_issues:raise RuntimeError('native_trace_incomplete')

    @staticmethod
    def _prefix_digest(handle, size):
        handle.seek(0)
        digest = hashlib.sha256()
        while size:
            chunk = handle.read(min(256 * 1024, size))
            if not chunk:
                return None
            digest.update(chunk)
            size -= len(chunk)
        return digest.digest()

    def _follow_copied_trace(self, paths):
        # Some Maa loggers copy to a timestamped backup and truncate the
        # existing file. Its identity stays the same but the cursor belongs to
        # the copy. A rename is already handled by trace_positions.
        if not self._active_prefix or self.trace_path not in paths:
            return
        active, digest = self._active_prefix
        offset = self.trace_positions[active][0]
        if not offset or digest is None:
            return
        with self.trace_path.open('rb') as handle:
            if self._native_trace_identity(handle) != active or self._prefix_digest(handle, offset) == digest:
                return
        copies = set()
        for path in paths:
            if path == self.trace_path:
                continue
            with path.open('rb') as handle:
                ident = self._native_trace_identity(handle)
                if ident and ident not in self.trace_positions and self._prefix_digest(handle, offset) == digest:
                    copies.add(ident)
        if len(copies) == 1:
            self.trace_positions[copies.pop()] = self.trace_positions.pop(active)
            self._active_prefix = None
        else:
            self.trace_issues.add('trace_truncated_or_rewritten')

    def _native_trace_files(self):
        if not self.trace_path:return []
        backup=re.compile(re.escape(self.trace_path.stem)+r'\.bak\.\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2}\.\d{1,3}'+re.escape(self.trace_path.suffix))
        try:
            return sorted(path for path in self.trace_path.parent.iterdir()
                if path.name==self.trace_path.name or backup.fullmatch(path.name))
        except FileNotFoundError:return []
        except OSError:
            self.trace_issues.add('trace_directory_unreadable');return []
    def _native_trace_identity(self,handle):
        stat=os.fstat(handle.fileno())
        if not stat.st_ino:
            self.trace_issues.add('trace_identity_unavailable');return None
        return stat.st_dev,stat.st_ino
    @staticmethod
    def _native_trace_position(handle,offset):
        length=min(offset,64)
        handle.seek(offset-length)
        return offset,length,hashlib.sha256(handle.read(length)).digest()
    def _snapshot_native_trace(self):
        for path in self._native_trace_files():
            try:
                with path.open('rb') as handle:
                    identity=self._native_trace_identity(handle)
                    if identity is not None:
                        self.trace_positions[identity]=self._native_trace_position(handle,os.fstat(handle.fileno()).st_size)
                        if path == self.trace_path:
                            self._active_prefix = identity, self._prefix_digest(handle, self.trace_positions[identity][0])
            except OSError:self.trace_issues.add('trace_read_failed')
    def trace_diagnostics(self):
        """Scalar completeness for a performance sidecar, never ledger authority."""
        with self.lock:
            return dict(status=('not_configured' if not self.trace_path else 'incomplete' if self.trace_issues
                else 'collected' if self.trace_collected else 'not_collected'),
                issues=sorted(self.trace_issues),files_seen=len(self.trace_positions),files_read=len(self.trace_read))

    def performance_summary(self, *, from_log=False):
        with self.timings.lock:
            metrics = self.timings.payload(diagnostics=True)
            recent = {}
            for key, samples in self.timings.samples.items():
                if samples:
                    values = sorted(samples)
                    recent[key] = dict(count=len(values), median_ms=statistics.median(values),
                                       p95_ms=values[math.ceil(len(values) * .95) - 1])
        metrics['ocr'] = dict(count=self.ocr_count, total_ms=self.ocr_ms) if self.ocr_count else None
        return dict(version=1, scope='native_logs' if from_log else 'labyrinth_screen',
                    categories_overlap=True, trace=self.trace_diagnostics(), metrics=metrics, recent=recent,
                    unpaired_capture_commands=len(self.capture_transfer.pending))

    def save_screen_summary(self):
        return self.save_performance_summary('screen')

    def save_performance_summary(self, mode):
        """Write scalar diagnostics only. A report is never evidence of an input."""
        if self.trace_path is None or mode not in ('protocol', 'screen'):
            return False
        try:
            report = self.performance_summary()
            report['scope'] = 'labyrinth_' + mode
            target = self.trace_path.parent.parent / 'performance-summary.json'
            temporary = target.with_suffix('.tmp')
            with temporary.open('x', encoding='utf-8') as stream:
                json.dump(report, stream, allow_nan=False, indent=2)
            temporary.replace(target)
            return True
        except (OSError, TypeError, ValueError):
            return False

class NativeTimings(NativeTimingTrace):
    """Attach to the Owner's actual Tasker/controller, including child Contexts.

    The sinks retain only IDs and elapsed times. An optional private native
    trace provides pipeline capture and leaf recognition durations, including
    Maa's bulk OCR preanalysis before Node.Recognition.Starting. No params, images, OCR words
    or account information. Detach after native completion, before disposal.
    """
    def __init__(self,tasker,controller,timings,*,trace_path=None,measure_page_wait=False,collect_input_evidence=True):
        from maa.controller import ControllerEventSink
        from maa.tasker import TaskerEventSink
        from maa.context import ContextEventSink
        from maa.event_sink import NotificationType
        self.tasker,self.controller,self.timings=tasker,controller,timings
        self.pending={};self.closed=False;self.action_kinds={}
        self.input_evidence={}
        super().__init__(timings, trace_path)
        owner=self
        class ControllerSink(ControllerEventSink):
            def on_controller_action(self,controller,noti_type,detail):
                action=detail.action.lower()
                if action=='screencap':owner.diagnostic_event('capture',noti_type,NotificationType)
                # The private trace covers both external and pipeline captures.
                # Use one source so an external capture is counted only once.
                category='screenshot' if action=='screencap' and owner.trace_path is None else None
                if category:owner.event(('controller',detail.ctrl_id),category,noti_type,NotificationType)
        class TaskSink(TaskerEventSink):
            def on_tasker_task(self,tasker,noti_type,detail):
                owner.diagnostic_event('task',noti_type,NotificationType)
                if measure_page_wait:owner.event(('task',detail.task_id),'page_wait',noti_type,NotificationType)
                if not collect_input_evidence:return
                with owner.lock:
                    if noti_type==NotificationType.Starting:
                        # ponytail: retain the last 256 native tasks, not a second ledger.
                        if len(owner.input_evidence)>=256:owner.input_evidence.pop(next(iter(owner.input_evidence)))
                        owner.input_evidence[detail.task_id]=dict(entry=detail.entry,started=True,
                            finished=False,recognition_failed=False,action_started=False,non_input_actions=[])
                    elif detail.task_id in owner.input_evidence:
                        owner.input_evidence[detail.task_id].update(finished=True,failed=noti_type==NotificationType.Failed)
        class ContextSink(ContextEventSink):
            def on_node_recognition(self,context,noti_type,detail):
                owner.diagnostic_event('recognition',noti_type,NotificationType)
                with owner.lock:
                    evidence=owner.input_evidence.get(detail.task_id) if collect_input_evidence else None
                    if evidence is not None and noti_type==NotificationType.Failed:evidence['recognition_failed']=True
                if owner.trace_path is None:
                    owner.event(('recognition',detail.task_id,detail.reco_id),'recognition',noti_type,NotificationType)
            def on_node_action(self,context,noti_type,detail):
                if detail.name not in owner.action_kinds:
                    node=context.get_node_data(detail.name) or {}
                    kind=node.get('action')
                    if type(kind) is dict:kind=kind.get('type')
                    owner.action_kinds[detail.name]=kind
                with owner.lock:
                    evidence=owner.input_evidence.get(detail.task_id) if collect_input_evidence else None
                    # Proven DoNothing guards cannot send input. Custom or
                    # unknown actions may, so their uncertainty is retained.
                    if evidence is not None:
                        if owner.action_kinds[detail.name]=='DoNothing':
                            if detail.name not in evidence['non_input_actions']:evidence['non_input_actions'].append(detail.name)
                        else:evidence['action_started']=True
                if owner.action_kinds[detail.name] in ('Click','Swipe','MultiSwipe','TouchDown','TouchMove','TouchUp','ClickKey','InputText','KeyDown','KeyUp','StartApp','StopApp'):
                    owner.diagnostic_event('input',noti_type,NotificationType)
                    owner.event(('input',detail.task_id,detail.action_id),'input',noti_type,NotificationType)
                if owner.action_kinds[detail.name] in ('Swipe','MultiSwipe'):
                    owner.event(('swipe',detail.task_id,detail.action_id),'swipe',noti_type,NotificationType)
        self.controller_sink=ControllerSink();self.context_sink=ContextSink();self.task_sink=TaskSink()
        self.task_id=self.controller_id=self.context_id=None
        try:
            self.task_id=tasker.add_sink(self.task_sink)
            self.controller_id=controller.add_sink(self.controller_sink)
            self.context_id=tasker.add_context_sink(self.context_sink)
            if self.controller_id is None or self.context_id is None or self.task_id is None:
                raise RuntimeError('native_timing_sink_unavailable')
            # Daily profiling must never replace the paired native input proof.
            if collect_input_evidence:tasker._labyrinth_input_evidence=self.input_evidence
        except Exception:
            self.close();raise
        for category in ('input','swipe')+ (('page_wait',) if measure_page_wait else ()):
            self.timings.observe(category)
        if trace_path is None:
            self.timings.observe('screenshot');self.timings.observe('recognition')
    def diagnostic_event(self,kind,notification,types):
        if self.closed:return
        diagnostics=getattr(self.timings,'diagnostics',None)
        if diagnostics is not None:
            status={types.Starting:'starting',types.Succeeded:'succeeded',types.Failed:'failed'}.get(notification)
            if status is not None:
                try:diagnostics.record_native(kind,status)
                except Exception:pass
    def rebind_controller(self, resource, controller):
        """Transfer the capture sink only at an idle, stop-serialized handoff."""
        if self.closed or self.tasker.running or self.tasker.stopping:
            raise RuntimeError('controller_not_idle')
        if controller is self.controller:
            return
        previous = self.controller
        previous_id = self.controller_id
        new_id = controller.add_sink(self.controller_sink)
        if new_id is None:
            raise RuntimeError('native_timing_sink_unavailable')
        try:
            if not self.tasker.bind(resource, controller) or not self.tasker.inited:
                raise RuntimeError('controller_connection_failed')
        except BaseException:
            # The Python SDK sets its holder before the C++ bind result. Keep
            # either possible native target alive until this tasker is released.
            self.tasker._failed_binding = (previous, controller)
            controller.remove_sink(new_id)
            raise
        self.controller, self.controller_id = controller, new_id
        previous.remove_sink(previous_id)

    def event(self,key,category,notification,types):
        with self.lock:
            if self.closed:return
            if notification==types.Starting:self.pending[key]=(category,perf_counter())
            elif notification in (types.Succeeded,types.Failed):
                started=self.pending.pop(key,None)
                if started:self.timings.record(started[0],(perf_counter()-started[1])*1000,
                    outcome='succeeded' if notification==types.Succeeded else 'failed')
    def close(self):
        with self.lock:
            if self.closed:return
            self.closed=True
            now=perf_counter()
            for category,start in self.pending.values():
                self.timings.record(category,(now-start)*1000,outcome='unknown')
            self.pending.clear()
        if self.controller_id is not None:self.controller.remove_sink(self.controller_id)
        if self.context_id is not None:self.tasker.remove_context_sink(self.context_id)
        if self.task_id is not None:self.tasker.remove_sink(self.task_id)
