"""Locate a shop row for OCR. Neither a thumb nor a button authorizes a purchase."""

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np


def shop_scroll_position(image):
    """Classify the right-hand shop track in a normalized 1280x720 BGR frame."""
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 3
            or image.shape[:2] != (720, 1280) or image.shape[2] < 3):
        return 'unknown'
    # The blue thumb covers about 360 pixels of the 416-pixel grey track
    # for two rows, or 244 for the three-row area-four assortment.
    # Check both colours. A dimmed background behind a dialog is not a shelf.
    strip = image[151:567, 1218:1223, :3].astype(np.int16)
    b, g, r = np.median(strip, axis=1).T
    blue = (b >= 185) & (b - r >= 65) & (b - g >= 22)
    track = (b >= 145) & (b <= 212) & (g >= 130) & (r >= 120) & (abs(b - r) <= 52)
    indices = np.flatnonzero(blue)
    if not indices.size and np.mean(np.min(strip, axis=2) >= 220) > .95:
        return 'absent'
    if not (229 <= indices.size <= 259 or 340 <= indices.size <= 377) or np.mean(blue | track) < .96:
        return 'unknown'
    start, end = indices[0], indices[-1] + 1
    if end - start - indices.size > 3:
        return 'unknown'
    if start <= 3:
        return 'top'
    if end >= len(blue) - 3:
        return 'bottom'
    return 'middle'


@lru_cache(maxsize=1)
def _buy_template():
    path = Path(__file__).resolve().parents[3] / 'assets/resource/image/labyrinth/scene/shop_buy_button.png'
    try:
        template = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
    except (OSError, cv2.error):
        return None
    return template if template is not None and template.shape == (60, 193) else None


def lower_row_offsets(image):
    """Map visible lower slots to vertical shifts of the standard shop OCR ROIs.

    The upper row's Buy controls remain visible at the lower scroll limit.
    Search only the lower card strip, never the upper row or the footer. Each
    slot must have its own complete button. The caller must separately read the
    name, quote and Buy glyphs, and check enabled brightness on the same frame.
    """
    if shop_scroll_position(image) != 'bottom':
        return {}
    template = _buy_template()
    if template is None:
        return {}
    offsets = {}
    for slot, x in enumerate((233, 617, 1001)):
        patch = cv2.cvtColor(image[476:579, x-5:x+198, :3], cv2.COLOR_BGR2GRAY)
        match = cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)
        _, score, _, (_, y) = cv2.minMaxLoc(match)
        if score >= .84:
            offsets[slot] = 476 + y - 320
    if offsets and max(offsets.values()) - min(offsets.values()) > 3:
        return {}
    return offsets


def _sold_seal(image, x, y):
    """Require the sloping red banner, white lettering and both arcs of 已售罄."""
    patch = image[y-70:y+70, x-84:x+84, :3]
    b, g, r = patch.astype(np.int16).transpose(2, 0, 1)
    red = (r > 200) & (r - b > 75) & (r - g > 105) & (b - g > 10)
    if not 4200 <= red.sum() <= 6800:
        return False
    rows, columns = np.nonzero(red)
    cx, cy = round(columns.mean()), round(rows.mean())
    if abs(cx - 84) > 5 or abs(cy - 70) > 12:
        return False
    # Project into the banner's axes (about -9.6 degrees). A bright item
    # icon alone has neither the two long edges nor the three white glyphs.
    dy, dx = np.ogrid[-cy:140-cy, -cx:168-cx]
    u = dx * .986 - dy * .166
    v = dy * .986 + dx * .166
    for side in (-1, 1):
        edge = (abs(u) < 60) & (v * side >= 16) & (v * side < 19)
        end = (u * side > 51) & (u * side < 62) & (abs(v) < 17)
        arc = (abs(u) < 39) & (v * side >= 38) & (v * side < 55)
        if red[edge].mean() < .55 or red[end].mean() < .78 or not .20 < red[arc].mean() < .55:
            return False
    white = (r > 210) & (g > 210) & (b > 210)
    for center in (-30, 0, 30):
        glyph = (abs(u - center) < 12) & (abs(v) < 13)
        if not .14 < white[glyph].mean() < .68:
            return False
    return True


def lower_sold_slots(image):
    """A missing Buy button is never itself evidence of a sold-out card."""
    if shop_scroll_position(image) != 'bottom':
        return set()
    return {i for i in range(3) if _sold_seal(image, 242 + i * 384, 451)}


def top_sold_slots(image):
    """Only inspect the first row. A second row's stamp is often visible too."""
    if shop_scroll_position(image) != 'top':
        return set()
    return {i for i in range(3) if _sold_seal(image, 242 + i * 384, 268)}
