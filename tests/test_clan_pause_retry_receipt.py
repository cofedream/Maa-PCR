"""Exercise the simulation owner with synthetic Start and settlement receipts."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa import clan_battle, clan_battle_native as backend
from test_clan_battle_native import result_page_receipt
from test_clan_pause_retry import running_reader


@pytest.fixture
def retry_trial(monkeypatch, tmp_path):
    reader, _, _, _, _, observe = running_reader(monkeypatch)
    plan = reader.plan
    state = observe().detail
    nodes = [dict(name=name, completed=True, action=dict(name=name, success=True))
             for name in ('CBStart', 'CBPauseOpening', 'CBPauseRetry')]
    nodes.append(dict(name='CBOpeningMatch', completed=True,
                      recognition=dict(best=dict(detail=state))))
    start = dict(tasker_inited=True, native_ok=True, nodes=nodes)
    result = result_page_receipt(dict(period=plan['period'], phase=plan['phase'],
        boss=plan['boss'], simulation=True, damage=125,
        round=None, round_source='selected_difficulty',
        selected_difficulty=dict(phase=plan['phase'], boss=plan['boss'], simulation=True)))
    port = backend.NativeClanBattle(NS(), tmp_path,
        calibration=dict(version=2, auto_battle=dict(speeds=[2])), battle_speed=2)
    port.plan, port.characters = plan, reader
    trial = NS(port=port, plan=plan, start=start, state=state, result=result, calls=[], owner=True)

    def arm(token, *, start_seconds, action_kind):
        assert (token, start_seconds, action_kind) == (reader.opening_token, 90, 'simulation')
        trial.calls.append('arm')

    def run(node, *, click):
        assert (node, click) == ('CBStart', True)
        trial.calls.append(node)
        return start

    def wait(names, *, seconds):
        assert names == ['CBPage_result']
        trial.calls.append(names[0])
        port.last_receipt = result
        return names[0]

    monkeypatch.setattr(backend, 'uuid4', lambda: NS(hex=reader.opening_token))
    monkeypatch.setattr(port, 'arm_opening_start', arm)
    monkeypatch.setattr(port, 'verify_team', lambda _: dict(native_evidence=dict(synthetic=True)))
    monkeypatch.setattr(port, 'account_binding_valid', lambda selected: selected is plan and trial.owner)
    monkeypatch.setattr(port, 'run', run)
    monkeypatch.setattr(port, 'wait', wait)
    monkeypatch.setattr(port, 'checkpoint', lambda: pytest.fail('unexpected control input'))
    return trial


def test_verified_running_retry_only_waits_for_simulation_result(retry_trial):
    t = retry_trial
    outcome = t.port._start_and_read_bound(t.plan)
    assert t.calls == ['arm', 'CBStart', 'CBPage_result']
    assert not t.port.opening_paused and outcome['settings_evidence']['actions'] == []
    assert clan_battle._settings(outcome, t.plan)
    assert outcome['result_verified'] and outcome['damage'] == 125
    assert outcome['native_evidence']['start'] is t.start
    assert t.port._simulation_result_receipt is outcome['result_evidence'] is t.result


@pytest.mark.parametrize('fault', [
    'retry_ack', 'pause_ack', 'order', 'owner', 'token', 'initial_token', 'native_failed', 'match_incomplete'])
def test_running_retry_rejects_incomplete_or_unbound_start_before_waiting(retry_trial, fault):
    t = retry_trial
    nodes = t.start['nodes']
    if fault == 'retry_ack':
        del nodes[2]['action']['success']
    elif fault == 'pause_ack':
        nodes[1]['action']['success'] = False
    elif fault == 'order':
        nodes[1], nodes[2] = nodes[2], nodes[1]
    elif fault == 'owner':
        t.owner = False
    elif fault == 'token':
        t.state['opening_start_token'] = 'another-start'
    elif fault == 'initial_token':
        t.state['initial_hud']['opening_start_token'] = 'another-start'
    elif fault == 'native_failed':
        t.start['native_ok'] = False
    elif fault == 'match_incomplete':
        nodes[-1]['completed'] = False
    with pytest.raises(RuntimeError):
        t.port._start_and_read_bound(t.plan)
    assert t.calls == ['arm', 'CBStart']
    assert getattr(t.port, '_simulation_result_receipt', None) is None


@pytest.mark.parametrize('change', [dict(simulation=False), dict(boss=1), dict(period='2025-10')])
def test_running_retry_cannot_accept_formal_or_other_simulation_result(retry_trial, change):
    t = retry_trial
    backend._detail(t.result).update(change)
    with pytest.raises(RuntimeError, match='clan_battle_target_mismatch_or_not_simulation'):
        t.port._start_and_read_bound(t.plan)
    assert t.calls == ['arm', 'CBStart', 'CBPage_result']
    assert getattr(t.port, '_simulation_result_receipt', None) is None
