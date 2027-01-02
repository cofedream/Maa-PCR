"""Simulated transport. No SDK connection, display or input device is used."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa import native
from pcr_maa.labyrinth.guarded_capture import CheckedCapture


@pytest.fixture
def guarded(monkeypatch):
    calls, checks = [], []
    def job(*args):
        calls.append(args)
        return NS(succeeded=True, get=lambda: NS(shape=(720, 1280, 3)))
    transport = NS(post_click=job, post_swipe=job, post_shell=job, post_screencap=job, connected=True, uuid='fake')
    display = NS(matches=lambda: checks.pop(0), close=lambda: calls.append('closed'))
    monkeypatch.setattr(native, 'wait_job', lambda task, **kw: task)
    # Avoid native controller allocation in the simulated transport.
    value = object.__new__(CheckedCapture)
    value.failed = value.observed = value.readonly = False
    value.display, value.transport = display, transport
    value.confirm_focus = None
    value._handle = None
    value._own = False
    return value, calls, checks


def test_no_input_before_an_observed_verified_frame_or_after_switch(guarded):
    guard, calls, checks = guarded
    assert not guard.click(10, 11) and not calls
    checks.extend([True, True, True, True, False])
    guard.screencap()
    assert guard.click(10, 11)
    assert guard.swipe(1, 2, 3, 4, 120)
    assert not guard.click(10, 12)
    assert not guard.swipe(1, 2, 4, 5, 80)
    assert not guard.connected() and guard.failed and not checks
    assert calls == [(), (10, 11), (1, 2, 3, 4, 120)]


def test_switch_during_capture_discards_even_a_valid_frame(guarded):
    guard, calls, checks = guarded
    checks.extend([True, False])
    with pytest.raises(RuntimeError, match='capture_display_changed'):
        guard.screencap()
    with pytest.raises(RuntimeError):
        guard.screencap()
    assert not guard.observed and not guard.click(1, 1) and calls == [()]


def test_read_only_transport_cannot_forward_actions(guarded):
    guard, calls, checks = guarded
    guard.readonly = True
    checks.extend([True] * 3)
    guard.screencap()
    assert not guard.click(1, 2) and not guard.swipe(1, 2, 3, 4, 120)
    assert not guard.stop_app('other') and not guard.start_app('other')
    assert guard.shell('input tap 1 2', 1000) is None
    assert calls == [()]


def test_timeout_cannot_replay_input(guarded, monkeypatch):
    guard, calls, checks = guarded
    checks.extend([True] * 3)
    guard.screencap()
    def timeout(*args, **kwargs):
        raise TimeoutError
    monkeypatch.setattr(native, 'wait_job', timeout)
    assert not guard.click(4, 5) and not guard.click(4, 5)
    assert calls == [(), (4, 5)]
    assert guard.failed


@pytest.mark.parametrize('when', ['frame', 'input'])
def test_default_screen_must_still_show_the_game(guarded, when):
    guard, calls, checks = guarded
    checks.extend([True] * 7)  # The package mapping remains cached on display 0.
    foreground = when == 'input'
    guard.confirm_focus = lambda: foreground
    if when == 'frame':
        with pytest.raises(RuntimeError, match='capture_display_changed'):
            guard.screencap()
    else:
        guard.screencap()
        foreground = False
    assert not guard.click(3, 4) and not guard.swipe(5, 6, 7, 8, 120)
    assert guard.failed and calls == [()]


def test_default_focus_query_errors_are_terminal(guarded):
    guard, calls, checks = guarded
    checks.extend([True] * 6)
    guard.screencap()
    def unreadable():
        raise OSError('foreground query failed')
    guard.confirm_focus = unreadable
    assert not guard.click(4, 5)
    assert guard.failed and calls == [()]


def test_shell_timeout_invalidates_the_observed_frame(guarded):
    guard, calls, checks = guarded
    checks.extend([True] * 3)
    guard.screencap()

    def timeout(*args, **kwargs):
        raise TimeoutError

    guard.transport.post_shell = timeout
    assert guard.shell('dumpsys window windows', 5000) is None
    assert guard.failure_reason == 'shell_TimeoutError'
    assert not guard.observed and not guard.click(2, 3)
    assert calls == [()]


def test_transient_focus_loss_requires_a_fresh_verified_frame(guarded):
    guard, calls, checks = guarded
    state = {'focus': False}
    guard.confirm_focus = lambda: state['focus']
    checks.extend([True] * 2)
    with pytest.raises(RuntimeError, match='capture_display_changed'):
        guard.screencap()
    assert guard.failed and guard.failure_reason == 'foreground_not_game'
    assert not guard.click(1, 1)  # no input before a new verified frame
    state['focus'] = True
    checks.extend([True] * 3)
    guard.screencap()
    assert not guard.failed and guard.failure_reason is None
    assert guard.click(2, 3)
    # The first rejected frame still reached the transport; no input follows it.
    assert calls == [(), (), (2, 3)]
