"""A live move whose native guard declined input can be replanned from a new map read."""
import json

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import screen_map
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.screen_run import run_screen_batch
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_move_resume import fork
from test_labyrinth_planning_view import PlanningPort


def lit_branch(frame, read_id, target):
    view = fork(frame, read_id=read_id)
    graph = view['map']
    graph['edges'] = [[0, target]]
    graph['rails']['pairs'] = [p for p in graph['rails']['pairs'] if p['target'] == target]
    for node in graph['nodes']:
        node['active'] = node['id'] == target
    view['position']['edges'] = graph['edges']
    view['choices'] = [target]
    return view


@pytest.mark.parametrize('scenario', ['new_branch', 'continuous_miss', 'input_started', 'incomplete_events'])
def test_fresh_move_reobserves_only_after_proven_native_noninput(tmp_path, monkeypatch, scenario):
    settings = Settings((Goal(3, 1),))
    store = ScreenRunStore(tmp_path, BINDING, settings.payload())
    store.update(dict(actual_guild_id=3, owned_unit_ids=[102501, 114501, 130801], owned_relic_ids=[40003],
                      gold=2000, entry_tickets=43))
    before = store.state
    first, second = lit_branch('a' * 64, 61, 1), lit_branch('b' * 64, 62, 2)
    port = PlanningPort(monkeypatch, settings, [first, second])
    now, attempts = [0.0], []

    def guard(tasker, entry, *, reset_hits, require_input):
        assert tasker is port.tasker and entry == screen_map._MOVE and reset_hits == (entry,) and require_input
        seen, target = screen_map._reader(port).expected
        pending = store.pending
        assert seen == pending['before']['map'] and target == pending['action']['target']
        attempts.append((pending['id'], pending['before']['frame'], target))
        now[0] += 8  # Include the time taken by each native guard in the no-input deadline.
        assert now[0] < 65, 'repeated guard misses never reached the observation deadline'
        if scenario == 'new_branch' and len(attempts) == 2:
            assert screen_map._corresponding_target(seen, target, port.last_game_view['map']) is not None
            port.clicks.append(target)
            raise BatchStopped('observed_physical_click')
        task_id = 200000000 + len(attempts)
        events = dict(source='native_task_events', entry=entry, task_id=task_id,
                      complete=scenario != 'incomplete_events', started=True, finished=True, failed=True,
                      recognition_failed=True, action_started=scenario == 'input_started', non_input_actions=[])
        native.require_native_input(dict(tasker_inited=True, task_id=task_id, native_ok=False, nodes=[],
                                         native_evidence=events), (entry,), proof_entry=entry)

    monkeypatch.setattr(native, 'run', guard)
    archived = []
    with pytest.raises(RuntimeError) as stopped:
        run_screen_batch(port, None, store, settings, account_id=UID, current_binding=BINDING,
                         checkpoint=lambda: None, clock=lambda: now[0],
                         sleep=lambda dt: now.__setitem__(0, now[0] + dt),
                         observe_frame=lambda view: archived.append(view['frame']))
    saved = json.loads(store.path.read_bytes())
    assert archived == port.reads == [frame for _, frame, _ in attempts]
    assert len({op for op, _, _ in attempts}) == len(attempts)
    assert [plan['target'] for _, plan in port.plans] == [target for _, _, target in attempts]
    assert not any(receipt in saved for receipt in ('paid_departures', 'joined_receipts', 'purchases'))
    for key in ('gold', 'entry_tickets', 'owned_unit_ids', 'owned_relic_ids'):
        assert saved['state'][key] == before[key]
    journal = saved.get('guard_miss_receipts', {})
    if scenario in ('incomplete_events', 'input_started'):
        assert str(stopped.value) == 'Native input outcome unknown; no retry'
        assert len(attempts) == 1 and not journal and not port.clicks
        assert saved['pending']['id'] == attempts[0][0] and saved['pending']['before']['frame'] == first['frame']
        return
    rejected = attempts[:-1] if scenario == 'new_branch' else attempts
    assert set(journal) == {op for op, _, _ in rejected}
    for op, frame, target in rejected:
        assert journal[op]['evidence']['native']['input_execution'] == 'not_sent'
        assert journal[op]['original']['before']['frame'] == frame and journal[op]['original']['action']['target'] == target
    if scenario == 'new_branch':
        assert str(stopped.value) == 'observed_physical_click' and port.clicks == [2]
        assert [target for _, _, target in attempts] == [1, 2] and port.reads == [first['frame'], second['frame']]
        assert saved['pending']['id'] == attempts[-1][0]
    else:
        assert str(stopped.value) == 'screen_observation_unknown' and now[0] >= 35
        assert saved['pending'] is None and not port.clicks and len(attempts) > 1


@pytest.mark.parametrize('scenario', ['operator_stop', 'no_stop', 'sdk_stop_only', 'input_started',
                                     'incomplete_events', 'task_mismatch', 'entry_mismatch',
                                     'node_has_action', 'non_input_action', 'failed_task'])
def test_native_move_stop_preserves_pending(tmp_path, monkeypatch, scenario):
    settings = Settings((Goal(3, 1),))
    store = ScreenRunStore(tmp_path, BINDING, settings.payload())
    store.update(dict(actual_guild_id=3, owned_unit_ids=[102501, 114501, 130801], owned_relic_ids=[40003],
                      gold=2000, entry_tickets=43))
    before = lit_branch('a' * 64, 61, 1)
    port = PlanningPort(monkeypatch, settings, [before])
    stopped, attempts = False, []
    port.stop = lambda: stopped

    def guard(tasker, entry, *, reset_hits, require_input):
        nonlocal stopped
        assert tasker is port.tasker and entry == screen_map._MOVE and reset_hits == (entry,) and require_input
        pending = store.pending
        attempts.append(pending['id'])
        task_id = 200008692
        evidence_entry = 'unrelated_task' if scenario == 'entry_mismatch' else entry
        evidence = native._InputEvidence(tasker, evidence_entry)
        evidence.sinks = [None, None]  # Both native event streams were registered.
        task = {'task_id': task_id, 'entry': evidence_entry}
        reco = dict(task, reco_id=17, name=entry)
        evidence.event('Tasker.Task.Starting', task)
        evidence.event('Node.Recognition.Starting', reco)
        stopped = scenario not in ('no_stop', 'sdk_stop_only')
        tasker.stopping = scenario == 'sdk_stop_only'
        if scenario != 'incomplete_events':
            evidence.event('Node.Recognition.Succeeded', reco)
        if scenario in ('input_started', 'non_input_action'):
            action_type = 'Click' if scenario == 'input_started' else 'DoNothing'
            action = dict(task, action_id=18, name=entry)
            evidence.event('Node.Action.Starting', action)
            evidence.event('Node.Action.Succeeded', dict(action, action_details={
                'success': True, 'action_id': 18, 'name': entry, 'action': action_type,
            }))
        task_ok = scenario != 'failed_task'
        evidence.event('Tasker.Task.Succeeded' if task_ok else 'Tasker.Task.Failed', task)
        nodes = [{'action': {'name': entry, 'success': False}}] if scenario == 'node_has_action' else []
        receipt = dict(tasker_inited=True, task_id=task_id + (scenario == 'task_mismatch'), native_ok=task_ok,
                       nodes=nodes, native_evidence=evidence.receipt_proof(task_id))
        native.require_native_input(receipt, (entry,), proof_entry=entry)

    monkeypatch.setattr(native, 'run', guard)
    with pytest.raises(RuntimeError) as caught:
        run_screen_batch(port, None, store, settings, account_id=UID, current_binding=BINDING,
                         checkpoint=lambda: None)
    if scenario == 'operator_stop':
        assert isinstance(caught.value, BatchStopped) and str(caught.value) == 'stopped'
        assert caught.value.__cause__.receipt['task_id'] == 200008692
    else:
        assert not isinstance(caught.value, BatchStopped)
        assert str(caught.value) == 'Native input outcome unknown; no retry'
    saved = json.loads(store.path.read_bytes())
    assert attempts == [saved['pending']['id']] and port.reads == [before['frame']]
    assert saved['pending']['before']['frame'] == before['frame']
    assert not saved.get('guard_miss_receipts') and not port.clicks
