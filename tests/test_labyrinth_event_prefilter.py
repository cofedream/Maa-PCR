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


def test_catalogue_shared_title_and_numeric_variants_are_not_randomly_collapsed():
    assert event.recognize_event('这里是公会管理协会！请问要找什么样的伙伴？') is None
    row = next(e for e in event.catalogue()['events'] if e['id'] == '1117')
    text = row['name'] + ''.join(c['name'] + c['description'] for c in row['choices'])
    actual = event.recognize_event(text)
    assert actual['event_id'] == 1117 and actual['text_trusted'] is True
    assert event.recognize_event('与事件无关的角色主菜单资料') is None


def test_event_text_uses_order_and_bounded_pair_counts_per_observation():
    match = event._text_matcher('甲乙甲乙')
    assert match('甲甲甲') == pytest.approx(.55 * 2/3)
    assert match('乙甲乙甲') == pytest.approx(.55 * 3/4 + .45 * 4/6)
    assert match('甲乙') == 1
    assert event._text_matcher('丙丁丙丁')('甲乙') == 0
    # The best window is at the end. Earlier noise must not dilute the score.
    assert event._text_matcher('杂' * 20 + '甲乙丙')('甲乙丁') == pytest.approx(.55 * 2/3 + .45 * 2/8)
