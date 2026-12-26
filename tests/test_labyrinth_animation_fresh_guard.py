"""Owned animations must recheck the current frame before their one-shot input."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa import native
from pcr_maa.labyrinth import autoplay, scene, shop_execution as shops
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.timing import NativeTimings
from pcr_maa.replay import SavedImages
from test_labyrinth_autoplay import make, receipt, route_for
from test_labyrinth_recognition_perf_r50 import SceneContext
from test_labyrinth_reward_shop_upstream import harness


_RESULT_NEXT = ('BATTLE_RESULT_BOSS_SUMMARY_NEXT_BUTTON', 'BATTLE_RESULT_NEXT_BUTTON')


@pytest.mark.parametrize('action,initial,following,target', [
    (action, 'unknown', following, target)
    for action, target in [('advance_character_animation', None),
                           ('advance_final_unknown', [640, 520, 1, 1])]
    for following in ['map', 'move_confirmation', 'unknown']
] + [
    ('advance_character_animation', 'event_animation', following, None)
    for following in ['map', 'move_confirmation']
] + [
    ('advance_final_unknown', 'unknown', following, [640, 520, 1, 1])
    for following in _RESULT_NEXT
] + [
    ('advance_character_animation', 'unknown', 'fading_victory', None)
])
def test_animation_input_checks_the_fresh_scene(tmp_path, monkeypatch, action, initial, following, target):
    previous = SceneContext(scene._RULES[initial][0] if initial != 'unknown' else ())
    # A result's Next alone is still classified unknown; the final guard must reject it.
    current = SceneContext(('WIN','ITEM_TITLE','BATTLE_RESULT_REWARD_BANNER') if following == 'fading_victory' else
        (following,) if following in _RESULT_NEXT else
        (*scene._RULES[following][0], 'AREA') if following != 'unknown' else ())
    original = scene.SceneRecognition.analyze

    def recognize(self, context, argv):
        # Only primitive recognitions are synthetic; keep the production scene guard.
        context = current if argv.image[0, 0, 0] else previous
        return original(context.observer, context, argv)

    monkeypatch.setattr(scene.SceneRecognition, 'analyze', recognize)
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource()
    controller = SavedImages([[np.zeros((720, 1280, 3), np.uint8)],
                              [np.full((720, 1280, 3), 37, np.uint8)]])
    owner = native.bind(resource, controller)
    runtime = scene.MaaSceneRuntime(owner)
    collector = NativeTimings(owner, controller, runtime.timings)
    try:
        stale = runtime.observe()
        assert stale.kind == initial
        controller.stage = 1
        observed = original(current.observer, current,
            NS(image=controller.stages[1][0], custom_recognition_param={}))
        assert observed.detail['kind'] == ('unknown' if following in (*_RESULT_NEXT, 'fading_victory') else following)
        sent = True
        try:
            result = runtime.perform(stale, action, target=target)
            assert result['native_ok']
        except native.NativeInputNotSent as error:
            sent = False
            assert error.receipt['input_execution'] == 'not_sent'
            assert error.receipt['native_evidence']['recognition_failed'] is True
            assert error.receipt['native_evidence']['action_started'] is False
        assert controller.clicks == ([[640, 520]] if following == 'unknown' else [])
        assert sent is (following == 'unknown')
        assert not controller.swipes
    finally:
        assert native.wait_job(owner.post_stop(), seconds=10).succeeded
        collector.close()


def failed_animation(status):
    if status == 'uncertain':
        return RuntimeError('Native input outcome unknown; no retry')
    return native.NativeInputNotSent(dict(input_execution='not_sent',
        native_evidence=dict(entry='LabySceneActionOnce', finished=True,
            recognition_failed=status == 'proven_unsent', action_started=False)))


@pytest.mark.parametrize('source', ['role_reward', 'free_role_reward'])
@pytest.mark.parametrize('page,parent,success', [
    ('joined', 60, True), ('joined', 12.5, False), ('unknown', 60, False),
    ('role_reward', 60, False),
])
def test_slow_reward_guard_grants_only_a_bounded_joined_read(monkeypatch, source, page, parent, success):
    batch, stamp = harness()
    clock = [0.0]
    reads, attempts = [], []
    def observe(*, timeout):
        reads.append(native.RUN_DEADLINE.get())
        clock[0] = 2 if len(reads) == 1 else 13
        return scene.Scene('unknown' if len(reads) == 1 else page, receipt(), {})
    def perform(current, action):
        attempts.append(action)
        clock[0] = 8
        raise failed_animation('proven_unsent')
    runtime = NS(tasker=NS(), stamp=stamp, observe=observe, perform=perform)
    monkeypatch.setattr(native, 'active_now', lambda: clock[0])
    monkeypatch.setattr(autoplay, '_poll_pause', lambda *args: None)
    token = native.RUN_DEADLINE.set(parent)
    try:
        def wait():
            return scene.MaaSceneRuntime.wait_for(runtime, batch, {'joined','role_reward'}, source=source,
                timeout=12, reason='role_reward_readback_unknown', acquisition_fields={'enter_id':282})
        if success:
            assert wait().kind == 'joined'
        else:
            with pytest.raises(BatchStopped, match='^role_reward_readback_unknown$'):
                wait()
        assert native.RUN_DEADLINE.get() == parent
        assert reads == [12, min(parent, 20)]
        assert attempts == ['advance_character_animation']
    finally:
        native.RUN_DEADLINE.reset(token)


@pytest.mark.parametrize('case', ['link', 'not_sent', 'other_wait', 'other_source',
                                  'no_block', 'invalid_enter', 'wrong_owner'])
def test_long_name_probe_needs_a_confirmed_advance_in_this_link_wait(monkeypatch, case):
    batch, stamp = harness()
    clock, observations, attempts = [0.0], [], []
    pages = iter(['character_animation', 'joined', 'joined'])
    fields = dict(source='maa', enter_id=148, block_id=10302)
    if case == 'no_block':
        fields.pop('block_id')
    if case == 'invalid_enter':
        fields['enter_id'] = True
    if case == 'wrong_owner':
        fields['source'] = 'replay'

    def observe(**options):
        observations.append(options)
        return scene.Scene(next(pages), receipt(), {})

    def perform(current, action):
        attempts.append(action)
        if case == 'not_sent':
            raise failed_animation('proven_unsent')
        return receipt(action=True)

    runtime = NS(tasker=NS(), stamp=stamp, observe=observe, perform=perform)
    monkeypatch.setattr(native, 'active_now', lambda: clock[0])
    monkeypatch.setattr(autoplay, '_poll_pause', lambda *args: clock.__setitem__(0, clock[0] + 1))
    for _ in range(2):
        result = scene.MaaSceneRuntime.wait_for(runtime, batch, {'joined', 'item_reward', 'map', 'area_transition'},
            source='role_reward' if case == 'other_source' else 'character_animation', timeout=20,
            reason='role_reward_readback_unknown' if case == 'other_wait' else 'link_result_unknown',
            acquisition_fields=fields)
        assert result.kind == 'joined' and runtime._scene_probe_kinds is None
    # Only the next read of the same active wait can ask for the wider search.
    assert [r.get('expect_link_entrance', False) for r in observations] == [False, case == 'link', False]
    if case == 'link':
        assert observations[1]['probe_kinds'] == sorted(scene._RULES)
    assert attempts == ['advance_character_animation']


@pytest.mark.parametrize('status', ['proven_unsent', 'uncertain', 'unproven_unsent'])
def test_autoplay_animation_recovery_preserves_input_evidence(tmp_path, status):
    route = route_for([1, 5])
    runner, batch, runtime, _, _ = make(tmp_path, route, [('joined', {})])
    runner.route = route
    runner.cursor = autoplay.RunCursor(index=1)
    runner.actions.enter_id = route.enter_id
    attempts = []

    def perform(current, action):
        attempts.append(action)
        raise failed_animation(status)

    runtime.perform = perform
    source = scene.Scene('event_animation', receipt(), {})
    if status == 'proven_unsent':
        following = runner._do(batch, route, source, 'advance_character_animation', {'joined'})
        assert following.kind == 'joined' and runner.last_scene is following
        assert runtime.reads == 1
    else:
        expected = RuntimeError if status == 'uncertain' else BatchStopped
        with pytest.raises(expected) as caught:
            runner._do(batch, route, source, 'advance_character_animation', {'joined'})
        assert type(caught.value) is expected
        assert runtime.reads == 0
    assert attempts == ['advance_character_animation']
    event = batch.journal.events()[-1]
    assert event['state'] == ('in_flight' if status == 'uncertain' else 'settled')
    if status != 'uncertain':
        assert event['result']['input_execution'] == 'not_sent'
        assert event['result']['input_action_verified'] is False


@pytest.mark.parametrize('status', ['proven_unsent', 'uncertain', 'unproven_unsent'])
def test_shop_animation_recovery_keeps_joined_and_input_evidence(status):
    batch, stamp = harness()
    shop = shops.MaaShop.__new__(shops.MaaShop)
    shop.stamp, shop.tasker, shop.timings = stamp, object(), NS()
    pages = iter(['event_animation', 'joined', 'shop'])
    reads, attempts = [], []

    def wait_for(*args, **kwargs):
        kind = next(pages)
        reads.append(kind)
        return scene.Scene(kind, receipt(), {})

    def perform(current, action):
        attempts.append(action)
        if action == 'advance_character_animation':
            raise failed_animation(status)
        assert current.kind == 'joined' and action == 'close_reward'
        return receipt(action=True)

    shop.scene = NS(wait_for=wait_for, perform=perform)
    characters = NS(read=lambda *a, **kw: (dict(roles_joined=['confirmed']), receipt()))
    selected = dict(choice_imprint=False, role_class=None)
    if status == 'proven_unsent':
        assert shop._imprint_following(batch, 1, 'imprint', [], characters, selected) == ['confirmed']
        assert reads == ['event_animation', 'joined', 'shop']
        assert attempts == ['advance_character_animation', 'close_reward']
    else:
        expected = RuntimeError if status == 'uncertain' else BatchStopped
        with pytest.raises(expected) as caught:
            shop._imprint_following(batch, 1, 'imprint', [], characters, selected)
        assert type(caught.value) is expected
        assert reads == ['event_animation'] and attempts == ['advance_character_animation']
    events = [event for event in batch.journal.events()
              if event['operation'] == 'shop_imprint_advance_character_animation']
    assert len(events) == (1 if status == 'uncertain' else 2)
    assert events[-1]['state'] == ('in_flight' if status == 'uncertain' else 'settled')
    if status != 'uncertain':
        assert events[-1]['result']['input_execution'] == 'not_sent'
        assert events[-1]['result']['input_action_verified'] is False


def test_fading_victory_waits_for_relic_without_animation_input(monkeypatch):
    batch, stamp = harness()
    clock = [0.0]
    reads = []
    anchors = dict.fromkeys(('WIN', 'ITEM_TITLE', 'BATTLE_RESULT_REWARD_BANNER'), {})
    pages = iter([scene.Scene('unknown', receipt(), dict(anchors=anchors)),
                  scene.Scene('relic_reward', receipt(), {})])

    def observe(*, timeout):
        reads.append(timeout)
        clock[0] += 6.18 if len(reads) == 1 else 15.25
        return next(pages)

    def perform(*args):
        pytest.fail('Victory reward transition is not a character animation')

    runtime = NS(tasker=NS(), stamp=stamp, observe=observe, perform=perform)
    monkeypatch.setattr(native, 'active_now', lambda: clock[0])
    monkeypatch.setattr(autoplay, '_poll_pause', lambda *args: None)
    result = scene.MaaSceneRuntime.wait_for(runtime, batch, {'battle_victory', 'relic_reward'},
        source='battle_victory', timeout=30, acquisition_fields=dict(source='maa', enter_id=1))
    assert result.kind == 'relic_reward'
    assert len(reads) == 2 and reads[1] <= 30 - 6.18
    assert result.payload['acquisition_driver_advanced'] is False
    assert not batch.journal.events()
