"""Account-bound route reconstruction; all test inputs are files or plain Python graphs."""
from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_map_history as history


def _json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


@pytest.fixture(scope='module')
def original():
    root = Path(os.environ.get('PCR_LABYRINTH_R190_HISTORY',
                                Path(__file__).resolve().parents[1] / '.runtime/clan-nov28'))
    ledger = root / 'lab-onsite/audit/guild5-close_joined-r190-private.json'
    app = root / 'integration/lab/app'
    if not ledger.is_file() or not app.is_dir():
        pytest.skip('Original R190 checkpoint and GUI owner logs are not installed')
    row = _json(ledger)
    store = SimpleNamespace(**{key: row[key] for key in ('state', 'revision', 'run_id', 'binding')})
    record = history.read_area_map_history(app, store)
    assert record is not None
    return root, store, record


def test_four_verified_inputs_recover_fifth_column(original):
    _, store, record = original
    assert record['gui_run'] == 'c9c3878ded0f42e899aaeeebbd15bf91'
    assert record['owner_run'] == '3c9717216c754c9d9d4d741ee2d4f025'
    route = record['graph']['route_column']
    assert route == dict(region=2, column=5, run_id=store.run_id,
                         start_frame=store.state['area_transfer_receipt']['frames'][1],
                         frame=store.state['joined_receipt']['map_frame'])
    assert len(record['map_reads']) == 10
    steps = record['steps']
    assert [s['click'] for s in steps] == [200000362,200001087,200003000,200003479]
    assert [s['kind'] for s in steps] == ['link','normal','relic','normal']
    for step in steps:
        assert step['source_read'] < step['click'] < step['confirm'] < step['entry'] < step['outcome'] < step['arrival_read']
        assert step['source_frame'] != step['arrival_frame']


@pytest.fixture(scope='module')
def sdk_rows(original):
    root, store, record = original
    local = root / 'integration/lab/app/.runtime'
    span = history._signed_span(store)
    gui = local / 'player-logs/labyrinth' / record['gui_run']
    signed = history._gui_interval(gui, store, span[0]['map_reads'][0], span[1]['map_read_id'])
    logs = local / 'labyrinth-work/runs' / record['owner_run'] / 'native/maa'
    rows = history._owner_rows(logs, *signed, lambda: None)
    assert rows
    return span, rows


@pytest.mark.parametrize('change', ['missing_click','wrong_sibling','absent_confirm','cancel_point',
                                    'wrong_kind','different_start','unsigned_final'])
def test_changed_archived_move_does_not_advance(original, sdk_rows, change):
    _, store, _ = original
    span, rows = deepcopy(sdk_rows)
    if change == 'missing_click':
        rows[:] = [r for r in rows if r['task_id'] != 200000362]
    elif change == 'wrong_sibling':
        move = next(r for r in rows if r['task_id'] == 200000362)
        nodes = history._detail(next(r for r in rows if r['task_id'] == 200000353),history._READ)['nodes']
        history._detail(move,history._MOVE)['node'] = nodes[2]
    elif change == 'absent_confirm':
        rows[:] = [r for r in rows if r['task_id'] != 200000423]
    elif change in ('cancel_point','wrong_kind'):
        confirm = next(r for r in rows if r['task_id'] == 200000423)
        if change == 'cancel_point':
            confirm['action_details']['detail']['point'] = [490,489]
        else:
            history._detail(confirm,'LabySceneActionGuard')['payload']['node_type'] = 2
    elif change == 'different_start':
        span[0]['frames'][1] = '6'*64
    else:
        span[1]['map_frame'] = '7'*64
    assert history._route(rows,span,store.run_id) is None


@pytest.mark.parametrize('change', ['foreign_gui','other_owner','wrong_target','changed_status','unsettled','valid'])
def test_later_settled_event_requires_its_own_landing_and_receipt(original, change):
    # Use the real first post-event map with a SYNTHETIC second-read settlement.
    # The single post-7M capture does not itself settle R190.
    root, store, record = original
    attempt = root / 'lab-screen-run/direct-event-r190/attempt-1-7m.json'
    if not attempt.is_file():
        pytest.skip('Post-event map capture is not installed')
    observed = _json(attempt)
    current = observed['maps'][0]['graph']
    state = deepcopy(store.state)
    evidence = observed['sidecar']['event_battle']
    operation = 'b'*32
    evidence['source'].update(gui_run=record['gui_run'], owner_run=record['owner_run'], operation_id=operation)
    event = dict(run_id=store.run_id, guild_id=state['actual_guild_id'], difficulty=state['actual_difficulty'],
                 operation_id=operation, region=2, event_battle=evidence, landing=dict(method='map_registration'),
                 joined_frame=evidence['joined_frame'], popup_frame='2'*64, map_frame=current['frame_sha256'],
                 map_read_id=102, map_reads=[101,102], map_anchor=history._anchor(current),
                 gold_after=current['gold'], relic_count=current['relic_count'], unit_count=current['unit_count'])
    state['move_target'] = dict(map=current)
    if change != 'unsettled':
        state['event_reward_receipt'] = event
    if change == 'foreign_gui':
        evidence['source']['gui_run'] = 'e'*32
    elif change == 'other_owner':
        evidence['source']['owner_run'] = 'd'*32
    elif change == 'wrong_target':
        evidence['target'] = 4
    elif change == 'changed_status':
        event['gold_after'] += 1
    result = history._current_source(record,state)
    if change == 'valid':
        assert result['graph']['route_column']['column'] == 6
        assert result['graph']['route_column']['frame'] == current['frame_sha256']
        assert result['steps'][-1]['click'] == 200004950
    else:
        assert result is None


def test_unproven_store_and_absent_logs_are_read_only(tmp_path):
    store = SimpleNamespace(state={}, binding={}, run_id='a'*32, revision=3)
    assert history.read_area_map_history(tmp_path,store) is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('change',['none','extra_move','failed_input_started','missing_guard_end','duplicate','out_of_order'])
def test_native_sequence_must_match_gui_and_explain_every_failed_move(tmp_path, change):
    tasks = {11:(history._READ,True,'12:00:04'), 13:(history._MOVE,False,'12:00:04'),
             15:(history._READ,True,'12:00:04')}
    def row(message, tid, key, name, **other):
        return message, {'task_id':tid, key:name, **other}
    def done(tid, name):
        return row('Node.PipelineNode.Succeeded',tid,'name',name)
    events = [done(11,history._READ), row('Tasker.Task.Starting',13,'entry',history._MOVE),
              row('Node.Recognition.Starting',13,'name',history._MOVE,reco_id=22),
              row('Node.Recognition.Failed',13,'name',history._MOVE,reco_id=22),
              row('Tasker.Task.Failed',13,'entry',history._MOVE), done(15,history._READ)]
    if change == 'extra_move':
        events.insert(1,done(12,history._MOVE))
    elif change == 'failed_input_started':
        events.insert(3,row('Node.Action.Starting',13,'name','OtherClick',action_id=1))
    elif change == 'missing_guard_end':
        events.pop(3)
    elif change == 'duplicate':
        events.append(done(15,history._READ))
    elif change == 'out_of_order':
        events.reverse()
    stamp = '2026-11-28 12:00:04'
    lines = [f'[{stamp}.200] [msg={msg}] [details={json.dumps(obj,separators=(",",":"))}]' for msg,obj in events]
    (tmp_path/'maafw.log').write_text('\n'.join(lines),encoding='utf-8')
    rows = history._owner_rows(tmp_path,tasks,[stamp,stamp],lambda:None)
    if change == 'none':
        assert [r['task_id'] for r in rows] == [11,15]
    else:
        assert rows is None
