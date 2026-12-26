"""A displaced entrance after a link reward still needs the name on the same frame."""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from pcr_maa import native
from pcr_maa.labyrinth import scene
from pcr_maa.labyrinth.timing import NativeTimings
from pcr_maa.replay import SavedImages
from test_labyrinth_character_port import offline


def _frame(x=765, label=1):
    image = np.zeros((720, 1280, 3), np.uint8)
    if x is not None:
        path = scene.ASSETS.parent / scene._anchors()['CHARACTER_ENTRANCE_PLATE']['template']
        plate = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        image[542:617, x:x+110] = plate
    image[:4, :4] = label
    return image


def _words(label):
    # Two OCR boxes from a synthetic 1280x720 Chinese nameplate. The native
    # reader can miss the first glyph, but must still see the entire variant.
    name = dict(box=[899, 556, 161, 31], score=.997455, text='比莉斯塔')
    variant = dict(box=[1082, 555, 116, 33], score=.990563, text='（超负荷）')
    return {
        0: [],
        1: [name, variant],
        2: [name],
        3: [variant],
        4: [name, dict(variant, text='（阿尔法）')],
        5: [name, dict(variant, box=[1082, 596, 116, 30])],
        6: [dict(name, box=[899, 555, 299, 33], text='菈比莉斯塔（超负荷）')],
    }[label]


@pytest.fixture
def replay(tmp_path, monkeypatch, offline):
    # Keep Maa's real template matcher, scene observer and native one-shot
    # action guard. Substitute only the name OCR so CI needs no CJK font.
    original = scene.same_frame_context

    class NameReader:
        def __init__(self, context, image):
            self.context = original(context, image)
            self.image = image

        def __getattr__(self, key):
            return getattr(self.context, key)

        def run_recognition(self, entry, image, pipeline_override=None):
            if entry != 'LabyLinkEntranceName':
                return self.context.run_recognition(entry, image, pipeline_override)
            assert image is self.image
            words = _words(int(image[0, 0, 0]))
            detail = dict(all=words, filtered=words, best=words[0] if words else None)
            return SimpleNamespace(hit=bool(words), reco_id=9, raw_detail=detail)

    monkeypatch.setattr(scene, 'same_frame_context', NameReader)
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    controller = SavedImages([[_frame()]])
    resource = native.load_resource()
    tasker = native.bind(resource, controller)
    try:
        runtime = scene.MaaSceneRuntime(tasker)
        timing = NativeTimings(tasker, controller, runtime.timings)
        try:
            yield runtime, controller
        finally:
            timing.close()
    finally:
        native.stop_tasker(tasker)


def _observe(replay, image, *, owned=True):
    runtime, controller = replay
    controller.stages = [[image]]
    controller.frame = 0
    return runtime.observe(probe_kinds=sorted(scene._RULES), expect_link_entrance=owned)


def test_late_link_requires_both_the_ornament_and_the_complete_name(replay):
    _, controller = replay
    assert _observe(replay, _frame(), owned=False).kind == 'unknown'
    for image in (_frame(None), _frame(665), *(_frame(label=i) for i in (0, 2, 3, 4, 5))):
        result = _observe(replay, image)
        assert result.kind == 'unknown' and 'link_entrance' not in result.payload
    ordinary = _observe(replay, _frame(845, 0))
    assert ordinary.kind == 'character_animation' and 'link_entrance' not in ordinary.payload
    whole = _observe(replay, _frame(label=6))
    assert whole.kind == 'character_animation' and isinstance(whole.payload['link_entrance'], dict)
    assert not controller.clicks and not controller.swipes


def test_late_link_rechecks_the_current_frame_before_one_click(replay):
    runtime, controller = replay
    observed = _observe(replay, _frame())
    assert observed.kind == 'character_animation' and isinstance(observed.payload['link_entrance'], dict)
    for replacement in (_frame(None), _frame(label=0), _frame(label=4), _frame(845, 0)):
        # A subsequent valid image may not receive the click intended for the lost one.
        controller.stages = [[replacement, _frame()]]
        controller.frame = 0
        with pytest.raises(native.NativeInputNotSent) as error:
            runtime.perform(observed, 'advance_character_animation')
        assert error.value.receipt['native_evidence']['recognition_failed'] is True
        assert error.value.receipt['native_evidence']['action_started'] is False
        assert not controller.clicks and not controller.swipes
    controller.stages = [[_frame()]]
    controller.frame = 0
    assert runtime.perform(observed, 'advance_character_animation')['native_ok']
    assert controller.clicks == [[640, 520]] and not controller.swipes


@pytest.mark.parametrize('fault', [
    None, 'name_confidence', 'plate_confidence', 'overlap', 'wide_gap',
    'extra_text', 'unbalanced', 'reused_id', 'partial_close', 'partial_confirm', 'partial_cancel', 'victory_next',
])
def test_displaced_entrance_cannot_override_partial_or_conflicting_evidence(fault):
    from test_labyrinth_recognition_perf_r50 import SceneContext

    keys = {'partial_close': ['JOINED_CLOSE'], 'partial_confirm': ['CONFIRM'],
            'partial_cancel': ['CANCEL'], 'victory_next': ['NEXT']}.get(fault, [])
    context = SceneContext(keys)
    image = _frame()
    name, suffix = _words(1)
    name['text'] = '拉比莉斯塔'
    if fault == 'name_confidence':
        name['score'] = .89
    if fault == 'overlap':
        suffix['box'][0] = 972
    if fault == 'wide_gap':
        suffix['box'][0] = 1142
    if fault == 'unbalanced':
        suffix['text'] = '超负荷）'
    words = [name, suffix]
    plate = dict(box=[765, 542, 110, 75], score=.89 if fault == 'plate_confidence' else .99)
    read = context.run_recognition

    def recognize(node, frame, override=None):
        assert frame is image
        if node == 'LabyLinkEntrancePlate':
            return SimpleNamespace(hit=True, reco_id=7, raw_detail=dict(filtered=[plate]))
        if node == 'LabyLinkEntranceName':
            all_words = words + [dict(suffix, text='确认')] if fault == 'extra_text' else words
            return SimpleNamespace(hit=True, reco_id=7 if fault == 'reused_id' else 8,
                raw_detail=dict(all=all_words, filtered=words, best=name))
        return read(node, frame, override)

    context.run_recognition = recognize
    guard = dict(probe_kinds=sorted(scene._RULES), kind='character_animation',
                 character_advance=True, expect_link_entrance=True)
    result = context.observer.analyze(context, SimpleNamespace(image=image, custom_recognition_param=guard))
    assert (result.box is not None) is (fault is None)
    if fault is None:
        assert result.detail['payload']['link_entrance']['character_id'] == '1212'
