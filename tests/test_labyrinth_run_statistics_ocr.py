"""The optional total must have two matching reads and never confer clear authority."""
from pathlib import Path
from types import SimpleNamespace as NS

import cv2
import numpy as np
import pytest

from pcr_maa import native
from pcr_maa.labyrinth import scene
from pcr_maa.replay import SavedImages
from test_labyrinth_recognition_perf_r50 import SceneContext


_CLEAR = {'RUN_RESULT_LOGO', 'RUN_CLEAR_BADGE', 'RUN_RESULT_CLOSE_BUTTON'}


def _read(text='52,000', *, index=0, box=None, score=.99, extras=False, bad_best=False):
    word = dict(box=box or ([544, 139, 192, 54] if index == 0 else [502, 128, 276, 77]),
                score=score, text=text)
    return NS(hit=True, reco_id=index+100, raw_detail=dict(
        all=[word, word] if extras else [word], filtered=[word], best=None if bad_best else word))


def _observe(keys, primary=None, check=None, *, guard=None):
    context = SceneContext(keys)
    frame = np.zeros((720, 1280, 3), np.uint8)
    read = context.run_recognition
    scans = []
    def recognize(name, image, override=None):
        if name.startswith('LabySceneTotal'):
            scans.append((name, image is frame))
            value = primary if name == 'LabySceneTotal0' else check
            if isinstance(value, Exception):
                raise value
            return value
        return read(name, image, override)
    context.run_recognition = recognize
    params = dict(probe_kinds=sorted(scene._RULES), **(guard or {}))
    result = context.observer.analyze(context, NS(image=frame, custom_recognition_param=params))
    return result.detail, scans


def test_read_two_different_crops_below_logo_and_above_all_rewards():
    first, second = [scene.scene_pipeline()[f'LabySceneTotal{idx}'] for idx in range(2)]
    assert first['only_rec'] is False and second['only_rec'] is True
    assert first['roi'] != second['roi']
    for node in (first, second):
        _, y, _, h = node['roi']
        assert node['action'] == 'DoNothing' and 120 <= y < y+h < 215
    detail, scans = _observe(_CLEAR, _read('52，000'), _read('52000', index=1))
    assert detail['kind'] == 'final_clear' and detail['payload']['settled_score'] == 52000
    assert detail['payload']['clear_verified'] is False
    assert detail['payload']['score'] == .99
    assert detail['payload']['controls']['next']['anchor'] == 'RUN_RESULT_CLOSE_BUTTON'
    assert scans == [('LabySceneTotal0', True), ('LabySceneTotal1', True)]


@pytest.mark.parametrize('primary,check', [
    (None, _read(index=1)), (_read(), None), (_read(), _read('50,000', index=1)), (_read(), _read()),
    (_read(score=.89), _read(index=1)), (_read(), _read(index=1, score=.89)),
    (_read(box=[550, 230, 185, 52]), _read(index=1)), (_read(box=[543, 155, 185, 18]), _read(index=1)),
    (_read(box=[490, 139, 115, 54]), _read(index=1)), (_read(extras=True), _read(index=1)),
    (_read(), _read(bad_best=True, index=1)), (RuntimeError('optional probe timed out'), None),
    (_read(), RuntimeError('second crop failed')),
])
def test_unavailable_or_ambiguous_total_preserves_normal_close_action(primary, check):
    detail, scans = _observe(_CLEAR, primary, check)
    assert len(scans) in (1, 2)
    assert detail['kind'] == 'final_clear' and 'settled_score' not in detail['payload']
    assert not detail['payload']['clear_verified']
    assert detail['payload']['controls']['next']['anchor'] == 'RUN_RESULT_CLOSE_BUTTON'


@pytest.mark.parametrize('bad', ['52,00', '0', '52000分', '5200.0', '52 000', '5,2000', '052000',
                                 '12,345', '52,000,000', '+52000', '1', '52000\n', None, 52000])
def test_two_agreeing_malformed_reads_are_rejected(bad):
    detail, _ = _observe(_CLEAR, _read(bad), _read(bad, index=1))
    assert 'settled_score' not in detail['payload']


@pytest.mark.parametrize('keys,guard', [
    ({'RUN_RESULT_LOGO', 'NEXT'}, None),
    ({'RUN_RESULT_LOGO', 'RUN_RESULT_CLOSE_BUTTON'}, None),
    ({'CLEAR'}, None),
    ({'RUN_CLEAR_CHEST_RESULT_TITLE', 'RUN_CLEAR_CHEST_CONFIRM_BUTTON'}, None),
    (_CLEAR, {'kind': 'final_clear', 'control_logical': 'next'}),
])
def test_non_score_modal_and_action_guard_never_run_the_extra_ocr(keys, guard):
    detail, scans = _observe(keys, _read(), _read(index=1), guard=guard)
    assert not scans and 'settled_score' not in detail['payload']


def test_stop_between_total_reads_cancels_the_optional_readback():
    calls = []
    context = NS(run_recognition=lambda name, _: calls.append(name) or _read())
    anchors = {key: {'score': .99} for key in _CLEAR}
    assert scene._settled_score(context, None, anchors, stopped=lambda: bool(calls)) is None
    assert calls == ['LabySceneTotal0']


def _native_replay(frames):
    controller = SavedImages([[frame] for frame in frames])
    resource = native.load_resource()
    tasker = native.bind(resource, controller)
    try:
        runtime = scene.MaaSceneRuntime(tasker)
        results = []
        for index in range(len(frames)):
            controller.stage = index
            controller.frame = 0
            current = runtime.observe(probe_kinds=('final_clear', 'score_result'))
            assert current.payload['clear_verified'] is False
            assert current.payload['controls']['next']['anchor'] in ('RUN_RESULT_CLOSE_BUTTON', 'NEXT')
            results.append((current.kind, current.payload.get('settled_score')))
        assert not controller.clicks and not controller.swipes
        return results
    finally:
        native.stop_tasker(tasker)


def test_native_score_and_rewards_are_separate_on_synthetic_result_pages():
    from test_labyrinth_scene_shop_dialog_titles import _paste
    no_total = np.full((720, 1280, 3), (103, 52, 85), np.uint8)
    for key in _CLEAR:
        _paste(no_total, key)
    cv2.putText(no_total, '45600', (510, 250), cv2.FONT_HERSHEY_SIMPLEX, 1.7, (255, 255, 255), 3, cv2.LINE_AA)
    scored = no_total.copy()
    cv2.putText(scored, '52,000', (522, 187), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 4, cv2.LINE_AA)
    assert _native_replay([no_total, scored]) == [('final_clear', None), ('final_clear', 52000)]


@pytest.mark.private_replay
def test_historical_result_pages_have_explicit_totals_but_roster_summary_does_not():
    # The two interrupted historical runs remain interrupted. These images verify
    # the visual number only and cannot alter the original settlement status.
    root = Path(__file__).resolve().parents[1] / '.runtime/limingjie-integration-20261003/candidate-r28-source/.runtime'
    frames = [root / 'labyrinth-work/runs' / uid / 'acceptance-ending/screen.png'
              for uid in ('8a44ce24fec74c3f8dcaeee721e35e35', 'fcbd89321e9245eeaec85892d89c514e')]
    frames.append(root / 'acceptance-after109/.runtime/labyrinth-work/runs'
                  / 'b2d83350add149bb87b84613abf8cc09/acceptance-ending/screen.png')
    if not all(path.is_file() for path in frames):
        pytest.skip('private score frames are not distributed')
    assert _native_replay([native.read_image(p) for p in frames]) == [
        ('final_clear', 11400), ('final_clear', 11300), ('score_result', None)]
