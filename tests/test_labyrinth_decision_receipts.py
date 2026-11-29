import json
from datetime import datetime

from pcr_maa.labyrinth import decision_receipts


def lines(tmp_path):
    return [json.loads(line) for line in (tmp_path / 'decision-receipts.ndjson').read_text(encoding='utf-8').splitlines()]


def test_missing_state_only_logs_known_fields_once(tmp_path, monkeypatch):
    messages = []
    monkeypatch.setattr(decision_receipts.player_log, 'text', messages.append)
    trace = decision_receipts.DecisionReceipts(tmp_path)
    for index in range(3):
        trace.write('ticket_choice', 'missing_state', missing=['gold', 'private-token'],
                    request_id='private-token', frame=str(index) * 64)
    trace.write('ticket_choice', 'missing_state', missing=['region'])
    records = lines(tmp_path)
    assert [r['missing'] for r in records] == [['gold'], ['region']]
    assert len(messages) == 1 and '金币' in messages[0]
    assert all('request_id' not in r for r in records)
    assert 'private-token' not in str(records)


def test_adoptions_link_each_request_to_its_own_frame_and_advice(tmp_path, monkeypatch):
    messages = []
    monkeypatch.setattr(decision_receipts.player_log, 'text', messages.append)
    trace = decision_receipts.DecisionReceipts(tmp_path)
    for index in (1, 2):
        request = str(index) * 32
        for stage in ('submitted', 'suggested', 'adopted'):
            trace.write('unit_choice', stage, request_id=request, frame='a' * 64, action='select', choice_num=index)
    records = lines(tmp_path)
    assert [r['stage'] for r in records] == ['submitted', 'suggested', 'adopted'] * 2
    assert {r['request_id'] for r in records} == {'1' * 32, '2' * 32}
    assert all(r['frame'] == 'a' * 64 and datetime.fromisoformat(r['timestamp']).utcoffset() is not None for r in records)
    assert len(messages) == 1 and '第 1 项' in messages[0]


def test_errors_strip_local_paths_and_arbitrary_reason_text(tmp_path, monkeypatch):
    messages = []
    monkeypatch.setattr(decision_receipts.player_log, 'text', messages.append)
    trace = decision_receipts.DecisionReceipts(tmp_path)
    trace.write('service', 'unavailable', reason='decision_component_unavailable: labyrinth_decision_component_launch_failed: /private-token')
    trace.write('path', 'invalid_request', reason='invalid gold')
    trace.write('shop', 'rejected', reason='private-token', action='private-token', frame='private-token', choice_num=True)
    trace.write('private-token', 'invalid_request', reason='private-token')
    records = lines(tmp_path)
    assert [r['reason'] for r in records] == ['labyrinth_decision_component_launch_failed', 'invalid gold', 'unknown_reason']
    assert all(key not in records[-1] for key in ('choice_num', 'action', 'frame'))
    assert 'private-token' not in str(records) + str(messages)


def test_unwritable_receipt_does_not_interrupt_a_decision(tmp_path, monkeypatch):
    messages = []
    monkeypatch.setattr(decision_receipts.player_log, 'text', messages.append)
    occupied = tmp_path / 'file'
    occupied.write_text('unchanged', encoding='utf-8')
    trace = decision_receipts.DecisionReceipts(occupied)
    trace.write('unit_choice', 'adopted', action='select', choice_num=2)
    assert occupied.read_text(encoding='utf-8') == 'unchanged'
    assert len(messages) == 1 and '第 2 项' in messages[0]
