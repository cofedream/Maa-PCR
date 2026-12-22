"""Incremental native scalar collection; synthetic logs, no controller input."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import timing


class Source:
    def add_sink(self, sink):return 1
    def add_context_sink(self, sink):return 2
    def remove_sink(self, number):pass
    def remove_context_sink(self, number):pass


def collector(path):
    return timing.NativeTimings(Source(), Source(), timing.Timings(), trace_path=path)


def test_protocol_summary_includes_login_and_handoff_without_changing_ledger(tmp_path):
    path = tmp_path / 'maa/maafw.log'
    path.parent.mkdir()
    native = collector(path)
    try:
        native.timings.record('protocol_request', 280, label='authentication', outcome='succeeded')
        native.timings.record('protocol_request', 40, label='labyrinth/top', outcome='succeeded')
        native.timings.record('business_phase', 3500, label='handoff')
        ledger = native.timings.payload()
        native.timings.record('client_display_binding', 177)
        native.timings.record('poll_wait', 500)
        path.write_text(capture(77) + 'private-token-never-exported\n', encoding='utf8')
        native.finish_native_trace()
        assert native.save_performance_summary('protocol')
        raw = (tmp_path/'performance-summary.json').read_text(encoding='utf-8')
        assert 'private-token' not in raw and str(tmp_path) not in raw
        report = json.loads(raw)
        assert report['scope'] == 'labyrinth_protocol'
        assert report['metrics']['protocol_request']['labels']['authentication']['total_ms'] == 280
        assert report['metrics']['business_phase']['labels']['handoff']['total_ms'] == 3500
        assert report['metrics']['client_display_binding']['total_ms'] == 177
        assert report['metrics']['poll_wait']['count'] == 1
        assert report['metrics']['screenshot']['count'] == 1
        assert set(ledger) == set(native.timings.payload()) == timing.Timings.categories
        assert not native.save_performance_summary('private-token-never-exported')
        assert (tmp_path/'performance-summary.json').read_text(encoding='utf-8') == raw
    finally:
        native.close()


def capture(value):
    return f'[DBG][MaaNS::CtrlUnitNS::ControlUnitMgr::screencap] | leave, {value}ms\n'


def recognition(value, kind='OCRer'):
    return f'[DBG][MaaNS::VisionNS::{kind}::analyze] synthetic [cost={value}ms]\n'


def test_screen_report_keeps_all_totals_but_bounds_percentiles_and_omits_raw_logs(tmp_path):
    path = tmp_path / 'native/maa/maafw.log'
    path.parent.mkdir(parents=True)
    native = collector(path)
    try:
        native.timings.record('business_phase', 151, label='resources')
        native.timings.record('page_wait', 502)
        native.timings.record('screen_poll_wait', 300)
        path.write_text('private-field\n' + ''.join(capture(i) for i in range(300))
                        + recognition(31) + recognition(7, 'ColorMatcher'), encoding='utf-8')
        native.finish_native_trace()
        native.save_screen_summary()
        raw = (path.parent.parent / 'performance-summary.json').read_text(encoding='utf-8')
        assert 'private-field' not in raw and str(tmp_path) not in raw
        result = json.loads(raw)
        assert result['trace']['status'] == 'collected'
        assert result['metrics']['screenshot']['count'] == 300
        assert result['metrics']['screenshot']['total_ms'] == sum(range(300))
        assert result['recent']['screenshot'] == dict(count=256, median_ms=171.5, p95_ms=287)
        assert result['metrics']['recognition']['total_ms'] == 38
        assert result['metrics']['ocr'] == dict(count=1, total_ms=31)
        assert result['metrics']['screen_poll_wait']['total_ms'] == 300
        assert result['metrics']['page_wait']['total_ms'] == 502
        assert result['metrics']['business_phase']['labels']['resources']['mean_ms'] == 151
        assert result['metrics']['strategy'] is None
    finally:
        native.close()


def test_poll_measurement_does_not_change_the_requested_wait(monkeypatch):
    times = timing.Timings()
    assert 'screen_poll_wait' not in times.payload()
    assert times.payload(diagnostics=True)['screen_poll_wait'] is None
    calls = []
    monkeypatch.setattr(timing, 'sleep', calls.append)
    monkeypatch.setattr(timing, 'perf_counter', iter([10, 10.25]).__next__)
    times.screen_wait(.25)
    assert calls == [.25]
    assert 'screen_poll_wait' not in times.payload() and set(times.payload()) == timing.Timings.categories
    result = times.payload(diagnostics=True)
    assert result['screen_poll_wait']['total_ms'] == 250 and result['page_wait'] is None


def test_516_paired_capture_transport_is_not_a_full_frame_or_an_input(tmp_path):
    path = tmp_path / 'maafw.log'
    native = collector(path)
    header = '[2026-12-15 16:25:11.542][DBG][Px42][Tx9]'

    def start(exe, args):
        return (header + '[ChildPipeIOStream.cpp][L132][MaaNS::ChildPipeIOStream::ChildPipeIOStream]'
                f' [exec_=C:/apps/{exe}] [args_={json.dumps(args)}] [child_.id()=2321] \n')

    def finish(ms):
        return (header + '[UnitBase.cpp][L60][MaaNS::CtrlUnitNs::UnitBase::startup_and_read_pipe]'
                f' [output.size()=1879226] [duration={ms}ms] \n')
    adb = start('adb.exe', ['-s', 'device', 'exec-out', 'screencap -d 123 | gzip -1'])
    worker = start('python.exe', ['-I', '-S', '-B', r'C:\root\src\pcr_maa\labyrinth\mumu_capture.py',
                                  '3', '789', '101'])
    other = start('adb.exe', ['-s', 'device', 'shell', 'input -d 3 tap 11 12'])
    compiled = start('runtime/capture/PcrMuMuFrame.exe', ['3', '789', '101'])
    path.write_text(finish(998) + adb + finish(999).replace('Tx9', 'Tx7') + finish(221)
                    + adb + other + finish(333) + worker + finish(122) + finish(888)
                    + compiled + finish(63) + compiled.replace('capture/', 'else/') + finish(708)
                    + compiled.replace('"789"', '"--arg"') + finish(709)
                    + adb.replace('screencap', 'echo screencap') + finish(222), encoding='utf-8')
    try:
        native.finish_native_trace()
        native.finish_native_trace()
        result = native.timings.payload(diagnostics=True)
        assert result['capture_transfer']['count'] == 3 and result['capture_transfer']['total_ms'] == 406
        assert result['screenshot'] is None and result['input']['count'] == 0
        assert 'capture_transfer' not in native.timings.payload()
    finally:
        native.close()


def test_failed_diagnostic_write_cannot_change_the_task_result(tmp_path):
    path = tmp_path / 'native/maa/maafw.log'
    path.parent.mkdir(parents=True)
    native = collector(path)
    try:
        (path.parent.parent / 'performance-summary.json').mkdir()
        assert native.save_screen_summary() is False
    finally:
        native.close()


def append(path, text):
    with path.open('a', encoding='utf-8') as handle:handle.write(text)


def test_snapshot_excludes_existing_files_and_rotation_resumes_same_identity(tmp_path):
    path=tmp_path/'maafw.log'
    old=tmp_path/'maafw.bak.2026.10.16-02.01.00.1.log'
    path.write_text(capture(900), encoding='utf-8')
    old.write_text(capture(800), encoding='utf-8')
    native=collector(path)
    append(path,capture(1))
    native.finish_native_trace()
    rotated=tmp_path/'maafw.bak.2026.10.16-02.02.00.22.log'
    path.rename(rotated)
    append(rotated,capture(2))
    path.write_text(capture(3)+recognition(4), encoding='utf-8')
    native.finish_native_trace()
    native.finish_native_trace()
    result=native.timings.payload()
    assert result['screenshot']['count']==3 and result['screenshot']['total_ms']==6
    assert result['recognition']['count']==1 and result['recognition']['total_ms']==4
    assert set(result)==timing.Timings.categories
    assert native.trace_diagnostics()==dict(status='collected',issues=[],files_seen=3,files_read=3)
    native.close()


def test_only_exact_current_and_timestamp_backup_family_is_read(tmp_path):
    path=tmp_path/'maafw.log'
    native=collector(path)
    for index, milliseconds in enumerate(('1','12','123'),1):
        (tmp_path/f'maafw.bak.2026.10.16-02.02.00.{milliseconds}.log').write_text(capture(index),encoding='utf-8')
    for name in ('maafw.log.1','maafw.bak.other.log','other.bak.2026.10.16-02.02.00.1.log',
                 'maafw.bak.2026.10.16-02.02.00.1234.log','maafw.bak.2026.10.16-02.02.00.1.log.copy'):
        (tmp_path/name).write_text(capture(999),encoding='utf-8')
    native.finish_native_trace()
    assert native.timings.payload()['screenshot']['total_ms']==6
    assert native.trace_diagnostics()['files_seen']==3
    native.close()


@pytest.mark.parametrize('after_read', [False, True])
def test_copy_then_truncate_keeps_active_identity_and_counts_only_new_bytes(tmp_path, after_read):
    path = tmp_path / 'maafw.log'
    path.write_text(capture(900), encoding='utf-8')
    native = collector(path)
    try:
        append(path, capture(4))
        if after_read:
            native.finish_native_trace()
        for n in (1, 2):
            append(path, recognition(n))
            backup = tmp_path / f'maafw.bak.2026.12.15-17.13.29.{n}.log'
            backup.write_bytes(path.read_bytes())
            path.write_text(capture(10 + n), encoding='utf-8')
        native.finish_native_trace()
        native.finish_native_trace()
        result = native.timings.payload()
        assert result['screenshot']['count'] == 3 and result['screenshot']['total_ms'] == 27
        assert result['recognition']['count'] == 2 and result['recognition']['total_ms'] == 3
        assert native.trace_diagnostics() == dict(status='collected', issues=[], files_seen=3, files_read=3)
    finally:
        native.close()


@pytest.mark.parametrize('case', ['unrelated_prefix', 'multiple_copies'])
def test_copied_trace_cursor_requires_a_unique_complete_prefix(tmp_path, case):
    path = tmp_path / 'maafw.log'
    path.write_text(capture(900) + recognition(42) * 4, encoding='utf-8')
    native = collector(path)
    try:
        content = path.read_bytes()
        if case == 'unrelated_prefix':
            content = content.replace(b'900ms', b'901ms')
        for n in range(2 if case == 'multiple_copies' else 1):
            (tmp_path / f'maafw.bak.2026.12.15-17.13.29.{n}.log').write_bytes(content)
        path.write_text(capture(8), encoding='utf-8')
        with pytest.raises(RuntimeError, match='native_trace_incomplete'):
            native.finish_native_trace()
        assert native.trace_diagnostics()['status'] == 'incomplete'
    finally:
        native.close()


def test_partial_line_waits_for_completion_and_repeated_summary_never_recounts(tmp_path):
    path=tmp_path/'maafw.log'
    native=collector(path)
    path.write_text(recognition(12).rstrip('\n'),encoding='utf-8')
    native.finish_native_trace()
    assert native.timings.payload()['recognition'] is None
    append(path,'\n'+capture(3))
    native.finish_native_trace()
    append(path,recognition(4))
    native.finish_native_trace()
    native.finish_native_trace()
    result=native.timings.payload()
    assert result['recognition']['count']==2 and result['recognition']['total_ms']==16
    assert result['screenshot']['count']==1
    native.close()


@pytest.mark.parametrize('content',('', '[DBG] screencap -p process started\n',
    '[DBG][MaaNS::ControlUnitMgr::screencap] | enter\n'+recognition(80,'CustomRecognizer')))
def test_no_native_scalar_remains_unobserved_instead_of_zero(tmp_path,content):
    path=tmp_path/'maafw.log'
    native=collector(path)
    path.write_text(content,encoding='utf-8')
    native.finish_native_trace()
    result=native.timings.payload()
    assert result['screenshot'] is result['recognition'] is None
    native.close()


def test_real_zero_is_a_sample_and_only_six_leaf_vision_classes_are_counted(tmp_path):
    path=tmp_path/'maafw.log'
    native=collector(path)
    kinds=('OCRer','TemplateMatcher','ColorMatcher','FeatureMatcher','NeuralNetworkClassifier','NeuralNetworkDetector')
    path.write_text(capture(0)+''.join(recognition(0,kind) for kind in kinds)
        +recognition(900,'CustomRecognizer')+recognition(900,'AndRecognizer')
        +'[DBG][MaaNS::TaskNS::Recognizer::analyze] [cost=900ms]\n',encoding='utf-8')
    native.finish_native_trace()
    result=native.timings.payload()
    assert result['screenshot']['count']==1 and result['screenshot']['total_ms']==0
    assert result['recognition']['count']==6 and result['recognition']['total_ms']==0
    native.close()


def test_unreadable_trace_reports_incomplete_without_false_zero_or_input_evidence_change(tmp_path,monkeypatch):
    path=tmp_path/'maafw.log'
    native=collector(path)
    saved=native.tasker._labyrinth_input_evidence
    path.write_text(capture(5),encoding='utf-8')
    original=Path.open
    def unreadable(candidate,*args,**kwargs):
        if candidate==path:raise PermissionError('synthetic private text must not escape')
        return original(candidate,*args,**kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path,'open',unreadable)
        with pytest.raises(RuntimeError,match='^native_trace_incomplete$'):native.finish_native_trace()
    assert native.timings.payload()['screenshot'] is None
    assert native.tasker._labyrinth_input_evidence is saved and saved=={}
    assert native.trace_diagnostics()['issues']==['trace_read_failed']
    with pytest.raises(RuntimeError,match='native_trace_incomplete'):native.finish_native_trace()
    assert native.timings.payload()['screenshot']['count']==1
    native.close()


def test_read_failure_after_complete_line_does_not_recount_that_line(tmp_path,monkeypatch):
    path=tmp_path/'maafw.log'
    native=collector(path)
    path.write_text(capture(2)+capture(3),encoding='utf-8')
    original=Path.open
    class FaultyReader:
        def __init__(self,handle):self.handle=handle;self.calls=0
        def __enter__(self):return self
        def __exit__(self,*args):return self.handle.__exit__(*args)
        def __getattr__(self,name):return getattr(self.handle,name)
        def readline(self):
            self.calls+=1
            if self.calls==2:raise OSError('synthetic read failure')
            return self.handle.readline()
    with monkeypatch.context() as patch:
        patch.setattr(Path,'open',lambda candidate,*args,**kwargs:
            FaultyReader(original(candidate,*args,**kwargs)) if candidate==path else original(candidate,*args,**kwargs))
        with pytest.raises(RuntimeError,match='native_trace_incomplete'):native.finish_native_trace()
    with pytest.raises(RuntimeError,match='native_trace_incomplete'):native.finish_native_trace()
    assert native.timings.payload()['screenshot']['count']==2
    assert native.timings.payload()['screenshot']['total_ms']==5
    native.close()


@pytest.mark.parametrize('replacement',(capture(9),capture(999)*5))
def test_truncation_or_overwrite_is_incomplete_and_never_replays_old_bytes(tmp_path,replacement):
    path=tmp_path/'maafw.log'
    path.write_text(capture(8),encoding='utf-8')
    native=collector(path)
    append(path,capture(2))
    native.finish_native_trace()
    path.write_text(replacement,encoding='utf-8')
    with pytest.raises(RuntimeError,match='native_trace_incomplete'):native.finish_native_trace()
    assert native.trace_diagnostics()['issues']==['trace_truncated_or_rewritten']
    append(path,capture(3))
    with pytest.raises(RuntimeError,match='native_trace_incomplete'):native.finish_native_trace()
    assert native.timings.payload()['screenshot']['count']==2
    assert native.timings.payload()['screenshot']['total_ms']==5
    native.close()


def test_unreliable_identity_and_lost_rotation_are_explicitly_incomplete(tmp_path,monkeypatch):
    path=tmp_path/'maafw.log'
    path.write_text(capture(2),encoding='utf-8')
    native=collector(path)
    original=os.fstat
    with monkeypatch.context() as patch:
        patch.setattr(os,'fstat',lambda handle:SimpleNamespace(st_ino=0,st_dev=0,st_size=original(handle).st_size))
        with pytest.raises(RuntimeError,match='native_trace_incomplete'):native.finish_native_trace()
    assert 'trace_identity_unavailable' in native.trace_diagnostics()['issues']
    path.unlink()
    with pytest.raises(RuntimeError,match='native_trace_incomplete'):native.finish_native_trace()
    assert 'trace_file_missing' in native.trace_diagnostics()['issues']
    assert native.timings.payload()['screenshot'] is None
    native.close()
