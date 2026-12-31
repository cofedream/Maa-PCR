import json
from pathlib import Path

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.legacy_checkpoint import pending_checkpoint
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore, existing_screen_context, screen_in_flight, screen_pending


BINDING = {'device': 'emulator-001', 'server': 'cn-bilibili', 'account_id': 123}
SETTINGS = {'goals': [{'guild_id': 1, 'clears': 1}]}
BEFORE = {'scene': 'shop', 'gold': 800, 'position': {'area': 1, 'column': 3}}
PURCHASE = {'type': 'buy', 'item': 57, 'price': 100}


def test_existing_context_reads_the_same_bound_run_without_advancing_any_action(tmp_path):
    server, device = BINDING['server'], BINDING['device']
    assert existing_screen_context(tmp_path,server,device) is None and not list(tmp_path.iterdir())
    store = ScreenRunStore(tmp_path,BINDING,SETTINGS)
    store.update(dict(run_id='0'*32))
    assert existing_screen_context(tmp_path,server,device) is None
    store.update(dict(run_id=store.run_id, gold=420))
    assert existing_screen_context(tmp_path,server,device)['pending'] is None
    store.begin(dict(type='close_joined',unit_ids=[101101]),dict(scene='joined',added_unit_ids=[101101]))
    raw = store.path.read_bytes()
    observed = existing_screen_context(tmp_path,server,device)
    assert observed['state'] == store.state and observed['pending'] == store.pending and observed['binding'] == BINDING
    observed['state'].clear()
    assert existing_screen_context(tmp_path,server,device)['state'] == store.state
    assert existing_screen_context(tmp_path,server,'other') is None and store.path.read_bytes() == raw


def test_crash_before_or_after_dispatch_cannot_repeat_unresolved_purchase(tmp_path):
    assert screen_pending(tmp_path) is None
    assert not list(tmp_path.iterdir())
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    progress = dict(BEFORE, owned_relic_ids=[57], entered=1)
    store.update(progress)
    ident = store.begin(PURCHASE, BEFORE)
    recovered = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    intent = {'id': ident, 'action': PURCHASE, 'before': BEFORE}
    assert recovered.pending == screen_pending(tmp_path, BINDING) == intent
    assert recovered.state == progress
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        recovered.begin(PURCHASE, BEFORE)
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        recovered.update(BEFORE)
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        recovered.finish()
    assert screen_pending(tmp_path) == intent
    observed = dict(BEFORE, gold=700, sold=[57])
    recovered.settle(observed)
    assert recovered.state == observed and recovered.pending is None
    assert ScreenRunStore(tmp_path, BINDING, SETTINGS).state == observed
    with pytest.raises(BatchStopped, match='no_pending_operation'):
        recovered.settle(observed)
    with pytest.raises(BatchStopped, match='changed'):
        store.settle(observed)


def test_selected_relic_needs_its_closed_disk_sidecar_and_an_independent_landing(tmp_path, monkeypatch):
    from pcr_maa.labyrinth import screen_relic_navigation_store as navigation
    from pcr_maa.labyrinth import screen_relic_reward_recovery as recovery

    origin = dict(owned_unit_ids=[70001,70002], owned_relic_ids=[40005,21001,21004,24005],
                  gold=7160, region=3, move_target=dict(kind='relic', target=3))
    action = dict(type='select_relic', choice_num=3, relic_id=21002, name='星泪辉盾', remaining=1)
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    store.update(origin)
    ident = store.begin(action, dict(scene='relic_choice', frame='a'*64))
    pending = store.pending
    context = dict(revision=store.revision, run_id=store.run_id, binding=BINDING, pending=pending, state=origin)
    popup = dict(status='closed', revision=store.revision, run_id=store.run_id, operation_id=ident,
                 source_relic_id=21002, after=dict(scene='map', frame='b'*64))
    saved_sidecar = dict(popup)
    home = dict(scene='labyrinth_home', run_active=True, tickets=42)
    previous, seen = dict(map_read_id=500), dict(map_read_id=501)
    monkeypatch.setattr(navigation, 'relic_context', lambda directory, server, device: context)
    monkeypatch.setattr(navigation, 'read_relic_close', lambda directory, scope: saved_sidecar)
    proof = dict(operation_id=ident, relic_id=21002, quantity=1)
    updated = dict(origin, owned_relic_ids=origin['owned_relic_ids']+[21002], relic_reward_receipt=proof)
    del updated['move_target']

    def build(old, original, disk, card, first, second, *, same_binding):
        assert same_binding and (old, original, disk, card) == (origin, pending, popup, home)
        return (updated, proof) if (first, second) == (previous, seen) else None

    monkeypatch.setattr(recovery, 'build_relic_reward', build)
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    original_bytes = store.path.read_bytes()
    for changes in (dict(status='prepared'), dict(source_relic_id=24005), dict(revision=store.revision-1),
                    dict(run_id='0'*32), dict(operation_id='0'*32)):
        saved_sidecar.update(changes)
        with pytest.raises(BatchStopped, match='pending_unresolved'):
            store.settle_relic_reward(saved_sidecar, home, previous, seen, BINDING)
        saved_sidecar.update(popup)
    for supplied, final, binding in [(dict(popup, after={}), seen, BINDING), (popup, previous, BINDING),
                                     (popup, seen, dict(BINDING, account_id=124))]:
        with pytest.raises(BatchStopped, match='pending_unresolved'):
            store.settle_relic_reward(supplied, home, previous, final, binding)
    assert store.path.read_bytes() == original_bytes

    stale = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    assert store.settle_relic_reward(popup, home, previous, seen, BINDING) == proof
    final = json.loads(store.path.read_bytes())
    assert final['revision'] == context['revision'] + 1 and final['pending'] is None
    assert final['state'] == updated and final['completed'] == {'1': 0}
    assert final['relic_reward_receipts'][ident] == dict(original=pending, selected=proof, popup=popup,
        verification=dict(binding=BINDING, home=home, maps=[previous, seen]))
    with pytest.raises(BatchStopped, match='changed'):
        stale.settle_relic_reward(popup, home, previous, seen, BINDING)
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        store.settle_relic_reward(popup, home, previous, seen, BINDING)


def test_changed_account_or_settings_cannot_clear_an_old_intent(tmp_path):
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    store.begin(PURCHASE, BEFORE)
    other = dict(BINDING, account_id=456)
    assert screen_pending(tmp_path, other) == store.pending
    assert screen_pending(tmp_path, dict(BINDING, device='other')) is None
    for binding, settings in [(other, SETTINGS), (BINDING, dict(SETTINGS, buy_relics=False))]:
        with pytest.raises(BatchStopped, match='binding_changed'):
            ScreenRunStore(tmp_path, binding, settings)
    assert screen_pending(tmp_path) == store.pending


@pytest.mark.parametrize(('field', 'details'), [
    ('shop_balance_due', {'before': 800, 'price': 100}),
    ('move_target', {'map': {'area': 1}, 'target': 7}),
])
def test_cross_mode_waits_for_multiscreen_readback_after_click_settled(tmp_path, field, details):
    assert not screen_in_flight(tmp_path) and not list(tmp_path.iterdir())
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    store.begin({'type': 'navigate'}, BEFORE)
    assert screen_in_flight(tmp_path)
    store.settle({'scene': 'confirmation', field: details})
    assert screen_pending(tmp_path) is None
    original = store.path.read_bytes()
    assert pending_checkpoint(tmp_path, **BINDING)[0]['state'][field] == details
    assert store.path.read_bytes() == original
    assert screen_in_flight(tmp_path, dict(BINDING, account_id=999))
    assert not screen_in_flight(tmp_path, dict(BINDING, device='other'))
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        store.finish()
    recovered = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    recovered.update({'scene': 'map'})
    assert not screen_in_flight(tmp_path)
    assert pending_checkpoint(tmp_path, **BINDING) is None


def test_finish_recovery_and_next_explicit_start_count_clear_once(tmp_path):
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    with pytest.raises(BatchStopped, match='goals_incomplete'):
        store.finish()
    store.begin({'type': 'claim_clear'}, {'scene': 'clear'})
    store.settle({'scene': 'lobby', 'tickets': 1}, completed_guild=1)
    store.finish()
    first_id = store.run_id
    restored = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    assert restored.finished and restored.completed == {'1': 1}
    restored.finish()
    restored.start_next()
    assert not restored.finished and first_id != restored.run_id
    assert restored.completed == {'1': 0} and restored.state == {}
    prev = json.loads((tmp_path / 'finished' / (first_id + '.json')).read_text(encoding='utf-8'))
    assert prev['finished'] and prev['completed'] == {'1': 1}


def test_returned_payloads_cannot_mutate_what_is_persisted(tmp_path):
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    before = dict(BEFORE, units=(121101, 123101))
    store.update(before)
    store.begin(PURCHASE, before)
    store.pending['action']['price'] = 0
    store.state['position']['area'] = 99
    persisted = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    assert store.pending == persisted.pending and store.state == persisted.state
    assert store.state['units'] == [121101, 123101]
    assert store.pending['action']['price'] == 100
    store.settle(dict(BEFORE, gold=700))


def test_interrupted_settlement_write_keeps_original_intent(tmp_path, monkeypatch):
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    store.begin(PURCHASE, BEFORE)
    before = (tmp_path / 'current.json').read_bytes()

    def fail_replace(*args):
        raise OSError('disk error')

    monkeypatch.setattr(Path, 'replace', fail_replace)
    with pytest.raises(OSError, match='disk error'):
        store.settle(dict(BEFORE, gold=700))
    assert (tmp_path / 'current.json').read_bytes() == before
    assert store.pending == screen_pending(tmp_path)
    assert not list(tmp_path.glob('*.tmp'))


@pytest.mark.parametrize('text', ['{', 'null', '{}', '{"version":1,"pending":null}'])
def test_malformed_state_blocks_screen_and_protocol_without_overwrite(tmp_path, text):
    path = tmp_path / 'current.json'
    path.write_text(text, encoding='utf-8')
    with pytest.raises(BatchStopped, match='invalid'):
        screen_pending(tmp_path, BINDING)
    with pytest.raises(BatchStopped, match='invalid'):
        screen_in_flight(tmp_path, BINDING)
    with pytest.raises(BatchStopped, match='invalid'):
        ScreenRunStore(tmp_path, BINDING, SETTINGS)
    assert path.read_text(encoding='utf-8') == text


def test_changed_goal_allows_only_same_account_joined_readback(tmp_path):
    original = dict(SETTINGS, difficulty=2)
    requested = {'goals': [{'guild_id': 5, 'clears': 1}], 'difficulty': 3}
    store = ScreenRunStore(tmp_path, BINDING, original)
    state = {'actual_guild_id': 1, 'actual_difficulty': 2, 'entry_tickets': 43}
    store.update(state)
    action = {'type': 'close_joined', 'unit_ids': [123101]}
    before = {'scene': 'joined', 'added_unit_ids': [123101]}
    ident = store.begin(action, before)
    original_bytes = store.path.read_bytes()

    for field, value in [('account_id', 321), ('server', 'other'), ('device', 'other')]:
        with pytest.raises(BatchStopped, match='binding_changed'):
            ScreenRunStore(tmp_path, dict(BINDING, **{field: value}), requested, reconcile_joined_only=True)
    assert not ScreenRunStore(tmp_path, BINDING, original, reconcile_joined_only=True).reconcile_only
    recovered = ScreenRunStore(tmp_path, BINDING, requested, reconcile_joined_only=True)
    assert recovered.reconcile_only and recovered.saved_settings == original
    recovered.saved_settings['difficulty'] = 99
    assert recovered.saved_settings == original
    for kwargs in ({}, {'completed_guild': 1}, {'joined_receipt': {'operation_id': 'wrong'}},
                   {'joined_receipt': {'operation_id': ident}, 'completed_guild': 1}):
        with pytest.raises(BatchStopped):
            recovered.settle(state, **kwargs)
    assert recovered.path.read_bytes() == original_bytes

    evidence = {'operation_id': ident, 'unit_ids': [123101], 'gold': 2000}
    updated = dict(state, known_unit_ids=[123101])
    recovered.settle(updated, joined_receipt=evidence)
    accepted = json.loads(store.path.read_text('utf-8'))
    assert accepted['joined_receipts'] == {ident: {'original': {'id': ident, 'action': action, 'before': before},
                                                   'evidence': evidence}}
    assert accepted['settings'] == original and accepted['state'] == updated
    assert accepted['pending'] is None and accepted['completed'] == {'1': 0}
    with pytest.raises(BatchStopped, match='changed'):
        recovered.begin({'type': 'open_departure'}, {'scene': 'labyrinth_home'})
    with pytest.raises(BatchStopped, match='changed'):
        recovered.update({'scene': 'opening'})
    with pytest.raises(BatchStopped, match='screen_other_goal_active'):
        ScreenRunStore(tmp_path, BINDING, requested, reconcile_joined_only=True)
    assert json.loads(store.path.read_text('utf-8')) == accepted


def test_changed_settings_cannot_reconcile_unrelated_action_or_anonymous_binding(tmp_path):
    requested = dict(SETTINGS, difficulty=3)
    for index, (binding, action) in enumerate([
            (BINDING, {'type': 'confirm_departure'}), (dict(BINDING, account_id=None), {'type': 'close_joined'})]):
        directory = tmp_path / str(index)
        store = ScreenRunStore(directory, binding, SETTINGS)
        ident = store.begin(action, BEFORE)
        saved = store.path.read_bytes()
        with pytest.raises(BatchStopped, match='binding_changed'):
            ScreenRunStore(directory, binding, requested, reconcile_joined_only=True)
        if action['type'] == 'confirm_departure':
            with pytest.raises(BatchStopped, match='pending_unresolved'):
                store.settle(BEFORE, joined_receipt={'operation_id': ident})
        assert store.path.read_bytes() == saved


def test_lookup_returns_only_the_exact_move_receipt_from_current_batch(tmp_path):
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    action, before = {'type': 'move', 'target': 3}, {'scene': 'map', 'region': 1}
    ident = store.begin(action, before)
    evidence = {'operation_id': ident, 'resolution': 'move_source_reobserved'}
    assert store.move_source_recovery(ident) is None
    store.settle_move_source(before, evidence)
    frozen = store.path.read_bytes()
    expected = {'original': {'id': ident, 'action': action, 'before': before}, 'evidence': evidence}
    history = store.move_source_recovery(ident)
    assert history == expected
    history['evidence']['resolution'] = 'changed'
    assert store.move_source_recovery(ident) == expected and store.path.read_bytes() == frozen
    assert store.move_source_recovery('f' * 32) is None
    store.begin({'type': 'claim_clear'}, {'scene': 'clear'})
    store.settle({'scene': 'labyrinth_home'}, completed_guild=1)
    store.finish()
    assert ScreenRunStore(tmp_path, dict(BINDING, account_id=321), SETTINGS).move_source_recovery(ident) is None
    store.start_next()
    assert store.move_source_recovery(ident) is None


def _joined_goal_switch(directory):
    original = {'goals': [{'guild_id': 3, 'clears': 1}], 'difficulty': 2}
    requested = {'goals': [{'guild_id': 5, 'clears': 1}], 'difficulty': 3}
    initial = ScreenRunStore(directory, BINDING, original)
    action = {'type': 'close_joined', 'unit_ids': [123101]}
    before = {'scene': 'joined', 'added_unit_ids': [123101]}
    state = {'actual_guild_id': 3, 'actual_difficulty': 2}
    initial.update(state)
    ident = initial.begin(action, before)
    recovery = ScreenRunStore(directory, BINDING, requested, reconcile_joined_only=True)
    assert recovery.reconcile_only and not recovery.goal_switch
    joined = {'operation_id': ident, 'unit_ids': [123101]}
    recovery.settle(dict(state, joined_receipt=joined, last_action=action, last_before=before), joined_receipt=joined)
    assert recovery.goal_switch and not recovery.reconcile_only
    receipt = dict(run_id=recovery.run_id, joined_operation_id=ident, resolution='manual_retreat_without_reward',
                   guild_id=3, difficulty=2, active_tickets=42, idle_tickets=43, live_idle_frames=['a'*64, 'a'*64])
    return recovery, receipt


def test_manual_exit_archives_without_a_clear_and_creates_only_one_successor(tmp_path):
    source, receipt = _joined_goal_switch(tmp_path)
    original = json.loads(source.path.read_text('utf-8'))
    recovered = ScreenRunStore(tmp_path, BINDING, source.selected_settings, reconcile_joined_only=True)
    assert recovered.goal_switch and not recovered.reconcile_only
    with pytest.raises(BatchStopped):
        recovered.begin({'type': 'confirm_departure'}, BEFORE)
    for tamper in (dict(run_id='a'*32), dict(joined_operation_id='b'*32), dict(difficulty=3),
                   dict(guild_id=5), dict(resolution='clear'), dict(idle_tickets=42), dict(live_idle_frames=[])):
        with pytest.raises(BatchStopped):
            recovered.archive_goal_switch(dict(receipt, **tamper))
    assert json.loads(source.path.read_text('utf-8')) == original

    new_id = recovered.archive_goal_switch(receipt)
    assert recovered.run_id == new_id != source.run_id
    assert not recovered.goal_switch and not recovered.reconcile_only and recovered.state == {}
    assert recovered.saved_settings == source.selected_settings and recovered.completed == {'5': 0}
    path = tmp_path / 'finished' / f'{source.run_id}.json'
    closed = json.loads(path.read_text('utf-8'))
    assert closed['terminal_status'] == 'closed_without_clear' and closed['finished'] is True
    assert closed['completed'] == {'3': 0} and closed['revision'] == original['revision'] + 1
    assert all(closed[k] == original[k] for k in ('settings', 'state', 'joined_receipts', 'run_id'))
    assert closed['goal_switch_receipt'] == receipt and closed['next_batch']['run_id'] == new_id
    clean = recovered.path.read_bytes()
    assert recovered.archive_goal_switch(receipt) == new_id and recovered.path.read_bytes() == clean


@pytest.mark.parametrize('failure_point', ['archive', 'successor'])
def test_relaunch_finishes_interrupted_manual_exit_with_original_successor_id(tmp_path, monkeypatch, failure_point):
    from pcr_maa.labyrinth import screen_run_store

    store, receipt = _joined_goal_switch(tmp_path)
    old_id, write = store.run_id, screen_run_store._write
    archive_path = tmp_path / 'finished' / f'{old_id}.json'

    def interrupt(path, row):
        if ((failure_point == 'archive' and path == archive_path) or
                (failure_point == 'successor' and path == store.path and row['run_id'] != old_id)):
            raise OSError('power loss')
        write(path, row)

    with monkeypatch.context() as patch:
        patch.setattr(screen_run_store, '_write', interrupt)
        with pytest.raises(OSError, match='power loss'):
            store.archive_goal_switch(receipt)
    terminal = json.loads(store.path.read_text('utf-8'))
    assert terminal['finished'] and terminal['goal_switch_receipt'] == receipt
    assert archive_path.exists() == (failure_point == 'successor')
    with pytest.raises(BatchStopped, match='binding_changed'):
        ScreenRunStore(tmp_path, dict(BINDING, account_id=321), store.selected_settings, reconcile_joined_only=True)
    assert json.loads(store.path.read_text('utf-8')) == terminal
    restarted = ScreenRunStore(tmp_path, BINDING, store.selected_settings, reconcile_joined_only=True)
    assert restarted.run_id == terminal['next_batch']['run_id'] != old_id
    assert restarted.revision == 0 and not restarted.finished and not restarted.goal_switch
    assert json.loads(archive_path.read_text('utf-8')) == terminal
    assert restarted.archive_goal_switch(receipt) == restarted.run_id


def test_reopened_difficulty_keeps_two_independent_reads_of_a_static_guild_list(tmp_path):
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    progress = {'entry_tickets': 43, 'target_guild_id': 5, 'difficulty': 3}
    store.update(progress)
    old = {'scene': 'guild', 'difficulty': 2, 'frame': 'c'*64, 'visible_guild_ids': [4, 5, 6]}
    action = {'type': 'open_difficulty', 'guild_id': 5, 'difficulty': 3}
    ident = store.begin(action, old)
    home = {'scene': 'labyrinth_home', 'run_active': False, 'ticket_count': 43, 'frame': 'a'*64}
    first = dict(old, frame='b'*64, guild_read_id=1)
    second = dict(first, guild_read_id=2)
    original = store.path.read_bytes()
    for bad_home, bad_second in [(dict(home, run_active=True), second), (dict(home, ticket_count=42), second),
                                 (home, first), (home, dict(second, guild_read_id=True)),
                                 (home, dict(second, scene='difficulty')), (home, dict(second, frame=None))]:
        with pytest.raises(BatchStopped, match='pending_unresolved'):
            store.settle_reopened_difficulty(progress, bad_home, first, bad_second)
        assert store.path.read_bytes() == original

    resumed = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    updated = dict(progress, last_after=second)
    resumed.settle_reopened_difficulty(updated, home, first, second)
    saved = json.loads(store.path.read_text('utf-8'))
    assert saved['difficulty_menu_receipts'][ident] == dict(original={'id': ident, 'before': old, 'action': action},
                                                          home=home, first=first, second=second, resolution='menu_reopened')
    assert saved['pending'] is None and saved['completed'] == {'1': 0} and saved['state'] == updated
    assert resumed.revision == store.revision + 1
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        resumed.settle_reopened_difficulty(updated, home, first, second)


@pytest.mark.parametrize('action', ['pick_difficulty', 'apply_difficulty', 'confirm_departure', 'browse_guild'])
def test_reopened_difficulty_cannot_settle_another_operation(tmp_path, action):
    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    state = {'entry_tickets': 43}
    store.update(state)
    first = {'scene': 'guild', 'guild_read_id': 1, 'frame': 'a'*64}
    second = dict(first, guild_read_id=2)
    home = {'scene': 'labyrinth_home', 'run_active': False, 'ticket_count': 43, 'frame': 'b'*64}
    store.begin({'type': action}, first)
    old = store.path.read_bytes()
    with pytest.raises(BatchStopped, match='pending_unresolved'):
        store.settle_reopened_difficulty(state, home, first, second)
    assert store.path.read_bytes() == old


def _guard_case(directory, kind='move'):
    store = ScreenRunStore(directory, BINDING, SETTINGS)
    state = {'gold': 2000, 'owned_unit_ids': [121101], 'entry_tickets': 43, 'actual_guild_id': 1}
    store.update(state)
    if kind == 'move':
        action = {'type': 'move', 'target': 2, 'kind': 'normal'}
        before = {'scene': 'map', 'handler': 'map', 'choices': [2]}
        entry = 'LabyScreenMapMoveOnce'
    else:
        action = {'type': 'enter_challenge', 'challenge_kind': kind}
        before = {'scene': kind, 'handler': 'battle', 'can_challenge': True}
        entry = 'LabySceneActionOnce'
    ident = store.begin(action, before)
    native = dict(tasker_inited=True, task_id=200000123, native_ok=False, nodes=[], input_execution='not_sent',
                  native_evidence=dict(source='native_task_events', task_id=200000123, entry=entry, complete=True,
                                       started=True, finished=True, failed=True, recognition_failed=True,
                                       action_started=False, non_input_actions=[]))
    return store, dict(run_id=store.run_id, binding=BINDING, operation_id=ident, native=native)


@pytest.mark.parametrize('kind', ['move', 'normal_challenge'])
def test_guard_miss_preserves_original_intent_and_leaves_game_state_intact(tmp_path, kind):
    store, receipt = _guard_case(tmp_path, kind)
    state, pending, revision = store.state, store.pending, store.revision
    assert store.settle_guard_miss(receipt)
    saved = json.loads(store.path.read_text('utf-8'))
    assert saved['guard_miss_receipts'][pending['id']] == dict(original=pending, evidence=receipt)
    assert store.pending is None and store.state == state and store.completed == {'1': 0}
    assert store.revision == revision + 1 and not store.settle_guard_miss(receipt)


def test_guard_miss_can_use_paired_events_kept_alongside_the_legacy_timing_evidence(tmp_path):
    store, receipt = _guard_case(tmp_path)
    raw = receipt['native']
    raw['paired_native_evidence'] = raw['native_evidence']
    raw['native_evidence'] = dict(recognition_failed=True, action_started=False)
    assert store.settle_guard_miss(receipt)


@pytest.mark.parametrize('defect', [
    'partial', 'different_node', 'different_native_task', 'action_started', 'unproven_node',
    'already_clicked', 'timing_only', 'pre_dispatch', 'uid', 'run_id', 'operation_id', 'reopened',
])
def test_guard_miss_never_settles_an_unknown_or_unbound_input(tmp_path, defect):
    store, receipt = _guard_case(tmp_path)
    original = store.path.read_bytes()
    raw = receipt['native']
    proof = raw['native_evidence']
    if defect == 'partial':
        proof['complete'] = False
    elif defect == 'different_node':
        proof['entry'] = 'LabySceneActionOnce'
    elif defect == 'different_native_task':
        proof['task_id'] += 1
    elif defect == 'action_started':
        proof['action_started'] = True
    elif defect == 'unproven_node':
        raw['nodes'] = [{'name': 'Other', 'action': {'name': 'Other', 'success': True}}]
    elif defect == 'already_clicked':
        raw['nodes'] = [{'name': proof['entry'], 'completed': True, 'action': {'name': proof['entry'], 'success': True}}]
    elif defect == 'timing_only':
        del proof['source']
    elif defect == 'pre_dispatch':
        raw['native_evidence'] = dict(source='pre_dispatch', entry=proof['entry'], complete=True)
    elif defect == 'uid':
        receipt['binding'] = dict(BINDING, account_id=124)
    elif defect in ('run_id', 'operation_id'):
        receipt[defect] = 'a'*32
    elif defect == 'reopened':
        store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    assert not store.settle_guard_miss(receipt)
    assert store.path.read_bytes() == original


def test_guard_miss_does_not_settle_entering_a_boss_challenge(tmp_path):
    store, receipt = _guard_case(tmp_path, 'boss_challenge')
    original = store.path.read_bytes()
    assert not store.settle_guard_miss(receipt) and store.path.read_bytes() == original


@pytest.mark.parametrize('partial', [False, True])
def test_event_gold_settlement_checks_both_receipts_then_updates_all_progress_once(tmp_path, monkeypatch, partial):
    from pcr_maa.labyrinth import screen_event_navigation_store as navigation

    store = ScreenRunStore(tmp_path, BINDING, SETTINGS)
    recruit, roster = 131701, [120101, 131701]
    select = dict(type='select_unit', choice_num=3, unit_id=recruit)
    close = dict(type='close_joined', unit_ids=[recruit])
    joined = dict(scene='joined', handler='encounters', added_unit_ids=[recruit], candidate_actions=[close], frame='a'*64)
    origin = dict(run_id=store.run_id, entry_tickets=43, actual_guild_id=1, target_guild_id=1, actual_difficulty=3,
                  challenge_kind='normal_challenge', battle_started=True, owned_unit_ids=[120101], gold=3570,
                  move_target=dict(kind='event', encounter=dict(kind='event', scene='event', frame='b'*64)),
                  last_action=select, last_before=dict(scene='unit_choice', frame='c'*64, candidate_actions=[select]),
                  last_after=dict(joined, frame='d'*64))
    if partial:
        del origin['owned_unit_ids']
        origin['known_unit_ids'] = roster
        origin['move_target']['map'] = dict(unit_count=2)
    store.update(origin)
    ident = store.begin(close, joined)
    pending = store.pending
    context = navigation.event_context(tmp_path, BINDING['server'], BINDING['device'])
    assert context['pending'] == pending
    event = {'amount': 300}
    award = dict(scene='event_gold_obtained', frame='e'*64, amount=300)
    popup = dict(status='closed', run_id=store.run_id, source_join_id=ident, operation_id=ident,
                 action=dict(type='close_event_gold', amount=300), award=award, event_battle=event)
    # The separate navigation-store tests exercise the on-disk popup and OCR binding.
    disk = dict(popup, status='prepared')
    monkeypatch.setattr(navigation, 'read_event_close', lambda path, scoped: disk)
    proof = dict(operation_id=ident, run_id=store.run_id, guild_id=1, difficulty=3, unit_ids=[recruit],
                 owned_unit_ids=roster, unit_count=2, amount=300, gold_before=3770, gold_after=4070,
                 home_tickets=42, home_frame='1'*64, joined_frame=joined['frame'], popup_frame=award['frame'],
                 map_frame='2'*64, map_reads=[51, 52], map_read_id=52, relic_count=1,
                 landing={'method': 'map_registration'}, map_anchor={'current': 5, 'region': 1}, event_battle=event)
    captured = dict(popup, verified_home_frame=proof['home_frame'], verified_map_frame=proof['map_frame'])
    updated = dict(origin, event_reward_receipt=proof, gold=4070, map_anchor=proof['map_anchor'], owned_unit_ids=roster)
    if partial:
        del proof['owned_unit_ids'], updated['owned_unit_ids']
        proof.update(unit_count_before=2, unit_count=3, known_unit_ids=roster)
        updated['last_after'] = dict(scene='map',handler='map',frame=proof['map_frame'],gold=4070,unit_count=3)
    del updated['move_target']
    old = store.path.read_bytes()
    with pytest.raises(BatchStopped):
        store.settle_event_reward(updated, proof, captured)
    disk.update(status='closed')
    for changes in (dict(gold_before=3570), dict(map_reads=[52, 52]), dict(amount=3), dict(unit_ids=[111101]),
                    dict(operation_id='3'*32), dict(owned_unit_ids=[recruit])):
        invalid = dict(proof, **changes)
        with pytest.raises(BatchStopped):
            store.settle_event_reward(dict(updated, event_reward_receipt=invalid), invalid, captured)
    if partial:
        for changes in (dict(unit_count_before=3), dict(unit_count=2), dict(known_unit_ids=[*roster,111101])):
            invalid = dict(proof, **changes)
            with pytest.raises(BatchStopped):
                store.settle_event_reward(dict(updated, event_reward_receipt=invalid), invalid, captured)
        with pytest.raises(BatchStopped):
            store.settle_event_reward(dict(updated,owned_unit_ids=roster),proof,captured)
    with pytest.raises(BatchStopped):
        store.settle_event_reward(dict(updated, move_target=origin['move_target']), proof, captured)
    with pytest.raises(BatchStopped):
        store.settle_event_reward(updated, proof, dict(captured, award=dict(award, amount=100)))
    assert store.path.read_bytes() == old and store.pending == pending

    store.settle_event_reward(updated, proof, captured)
    saved = json.loads(store.path.read_text('utf-8'))
    assert saved['pending'] is None and saved['state'] == updated and saved['completed'] == {'1': 0}
    assert saved['event_reward_receipts'][ident] == dict(original=pending, joined=proof, popup=captured)
    with pytest.raises(BatchStopped):
        store.settle_event_reward(updated, proof, captured)


def test_partial_link_recruitment_persists_only_the_ids_actually_seen(tmp_path):
    from test_labyrinth_screen_reward_navigation_store import JOINED, MAP, MEMBERS, start
    from pcr_maa.labyrinth.screen_reward_navigation_store import pending_ticket_context, prepare_reward_close, mark_reward_closed

    template = start(tmp_path/'template')
    store = ScreenRunStore(tmp_path/'replay',template.binding,template.saved_settings)
    origin = dict(template.state, run_id=store.run_id, known_unit_ids=[120101],
                  move_target=dict(kind='link',map=dict(unit_count=5)))
    del origin['owned_unit_ids']
    store.update(origin)
    operation_id = store.begin(template.pending['action'],template.pending['before'])
    ctx = pending_ticket_context(store.directory,store.binding['server'],store.binding['device'])
    prepare_reward_close(store.directory,ctx,JOINED)
    closed = mark_reward_closed(store.directory,ctx,MAP)
    known = [120101, *MEMBERS]
    landing = dict(MAP, map_read_id=47, frame='f'*64, gold=1500, unit_count=8)
    ticket = dict(operation_id=operation_id, run_id=store.run_id, guild_id=5, difficulty=3, ticket_id=31100000,
                  unit_ids=MEMBERS, known_unit_ids=known, unit_count_before=5,unit_count=8,
                  home_tickets=42, home_frame='e'*64, joined_frame=JOINED['frame'], map_frame=landing['frame'],
                  map_reads=[44,47],gold_after=1500,relic_count=2)
    state = dict(store.state, known_unit_ids=known, gold=1500,last_after=landing)
    del state['move_target']
    popup = dict(closed,verified_home_frame=ticket['home_frame'],verified_map_frame=landing['frame'])
    original = store.path.read_bytes()
    for defect in (dict(unit_count_before=7),dict(unit_count=7),dict(owned_unit_ids=known),
                   dict(known_unit_ids=[*known, 99999]),dict(known_unit_ids=[120101]*4)):
        with pytest.raises(BatchStopped):
            store.settle_link_reward(state,dict(ticket,**defect),popup)
    for fabricated in (known, [], None):
        with pytest.raises(BatchStopped):
            store.settle_link_reward(dict(state,owned_unit_ids=fabricated),ticket,popup)
    with pytest.raises(BatchStopped):
        store.settle_link_reward(dict(state,last_after=dict(landing,scene='shop')),ticket,popup)
    assert store.path.read_bytes() == original
    store.settle_link_reward(state,ticket,popup)
    assert store.pending is None and store.state['known_unit_ids'] == known and 'owned_unit_ids' not in store.state


def test_only_a_preaward_complete_link_roster_can_supply_an_omitted_source_counter():
    from pcr_maa.labyrinth.screen_run_store import _reward_roster_matches

    saved = dict(owned_unit_ids=[101,102])
    full = [101,102,103]
    updated = dict(owned_unit_ids=full)
    proof = dict(unit_ids=[103], unit_count_before_source='confirmed_roster',unit_count_before=2,
                 unit_count=3,known_unit_ids=full,owned_unit_ids=full)
    assert _reward_roster_matches(saved,updated,proof,already_applied=False)
    assert not _reward_roster_matches(dict(known_unit_ids=[101,102]),updated,proof,already_applied=False)
    assert not _reward_roster_matches(saved,updated,dict(proof,unit_count_before=1),already_applied=False)
    assert not _reward_roster_matches(saved,updated,proof,already_applied=True)
