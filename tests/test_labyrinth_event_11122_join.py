"""11122 has a fixed recruit, followed by a separately verified join notice."""
from copy import deepcopy
import json
import os
from pathlib import Path

import pytest

from pcr_maa.labyrinth import screen_encounters, screen_inventory, screen_joined_inventory
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.screen_run import run_screen_batch
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_move_resume import fork, original


OFFER = dict(type='event_select', event_id=1112, choice_id=11122)
VISIBLE = [135601, 124701, 119001]
KNOWN = [100101, 100201, 100301, 104701]


def joined(ids, read, frame):
    return dict(scene='joined', handler='encounters', added_unit_ids=ids, gold=3440,
                joined_read_id=read, frame=frame * 64,
                candidate_actions=[dict(type='close_joined', unit_ids=ids)])


def checkpoint():
    row = original()
    page = joined([104701], 12, 'b')
    row['pending'] = dict(id='2' * 32, action=page['candidate_actions'][0], before=page)
    source = fork('a' * 64)['map']
    source.update(region=4, gold=3440, actor_template='pecorine')
    source['nodes'][1]['kind'] = 'event'
    source['nodes'][2]['kind'] = 'ex'
    offer = dict(scene='event', handler='encounters', event_id=1112, frame='c' * 64,
                 candidate_actions=[OFFER])
    row['state'].update(region=4, gold=3440, owned_unit_ids=KNOWN, last_action=OFFER,
                        last_before=offer, last_after=joined([104701], 11, 'd'),
                        move_target=dict(kind='event', target=1, map=source, source_known_unit_ids=KNOWN[:-1],
                                         encounter=dict(kind='event', scene='event', frame='c' * 64)))
    return row


def arrival(row, read, actor=1, *, gold=3440, count=8):
    move = row['state']['move_target']
    graph = deepcopy(move['map'])
    frame = ('3' if read == 31 else '4') * 64
    graph.update(current=actor, gold=gold, unit_count=count, frame_sha256=frame, edges=[[actor, 3]])
    for n in graph['nodes']:
        n['active'] = n['id'] == 3
    graph['rails'] = dict(frame_sha256=frame, pairs=[dict(source=actor, target=3,
                                                         evidence='bright_ribbon', state='connected')])
    return dict(scene='map', handler='map', region=4, gold=gold, relic_count=graph['relic_count'],
                unit_count=count, frame=frame, map_read_id=read, map=graph)


@pytest.mark.parametrize('scenario', ['verified', 'missing_background_gold', 'different_background_gold',
                                      'new_owner_reused_task_id', 'wrong_event', 'same_read',
                                      'old_recruit', 'changed_party', 'changed_archive'])
def test_second_notice_closes_by_visible_id_then_returns_to_normal_planning(tmp_path, monkeypatch, scenario):
    row = checkpoint()
    first, second = joined(VISIBLE, 21, 'e'), joined(VISIBLE, 22, 'e')
    archive = None
    if scenario == 'wrong_event':
        row['state']['last_action'] = dict(OFFER, choice_id=11121)
    elif scenario == 'same_read':
        second['joined_read_id'] = first['joined_read_id']
    elif scenario == 'missing_background_gold':
        for page in (first, second, row['pending']['before'], row['state']['last_after']):
            del page['gold']
    elif scenario == 'different_background_gold':
        first['gold'], second['gold'] = 3441, 3450
    elif scenario == 'new_owner_reused_task_id':
        first['joined_read_id'] = row['pending']['before']['joined_read_id']
    elif scenario == 'old_recruit':
        first = second = joined([104701], 23, 'e')
    elif scenario == 'changed_party':
        second = joined(VISIBLE[:-1], 22, 'e')
    elif scenario == 'changed_archive':
        archive = dict(screen_encounters.event_11122_followup(row['state'], row['pending'], first, second),
                       run_id=row['run_id'], revision=row['revision'], binding=BINDING)
        archive['visible_unit_ids'] = VISIBLE[:-1]
    path = tmp_path / 'current.json'
    path.write_text(json.dumps(row), encoding='utf-8')
    store = ScreenRunStore(tmp_path, BINDING, row['settings'])
    inputs, now = [], [0.]
    reads = [first, second]

    class Replay:
        def set_progress(self, state):
            self.progress = state

        def observe(self):
            if not inputs:
                if scenario == 'changed_party':
                    reads.append(reads.pop(0))
                    return deepcopy(reads[0])
                return deepcopy(reads.pop(0) if len(reads) > 1 else reads[0])
            self.n = getattr(self, 'n', 30) + 1
            return arrival(row, self.n, gold=3470)

        def reconcile(self, action, before, seen):
            return screen_encounters.reconcile(action, before, seen)

        def choose_action(self, before, progress, decision):
            if before['scene'] == 'map':
                assert screen_inventory.choose_map(self, before, progress) == dict(
                    type='inventory_roles_open', unit_count=8, region=4)
                raise BatchStopped('inspect_normal_map_planning')
            return screen_encounters.choose(self, before, progress, decision)

        def dispatch(self, action, before):
            assert action == second['candidate_actions'][0]
            assert store.pending['id'] != row['pending']['id']
            assert 'owned_unit_ids' not in store.state
            assert store.state['known_unit_ids'] == [*KNOWN, *VISIBLE]
            inputs.append(action)

    def read_bag(*args, **kwargs):
        pytest.fail('joined dialog forced a separate bag scan')

    game = Replay()
    monkeypatch.setattr(screen_joined_inventory, 'read_joined_inventory', read_bag)
    with pytest.raises(BatchStopped) as stop:
        run_screen_batch(game, None, store, Settings.parse(row['settings']), account_id=UID,
                         checkpoint=lambda: None, current_binding=BINDING, clock=lambda: now[0],
                         sleep=lambda step: now.__setitem__(0, now[0] + step),
                         event_join_followup=archive)
    if scenario in ('verified', 'missing_background_gold', 'different_background_gold', 'new_owner_reused_task_id'):
        assert stop.value.args == ('inspect_normal_map_planning',)
        assert len(inputs) == 1 and store.pending is None and 'move_target' not in store.state
        assert 'owned_unit_ids' not in store.state and store.state['known_unit_ids'] == [*KNOWN, *VISIBLE]
        assert store.state['gold'] == 3470
    else:
        assert stop.value.args == ('screen_pending_readback_unknown',)
        assert not inputs and json.loads(path.read_bytes()) == row


def test_direct_map_after_fixed_recruit_keeps_existing_event_path(tmp_path):
    row = checkpoint()
    path = tmp_path / 'current.json'
    path.write_text(json.dumps(row), encoding='utf-8')
    store = ScreenRunStore(tmp_path, BINDING, row['settings'])

    class Replay:
        def set_progress(self, progress):
            pass

        def observe(self):
            return arrival(row, 31, count=len(KNOWN))

        def reconcile(self, action, before, seen):
            return screen_encounters.reconcile(action, before, seen)

    def check():
        if not store.pending:
            raise BatchStopped('inspect_direct_return')

    with pytest.raises(BatchStopped, match='^inspect_direct_return$'):
        run_screen_batch(Replay(), None, store, Settings.parse(row['settings']), account_id=UID,
                         checkpoint=check, current_binding=BINDING)
    assert store.pending is None and store.state['owned_unit_ids'] == KNOWN
    assert 'event_11122_join' not in store.state['move_target']


@pytest.mark.private_replay
def test_native_11122_second_popup_ignores_the_background_hud(tmp_path, monkeypatch):
    from test_labyrinth_direct_event_gold_frames import _screen

    value = os.getenv('MAA_PCR_EVENT_11122_REPLAY_DIR')
    if not value:
        pytest.skip('December 5 actual second notice and checkpoint unavailable')
    root = Path(value)
    log = root / 'release-extracted/.runtime/player-logs/labyrinth/a6c6263dc2ed4a439e1108e5ff553dae'
    picture = log / 'image-9576936d06d34fb9bf79eb87840f6588.png'
    record = root / 'single-r103-boundary-recovery/stop-state.json'
    row = json.loads(record.read_text(encoding='utf-8-sig'))
    assert row['revision'] == 394
    progress, pending = row['state'], row['pending']
    assert pending['action'] == dict(type='close_joined', unit_ids=[104701])
    progress['gold'], pending['before']['gold'] = 0, 90000
    from pcr_maa.labyrinth import screen_inventory_gold
    monkeypatch.setattr(screen_inventory_gold, 'read_dialog_gold', lambda *_: pytest.fail('read background gold'))
    with _screen([picture], tmp_path, monkeypatch) as (port, controller):
        port.set_progress(dict(progress, pending=pending, pending_action=pending['action']))
        first = port.observe()
        # Reuse the exact saved foreground while leaving no readable coin HUD.
        controller.stages[0][0][10:50, 971:1165] = 0
        second = port.observe()
        proof = screen_encounters.event_11122_followup(progress, pending, first, second)
        assert proof['visible_unit_ids'] == VISIBLE
        assert 'gold' not in first and 'gold' not in second and 'gold' not in proof
        assert first['frame'] != second['frame'] and first['joined_read_id'] != second['joined_read_id']
        assert not controller.clicks
        from pcr_maa.labyrinth.screen_opening_invite import close_joined_once
        from pcr_maa import native
        with pytest.raises((BatchStopped, native.NativeInputNotSent)):
            close_joined_once(port, VISIBLE[:-1])
        assert not controller.clicks
        assert close_joined_once(port, VISIBLE)['native_ok']
        assert len(controller.clicks) == 1


@pytest.mark.private_replay
def test_actual_legacy_second_close_uses_the_normal_visible_map(tmp_path, monkeypatch):
    from test_labyrinth_direct_event_gold_frames import _screen

    value = os.getenv('MAA_PCR_EVENT_11122_REPLAY_DIR')
    if not value:
        pytest.skip('December 5 actual revision 396 pending close and map unavailable')
    root = Path(value)
    picture = root / 'preflight-frames/r103-event-popup-review-stop.png'
    checkpoint_path = root / 'single-r103-event-join-recovery/stop-state.json'
    row = json.loads(checkpoint_path.read_text(encoding='utf-8-sig'))
    assert row['revision'] == 396 and row['pending']['action'] == dict(type='close_joined', unit_ids=VISIBLE)
    assert row['state']['move_target']['event_11122_join']['gold'] == 3440
    settings = Settings.parse(row['settings'])
    binding = row['binding']
    ledger = tmp_path / 'ledger'
    ledger.mkdir()
    (ledger / 'current.json').write_text(json.dumps(row), encoding='utf-8')
    store = ScreenRunStore(ledger, binding, row['settings'])
    with _screen([picture], tmp_path, monkeypatch) as (port, controller):
        port.settings = settings

        def inspect(page, state, decision):
            assert page['scene'] == 'map' and page['unit_count'] == 35 and page['region'] == 4
            assert state['known_unit_ids'] == row['state']['known_unit_ids'] and 'owned_unit_ids' not in state
            assert screen_inventory.choose_map(port, page, state) == dict(
                type='inventory_roles_open', unit_count=35, region=4)
            raise BatchStopped('inspect_normal_map_planning')

        monkeypatch.setattr(port, 'choose_action', inspect)
        monkeypatch.setattr(port, 'dispatch', lambda *_: pytest.fail('unexpected input'))
        with pytest.raises(BatchStopped, match='^inspect_normal_map_planning$'):
            run_screen_batch(port, None, store, settings, account_id=binding['account_id'],
                             checkpoint=lambda: None, current_binding=binding)
        assert store.pending is None and not controller.clicks and not controller.swipes
