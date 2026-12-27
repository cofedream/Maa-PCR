"""Offline reroll chain, including the real ledger and HTTP response handling."""
import json
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth.acquisition import ProtocolAcquisitionPort
from pcr_maa.labyrinth.batch import Batch, Binding, BatchStopped
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.restart import is_closed_run_history
from pcr_maa.preset_execution import Journal
from test_labyrinth import map_nodes
from test_labyrinth_gateway_readback import reply, wire


def top(enter_id=0, *, unlocks=(11, 21, 31, 41), difficulty=1):
    return reply(dict(enter_id=enter_id, guild_id=3, difficulty=difficulty,
                      labyrinth_enhance_node_list=list(unlocks)))


def nodes(boss=1):
    return [node.payload() for node in map_nodes(1, template=True, boss3=boss)]


def created(enter_id, boss=1):
    return reply(dict(enter_id=enter_id, map_list=nodes(boss), item_list=[dict(id=99013, stock=42)]))


def resumed(boss=1, block=101):
    return reply(dict(block_id=block, guild_id=3, map_list=nodes(boss)))


def run(tmp_path, wire, *, limit=2, mode='smart_score', target=12000, hook=None, stop=None):
    route = dict(mode=mode, perfect_start=True, area3_bosses=[312505], area5_bosses=[],
                 third_choice='relic')
    if mode == 'smart_score':
        route.update(target_score=target, score_max_rerolls=limit,
                     score_screening='smart', score_action='opening' if limit else 'hint')
    settings = Settings.parse(dict(version=1, difficulty=1, goals=[dict(guild_id=3, clears=1)],
                                   max_attempts=limit+1, reroll=bool(limit), route=route))
    binding = Binding(123, 'offline')
    def stopped():
        return False
    stopped.paused_seconds = 0
    port = ProtocolAcquisitionPort(wire.client, SimpleNamespace(), binding, stopped=stop or stopped)
    port.timings = wire.client.timings
    journal = Journal(tmp_path)
    logs = []
    def log(line):
        logs.append(line)
        if hook:
            hook(line, port)
    def handoff(route, batch):
        snapshot = port.require_created_opening(port.openings[route.enter_id], batch=batch)
        assert snapshot.protocol_current_block_source == 'protocol_resume'
        assert snapshot.protocol_current_block_id == 101
        raise BatchStopped('offline_handoff_boundary')
    port.handoff = handoff
    try:
        result = Batch(settings, port, journal, binding, stopped=port.stopped, log=log).run()
    finally:
        port.close()
    record = tmp_path/'runs'/result['run_id']/'events.jsonl'
    with journal.locked():
        rows = journal.recent_events(100)
    return SimpleNamespace(outcome=result['outcome'], ledger=rows, logs=logs, port=port, settings=settings,
                           events=[json.loads(line) for line in record.read_text(encoding='utf8').splitlines()])


@pytest.mark.parametrize('mode', ['template', 'smart_score'])
def test_only_rejections_use_enter_map_and_one_retire_readback(tmp_path, wire, mode):
    wire.replies = [top(), created(1), top(1), reply(dict(reward_list=[dict(id=99013, count=1, stock=43)])), top(), created(2, 4), top(2),
                    top(2), resumed(4), top(2)]
    result = run(tmp_path, wire, mode=mode)
    assert result.outcome == 'offline_handoff_boundary'
    assert wire.calls == ['top', 'enter', 'top', 'retire', 'top', 'enter', 'top', 'top', 'resume', 'top']
    assert result.ledger[3]['result']['idle_verified'] is True
    assert result.ledger[3]['result']['enter_id'] == 1
    assert [r['operation'] for r in result.ledger[::2]] == ['enter', 'retire', 'enter']


@pytest.mark.parametrize('mode', ['template', 'smart_score'])
def test_limit_keeps_last_map_after_full_readback(tmp_path, wire, mode):
    wire.replies = [top(), created(1), top(1), reply(dict(reward_list=[dict(id=99013, count=1, stock=43)])), top(), created(2), top(2),
                    top(2), resumed(), top(2)]
    result = run(tmp_path, wire, mode=mode, limit=1)
    assert result.outcome == ('reroll_attempt_limit' if mode == 'template' else 'score_filter_reroll_limit')
    assert wire.calls.count('retire') == 1 and wire.calls.count('enter') == 2
    assert wire.calls[-3:] == ['top', 'resume', 'top']


@pytest.mark.parametrize('mode', ['template', 'smart_score'])
def test_idle_gateway_archives_without_claiming_success_and_charges_retry(tmp_path, wire, mode):
    wire.replies = [top(), reply(status=502, size=253), top(), top(), created(2), top(2),
                    top(2), resumed(), top(2)]
    result = run(tmp_path, wire, mode=mode, limit=1)
    assert result.outcome == ('reroll_attempt_limit' if mode == 'template' else 'score_filter_reroll_limit')
    assert wire.calls == ['top', 'enter', 'top', 'top', 'enter', 'top', 'top', 'resume', 'top']
    pending, history, next_attempt, confirmed = result.ledger
    assert is_closed_run_history(history, pending)
    assert history['evidence']['session_reestablished'] is True
    assert pending['operation_id'] != next_attempt['operation_id'] == confirmed['operation_id']
    if mode == 'smart_score':
        retries = [r for r in result.events if r['stage'] == 'score_gateway_retry']
        assert len(retries) == retries[0]['rerolls'] == 1
        assert retries[0]['operation_id'] == pending['operation_id']
        assert not any(r['stage'] == 'score_retired' for r in result.events)


@pytest.mark.parametrize('second', [False, True])
def test_gateway_active_never_retires_or_starts_a_second_map(tmp_path, wire, second):
    wire.replies = [top(), reply(status=502)] + ([top()] if second else []) + [top(88)]
    result = run(tmp_path, wire)
    assert result.outcome == 'gateway_active_run'
    assert wire.calls.count('enter') == 1 and 'retire' not in wire.calls
    assert len(result.ledger) == 1 and result.ledger[0]['state'] == 'in_flight'


@pytest.mark.parametrize('limit', [0, 2])
def test_no_unbounded_gateway_loop(tmp_path, wire, limit):
    wire.replies = [top(), reply(status=502), top(), top(), reply(status=502), top(), top()]
    result = run(tmp_path, wire, limit=limit)
    assert result.outcome == ('network_failed' if not limit else 'gateway_retry_exhausted')
    assert wire.calls.count('enter') == (1 if not limit else 2)
    assert 'retire' not in wire.calls
    assert all(is_closed_run_history(b, a) for a, b in zip(result.ledger[::2], result.ledger[1::2]))


@pytest.mark.parametrize('fault', ['duplicate','start','missing_boss','link','identity'])
def test_bad_creation_never_becomes_rejection(tmp_path, wire, fault):
    values = nodes()
    if fault == 'duplicate':
        values.append(values[0])
    if fault == 'start':
        values[0]['block_type'] = 6
    if fault == 'missing_boss':
        values[-1].pop('quest_id')
    if fault == 'link':
        values[0]['next_block_id_list'] = [999]
    wire.replies = [top(), reply(dict(enter_id=1, map_list=values)), top(2 if fault == 'identity' else 1)]
    result = run(tmp_path, wire)
    assert result.outcome in ('map_invalid','opening_ack_unknown','enter_identity_unknown')
    assert wire.calls == ['top', 'enter', 'top']


@pytest.mark.parametrize('fault', ['generation', 'intervening', 'account', 'pause'])
def test_precommit_revalidation_after_slow_or_changed_session(tmp_path, wire, fault):
    wire.replies = [top(), created(1), top(1), top(1), resumed(block=102), top(1)]
    def change(line, port):
        if '准备重刷' not in line:
            return
        if fault == 'generation':
            port.client._session_generation = object()
        if fault == 'intervening':
            port.client.request_sequence += 1
        if fault == 'account':
            port.client.auth.viewer_id = 999
        if fault == 'pause':
            port.stopped.paused_seconds += 1
    result = run(tmp_path, wire, hook=change)
    assert result.outcome in ('opening_creation_unknown','protocol_binding_unknown','mid_run_not_supported')
    assert 'retire' not in wire.calls
    assert ('resume' in wire.calls) == (fault == 'pause')
    assert len(result.ledger) == 2


def test_unknown_retire_readback_blocks_restart(tmp_path, wire):
    wire.replies = [top(), created(1), top(1), reply({}), top(1)]
    result = run(tmp_path, wire)
    assert result.outcome == 'adapter_failed'
    assert wire.calls == ['top','enter','top','retire','top']
    assert result.ledger[-1]['operation'] == 'retire' and result.ledger[-1]['state'] == 'in_flight'
    assert run(tmp_path, wire).outcome == 'blocked_in_flight'
    assert wire.calls.count('enter') == wire.calls.count('retire') == 1


def test_pause_readback_stop_is_not_shielded_before_retire_intent(tmp_path, wire):
    from pcr_maa.labyrinth.owned_runtime import StopSignal
    import io
    stop = StopSignal(io.StringIO())
    wire.replies = [top(), created(1), top(1), top(1), resumed(), top(1)]
    def change(line, port):
        if '准备重刷' in line:
            stop.paused_seconds += 1
            original = port.read_opening
            def paused_read(enter):
                result = original(enter)
                stop.request()
                return result
            port.read_opening = paused_read
    result = run(tmp_path, wire, hook=change, stop=stop)
    assert result.outcome == 'stopped'
    assert len(result.ledger) == 2
    assert 'retire' not in wire.calls and 'resume' in wire.calls


@pytest.mark.parametrize('failure', ['idle_at_limit', 'retry_after', 'connection_lost'])
def test_legacy_outer_retry_loop_does_not_reset_after_enter(tmp_path, wire, failure):
    from pcr_maa.labyrinth.owned_runtime import OwnedRuntime
    from requests import Timeout
    errors = dict(idle_at_limit=[reply(status=502), top(), top()],
                  retry_after=[reply(status=503, headers={'Retry-After': '60'})],
                  connection_lost=[Timeout('offline')])
    wire.replies = [top(), created(1), top(1), reply(dict(reward_list=[dict(id=99013, count=1, stock=43)])), top()] + errors[failure]
    result = run(tmp_path, wire, mode='template', limit=1)
    assert result.port.entry_started and wire.calls.count('enter') == 2
    owner = object.__new__(OwnedRuntime)
    owner.stop = lambda: False
    owner.request = SimpleNamespace(settings=result.settings)
    def attempt(*args):
        calls.append(1)
        owner.last_stage = 'opening'
        owner.port = result.port
        return dict(outcome=result.outcome, completed={3: 0}, batch_complete=False), True
    owner._protocol_attempt = attempt
    owner._wait_retry = lambda: True
    owner._retry_ledger_reconcilable = lambda ledger: True
    owner._progress = lambda progress: None
    calls = []
    outcome = owner._protocol_retry_loop(None, None, None)
    assert outcome['outcome'] in ('network_failed', 'network_or_protocol_failed')
    assert len(calls) == 1


@pytest.mark.parametrize('change', [False, True])
def test_accepted_forecast_reused_only_with_identical_verified_inputs(tmp_path, wire, monkeypatch, change):
    from pcr_maa.labyrinth import score_planning
    original = score_planning.plan_score
    scores = []
    def counted(*args, **kwargs):
        scores.append(kwargs['state']['enhance_node_ids'])
        return original(*args, **kwargs)
    monkeypatch.setattr(score_planning, 'plan_score', counted)
    actual = top(1, unlocks=[11]) if change else top(1)
    wire.replies = [top(), created(1, 4), top(1), actual, resumed(4), actual]
    result = run(tmp_path, wire, target=1)
    assert result.outcome == 'offline_handoff_boundary'
    assert scores == [(11,21,31,41)] + ([(11,)] if change else [])
    assert 'retire' not in wire.calls


def test_unverified_enhancements_only_use_full_reads_for_soft_rejection(tmp_path, wire):
    wire.replies = [top(unlocks=[]), created(1, 4), top(1), top(1), resumed(4), top(1),
                    top(1), reply(dict(reward_list=[dict(id=99013, count=1, stock=43)])), top(), top(), created(2, 4), top(2), top(2), resumed(4), top(2)]
    result = run(tmp_path, wire, limit=1, target=50000)
    assert result.outcome == 'score_opening_below_floor'
    assert wire.calls[:7] == ['top', 'enter', 'top', 'top', 'resume', 'top', 'top']
    assert wire.calls.count('retire') == 1 and wire.calls.count('resume') == 2


def test_opening_progress_stop_does_not_charge_an_unsent_reservation(tmp_path, wire):
    wire.replies = [top()]
    def stop():
        return stop.requested
    stop.requested = False
    def request(line, port):
        if '开始第 1 次开局' in line:
            stop.requested = True
    result = run(tmp_path, wire, stop=stop, hook=request)
    assert result.outcome == 'stopped'
    assert not result.ledger and wire.calls == ['top']
    assert not any(r['stage'] == 'score_ticket' for r in result.events)


def test_long_screening_summary_counts_only_actual_requests(tmp_path, wire):
    wire.replies = [top()]
    for enter in range(1, 51):
        wire.replies.extend([created(enter), top(enter), reply(dict(reward_list=[dict(id=99013, count=1, stock=43)])), top()])
    wire.replies.extend([created(51), top(51), top(51), resumed(), top(51)])
    result = run(tmp_path, wire, limit=50)
    assert result.outcome == 'score_filter_reroll_limit'
    summary, = [line for line in result.logs if '筛图统计' in line]
    assert '已退 50 张' in summary and '4.0 次' in summary


def test_refund_verifies_preopening_balance_without_extra_reads(tmp_path, wire):
    opening = reply(dict(enter_id=1, map_list=nodes()))
    credit = reply(dict(reward_list=[dict(id=99013, stock=43, count=1)]))
    wire.replies = [top(), opening, top(1), credit, top(), created(2, 4), top(2),
                    top(2), resumed(4), top(2)]
    result = run(tmp_path, wire)
    assert not wire.auth and wire.calls.count('enter') == 2 and wire.calls.count('retire') == 1
    assert result.ledger[3]['result']['refund'] == dict(enter_id=1, expected=43, after=43, source='retire')
