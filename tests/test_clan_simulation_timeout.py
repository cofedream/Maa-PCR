"""Offline diagnostics for a missing result after an acknowledged simulation."""
import json
import os
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa import clan_battle_native as backend, native
from pcr_maa.clan_battle_recovery import ClanDisconnected
from test_clan_pause_retry_receipt import retry_trial


TIMEOUT = 'clan_battle_simulation_result_timeout'
STATIC = 'clan_battle_simulation_result_static'
SECOND = 1_000_000_000


def failed_wait(monkeypatch, trial, error, *, count=0, elapsed=360):
    now = 1_750_000_000 * SECOND
    trial.port.sequence = 433 - count

    def wait(names, *, seconds):
        nonlocal now
        assert (names, seconds) == (['CBPage_result'], 360)
        trial.calls.append('wait')
        trial.port.sequence += count
        now += elapsed * SECOND
        raise error

    monkeypatch.setattr(backend, 'time', NS(time_ns=lambda: now))
    monkeypatch.setattr(trial.port, 'wait', wait)
    with pytest.raises(RuntimeError) as caught:
        trial.port._start_and_read_bound(trial.plan)
    assert trial.calls == ['arm', 'CBStart', 'wait']
    assert getattr(trial.port, '_simulation_result_receipt', None) is None
    return caught.value


def test_simulation_timeout_preserves_cause_without_evidence(monkeypatch, retry_trial):
    error = RuntimeError('guide_trial_page_timeout')
    caught = failed_wait(monkeypatch, retry_trial, error)
    assert str(caught) == TIMEOUT and caught.__cause__ is error


@pytest.mark.parametrize('error', [
    ClanDisconnected({}, 'sent'), RuntimeError('clan_battle_disconnected_6002:battle_start=sent'),
    RuntimeError('guide_trial_page_unknown:GTChoose'), RuntimeError('stop_requested')])
def test_other_final_wait_errors_propagate(monkeypatch, retry_trial, error):
    assert failed_wait(monkeypatch, retry_trial, error) is error


def test_opening_timeout_is_not_a_missing_settlement(monkeypatch, retry_trial):
    error = RuntimeError('guide_trial_page_timeout')
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(retry_trial.port, 'run', fail)
    with pytest.raises(RuntimeError) as caught:
        retry_trial.port._start_and_read_bound(retry_trial.plan)
    assert caught.value is error


def saved_tail(directory, fault):
    image = np.full((720, 1280, 3), 35, np.uint8)
    assert native.write_png(directory / 'sample.png', image)
    png = (directory / 'sample.png').read_bytes()
    if fault == 'unreadable':
        png = png[:32]
    end = (1_750_000_000 + 360) * SECOND
    for number in range(402, 434):
        nodes = [dict(name=name, completed=True, action=dict(name=name, success=True))
                 for name in ('GTChoose', 'GTUnknown')]
        receipt = dict(tasker_inited=True, native_ok=True, task_id=number, nodes=nodes)
        data = png
        stamp = end - (434 - number) * (SECOND // 5 if fault == 'brief' else SECOND)
        if fault == 'old':
            stamp -= 400 * SECOND
        if fault == 'gap' and number <= 420:
            stamp -= 10 * SECOND
        if number == 420:
            if fault == 'changed':
                image[3, 4, 0] += 1
                assert native.write_png(directory / 'other.png', image)
                data = (directory / 'other.png').read_bytes()
            elif fault == 'other_page':
                nodes[-1]['name'] = 'CBPage_result'
            elif fault == 'incomplete':
                nodes[-1]['completed'] = False
            elif fault == 'failed':
                receipt['native_ok'] = False
            elif fault == 'reused_task':
                receipt['task_id'] -= 1
        for extension, payload in [('png', data), ('json', json.dumps(receipt).encode())]:
            path = directory / f'{number:03d}-GTChoose.{extension}'
            if number == 420 and fault == 'missing_' + extension:
                continue
            path.write_bytes(b'{' if number == 420 and extension == 'json' and fault == 'corrupt' else payload)
            os.utime(path, ns=(stamp, stamp))


@pytest.mark.parametrize('fault', [
    None, 'changed', 'brief', 'old', 'gap', 'unreadable', 'other_page', 'incomplete', 'failed',
    'reused_task', 'missing_json', 'missing_png', 'corrupt', 'previous_wait'])
def test_only_a_long_consecutive_identical_tail_is_static(monkeypatch, retry_trial, fault):
    saved_tail(retry_trial.port.directory, fault)
    error = RuntimeError('guide_trial_page_timeout')
    caught = failed_wait(monkeypatch, retry_trial, error, count=31 if fault == 'previous_wait' else 32)
    assert str(caught) == (STATIC if fault is None else TIMEOUT)
    assert caught.__cause__ is error
