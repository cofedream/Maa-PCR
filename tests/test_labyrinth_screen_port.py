from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from pcr_maa.labyrinth import screen_port
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.timing import Timings


@pytest.fixture
def port(monkeypatch):
    writes = []
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    scene = SimpleNamespace(kind='map')
    tasker = SimpleNamespace(controller=SimpleNamespace(cached_image=frame))
    monkeypatch.setattr(screen_port, 'MaaSceneRuntime',
                        lambda tasker, stopped, timings: SimpleNamespace(
                            observe=lambda **kwargs: scene, timings=timings or Timings()))
    handlers = {
        name: SimpleNamespace(
            SCENES={kind}, observe=lambda port, item: dict(scene=item.kind),
            choose=lambda port, before, progress, decision: {'type': 'move', 'target': 2},
            dispatch=lambda port, action, before: writes.append(deepcopy(action)),
            reconcile=lambda action, before, after: after['scene'] == 'rest')
        for name, kind in [('map', 'map'), ('shop', 'shop'), ('entry', 'labyrinth_home'),
                           ('settlement', 'final_clear'), ('inventory', 'inventory_roles')]}
    handlers['inventory'].map_facts = lambda owner, view: view
    handlers['inventory'].choose_map = lambda *args: None
    monkeypatch.setattr(screen_port, '_HANDLERS', tuple(handlers))
    monkeypatch.setattr(screen_port, '_handler', handlers.__getitem__)
    return screen_port.ScreenGamePort(tasker, None, 'cn-bilibili', lambda: False), writes, scene, handlers


def test_live_action_bound_to_its_observation_and_consumed_once(port):
    driver, writes, *_ = port
    before = driver.observe()
    assert driver.is_current_observation(before)
    action = driver.choose_action(before, {}, None)
    assert not driver.is_current_observation(before)
    driver.dispatch(action, before)
    assert not driver.is_current_observation(before)
    with pytest.raises(BatchStopped, match='screen_action_stale'):
        driver.dispatch(action, before)
    assert writes == [{'type': 'move', 'target': 2}]
    assert driver.reconcile(action, before, {'scene': 'rest'})
    assert not driver.reconcile(action, before, {'scene': 'map'})
    assert len(writes) == 1


@pytest.mark.parametrize('case', ['pending', 'started', 'no_hud', 'unowned', 'result', 'after_next'])
def test_moving_battle_hud_uses_classifier_frame_before_other_pages(port, monkeypatch, case):
    driver, writes, scene, handlers = port
    scene.kind = 'unknown'
    scene.payload = dict(same_frame=True, controls={'next': {}} if case == 'result' else {})
    scene.payload['frame_pixel_sha256'] = driver._digest()
    calls = []
    def entry(owner, item):
        calls.append('entry')
        owner.tasker.controller.cached_image[0, 0] = 42
        return None
    def battle(owner, item):
        calls.append('battle')
        if case != 'no_hud' and owner._digest() == item.payload['frame_pixel_sha256']:
            return dict(scene='battle', timer='1:02')
    handlers['entry'].SCENES = {'unknown'}
    handlers['entry'].observe = entry
    handlers['battle'] = SimpleNamespace(SCENES={'unknown'}, observe=battle)
    monkeypatch.setattr(screen_port, '_HANDLERS', tuple(handlers))
    driver.progress = dict(challenge_kind='ex_challenge', battle_started=case not in ('unowned', 'pending'),
                           last_action=dict(type='start_battle'))
    if case == 'pending':
        driver.progress.update(last_action={}, pending_action=dict(type='start_battle'))
    if case == 'after_next':
        driver.progress['pending_action'] = dict(type='battle_next')
    seen = driver.observe()
    if case in ('pending', 'started'):
        assert calls == ['battle'] and seen['scene'] == 'battle'
        assert seen['frame'] == scene.payload['frame_pixel_sha256']
    else:
        assert seen['scene'] == 'unknown'
        assert calls == (['battle', 'entry'] if case == 'no_hud' else ['entry', 'battle'])
    assert not writes


def test_reading_new_frame_invalidates_issued_click(port):
    driver, writes, *_ = port
    before = driver.observe()
    action = driver.choose_action(before, {}, None)
    driver.tasker.controller.cached_image[0, 0] = 255
    driver.observe()
    with pytest.raises(BatchStopped, match='screen_observation_stale'):
        driver.choose_action(before, {}, None)
    with pytest.raises(BatchStopped, match='screen_action_stale'):
        driver.dispatch(action, before)
    assert not writes


@pytest.mark.parametrize('fail', [False, True])
def test_score_memo_is_reused_inside_one_action_then_released(port, fail):
    from pcr_maa.labyrinth.roles import Context, load_optimizer

    driver, writes, _, handlers = port
    score = load_optimizer().score
    score.cache_clear()
    team = ('1001', '1003', '1011', '1023', '1059')
    context = Context()

    def choose(*args):
        evaluation = score(team, context)
        assert score(team, context) is evaluation
        info = score.cache_info()
        assert (info.hits, info.misses, info.currsize) == (1, 1, 1)
        if fail:
            raise BatchStopped('test_plan_failed')
        return {'type': 'move', 'target': 2}

    handlers['map'].choose = choose
    before = driver.observe()
    try:
        if fail:
            with pytest.raises(BatchStopped, match='test_plan_failed'):
                driver.choose_action(before, {}, None)
        else:
            assert driver.choose_action(before, {}, None) == {'type': 'move', 'target': 2}
        assert score.cache_info().currsize == 0
        assert not writes
    finally:
        score.cache_clear()


def test_idle_native_history_trim_is_rate_limited_and_requires_a_fresh_read(port, monkeypatch):
    driver, writes, _, _ = port
    monkeypatch.setattr(screen_port, '_NATIVE_HISTORY_OBSERVATIONS', 3)
    cleared = []
    driver.tasker.running = False
    driver.tasker.clear_cache = lambda: cleared.append(True) or True
    driver.observe()
    before = driver.observe()
    assert not driver.trim_native_history() and driver.is_current_observation(before)
    before = driver.observe()
    assert driver.trim_native_history()
    assert not driver.is_current_observation(before)
    with pytest.raises(BatchStopped, match='screen_observation_stale'):
        driver.choose_action(before, {}, None)
    after = driver.observe()
    action = driver.choose_action(after, {}, None)
    driver.dispatch(action, after)
    assert writes == [{'type': 'move', 'target': 2}]
    assert not driver.trim_native_history()
    assert cleared == [True]


@pytest.mark.parametrize('stage,limit,pending', [('team', 16, False), ('team', 16, True),
                                                ('map', 32, False), ('boss_summary', 32, False)])
def test_native_history_trim_uses_shorter_team_interval(port, stage, limit, pending):
    driver, writes, scene, handlers = port
    scene.kind = stage
    handlers['map'].SCENES.add(stage)
    cleared = []
    driver.tasker.running = False
    driver.tasker.clear_cache = lambda: cleared.append(True) or True
    for _ in range(limit - 1):
        before = driver.observe()
        assert not driver.trim_native_history() and driver.is_current_observation(before)
    before = driver.observe()
    if pending:
        driver.set_progress({'pending': {'action': {'type': 'toggle_unit'}}})
        assert not driver.trim_native_history() and driver.is_current_observation(before)
        driver.set_progress({})
        before = driver.observe()
    assert driver.trim_native_history() and not driver.is_current_observation(before)
    assert cleared == [True] and not writes


@pytest.mark.parametrize('busy', ['pending', 'pending_action', 'running', 'stopping', 'cancelled', 'issued'])
def test_keeps_native_history_until_the_next_safe_boundary(port, monkeypatch, busy):
    driver, writes, _, _ = port
    monkeypatch.setattr(screen_port, '_NATIVE_HISTORY_OBSERVATIONS', 1)
    driver.tasker.running = False
    cleared = []
    driver.tasker.clear_cache = lambda: cleared.append(True) or True
    before = driver.observe()
    if busy in ('pending', 'pending_action'):
        driver.set_progress({busy: {'type': 'move'}})
    elif busy in ('running', 'stopping'):
        setattr(driver.tasker, busy, True)
    elif busy == 'cancelled':
        driver.stop = lambda: True
    else:
        driver.choose_action(before, {}, None)
    if busy in ('cancelled', 'stopping'):
        with pytest.raises(BatchStopped, match='stopped'):
            driver.trim_native_history()
    else:
        assert not driver.trim_native_history()
    assert not cleared and not writes


def test_failed_native_trim_keeps_current_read_and_is_rate_limited(port, monkeypatch):
    driver, *_ = port
    monkeypatch.setattr(screen_port, '_NATIVE_HISTORY_OBSERVATIONS', 1)
    driver.tasker.running = False
    attempted = []

    def reject_trim():
        attempted.append(True)
        return False

    driver.tasker.clear_cache = reject_trim
    before = driver.observe()
    assert not driver.trim_native_history() and driver.is_current_observation(before)
    assert not driver.trim_native_history() and attempted == [True]


@pytest.mark.parametrize('stage,resuming', [('map', False), ('map', True), ('team', False),
                                           ('battle', False), ('boss_summary', False), ('relic_reward', False)])
def test_screen_runner_trims_only_before_a_fresh_plan(port, monkeypatch, stage, resuming):
    from pcr_maa.labyrinth import screen_run
    from pcr_maa.labyrinth.config import Goal, Settings

    driver, writes, scene, handlers = port
    trace = []
    driver.tasker.running = False
    driver.tasker.clear_cache = lambda: trace.append('trim') or True
    monkeypatch.setattr(screen_port, '_NATIVE_HISTORY_OBSERVATIONS', 2)
    monkeypatch.setattr(screen_port, '_NATIVE_HISTORY_TEAM_OBSERVATIONS', 2)
    monkeypatch.setattr(screen_run, '_ready_to_plan', lambda *args, **kwargs: True)
    observe = driver.observe
    observe()
    scene.kind = stage
    handlers['map'].SCENES.add(stage)

    def read_map():
        trace.append('observe')
        return observe()

    def plan(port, before, progress, decision):
        assert port.is_current_observation(before)
        trace.append('plan')
        raise BatchStopped('end_of_probe')

    driver.observe = read_map
    handlers['map'].choose = plan
    state = {'position': {'region': 1}} if resuming else {}
    if stage == 'battle':
        state.update(challenge_kind='boss_challenge', last_action={'type': 'start_battle'}, battle_started=True)
    store = SimpleNamespace(
        state=state, pending=None, completed={'1': 0}, finished=False, run_id='a' * 32, revision=1,
        update=lambda _: None,
    )
    with pytest.raises(BatchStopped, match='end_of_probe'):
        screen_run.run_screen_batch(driver, None, store, Settings((Goal(1, 1),)),
                                    account_id=1, checkpoint=lambda: None, sleep=lambda _: None)
    assert trace == (['observe', 'plan'] if resuming else ['observe', 'trim', 'observe', 'plan'])
    assert not writes


@pytest.mark.parametrize('scenario', ['owned', 'unowned', 'pending', 'expired', 'expires_after_trim'])
def test_hidden_battle_cleanup_keeps_readback_and_deadline(port, monkeypatch, scenario):
    from pcr_maa.labyrinth import screen_run
    from pcr_maa.labyrinth.config import Goal, Settings

    driver, writes, scene, handlers = port
    trace = []
    driver.tasker.running = False
    driver.tasker.clear_cache = lambda: trace.append('trim') or True
    monkeypatch.setattr(screen_port, '_NATIVE_HISTORY_OBSERVATIONS', 2)
    observe = driver.observe
    observe()
    views = iter(['unknown', 'boss_summary' if scenario == 'owned' else 'unknown'])
    handlers['map'].SCENES.add('boss_summary')

    def read():
        scene.kind = next(views)
        trace.append(scene.kind)
        return observe()

    def plan(port, before, progress, decision):
        assert port.is_current_observation(before)
        trace.append('plan')
        raise BatchStopped('end_of_probe')

    driver.observe = read
    handlers['map'].choose = plan
    start = {'type': 'start_battle'}
    state, pending = {}, None
    if scenario != 'unowned':
        state['challenge_kind'] = 'boss_challenge'
        if scenario == 'pending':
            pending = {'action': start, 'before': {'scene': 'team', 'handler': 'map'}}
        else:
            state.update(last_action=start, battle_started=True)
    store = SimpleNamespace(state=state, pending=pending, completed={'1': 0}, finished=False,
                            run_id='a' * 32, revision=1, update=lambda _: None)
    last_tick = {'owned': 2., 'unowned': 35.}.get(scenario, 300.)
    clock = iter([0., 0., 300. if scenario == 'expired' else 1., last_tick])
    status = {'owned': 'end_of_probe', 'pending': 'screen_pending_readback_unknown'}
    with pytest.raises(BatchStopped, match=status.get(scenario, 'screen_observation_unknown')):
        screen_run.run_screen_batch(driver, None, store, Settings((Goal(1, 1),)),
                                    account_id=1, checkpoint=lambda: None, clock=lambda: next(clock),
                                    sleep=lambda _: None)
    expected = {
        'owned': ['unknown', 'trim', 'boss_summary', 'plan'],
        'unowned': ['unknown', 'unknown'],
        'pending': ['unknown', 'unknown'],
        'expired': ['unknown'],
        'expires_after_trim': ['unknown', 'trim', 'unknown'],
    }
    assert trace == expected[scenario] and not writes


def test_map_classification_with_no_position_waits_for_new_observation(port):
    driver, writes, scene, handlers = port
    handlers['map'].observe = lambda *_: None
    observation = driver.observe()
    assert observation['scene'] == 'unknown' and observation['raw_scene'] == 'map'
    assert driver.choose_action(observation, {}, None) is None
    assert not writes


def _classifications(driver, *kinds):
    sequence = iter(kinds)
    driver.runtime.observe = lambda **_: SimpleNamespace(kind=next(sequence))


def _failed_read(reason):
    def observe(*_):
        raise BatchStopped(reason)
    return observe


@pytest.mark.parametrize('reason', ['game_session_readback_unknown', 'link_result_unknown',
                                    'screen_detail_readback_unknown', 'character_stability_unknown',
                                    'character_readback_unknown'])
def test_changed_page_needs_a_complete_fresh_observation(port, reason):
    driver, writes, _, handlers = port
    _classifications(driver, 'shop', 'map', 'map')
    handlers['shop'].observe = _failed_read(reason)
    transition = driver.observe()
    assert (transition['scene'], transition['previous_scene'], transition['raw_scene']) == ('unknown', 'shop', 'map')
    assert driver.choose_action(transition, {}, None) is None
    assert driver.observe()['handler'] == 'map'
    assert not writes


@pytest.mark.parametrize('reason', ['game_session_readback_unknown', 'link_result_unknown',
                                    'screen_detail_readback_unknown', 'character_stability_unknown',
                                    'character_readback_unknown'])
def test_failed_read_on_same_page_preserves_original_reason(port, reason):
    driver, writes, _, handlers = port
    _classifications(driver, 'shop', 'shop')
    handlers['shop'].observe = _failed_read(reason)
    with pytest.raises(BatchStopped, match=reason):
        driver.observe()
    assert not writes


@pytest.mark.parametrize('interruption', ['date_changed', 'disconnected'])
def test_second_observation_preserves_game_interruptions(port, interruption):
    driver, writes, _, handlers = port
    _classifications(driver, 'shop', interruption)
    handlers['shop'].observe = _failed_read('link_result_unknown')
    with pytest.raises(BatchStopped, match=interruption):
        driver.observe()
    assert not writes


def test_different_error_and_failed_dispatch_do_not_request_a_second_read(port):
    driver, writes, _, handlers = port
    _classifications(driver, 'shop', 'map')
    handlers['shop'].observe = _failed_read('shop_wrong_balance')
    with pytest.raises(BatchStopped, match='shop_wrong_balance'):
        driver.observe()
    before = driver.observe()
    action = driver.choose_action(before, {}, None)
    handlers['map'].dispatch = _failed_read('link_result_unknown')
    with pytest.raises(BatchStopped, match='link_result_unknown'):
        driver.dispatch(action, before)
    with pytest.raises(BatchStopped, match='screen_action_stale'):
        driver.dispatch(action, before)
    assert not writes


def test_cancellation_after_failed_observation_stops_before_recapture(port):
    driver, writes, _, handlers = port
    _classifications(driver, 'shop')
    def cancel(*_):
        driver.stop = lambda: True
        raise BatchStopped('game_session_readback_unknown')
    handlers['shop'].observe = cancel
    with pytest.raises(BatchStopped, match='stopped'):
        driver.observe()
    assert not writes


def test_map_during_the_opening_grant_wait_cannot_issue_movement(port, monkeypatch):
    from pcr_maa.labyrinth import screen_opening_invite
    driver, writes, _, _ = port
    guards = []

    def awaiting_reward(current_port, map_view):
        guards.append((current_port, map_view['scene']))
        return dict(scene='unknown', raw_scene='map')

    monkeypatch.setattr(screen_opening_invite, 'guard_map_after_grant', awaiting_reward)
    observed = driver.observe()
    assert guards == [(driver, 'map')]
    assert observed['scene'] == 'unknown' and observed['raw_scene'] == 'map'
    assert driver.choose_action(observed, {}, None) is None and not writes


@pytest.mark.parametrize('kind', ['date_changed', 'disconnected'])
def test_explicit_interruption_stops_with_original_game_reason(port, kind):
    driver, writes, scene, _ = port
    scene.kind = kind
    with pytest.raises(BatchStopped, match=kind):
        driver.observe()
    assert not writes


@pytest.mark.parametrize('operation', ['settle_clear', 'settle_external_clear'])
def test_clear_verification_belongs_to_finished_run_not_home_entry(port, operation):
    driver, writes, scene, handlers = port
    scene.kind = 'labyrinth_home'
    handlers['settlement'].choose = lambda *args: {'type': operation, 'guild_id': 2}
    handlers['settlement'].reconcile = lambda action, before, after: (
        after.get('run_active') is False and after.get('ticket_count') == 2)
    before = driver.observe()
    action = driver.choose_action(before, {'final_boss_victory': True, 'clear_seen': True}, None)
    assert action['type'] == operation
    assert not driver.reconcile(action, before, {'scene': 'labyrinth_home', 'run_active': True})
    assert driver.reconcile(action, before, {'scene': 'labyrinth_home', 'run_active': False, 'ticket_count': 2})
    assert not writes


def test_map_inventory_open_and_resume_use_the_inventory_handler(port):
    driver, writes, _, handlers = port
    action = dict(type='inventory_roles_open', unit_count=2, region=1)
    handlers['inventory'].choose_map = lambda *args: action
    handlers['inventory'].reconcile = lambda action, before, after: after['scene'] == 'inventory_roles'
    before = driver.observe()
    assert before['handler'] == 'map'
    assert driver.choose_action(before, {'resume_map_inventory': True}, None)['type'] == 'move'
    assert driver.choose_action(before, {'verify_joined_inventory': True}, None) == action
    driver.dispatch(action, before)
    assert driver.reconcile(action, before, {'scene':'inventory_roles'})
    assert writes == [action]


def test_service_requires_observed_difficulty_and_a_current_path_position(port):
    driver, *_ = port
    calls = []
    def decide(kind, common, observed):
        calls.append((kind, common))
        return {'action': 'manual'}
    decision = SimpleNamespace(decide=decide)
    progress = dict(decision_run_id=4, region=2, difficulty=5, block_id=22,
                    gold=100, owned_unit_ids=[100101], owned_relic_ids=[])
    assert driver.suggest(decision, 'team', {'past_attempts': []}, {}, progress) is None
    progress['actual_difficulty'] = 5
    assert driver.suggest(decision, 'path', {}, {}, progress) is None
    assert calls == []
    assert driver.suggest(decision, 'team', {'past_attempts': []}, {}, progress) == {'action':'manual'}
    assert len(calls) == 1 and calls[0][1]['difficulty'] == 5
