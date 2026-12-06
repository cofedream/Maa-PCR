"""Cold recovery of a stopped map move requires both native and live evidence."""
from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth import screen_account, screen_unissued_move_trace
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_link_resume import LinkReplay
from test_labyrinth_move_resume import fork, original
from test_labyrinth_relic_area_owner import open_owner


def area_view(frame, read_id, *, region=2):
    observed = fork(frame, read_id=read_id)
    observed.update(region=region, gold=800)
    observed['position']['region'] = region
    observed['map'].update(region=region, actor_template='pecorine', gold=800)
    return observed


def stopped_move():
    row = original()
    row.pop('paid_departures')
    state = row['state']
    state.pop('departure_receipt')
    before = area_view('9' * 64, 40)
    state.update(region=2, gold=800, last_after=before, actual_difficulty=state['difficulty'],
                 total_areas=5, owned_unit_ids=[100101, 100201, 100301], owned_relic_ids=[314],
                 map_anchor=dict(region=2, current=0, nodes=before['map']['nodes']),
                 area_transfer_receipt=dict(run_id=state['run_id'], from_region=1, to_region=2,
                                            guild_id=3, operation_id='8' * 32))
    row['pending']['before'] = before
    proof = dict(source='native_task_events', entry='LabyScreenMapMoveOnce', task_id=43,
                 complete=True, started=True, finished=True, failed=False,
                 recognition_failed=False, action_started=False, non_input_actions=[])
    trace = dict(reason='operator_stop_before_input', entry=proof['entry'], run_id=state['run_id'],
                 operation_id=row['pending']['id'], binding=BINDING, source_frame=before['frame'],
                 map_read_id=40, region=2, target=1, target_kind='normal', sdk_sha256='c' * 64,
                 owner_run='d' * 32, task_id=43, stop_task_id=44, native_evidence=proof)
    return row, trace


@pytest.mark.parametrize('case', ['confirmed', 'no_trace', 'action_began', 'other_operation',
                                  'wrong_ticket', 'wrong_account', 'same_read', 'changed_inventory',
                                  'changed_fork', 'different_transfer'])
def test_owner_retires_only_stopped_move_at_proven_source(tmp_path, monkeypatch, case):
    row, trace = stopped_move()
    views = [area_view(frame * 64, read_id) for frame, read_id in [('a', 1), ('b', 2), ('c', 3)]]
    if case == 'action_began':
        trace['native_evidence']['action_started'] = True
    if case == 'other_operation':
        trace['operation_id'] = 'e' * 32
    if case == 'different_transfer':
        row['state']['area_transfer_receipt']['run_id'] = 'f' * 32
    if case == 'same_read':
        views[-1]['map_read_id'] = views[-2]['map_read_id']
    if case == 'changed_inventory':
        views[-1]['relic_count'] += 1
    if case == 'changed_fork':
        views[-1]['map']['nodes'][1]['kind'] = 'event'
    game = LinkReplay(monkeypatch, views, start='map', uid=UID + int(case == 'wrong_account'),
                      tickets=41 if case == 'wrong_ticket' else 42)
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    monkeypatch.setattr(game, 'restore_after_identity',
                        lambda progress, pending, **options:
                        screen_account.restore_after_identity(game, progress, pending, **options))
    monkeypatch.setattr(screen_unissued_move_trace, 'read_stopped_move',
                        lambda *args, **kw: trace if case != 'no_trace' else None, raising=False)

    def inspect():
        saved = json.loads(path.read_bytes())
        if saved['pending'] is None:
            raise BatchStopped('inspected_stopped_move')
        assert owner.stop.now() < 100

    monkeypatch.setattr(owner, '_checkpoint', inspect)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_bytes())
    assert game.profile_reads == 1
    assert set(game.inputs) <= {'open_labyrinth', 'continue_labyrinth'}
    if case != 'confirmed':
        assert str(stopped.value) != 'inspected_stopped_move'
        assert saved == row
        return
    assert str(stopped.value) == 'inspected_stopped_move'
    assert game.inputs == ['open_labyrinth', 'continue_labyrinth']
    assert saved['state'] == row['state'] and saved['completed'] == row['completed']
    evidence = saved['guard_miss_receipts'][row['pending']['id']]
    assert evidence['original'] == row['pending']
    assert evidence['evidence']['native_trace'] == trace
    assert [read['map_read_id'] for read in evidence['evidence']['readings']] == [2, 3]


def stopped_boss_move():
    row, trace = stopped_move()
    state = row['state']
    before = area_view('9' * 64, 40, region=4)
    anchor = dict(region=4, current=0, nodes=before['map']['nodes'])
    joined_frame = '1' * 64
    operation_id = '5' * 32
    unit_ids = [100201, 100301]
    action = dict(type='close_joined', unit_ids=unit_ids)
    receipt = dict(operation_id=operation_id, run_id=row['run_id'], unit_ids=unit_ids, gold_after=800,
                   unit_count=3, relic_count=1, joined_frame=joined_frame, map_frame=before['frame'],
                   map_read_id=40, region=4, map_anchor=anchor, landing=dict(
                       method='boss_awards_next_area', from_region=3, to_region=4, map_anchor=anchor,
                       map_reads=[39, 40], frames=['2' * 64, before['frame']], gold=800, unit_count=3,
                       relic_count=1, unit_ids=unit_ids))
    joined_view = dict(frame=joined_frame, scene='joined', handler='battle')
    state.update(region=4, map_anchor=anchor, last_after=before, last_action=action, last_before=joined_view,
                 joined_receipt=receipt)
    state['area_transfer_receipt'].update(from_region=2, to_region=3)
    row['joined_receipts'] = {operation_id: dict(original=dict(id=operation_id, action=action, before=joined_view),
                                                evidence=deepcopy(receipt))}
    row['pending']['before'] = before
    trace['region'] = 4
    return row, trace


@pytest.mark.parametrize('case', ['confirmed', 'no_trace', 'wrong_account', 'wrong_ticket',
                                  'different_run', 'different_origin', 'wrong_amount', 'same_landing_read',
                                  'missing_journal', 'foreign_journal', 'wrong_method', 'fresh_changed_fork'])
def test_owner_matches_a_settled_boss_join_on_the_original_stopped_map(tmp_path, monkeypatch, case):
    row, trace = stopped_boss_move()
    views = [area_view(frame * 64, read_id, region=4) for frame, read_id in [('a', 1), ('b', 2), ('c', 3)]]
    receipt = row['state']['joined_receipt']
    if case == 'different_run':
        receipt['run_id'] = 'b' * 32
    elif case == 'different_origin':
        receipt['map_read_id'] -= 1
    elif case == 'wrong_amount':
        receipt['landing']['gold'] += 1
    elif case == 'same_landing_read':
        receipt['landing']['map_reads'][0] = receipt['landing']['map_reads'][1]
    elif case == 'wrong_method':
        receipt['landing']['method'] = 'some_other_return'
    elif case == 'fresh_changed_fork':
        views[-1]['map']['nodes'][1]['kind'] = 'event'
    if case == 'missing_journal':
        del row['joined_receipts']
    elif case == 'foreign_journal':
        row['joined_receipts'][receipt['operation_id']]['original']['before']['frame'] = 'c' * 64
    else:
        # A coherently stored but structurally invalid receipt must still fail.
        row['joined_receipts'][receipt['operation_id']]['evidence'] = deepcopy(receipt)
    game = LinkReplay(monkeypatch, views, start='map', uid=UID + int(case == 'wrong_account'),
                      tickets=41 if case == 'wrong_ticket' else 42)
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    monkeypatch.setattr(game, 'restore_after_identity',
                        lambda progress, pending, **options:
                        screen_account.restore_after_identity(game, progress, pending, **options))
    monkeypatch.setattr(screen_unissued_move_trace, 'read_stopped_move',
                        lambda *args, **kw: trace if case != 'no_trace' else None)

    def inspect():
        saved = json.loads(path.read_bytes())
        if saved['pending'] is None:
            raise BatchStopped('inspected_stopped_boss_move')
        assert owner.stop.now() < 100

    monkeypatch.setattr(owner, '_checkpoint', inspect)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_bytes())
    assert game.profile_reads == 1
    assert set(game.inputs) <= {'open_labyrinth', 'continue_labyrinth'}
    if case != 'confirmed':
        assert str(stopped.value) != 'inspected_stopped_boss_move'
        assert saved == row
        return
    assert str(stopped.value) == 'inspected_stopped_boss_move'
    assert game.inputs == ['open_labyrinth', 'continue_labyrinth']
    assert saved['state'] == row['state'] and saved['completed'] == row['completed']
    assert saved['joined_receipts'] == row['joined_receipts']
    proof = saved['guard_miss_receipts'][row['pending']['id']]['evidence']
    assert proof['native_trace'] == trace and proof['joined_operation_id'] == receipt['operation_id']
