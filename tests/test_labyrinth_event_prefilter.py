"""A negative layout test can only skip OCR that cannot produce an event."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa.labyrinth import event_observation as event, scene
from test_labyrinth_recognition_perf_r50 import SceneContext


def read(context, image, **guard):
    return context.observer.analyze(context, NS(image=image, custom_recognition_param=guard)).detail


def test_unknown_observation_avoids_impossible_event_and_invalidates_stability():
    ctx = SceneContext([])
    ctx.observer.event.last, ctx.observer.event.stable = 1108, 2
    detail = read(ctx, np.zeros((720, 1280, 3), np.uint8), probe_kinds=list(scene._RULES))
    assert detail['kind'] == 'unknown'
    assert 'LabyEventWords' not in ctx.calls
    assert (ctx.observer.event.last, ctx.observer.event.stable) == (None, 0)
    assert {'LabySceneWord_DATE', 'LabySceneWord_DISCONNECT', 'LabySceneWord_CLEAR',
            'LabySceneWord_NEXT'} <= set(ctx.calls)


@pytest.mark.parametrize('count', [1, 2, 3])
def test_each_possible_layout_still_gets_text_and_never_suffices_on_its_own(count):
    ctx = SceneContext([])
    image = np.zeros((720, 1280, 3), np.uint8)
    layout = next(x for x in event.catalogue()['layouts'] if x['optionCount'] == count)
    for roi in layout['selectButtonRois']:
        x, y, width, height = event.pixel_rect(roi)
        image[y:y+height, x:x+width] = (173, 101, 82)  # present, not enabled
    assert read(ctx, image, probe_kinds=['event'])['kind'] == 'unknown'
    assert ctx.calls.count('LabyEventWords') == 1


@pytest.mark.parametrize('guard', [{}, dict(kind='unknown', probe_kinds=['event']),
                                  dict(probe_kinds=['event'], control_anchor='NEXT')])
def test_action_guards_and_full_diagnostics_are_not_pruned(guard):
    ctx = SceneContext([])
    read(ctx, np.zeros((720, 1280, 3), np.uint8), **guard)
    assert ctx.calls.count('LabyEventWords') == 1


def test_matching_event_anchors_keep_full_event_readback():
    ctx = SceneContext(scene._RULES['event'][0])
    detail = read(ctx, np.zeros((720, 1280, 3), np.uint8), probe_kinds=['event'])
    assert detail['kind'] == 'event'
    assert ctx.calls.count('LabyEventWords') == 1


@pytest.mark.parametrize('fraction,read_text', [(.35, True), (.3499, False)])
def test_same_observation_threshold_as_button_proof(monkeypatch, fraction, read_text):
    ctx = SceneContext([])
    monkeypatch.setattr(event, 'button_fraction', lambda *args, **kwargs: fraction)
    read(ctx, np.zeros((720, 1280, 3), np.uint8), probe_kinds=['event'])
    assert ('LabyEventWords' in ctx.calls) is read_text


def test_unknown_layout_falls_back_to_ocr(monkeypatch):
    original = event.catalogue()
    layout = dict(original['layouts'][0], selectButtonRois=[])
    monkeypatch.setattr(event, 'catalogue', lambda: dict(original, layouts=[layout]))
    ctx = SceneContext([])
    read(ctx, np.zeros((720, 1280, 3), np.uint8), probe_kinds=['event'])
    assert 'LabyEventWords' in ctx.calls

