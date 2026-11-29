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
