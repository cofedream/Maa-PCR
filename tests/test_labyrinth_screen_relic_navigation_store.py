from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_relic_navigation_store import (
    mark_relic_closed, prepare_relic_close, read_relic_close, relic_context,
)
from test_labyrinth_screen_relic_offer_resume import checkpoint


def original(directory):
    row = checkpoint()
    state = row['state']
    state.update(owned_relic_ids=[40005, 21001, 21004, 23001], owned_unit_ids=[100101], gold=1000)
    state['move_target']['map'].update(gold=1000, relic_count=4, unit_count=1)
    before = deepcopy(state['last_after'])
    before['frame'] = '1' * 64
    row['pending'] = dict(id='2' * 32, before=before, action=deepcopy(before['candidate_actions'][2]))
    path = directory / 'current.json'
    path.write_text(json.dumps(row), encoding='utf-8')
    return row, path


def view(selected, read_id):
    return dict(scene='relic_obtained', handler='encounters', relic_id=selected['relic_id'],
                relic_name=selected['name'], quantity=1, remaining=1, added_relic_ids=[selected['relic_id']],
                inventory_added=True, candidate_actions=[dict(selected, type='close_relic')],
                frame='a'*64, result_frame='a'*64, result_read_id=read_id)


def prepare_read(selected):
    # The artwork can be bit-for-bit identical across independent Maa recognition tasks.
    return dict(view(selected, 100), first_read=view(selected, 99))


def test_independent_reads_of_obtained_relic_allow_only_one_informational_close(tmp_path):
    row, path = original(tmp_path)
    original_bytes = path.read_bytes()
    ctx = relic_context(tmp_path, 'test', 'test-device')
    pending = row['pending']
    award = prepare_read(pending['action'])
    assert relic_context(tmp_path, 'test', 'other-device') is None and read_relic_close(tmp_path, ctx) is None
    intent = prepare_relic_close(tmp_path, ctx, award)
    assert intent['status'] == 'prepared' and intent['operation_id'] == pending['id']
    assert intent['source_relic_id'] == pending['action']['relic_id']
    assert intent['action'] == dict(pending['action'], type='close_relic')
    assert intent['first_read'] == award['first_read'] and 'first_read' not in intent['award']
    assert read_relic_close(tmp_path, ctx) == intent
    with pytest.raises(BatchStopped, match='already_prepared'):
        prepare_relic_close(tmp_path, ctx, award)
    graph = deepcopy(ctx['state']['move_target']['map'])
    graph.update(current=5, frame_sha256='e' * 64, relic_count=5)
    arrived = dict(scene='map', handler='map', region=2, frame='e'*64, map_read_id=120,
                   map=graph, gold=1000, unit_count=1, relic_count=5)
    with pytest.raises(BatchStopped):
        mark_relic_closed(tmp_path, ctx, dict(arrived, region=3))
    with pytest.raises(BatchStopped):
        mark_relic_closed(tmp_path, ctx, dict(arrived, relic_count=4))
    receipt = mark_relic_closed(tmp_path, ctx, arrived)
    assert receipt == dict(intent, status='closed', after=arrived)
    assert mark_relic_closed(tmp_path, ctx, dict(arrived, map_read_id=121)) == receipt
    assert path.read_bytes() == original_bytes
    row['revision'] += 1
    path.write_text(json.dumps(row), encoding='utf-8')
    with pytest.raises(BatchStopped):
        read_relic_close(tmp_path, ctx)


@pytest.mark.parametrize('defect', ['task', 'name', 'quantity', 'added', 'other_item', 'choice', 'identity', 'frame'])
def test_wrong_or_unproven_relic_keeps_the_original_uncertain_selection(tmp_path, defect):
    row, path = original(tmp_path)
    ctx = relic_context(tmp_path, 'test', 'test-device')
    award = prepare_read(row['pending']['action'])
    if defect == 'task':
        award['result_read_id'] = award['first_read']['result_read_id']
    elif defect == 'name':
        award['first_read']['relic_name'] = '绯红太刀'
    elif defect == 'quantity':
        award['quantity'] = 2
    elif defect == 'added':
        award['inventory_added'] = False
    elif defect == 'other_item':
        award['first_read']['added_relic_ids'] = [23002]
    elif defect == 'choice':
        award['candidate_actions'][0]['choice_num'] = 1
    elif defect == 'identity':
        award['relic_id'] = 23002
    else:
        award['result_frame'] = '0' * 64
    initial = path.read_bytes()
    with pytest.raises(BatchStopped):
        prepare_relic_close(tmp_path, ctx, award)
    assert read_relic_close(tmp_path, ctx) is None and path.read_bytes() == initial
