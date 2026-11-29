from pathlib import Path
from types import SimpleNamespace
from contextlib import contextmanager
import os
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from pcr_maa.labyrinth import screen_event_choice as events
from pcr_maa.labyrinth.batch import BatchStopped


def test_event_gold_read_and_close_keep_separate_native_receipts(monkeypatch):
    pipelines = {}
    def install(nodes):
        pipelines.update(nodes)
        return True

    resource = SimpleNamespace(_labyrinth_screen_event_result=SimpleNamespace(item=SimpleNamespace()),
                               override_pipeline=install)
    port = SimpleNamespace(stop=lambda: False, tasker=SimpleNamespace(_resource_holder=resource))
    read = 'LabyScreenArenaGoldRead'
    close = 'LabyScreenArenaGoldClose'
    proof = dict(entry=read, source='native_task_events', complete=True, task_id=155, failed=True,
                 recognition_failed=True, action_started=False)
    missed = dict(native_ok=False, tasker_inited=True, task_id=155, nodes=[], native_evidence=proof)
    def run(tasker, node, **kwargs):
        if node == read:
            assert kwargs == {} and pipelines[node]['action'] == 'DoNothing' and 'max_hit' not in pipelines[node]
            return missed
        assert node == close and kwargs == dict(reset_hits=(close,), require_input=True)
        assert pipelines[node]['action'] == 'Click' and pipelines[node]['max_hit'] == 1
        raise RuntimeError('Native input outcome unknown; no retry')

    monkeypatch.setattr(events.native, 'run', run)
    with pytest.raises(BatchStopped, match='^screen_detail_readback_unknown$'):
        events._result_receipt(port, read_gold=True)
    # A different task cannot establish that this read missed.
    proof['task_id'] = 104
    assert events._result_receipt(port, read_gold=True) is None
    with pytest.raises(RuntimeError, match='Native input outcome unknown'):
        events._result_receipt(port, ['获得道具', '阿尔法金币×200'], read_gold=True, amount=200, gold=4580)


def scene(event_id, *, trusted=True):
    options = events._option_data()[event_id]
    controls = [dict(choice_id=key, slot=row['choice_num'] - 1, box=[10, 10, 90, 40],
                     enabled_confidence=.8) for key, row in options.items()]
    event = dict(event_id=event_id, trusted=trusted, same_frame=True, choices=controls,
                 frame_pixel_sha256='a' * 64)
    return SimpleNamespace(kind='event', payload=dict(event=event))


def test_event_needs_matching_identity_slots_and_a_second_frame():
    port = SimpleNamespace(runtime=SimpleNamespace(observe=lambda **kw: scene(1314)))
    assert events.observe(port, scene(1101, trusted=False)) is None
    saved = scene(1314, trusted=False)
    assert events.observe(port, saved)['event_id'] == 1314
    swapped = scene(1101)
    swapped.payload['event']['choices'][0]['slot'] = 1
    assert events.observe(port, swapped) is None
    mismatched = scene(1314)
    mismatched.payload['event']['same_frame'] = False
    assert events.observe(port, mismatched) is None


def test_options_pass_current_master_fields_and_enforce_affordability():
    replies = []

    def suggest(decision, kind, data, before, progress):
        replies.append((kind, data))
        return {'action': 'select', 'choice_num': 2}

    port = SimpleNamespace(settings=SimpleNamespace(strategy=None), suggest=suggest,
                           stop=lambda: False, progress={'gold': 1999})
    before = events.observe(port, scene(1107))
    free = events.choose(port, before, {}, object())
    assert free['choice_id'] == 11073 and not replies
    assert events.choose(port, before, {'gold': 1999}, object()) == free
    paid = events.choose(port, before, {'gold': 2000}, object())
    assert paid['choice_id'] == 11072
    assert replies[0][0] == 'event'
    assert replies[0][1]['options'][1] == dict(choice_num=2, choice_id=11072, condition_type=1,
                                               condition_value=2000, unit_id=102301)
    with pytest.raises(BatchStopped):
        events.dispatch(port, paid, before)
    port.settings.strategy = {'event_choice_overrides': {'1107': 11071}}
    assert events.choose(port, before, {'gold': 2000}, object())['choice_id'] == 11071
    assert len(replies) == 1


def test_disabled_recruit_choices_and_wrong_page_cannot_be_settled():
    port = SimpleNamespace(settings=SimpleNamespace(strategy=None))
    guild = scene(1101)
    guild.payload['event']['choices'][0]['enabled_confidence'] = .1
    before = events.observe(port, guild)
    assert [a['choice_id'] for a in before['candidate_actions']] == [11012]
    action = events.choose(port, before, {}, None)
    assert not events.reconcile(action, before, before)
    assert not events.reconcile(action, before, {'scene': 'unknown'})
    assert not events.reconcile(action, before, {'scene': 'event', 'event_id': 999})
    assert not events.reconcile(dict(action, choice_id=11011), before, {'scene': 'joined'})
    assert events.reconcile(action, before, {'scene': 'joined'})
    assert events.reconcile(action, before, events.observe(port, scene(1314)))
    assert 'added_unit_ids' not in action and 'owned_unit_ids' not in before


def test_generic_result_needs_the_last_event_action_and_retains_only_read_rows(monkeypatch):
    port = SimpleNamespace(progress={}, stop=lambda: False)
    raw = SimpleNamespace(kind='item_reward', payload={})
    before = events.observe(port, scene(1314))
    action = events.choose(port, before, {}, None)
    item = dict(name='银币', quantity=250)
    monkeypatch.setattr(events, '_result_receipt', lambda port, signature=None:
                        (dict(signature=['获得道具', '银币×250'], items=[item]), {}))
    assert events.observe(port, raw) is None
    port.progress = dict(pending=dict(before=before, action=action))
    observed = events.observe(port, raw)
    assert observed['items'] == [item] and 'gold' not in observed and 'added_relic_ids' not in observed
    assert not events.reconcile(action, before, dict(scene='item_reward'))
    assert events.reconcile(action, before, observed)
    last = dict(last_action=action, last_before=before, last_after=observed)
    close = events.choose(port, observed, last, None)
    assert close['event_source'] == action and not events.reconcile(close, observed, observed)
    for progress in (dict(last, opening_active=True), dict(last, clear_seen=True),
                     dict(last, pending=dict(action=dict(type='shop_buy'), before={})),
                     dict(last, last_after={'scene': 'map'})):
        port.progress = progress
        assert events.observe(port, raw) is None
        assert events.choose(port, observed, progress, None) is None
    assert events.reconcile(close, observed, dict(scene='map'))
    assert not events.reconcile(close, observed, dict(scene='unknown'))


def test_rest_result_uses_the_tracked_event_and_original_gold_until_back_on_map(monkeypatch):
    from pcr_maa.labyrinth import screen_encounters, screen_map

    before = dict(scene='rest', handler='map', frame='a' * 64)
    rest = screen_map.choose(None, before, {}, None)
    tracking = dict(gold=2760, move_target=dict(kind='event', map=dict(region=1)))
    pending = dict(before=before, action=rest)
    port = SimpleNamespace(progress=dict(tracking, pending=pending), stop=lambda: False)
    signature = ['获得道具', '测试物品×1']
    reads = []
    def sample(port, expected=None):
        reads.append(expected)
        if expected not in (None, signature):
            return None
        return dict(signature=signature, items=[dict(name='测试物品', quantity=1)]), {'native_ok': True}

    monkeypatch.setattr(events, '_result_receipt', sample)
    raw = SimpleNamespace(kind='item_reward')
    obtained = screen_encounters.observe(port, raw)
    assert obtained['scene'] == 'item_reward' and screen_map.reconcile(rest, before, obtained)
    assert obtained['event_source'] == dict(type='rest', rest_frame=before['frame'], region=1, gold_before=2760)
    assert 'owned_relic_ids' not in obtained and 'gold' not in obtained
    saved = dict(tracking, last_action=rest, last_before=before, last_after=obtained)
    port.progress = saved
    close = screen_encounters.choose(port, obtained, saved, None)
    assert screen_encounters.dispatch(port, close, obtained) == {'native_ok': True}
    assert reads == [None, signature]
    port.progress = dict(saved, pending=dict(action=close, before=obtained))
    assert screen_encounters.observe(port, raw)['event_source'] == obtained['event_source']
    assert not screen_encounters.reconcile(close, obtained, obtained)
    after = dict(scene='map', handler='map', region=1, gold=2760)
    assert screen_encounters.reconcile(close, obtained, after)
    assert not screen_encounters.reconcile(close, obtained, dict(after, region=2))
    assert not screen_encounters.reconcile(close, obtained, dict(after, gold=2759))
    assert not screen_encounters.reconcile(close, obtained, dict(after, gold=None))
    assert not screen_encounters.reconcile(close, obtained, dict(scene='unknown'))
    for changed in (dict(gold=None), dict(move_target={'kind': 'shop'}), dict(shop_balance_due={'price': 20}),
                    dict(pending=dict(action=rest, before=dict(before, frame='')))):
        port.progress = dict(tracking, pending=pending) | changed
        assert screen_encounters.observe(port, raw) is None


@contextmanager
def saved_port(tmp_path, monkeypatch, paths):
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from pcr_maa.labyrinth.scene import MaaSceneRuntime
    import cv2
    import numpy as np

    images = [cv2.resize(cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR), (1280, 720),
                         interpolation=cv2.INTER_AREA) for p in paths]
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    controller = SavedImages([[image] for image in images])
    resource = native.load_resource(ROOT / 'assets/resource')
    tasker = native.bind(resource, controller)
    token = native.RUN_DEADLINE.set(native.active_now() + 120)
    try:
        runtime = MaaSceneRuntime(tasker)
        port = SimpleNamespace(tasker=tasker, runtime=runtime, progress={}, stop=lambda: False,
                               settings=SimpleNamespace(strategy=None))
        yield port, runtime, controller
    finally:
        try:
            assert native.wait_job(tasker.post_stop(), seconds=10).succeeded
        finally:
            native.RUN_DEADLINE.reset(token)


def test_public_obtained_dialog_only_records_the_visible_row(tmp_path, monkeypatch):
    # Real generic item dialog from a relic selection, used to exercise the shared UI.
    with saved_port(tmp_path, monkeypatch, [ROOT / 'tests/data/labyrinth-relic-obtained-20261108.png']) as replay:
        port, runtime, controller = replay
        raw = runtime.observe(probe_kinds=('item_reward',))
        assert raw.kind == 'item_reward' and events.observe(port, raw) is None
        before = events.observe(port, scene(1314))
        origin = events.choose(port, before, {}, None)
        port.progress = dict(pending=dict(action=origin, before=before))
        obtained = events.observe(port, raw)
        assert len(obtained['items']) == 1
        item = obtained['items'][0]
        assert item['name'].replace('·', '') == '白光辉铠断壁' and item['quantity'] == 1
        assert not {'added_relic_ids', 'owned_relic_ids', 'marks'} & obtained.keys()
        assert not controller.clicks
        # The actual photograph came from a relic. Exercise the same native result/close
        # controls against a separate rest intent, without claiming that the photo followed it.
        rest = dict(type='rest')
        resting = dict(scene='rest', handler='map', frame='a' * 64)
        tracking = dict(move_target=dict(kind='event', map=dict(region=1)), gold=2000)
        port.progress = dict(tracking, pending=dict(action=rest, before=resting))
        result = events.observe(port, raw)
        assert result['scene'] == 'item_reward' and result['items'] == obtained['items']
        port.progress = dict(tracking, last_action=rest, last_before=resting, last_after=result)
        close = events.choose(port, result, port.progress, None)
        assert events.dispatch(port, close, result)['native_ok'] and len(controller.clicks) == 1


def test_saved_game_event_and_reconciled_result_close(tmp_path, monkeypatch):
    directory = Path(os.environ.get('PCR_LAB_EVENT_REPLAY_DIR',
        ROOT.parent / 'upstream/snapshot/android/app/src/test/resources/labyrinth'))
    paths = [directory / filename for filename in ('event-guild-tank-healer-20260913.png',
        'event-single-choice-fishing-20260911.png', 'event-no-reward-over-map-20260918.jpg')]
    saved_map = directory / 'map.png'
    paths.append(saved_map if saved_map.is_file() else ROOT.parent / 'evidence/area-transition-live-01/after.png')
    if not all(p.is_file() for p in paths):
        pytest.skip('private upstream event frames are not distributed')
    with saved_port(tmp_path, monkeypatch, paths) as replay:
        port, runtime, controller = replay
        guild = events.observe(port, runtime.observe(probe_kinds=('event',), timeout=15))
        assert guild['event_id'] == 1101 and len(guild['candidate_actions']) == 2
        assert not controller.clicks
        controller.stage, controller.frame = 1, 0
        fish = events.observe(port, runtime.observe(probe_kinds=('event',), timeout=15))
        assert fish['event_id'] == 1314
        action = events.choose(port, fish, {}, None)
        receipt = events.dispatch(port, action, fish)
        assert receipt['native_ok'] and len(controller.clicks) == 1
        raw = runtime.observe(timeout=20)
        assert raw.kind == 'item_reward'
        port.progress = dict(pending=dict(action=action, before=fish))
        after = events.observe(port, raw)
        assert after['scene'] == 'event_obtained' and after['signature'] == ['无法获得报酬']
        assert after['items'] == [] and events.reconcile(action, fish, after)
        with pytest.raises(BatchStopped):
            events.dispatch(port, action, fish)
        assert len(controller.clicks) == 1 and not controller.swipes
        port.progress = dict(last_action=action, last_before=fish, last_after=after)
        close = events.choose(port, after, port.progress, None)
        assert events.dispatch(port, close, after)['native_ok']
        assert len(controller.clicks) == 2
        final = runtime.observe(timeout=20)
        assert final.kind == 'map' and events.reconcile(close, after, {'scene': final.kind})
        with pytest.raises(events.native.NativeInputNotSent) as guarded:
            events.dispatch(port, close, after)
        assert guarded.value.receipt['input_execution'] == 'not_sent'
        assert len(controller.clicks) == 2 and not controller.swipes
