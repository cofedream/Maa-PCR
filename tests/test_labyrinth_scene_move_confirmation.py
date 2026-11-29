import os
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import scene
from pcr_maa.labyrinth.timing import NativeTimings
from pcr_maa.replay import SavedImages
from test_labyrinth_character_port import offline


@pytest.mark.parametrize(('text', 'expected'), [
    ('将移动到战斗格子 （普通）。确定吗？', 2),
    ('将移动到战斗格子(极难)。', 3), ('将移动到EX战斗格子。', 3),
    ('将移动到首领战格子。', 8), ('将移动到战斗格子（Boss）。', 8),
    ('将移动到连结印记格子。', 4), ('将移动到事件格子。', 5),
    ('将移动到迷宫遗物格子。', 6), ('将移动到商店格子。', 7),
    ('将移动到商店格子或事件格子。', None), ('确定吗？', None),
    ('目前所在的普通战斗格子。', None), ('将移动到未知格子。', None),
])
def test_only_an_unambiguous_destination_sentence_provides_type(text, expected):
    assert scene._move_type(text) == expected


def test_split_description_with_second_line_is_bound_to_its_own_roi():
    words = [dict(text='确定吗？', box=[596,410,80,19], score=.98),
             dict(text='（普通）。', box=[677,384,100,23], score=.96),
             dict(text='将移动到战斗格子', box=[494,385,180,22], score=.98)]
    evidence = NS(hit=True, raw_detail=dict(filtered=words), reco_id=12)
    line = scene._move_description(evidence)
    assert scene._move_type(line['text']) == 2 and line['score'] == .96
    words[1]['box'] = [677,490,100,23]
    assert scene._move_description(evidence) is None


def test_unverified_or_untyped_original_scene_never_installs_a_click():
    for payload in (dict(node_type=2), dict(move_target_verified=True, node_type=None),
                    dict(move_target_verified=True, node_type=89, same_frame=True)):
        with pytest.raises(native.NativeInputNotSent) as error:
            scene.perform_scene_action(NS(), scene.Scene('move_confirmation', {}, payload), 'confirm_move')
        assert error.value.receipt['input_execution'] == 'not_sent'


def test_r29_saved_modal_binds_fresh_target_before_click(tmp_path, monkeypatch, offline):
    directory = Path(os.environ.get('MAA_PCR_MOVE_FRAME_DIR',
        Path(__file__).resolve().parents[1]/'.runtime/clan-nov28/lab-onsite/frames/normalized'))
    files = [directory/name for name in ('guild3-first-playable-map-stop.png',
             'guild3-map-cancel-preview-before.png', 'guild3-map-cancel-preview.png')]
    missing = [path.name for path in files if not path.is_file()]
    if missing:
        pytest.skip('private R29 evidence absent: ' + ', '.join(missing))
    first, second, cancelled = [native.read_image(path) for path in files]
    dark = first // 5
    monkeypatch.setattr(native, 'RUNTIME', tmp_path/'native')
    controller = SavedImages([[first], [second], [cancelled], [dark]])
    resource = native.load_resource()
    tasker = native.bind(resource, controller)
    runtime = scene.MaaSceneRuntime(tasker)
    timings = NativeTimings(tasker, controller, runtime.timings)
    try:
        for stage in (0, 1):
            controller.stage = stage
            original = runtime.observe(probe_kinds=('map', 'move_confirmation'))
            assert original.kind == 'move_confirmation'
            assert original.payload['move_target_verified'] is True
            assert original.payload['node_type'] == 2
        assert not controller.clicks
        # A stale plan for another node type must fail on this same normal modal.
        wrong = scene.Scene(original.kind, original.native, dict(original.payload, node_type=7))
        with pytest.raises(native.NativeInputNotSent):
            runtime.perform(wrong, 'confirm_move')
        controller.stage = 2
        assert runtime.observe(probe_kinds=('map', 'move_confirmation')).kind == 'map'
        with pytest.raises(native.NativeInputNotSent):
            runtime.perform(original, 'confirm_move')
        controller.stage = 3
        assert runtime.observe(probe_kinds=('map', 'move_confirmation')).payload.get('move_target_verified') is not True
        with pytest.raises(native.NativeInputNotSent):
            runtime.perform(original, 'confirm_move')
        assert not controller.clicks and not controller.swipes
        controller.stage = 1
        assert runtime.perform(original, 'confirm_move')['native_ok']
        assert len(controller.clicks) == 1
        x, y = controller.clicks[0]
        assert 670 <= x < 920 and 460 <= y < 530
    finally:
        assert native.wait_job(tasker.post_stop(), seconds=10).succeeded
        timings.close()
