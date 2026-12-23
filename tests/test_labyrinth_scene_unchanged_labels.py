"""Consecutive passive scene scans share only exact, confirmed label misses."""
import gc
from types import SimpleNamespace as NS
import weakref

import numpy as np
import pytest

from pcr_maa.labyrinth import scene
from test_labyrinth_recognition_perf_r50 import SceneContext


def classified(target='JOINED', result=None):
    ctx = SceneContext({'BATTLE_IN_PROGRESS_MENU_BUTTON'})
    scan = ctx.run_recognition
    attempts = []
    if result is None:
        result = NS(hit=False, reco_id=1, raw_detail=dict(all=[], filtered=[], best=None))
    def recognize(name, image):
        if name == 'LabySceneWord_' + target:
            attempts.append(name)
            return result
        return scan(name, image)
    ctx.run_recognition = recognize
    def read(image, **params):
        guard = dict(probe_kinds=tuple(scene._RULES)) | params
        obj = NS(image=image, custom_recognition_param=guard)
        return ctx.observer.analyze(ctx, obj).detail
    return read, attempts


@pytest.mark.parametrize('target', ['JOINED', 'REST', 'CHEST_TITLE', 'CHEST_ANIMATION', 'ITEM_TITLE',
                                    'FREE_ROLE_TITLE', 'NO_REWARD_TITLE'])
def test_reuse_requires_equal_pixels_inside_the_exact_box(target):
    read, calls = classified(target)
    image = np.zeros((720, 1280, 3), np.uint8)
    first = read(image)
    image[718, 1278, 2] = 1
    second = read(image)
    assert len(calls) == 1
    assert first['kind'] == second['kind'] == 'battle'
    assert first['payload']['scanned_anchor_keys'] == second['payload']['scanned_anchor_keys']
    assert first['payload']['frame_pixel_sha256'] != second['payload']['frame_pixel_sha256']
    x, y, w, h = scene._OCR[target][1]
    image[y+h-1, x+w-1, 1] = 1
    read(image)
    assert len(calls) == 2
    image[y+h-1, x+w-1, 1] = 0
    read(image)
    assert len(calls) == 3  # No lookup of the first frame after a different second input.


@pytest.mark.parametrize('guard', [dict(kind='battle'), dict(control_anchor='NEXT'),
                                    dict(unknown_guard=True), dict(probe_kinds=['battle'])])
def test_input_or_narrow_observation_breaks_reuse(guard):
    read, calls = classified()
    image = np.zeros((720, 1280, 3), np.uint8)
    read(image)
    read(image, **guard)
    read(image)
    assert len(calls) == (2 if 'probe_kinds' in guard else 3)


@pytest.mark.parametrize('target', ['MOVE_TITLE', 'DATE', 'DISCONNECT', 'CLEAR', 'TRANSITION'])
def test_critical_checks_always_use_the_new_frame(target):
    read, calls = classified(target)
    for _ in range(2):
        read(np.zeros((720, 1280, 3), np.uint8))
    assert len(calls) == 2


@pytest.mark.parametrize('result', [NS(hit=False), NS(hit=False, reco_id=0, raw_detail=dict(all=[], filtered=[], best=None)),
                                    NS(hit=True, reco_id=1, raw_detail=dict(filtered=[dict(text='角色加入',
                                       box=[120, 120, 50, 25], score=.92)]))])
def test_no_reuse_of_matches_or_incomplete_recognition(result):
    read, calls = classified(result=result)
    for _ in range(2):
        read(np.zeros((720, 1280, 3), np.uint8))
    assert len(calls) == 2


def test_callback_releases_frame_without_waiting_for_cyclic_collection():
    read, calls = classified()
    enabled = gc.isenabled()
    try:
        gc.disable()
        for _ in range(2):
            image = np.zeros((720, 1280, 3), np.uint8)
            ref = weakref.ref(image)
            assert read(image)['kind'] == 'battle'
            del image
            assert ref() is None
        assert len(calls) == 1  # Reuse the crop, never the full frame or SDK context.
    finally:
        if enabled:
            gc.enable()


def test_static_screen_is_checked_again_and_unexpected_pixel_formats_bypass_reuse():
    read, calls = classified()
    image = np.zeros((720, 1280, 3), np.uint8)
    for _ in range(3):
        read(image)
    assert len(calls) == 2
    for _ in range(2):
        read(image.astype(np.uint16))
    assert len(calls) == 4
