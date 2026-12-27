"""Synthetic stopped-run and Owner reads. No connection or game input."""
from copy import deepcopy
from datetime import timedelta
import json
import os
from types import SimpleNamespace

import numpy as np
import pytest

from pcr_maa import alpha_owner, clan_battle_batch as batch, clan_battle_interruption as review, native
from pcr_maa.clan_battle_daily_native import NativeClanDailyAdapter
from pcr_maa.labyrinth import profile
from pcr_maa.preset_execution import Journal
from test_clan_battle_batch import NOW, Port, daily_request, ledgers, run
from test_clan_consumption_consent import ConsentPort, approval


def receipt(task, *nodes):
    return dict(native_ok=True, tasker_inited=True, task_id=task, nodes=[
        dict(name=name, completed=True, action=dict(name=name, success=True),
             recognition=dict(best=dict(detail=detail))) for name, detail in nodes])


def observed(value, task):
    row = deepcopy(value)
    def evidence(page):
        return dict(page=page, calibration_id='test', frame_pixel_sha256='a' * 64)
    bosses = [{k: boss[k] for k in ('available', 'boss', 'phase', 'round')} for boss in row['bosses']]
    lobby = dict(page='lobby', evidence=evidence('lobby'), bosses=bosses, cp=900,
        remaining_count=3, carry_count=0, period=row['period'])
    empty = dict(page='carry_empty', evidence=evidence('carry_empty'), carry_stock_indices=[])
    row['cp_evidence'] = receipt(task, ('GTChoose', {}), ('CBPage_lobby', lobby))
    row['reset_evidence'] = dict(account={'player': row['account_id']},
        inventory=receipt(task + 100, ('CBPage_carry_empty', empty)),
        consumption_history=dict(source='journal_and_live_counter', settled_regular_intents=[],
            external_regular_observed_slots=[], external_regular_unconfirmed=False, pending_result_intent=None),
        observation_window=dict(started_at=row['observed_at'], ended_at=row['observed_at']))
    return row


def stopped_run(parent, intent):
    folder = parent / ('run-' + '1' * 32)
    folder.mkdir(parents=True)
    binding = {k: intent[k] for k in batch.BINDING_KEYS}
    result = dict(binding, outcome='stopped', operation=batch.OPERATION, consumption_sent=True,
        unsettled_step='waiting_for_result', attempts=[], regular_settled=0, carryover_settled=0,
        external_regular_observed=0, remaining_count=3, cp=900, error='clan_battle_daily_result_static')
    report = dict(outcome='stopped', selected_modules=[batch.OPERATION], steps=[dict(result=result, status='stopped')])
    token, ready = intent['intent_id'], intent['ready']
    formation = dict(page='formation', formal=True, battle_kind='regular', opening_anchor=dict(start_token=token),
        support_unit_id=None, support_owner_viewer_id=None,
        **{k: ready[k] for k in ('period', 'boss', 'phase', 'round', 'instance_id', 'unit_ids', 'stars')})
    opening = dict(formal=True, paused=True, opening_owner_bound=True, opening_action_kind='regular',
        opening_start_seconds=90, opening_start_token=token, intent_id=token, unit_ids=ready['unit_ids'])
    start = receipt(1, ('CBStart', formation), ('CBDailyStartConfirmation', dict(page='start_confirmation', intent_id=token)),
        ('CBDailyPauseOpening', {}), ('CBOpeningRead', opening))

    def put(name, value, seconds):
        path = folder / name
        path.write_bytes(value if type(value) is bytes else json.dumps(value).encode())
        stamp = (NOW + timedelta(seconds=seconds)).timestamp()
        os.utime(path, (stamp, stamp))
    assert native.write_png(folder / 'sample.png', np.zeros((720, 1280, 3), np.uint8))
    png = (folder / 'sample.png').read_bytes()
    put('001-CBStart.json', start, 1)
    put('002-CBResumeOpening.json', receipt(2, ('CBResumeOpening', {})), 2)
    put('002-CBResumeOpening.png', png, 2)
    for number in range(3, 35):
        put(f'{number:03d}-GTChoose.json', receipt(number, ('GTChoose', {}), ('GTUnknown', {})), 327 + number)
        put(f'{number:03d}-GTChoose.png', png, 327 + number)
    put('report.json', report, 362)
    return folder


@pytest.fixture
def pending(tmp_path, daily_request, monkeypatch):
    monkeypatch.setattr(profile, 'profile_player_id', lambda r: int(r['player']))
    original = ConsentPort(daily_request)
    original.fail = 'guide_trial_page_timeout'
    original.observe = lambda binding: observed(Port.observe(original, binding), 1)
    original.prepare_change = lambda ready, _: ready['evidence'].update(calibration_id='test', prepared_at=NOW.isoformat())
    result, _ = run(tmp_path, daily_request, original)
    assert result['consumption_sent'] and len(original.executions) == 1
    intent, = original.executions
    path, = ledgers(tmp_path)
    work = tmp_path / 'supported-daily-work'
    prior = stopped_run(work, intent)
    port = object.__new__(NativeClanDailyAdapter)
    port.directory = work / ('run-' + '2' * 32)
    port.started, port.pending, port.battle_start = False, None, 'not_sent'
    port.plan, port.stocks = daily_request['slot_plans']['1'], []
    port.checkpoint = lambda: None
    port.bind_history = lambda *args: None
    port.account_binding_valid = lambda plan: True
    port.consumption_binding = original.consumption_binding
    port.request = daily_request
    calls = []
    original.clock += timedelta(seconds=400)

    def observe(binding):
        original.clock += timedelta(seconds=1)
        calls.append('read')
        return observed(Port.observe(original, binding), len(calls) + 10)

    def approve(key, preview):
        calls.append(deepcopy(preview))
        answer = approval(preview, key, 'c' * 32)
        answer['invocation_id'] = 'd' * 32
        return answer

    port.now, port.observe, port.consumption_consent = original.now, observe, approve
    return SimpleNamespace(port=port, prior=prior, path=path, calls=calls, intent=intent,
        run=lambda: run(tmp_path, daily_request, port, now=port.now())[0])


def test_separate_interruption_review_preserves_unknown_and_requires_new_consent(tmp_path, daily_request, pending):
    before = pending.path.read_bytes()
    result = pending.run()
    assert result['outcome'] == 'interruption_reviewed' and result['consumption_sent'] is False
    assert result['attempts'] == [] and result['regular_settled'] == result['carryover_settled'] == 0
    assert len(pending.calls) == 3 and pending.calls[::2] == ['read', 'read']
    preview = pending.calls[1]
    assert preview['kind'] == review.KIND and preview['max_count'] == 0
    assert preview['actions'][0]['source_intent_id'] == pending.intent['intent_id']
    assert pending.path.read_bytes().startswith(before)
    events = Journal(pending.path.parent).events()
    intent, event = events
    assert event['state'] == 'historical_unknown' and event['recovery']['battle_result'] == 'unknown'
    assert event['recovery']['input_sent'] and 'result' not in event
    assert batch._history(events, daily_request, batch._binding(daily_request, NOW)) == ({}, {}, set(), False, {})
    port = ConsentPort(daily_request)
    port.clock = pending.port.now() + timedelta(seconds=1)
    port.consent_fault = 'deny'
    rejected, _ = run(tmp_path, daily_request, port, now=port.now())
    assert not rejected['consumption_sent'] and not port.executions and port.confirmations[0]['kind'] == 'regular'
    assert Journal(pending.path.parent).events() == events
    port.consent_fault, port.issue = None, {1, 2, 3}
    complete, _ = run(tmp_path, daily_request, port, now=port.now())
    assert complete['regular_settled'] == complete['carryover_settled'] == 3
    assert len(port.executions) == 6 and port.executions[0]['intent_id'] != intent['intent_id']
    assert port.confirmations[2]['actions'][0]['source_intent_id'] == port.executions[0]['intent_id']


@pytest.mark.parametrize('fault', ['deny', 'reused_reply', 'spent', 'stock', 'account', 'instance', 'bad_lobby',
    'same_read', 'missing_frame', 'result', 'invalid_start', 'tamper', 'change_connection', 'old_plan', 'second_start'])
def test_failed_review_never_appends_or_starts(pending, fault):
    port, folder = pending.port, pending.prior
    before = pending.path.read_bytes()
    observe, approve = port.observe, port.consumption_consent

    def changed(binding):
        row = observe(binding)
        if len(pending.calls) == 3:
            if fault == 'spent':
                row['remaining_count'] = 2
            if fault == 'stock':
                row['carry_stock_indices'] = [2]
            if fault == 'account':
                row['reset_evidence']['account']['player'] = '456'
            if fault == 'instance':
                row['bosses'][0]['round'] += 1
            if fault == 'bad_lobby':
                row['cp_evidence']['nodes'][-1]['recognition']['best']['detail']['carry_count'] = 1
            if fault == 'same_read':
                row['cp_evidence']['task_id'] = 11
        return row

    def consent(key, preview):
        answer = approve(key, preview)
        if fault == 'deny':
            return None
        if fault == 'reused_reply':
            answer['invocation_id'] = 'b' * 32
        if fault == 'tamper':
            (folder / 'report.json').write_text('{}', encoding='utf-8')
        if fault == 'change_connection':
            port.consumption_binding = lambda: {}
        if fault == 'old_plan':
            answer['daily_plan_hash'] = 'a' * 64
        return answer

    port.observe, port.consumption_consent = changed, consent
    if fault == 'missing_frame':
        (folder / '033-GTChoose.png').unlink()
    if fault == 'result':
        (folder / 'result-unverified.json').write_text('{}', encoding='utf-8')
    if fault == 'invalid_start':
        (folder / '001-CBStart.json').write_text('{}', encoding='utf-8')
    if fault == 'second_start':
        (folder / '003-CBStart.json').write_text('{}', encoding='utf-8')
    result = pending.run()
    assert result['outcome'] == 'stopped' and result['error'] and not result['consumption_sent']
    assert pending.path.read_bytes() == before and len(pending.calls) <= 3


@pytest.mark.parametrize('key,value', [('max_count', 1), ('remaining_count', 2), ('cp', 899),
                                        ('kind', 'regular'), ('actions', [])])
def test_interruption_preview_rejects_wrong_budget(pending, key, value):
    assert pending.run()['outcome'] == 'interruption_reviewed'
    with pytest.raises(ValueError):
        alpha_owner.validate_clan_preview(dict(pending.calls[1], **{key: value}))
