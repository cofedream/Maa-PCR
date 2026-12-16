from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import benchmark_performance as bench


def test_nearest_rank_and_median():
    assert bench.summary([20, *range(1, 20)]) == dict(n=20, median_ms=10.5, p95_ms=19, mean_ms=10.5)
    assert bench.summary([5])['p95_ms'] == 5


def sample():
    return dict(environment=dict(inference='CPU', fixtures='same-hash', rounds=2),
                observations=dict(slots=[18, 19, 18, 19]),
                metrics={'capture.saved': bench.summary([20, 30])})


def test_source_changes_are_allowed_but_evidence_must_match():
    baseline = sample()
    candidate = dict(deepcopy(baseline), source_sha256='candidate')
    candidate['metrics']['capture.saved'] = bench.summary([10, 15])
    row = bench.compare(baseline, candidate)['capture.saved']
    assert row == dict(before_ms=25, after_ms=12.5, change_pct=-50)
    for key, value in [
        ('environment', dict(baseline['environment'], inference='DirectML')),
        ('environment', dict(baseline['environment'], fixtures='other-hash')),
        ('observations', dict(slots=[18, 19, 18])),
        ('metrics', {'capture.saved': bench.summary([12])}),
        ('metrics', {}),
    ]:
        with pytest.raises(ValueError):
            bench.compare(baseline, dict(candidate, **{key: value}))


def test_benchmark_fingerprint_tracks_bytes_and_names(tmp_path):
    for name in ['a', 'b']:
        (tmp_path / name).write_bytes(b'first')
    assert bench.digest_files(tmp_path, ['a']) != bench.digest_files(tmp_path, ['b'])
    before = bench.digest_files(tmp_path, ['b', 'a'])
    assert bench.digest_files(tmp_path, ['a', 'b']) == before
    (tmp_path / 'a').write_bytes(b'second')
    assert bench.digest_files(tmp_path, ['a', 'b']) != before


def test_parent_requires_clean_exit_even_after_result_write(tmp_path, monkeypatch):
    output = tmp_path / 'bench'
    def child(cmd, **kwargs):
        assert kwargs['timeout'] == 30 and 'faulthandler' in cmd
        (output / 'worker.json').write_bytes(b'{}')
        return subprocess.CompletedProcess(cmd, 4)
    monkeypatch.setattr(sys, 'argv', ['bench', '--output', str(output), '--timeout', '30'])
    monkeypatch.setattr(subprocess, 'run', child)
    with pytest.raises(SystemExit, match='Worker exit 4'):
        bench.main()
    assert not (output / 'report.json').exists()
    with pytest.raises(FileExistsError):
        bench.main()


def test_public_frames_are_present():
    assert all((Path(bench.ROOT) / name).is_file() for name in bench.FRAMES.values())


def test_closed_trace_reads_rotations_without_copying_private_fields(tmp_path):
    log = tmp_path / 'maafw.log'
    backup = tmp_path / 'maafw.bak.2026.12.15-16.02.03.800.log'
    backup.write_text('[MaaNS::TaskNS::TaskBase::sleep] 200ms \n'
                      '[MaaNS::VisionNS::OCRer::analyze] private-text [cost=21ms]\n', encoding='utf-8')
    log.write_text('[MaaNS::TaskNS::TaskBase::sleep] 500ms\naccount-id=private-field\n', encoding='utf-8')
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    report = bench.summarize_trace(log)
    assert report['scope'] == 'native_logs' and report['trace']['files_read'] == 2
    assert report['metrics']['requested_node_delay']['total_ms'] == 700
    assert report['metrics']['ocr'] == dict(count=1, total_ms=21)
    assert report['metrics']['page_wait'] is None
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before
    assert 'private-' not in json.dumps(report) and str(tmp_path) not in str(report)
    with pytest.raises(ValueError):
        bench.summarize_trace(backup)
