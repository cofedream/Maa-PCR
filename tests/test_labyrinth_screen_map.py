from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_map as sm


def graph():
    return dict(region=2, current=11, edges=[[11, 12], [11, 13]], nodes=[
        dict(id=11, kind='normal', box=[80, 310, 90, 42]),
        dict(id=12, kind='relic', box=[410, 120, 90, 42]),
        dict(id=13, kind='event', box=[410, 410, 90, 42]),
    ])


def test_choose_local_observed_edge_with_region_preferences():
    before = dict(scene='map', map=graph())
    port = SimpleNamespace(settings=SimpleNamespace(policy=SimpleNamespace(third_choice='event')))
    assert sm.choose(port, before, {}, None) == dict(type='move', target=12, kind='relic')
    before['map']['region'] = 3
    assert sm.choose(port, before, {}, None) == dict(type='move', target=13, kind='event')
    before['map']['edges'].remove([11, 13])
    assert sm.choose(port, before, {}, None) == dict(type='move', target=12, kind='relic')
    before['map']['edges'] = []
    assert sm.choose(port, before, {}, None) is None


@pytest.mark.parametrize('change', ['source_moved', 'target_moved', 'missing_edge',
                                    'replaced_target', 'other_region', 'duplicate', 'other_actor'])
def test_click_frame_rechecks_target_and_enabled_edge(change):
    original = graph()
    frame = deepcopy(original)
    assert sm._corresponding_target(original, 12, frame)['id'] == 12
    if change == 'source_moved':
        frame['nodes'][0]['box'][0] += 50
    if change == 'target_moved':
        frame['nodes'][1]['box'][1] += 50
    if change == 'missing_edge':
        frame['edges'] = [[11, 13]]
    if change == 'replaced_target':
        frame['nodes'][1]['kind'] = 'ex'
    if change == 'other_region':
        frame['region'] = 3
    if change == 'duplicate':
        frame['nodes'].append(dict(frame['nodes'][1], id=14))
        frame['edges'].append([11, 14])
    if change == 'other_actor':
        original['actor_template'], frame['actor_template'] = 'labyrista', 'saren'
    assert sm._corresponding_target(original, 12, frame) is None


def test_unselected_branch_does_not_change_the_planned_target():
    original = graph()
    fresh = deepcopy(original)
    fresh['nodes'][2]['kind'] = 'ex'
    assert sm._corresponding_target(original, 12, fresh) == fresh['nodes'][1]


def test_move_confirmation_follows_original_target_only():
    before = dict(scene='map', map=graph())
    action = dict(type='move', target=12, kind='relic')
    right = dict(scene='move_confirmation', node_kind='relic', move_target_verified=True)
    wrong = dict(scene='move_confirmation', node_kind='shop', move_target_verified=True)
    assert sm.reconcile(action, before, right)
    assert not sm.reconcile(action, before, wrong)
    assert not sm.reconcile(action, before, dict(right, move_target_verified=False))
    assert not sm.reconcile(dict(action, kind=None), before, right)
    tracked = dict(move_target=dict(map=graph(), kind='relic', target=12))
    assert sm.choose(None, right, tracked, None) == dict(type='confirm_move', kind='relic')
    assert sm.choose(None, wrong, tracked, None) is None
    assert sm.choose(None, right, dict(move_target=dict(map=graph(), kind='relic', target=13)), None) is None
    with pytest.raises(sm.BatchStopped, match='screen_move_confirmation_unverified'):
        sm.dispatch(None, dict(type='confirm_move', kind='shop'), right)
    assert sm.choose(None, right, {}, None) is None
    assert sm.reconcile(dict(type='confirm_move', kind='relic'), right, dict(scene='relic_choice'))
    assert not sm.reconcile(dict(type='confirm_move', kind='relic'), right, dict(scene='shop'))


def test_pending_region_transition_proves_exact_next_region():
    before = dict(scene='area_transition')
    assert sm.choose(None, before, {}, None) is None
    action = sm.choose(None, before, dict(move_target=dict(map=graph())), None)
    assert not sm.reconcile(action, before, dict(scene='map', region=3))
    assert sm.reconcile(action, before, dict(scene='map', region=3, map=dict(graph(), region=3)))
    assert not sm.reconcile(action, before, dict(scene='map', region=2))
    assert not sm.reconcile(action, before, dict(scene='map', region=4))


def test_clipped_next_column_allows_one_guarded_viewport_pan():
    frame = graph()
    frame.update(current=12, edges=[])
    frame['nodes'][1]['box'][0] = 1010
    before = dict(scene='map', map=frame)
    assert sm.choose(None, before, {}, None) == dict(type='pan_map')
    assert sm.choose(None, before, dict(last_action=dict(type='pan_map')), None) is None
    assert not sm.reconcile({'type': 'pan_map'}, before, before)


def test_service_path_only_on_complete_bound_region_and_reachable_recommendation():
    calls = []
    def suggest(decision, kind, observed, current, progress):
        calls.append(observed)
        return dict(action='move', next_block_id=30050)
    port = SimpleNamespace(settings=SimpleNamespace(policy=SimpleNamespace(third_choice='relic')),
                           suggest=suggest)
    frame = graph()
    frame['nodes'][2]['block_id'] = 30050
    before = dict(scene='map', map=frame)
    assert sm.choose(port, before, {}, object())['target'] == 12
    assert not calls
    frame.update(complete=True, service_map=[{'block_id': 30050}])
    assert sm.choose(port, before, {}, object())['target'] == 12
    assert not calls
    before['block_id'] = frame['nodes'][0]['block_id'] = 30001
    assert sm.choose(port, before, {}, object())['target'] == 13
    frame['edges'].pop()
    assert sm.choose(port, before, {}, object())['target'] == 12
    assert len(calls) == 2


def test_direct_arrival_requires_typed_reward_or_team():
    before = dict(scene='map', map=graph())
    def arrived(kind, **result):
        return sm.reconcile(dict(type='move', target=12, kind=kind), before, result)
    assert arrived('link', scene='ticket_choice')
    assert not arrived('link', scene='relic_choice')
    assert arrived('boss', scene='team', team_mode='boss')
    assert not arrived('boss', scene='team', team_mode='battle')
    assert not arrived('normal', scene='team')


def test_saren_opening_preview_never_supplies_a_playable_map(tmp_path, monkeypatch):
    capture = os.environ.get('PCR_LABYRINTH_SAREN_OPENING_PREVIEW')
    if not capture:
        pytest.skip('requires the original CN guild three opening map preview')
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from pcr_maa.labyrinth.scene import MaaSceneRuntime
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    controller = SavedImages([[native.read_image(capture)]])
    tasker = native.bind(resource, controller)
    try:
        port = SimpleNamespace(tasker=tasker, runtime=MaaSceneRuntime(tasker, stopped=lambda: False))
        # Even a caller that suspects a map must pass the live map HUD guard.
        assert sm.observe(port, SimpleNamespace(kind='map')) is None
        assert not controller.clicks and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded


def test_r29_saren_fork_recovers_original_position_after_cancel(tmp_path, monkeypatch, record_property):
    archive = os.environ.get('PCR_LABYRINTH_SAREN_MAP_EVIDENCE')
    if not archive:
        pytest.skip('requires both original map frames from the CN guild three move preview')
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from pcr_maa.labyrinth import screen_inventory_gold
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.scene import MaaSceneRuntime
    from pcr_maa.labyrinth.screen_map_registration import correspondence, landed, same_position
    archive = Path(archive)
    source = archive / ('integration/lab/app/.runtime/labyrinth-work/runs/'
                        'ccce794611a045f5bb6cb30cd152d26d/screen-frames/03-map-b6d951adc867.png')
    cancelled = archive / 'lab-onsite/frames/normalized/guild3-map-cancel-preview.png'
    assert sha256(source.read_bytes()).hexdigest() == 'aee204c2e1077f5fff657beadc67ce232f0dd1532234f84cb4550241706b198b'
    assert sha256(cancelled.read_bytes()).hexdigest() == 'f8377c3237537c91a23ee44bec5d69458ef0f99c197672c4719d1f785ba35409'
    journal = json.loads((archive / 'lab-onsite/audit/move-preview-r29-private.json').read_text(encoding='utf-8'))
    assert journal['revision'] == 29
    origin = journal['pending']['before']
    target = journal['pending']['action']['target']
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    screen_inventory_gold.install(resource)
    controller = SavedImages([[native.read_image(source)], [native.read_image(cancelled)]])
    tasker = native.bind(resource, controller)
    try:
        port = SimpleNamespace(tasker=tasker, settings=Settings((Goal(3, 1),)),
                               runtime=MaaSceneRuntime(tasker, stopped=lambda: False))
        observed = []
        for index in range(2):
            controller.stage = index
            seen = sm.observe(port, port.runtime.observe())
            record_property(('map_before_preview', 'map_after_cancel')[index],
                            json.dumps(seen, separators=(',', ':')))
            assert seen is not None and seen['region'] == 1
            assert seen['unit_count'] == origin['unit_count'] == 3
            # R29 only had a unit count. A HUD field the reader cannot resolve
            # cannot be used to establish a match with the earlier receipt.
            assert seen.get('gold') in (None, 2000) and seen.get('relic_count') in (None, 1)
            graph = seen['map']
            assert same_position(origin['map'], graph)
            mapping = correspondence(origin['map'], graph)
            assert mapping and {mapping[uid] for uid in origin['choices']} == set(seen['choices'])
            assert mapping[target] in seen['choices'] and not landed(origin['map'], graph, target)
            assert [sm._node(graph, uid)['kind'] for uid in seen['choices']] == ['normal', 'normal']
            observed.append(seen)
        first, second = observed
        assert type(first['map_read_id']) is int and type(second['map_read_id']) is int
        assert min(first['map_read_id'], second['map_read_id']) > 0
        assert first['map_read_id'] != second['map_read_id']
        assert first['map']['frame_sha256'] != second['map']['frame_sha256']
        assert not controller.clicks and not controller.swipes
        # A subsequent, newly planned input uses this recorded controller only.
        action = sm.choose(port, second, {}, None)
        assert action == dict(type='move', target=second['choices'][0], kind='normal')
        assert sm.dispatch(port, action, second)['native_ok']
        assert len(controller.clicks) == 1 and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded


def test_r56_post_battle_landing_and_event_on_two_saved_maps(tmp_path, monkeypatch, record_property):
    archive = os.environ.get('PCR_LABYRINTH_SAREN_MAP_EVIDENCE')
    if not archive:
        pytest.skip('requires the two real CN guild three post-battle map frames and R56 checkpoint')
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from pcr_maa.labyrinth import screen_inventory_gold
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.scene import MaaSceneRuntime
    from pcr_maa.labyrinth.screen_map_registration import landed, landed_after_encounter, landed_via_source_recovery
    archive = Path(archive)
    captures = ((archive / ('integration/lab/app/.runtime/player-logs/labyrinth/23b638c34f814eaea3210ede8393d695/'
                            'image-4bbbfb62b8de46c5941d9a30e26771be.png'),
                 'd74ef7caeba1b4928d27deaa207be9141fcc81293290048366c9acb24f4bf2d4'),
                (archive / 'lab-onsite/frames/guild3-first-win-map-live.png',
                 '21cb0396b6517a7a75cd78735570b9177c4209c4da0548931ed3ff8762d151d5'))
    saved = json.loads((archive / 'lab-onsite/audit/close_joined-r56-private.json').read_text(encoding='utf-8'))
    move = saved['state']['move_target']
    receipt = saved['state']['move_source_receipt']
    recovery = saved['move_source_recoveries'][receipt['operation_id']]
    assert saved['revision'] == 56 and move['kind'] == 'normal' and move['target'] == 1
    frames = []
    for path, digest in captures:
        assert sha256(path.read_bytes()).hexdigest() == digest
        frames.append([native.read_image(path)])
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    screen_inventory_gold.install(resource)
    controller = SavedImages(frames)
    tasker = native.bind(resource, controller)
    try:
        port = SimpleNamespace(tasker=tasker, settings=Settings((Goal(3, 1),)),
                               runtime=MaaSceneRuntime(tasker, stopped=lambda: False))
        maps = []
        for index in range(2):
            controller.stage = index
            seen = sm.observe(port, port.runtime.observe())
            record_property(('post_battle_gui', 'post_battle_device')[index], json.dumps(seen, separators=(',', ':')))
            assert seen and (seen['region'], seen['gold'], seen['unit_count'], seen['relic_count']) == (1, 2770, 4, 1)
            graph = seen['map']
            assert graph['actor_template'] == 'saren' and len(seen['choices']) == 1
            assert not landed(move['map'], graph, move['target'])
            assert landed_via_source_recovery(move, graph, recovery, receipt)
            assert not landed_via_source_recovery(dict(move, target=2), graph, recovery, receipt)
            assert landed_after_encounter(move, graph)
            assert not landed_after_encounter(dict(move, target=2), graph)
            only = seen['choices'][0]
            assert sm.choose(port, seen, {}, None) == dict(type='move', kind='event', target=only)
            maps.append(seen)
        assert maps[0]['map_read_id'] != maps[1]['map_read_id']
        assert maps[0]['map']['frame_sha256'] != maps[1]['map']['frame_sha256']
        assert not controller.clicks and not controller.swipes
        last = maps[-1]
        action = sm.choose(port, last, {}, None)
        assert sm.dispatch(port, action, last)['native_ok']
        x, y, w, h = sm._node(last['map'], action['target'])['box']
        assert controller.clicks == [[x + w//2, y + int(h*.32 + .5)]]
    finally:
        assert tasker.post_stop().wait().succeeded


@pytest.mark.parametrize('capture,region,choices,expected', [
    (Path(__file__).parent / 'data/labyrinth-map-portal-20261102.png', 4, 1, 'shop'),
    (os.environ.get('PCR_LABYRINTH_AREA2_LINK_MAP'), 2, 3, 'link'),
])
def test_actual_map_saved_frame_native_observe_and_click(tmp_path, monkeypatch, capture, region,
                                                        choices, expected):
    if capture is None:
        pytest.skip('private area two link map screenshot was not supplied')
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from pcr_maa.labyrinth import screen_inventory_gold
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.scene import MaaSceneRuntime
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    screen_inventory_gold.install(resource)
    controller = SavedImages([[native.read_image(capture)]])
    tasker = native.bind(resource, controller)
    port = SimpleNamespace(tasker=tasker, settings=Settings((Goal(1,1),)),
                           runtime=MaaSceneRuntime(tasker, stopped=lambda: False))
    try:
        scene = port.runtime.observe()
        assert scene.kind == 'map'
        before = sm.observe(port, scene)
        assert before and before['region'] == region and len(before['choices']) == choices
        if region == 4:
            assert (before.get('gold'), before.get('unit_count'), before.get('relic_count')) == (4220, 31, 14)
        action = sm.choose(port, before, {}, None)
        assert action['type'] == 'move' and action['kind'] == expected
        assert sm.dispatch(port, action, before)['native_ok']
        x, y, w, h = sm._node(before['map'], action['target'])['box']
        assert controller.clicks == [[x + w//2, y + int(h*.32+.5)]]
        assert not sm.reconcile(action, before, sm.observe(port, scene))
        assert len(controller.clicks) == 1
    finally:
        assert tasker.post_stop().wait().succeeded
