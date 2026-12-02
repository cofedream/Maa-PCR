"""Shop dialog title anchors must tolerate small live-layout shifts.

A live capture (2026-12-01) showed the `购买完毕` banner matching only 3px below the
1920x1080 derived crop. The anchor ROI was exactly template-sized, so MaaFramework
could only match at the ROI origin (score ~0.25 instead of ~0.80) and the scene
classifier reported the receipt as `shop`. The anchor is a search window now; it
keeps the same template and threshold but lets TemplateMatch slide inside it.
"""
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from pcr_maa import native
from pcr_maa.labyrinth import scene
from pcr_maa.replay import SavedImages

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'assets/resource/image'
ANCHORS = json.loads(
    (ROOT / 'assets/resource/image/labyrinth/scene-anchors.json').read_text(encoding='utf-8'))


def _template(key):
    """Read a shipped template the same way production reads it."""
    raw = (ASSETS / ANCHORS[key]['template']).read_bytes()
    return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)


def _frame():
    return np.zeros((720, 1280, 3), np.uint8)


def _paste(frame, key, *, index=0, dx=0, dy=0):
    """Paste the template at its reference position plus an explicit shift.

    A search window is larger than its template; the derived reference position is
    the centred template origin inside the window (margin 0 for exact-size anchors).
    """
    template = _template(key)
    x, y, width, height = ANCHORS[key]['rois'][index]
    template_height, template_width = template.shape[:2]
    x += (width - template_width) // 2 + dx
    y += (height - template_height) // 2 + dy
    assert 0 <= x and 0 <= y and x + template_width <= 1280 and y + template_height <= 720
    frame[y:y + template_height, x:x + template_width] = template
    return x, y


def _recognise(frame, probe=('shop_complete', 'shop')):
    resource = native.load_resource()
    tasker = native.bind(resource, SavedImages([[frame], [frame], [frame], [frame]]))
    try:
        return scene.MaaSceneRuntime(tasker).observe(probe_kinds=probe).kind
    finally:
        native.stop_tasker(tasker)


def test_purchase_complete_title_anchor_is_a_search_window():
    template = _template('SHOP_PURCHASE_COMPLETE_TITLE')
    height, width = template.shape[:2]
    for _, _, roi_width, roi_height in ANCHORS['SHOP_PURCHASE_COMPLETE_TITLE']['rois']:
        assert roi_width > width and roi_height > height


@pytest.mark.parametrize('dx,dy', [(0, 3), (3, 3), (-3, 3), (0, -3)])
def test_shifted_purchase_complete_title_is_recognised(dx, dy):
    frame = _frame()
    _paste(frame, 'SHOP_TITLE')
    _paste(frame, 'SHOP_PURCHASE_COMPLETE_TITLE', dx=dx, dy=dy)
    assert _recognise(frame) == 'shop_complete'


def test_exact_size_roi_could_not_match_the_same_shift():
    """Keeps the original defect reproducible: the search window is what fixes it."""
    frame = _frame()
    _paste(frame, 'SHOP_TITLE')
    _paste(frame, 'SHOP_PURCHASE_COMPLETE_TITLE', dy=3)
    resource = native.load_resource()
    tasker = native.bind(resource, SavedImages([[frame], [frame], [frame], [frame]]))
    try:
        runtime = scene.MaaSceneRuntime(tasker)
        assert resource.override_pipeline({'LabySceneTemplate_SHOP_PURCHASE_COMPLETE_TITLE_0':
            dict(roi=[500, 163, 280, 50])})
        assert runtime.observe(probe_kinds=('shop_complete',)).kind != 'shop_complete'
    finally:
        native.stop_tasker(tasker)


def test_shop_page_anchors_do_not_claim_a_purchase_receipt():
    frame = _frame()
    for key in ('SHOP_TITLE', 'SHOP_INSTRUCTION', 'SHOP_CLOSE'):
        _paste(frame, key)
    assert _recognise(frame) == 'shop'


# Real frames already shipped for the shop identity tests; the receipt frame is the
# same live layout that exposed the 3px drift, so no extra screenshot is needed.
DATA = ROOT / 'tests/data'
SHOP_FRAMES = {
    'shop': 'labyrinth-shop-relics-20261108.png',
    'shop_confirmation': 'labyrinth-shop-relics-confirm-20261108.png',
    'shop_complete': 'labyrinth-shop-relics-complete-20261108.png',
}


@pytest.mark.parametrize('kind,filename', sorted(SHOP_FRAMES.items()))
def test_committed_shop_frames_keep_their_scene_kind(kind, filename):
    frame = cv2.imread(str(DATA / filename))
    assert frame is not None and frame.shape == (720, 1280, 3)
    assert _recognise(frame, probe=('shop', 'shop_confirmation', 'shop_complete')) == kind


def test_committed_receipt_frame_needs_the_search_window():
    frame = cv2.imread(str(DATA / SHOP_FRAMES['shop_complete']))
    resource = native.load_resource()
    tasker = native.bind(resource, SavedImages([[frame], [frame], [frame], [frame]]))
    try:
        runtime = scene.MaaSceneRuntime(tasker)
        assert resource.override_pipeline({'LabySceneTemplate_SHOP_PURCHASE_COMPLETE_TITLE_0':
            dict(roi=[500, 163, 280, 50])})
        assert runtime.observe(probe_kinds=('shop_complete',)).kind != 'shop_complete'
    finally:
        native.stop_tasker(tasker)
