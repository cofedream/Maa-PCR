"""Numerical parity of card edge scores and clipped-row alignment."""
from itertools import groupby

import numpy as np
import pytest

from pcr_maa.labyrinth import character_recognition as cr


@pytest.mark.parametrize('horizontal,trailing', [(True, False), (True, True), (False, False)])
def test_edge_samples_and_first_max_are_unchanged(horizontal, trailing):
    rng = np.random.default_rng(116)
    frame = rng.integers(0, 256, size=(72, 130, 3), dtype=np.uint8)
    frame[::3, ::2] = (224, 225, 226)
    frame[2:4, 10:40] = (228, 228, 245)
    frame[10:20, 15:42] = (255, 255, 237)
    rgb = frame[:, :, ::-1].astype(float)
    mask = ((rgb.max(axis=2) - rgb.min(axis=2)) >= 18) | (rgb.mean(axis=2) <= 224)
    assert np.array_equal(cr._content(frame), mask)
    positions = np.arange(2, (72 if horizontal else 130))
    bands = [(-2, 28), (29, 66), (64, 100), (115, 123)]
    expected = []
    for pos in positions:
        values = []
        if pos+2 < (72 if horizontal else 130):
            for a, z in bands:
                points = np.arange(max(0, a+10), min(z-10, 130 if horizontal else 72), 3)
                if not len(points):
                    continue
                outside = rgb[pos+1 if trailing else pos-1, points] if horizontal else rgb[points, pos-1]
                inside = rgb[pos-2 if trailing else pos+2, points] if horizontal else rgb[points, pos+2]
                blank = (np.ptp(outside, axis=1) < 18) & (outside.mean(axis=1) > 224)
                structure = blank & ((np.ptp(inside, axis=1) >= 18) | (inside.mean(axis=1) <= 224))
                transition = np.abs(inside-outside).sum(axis=1) / 765
                r, g, b = inside.T
                warm = (r >= 90) & (r-g >= 10) & (r-b >= 8)
                values.append((structure*.75 + transition*.25 + ((blank & warm)*1.25 if horizontal else 0)).mean())
        expected.append(np.mean(sorted(values, reverse=True)[:2]) if values else 0.)
    actual = cr._edge_scores(frame, mask, positions, bands, horizontal=horizontal, trailing=trailing)
    np.testing.assert_array_equal(actual, expected)
    assert actual.argmax() == expected.index(max(expected))


@pytest.mark.parametrize('size', [120, 130])
def test_visible_rows_keep_original_stride_and_clipping(size):
    rng = np.random.default_rng(117)
    active = rng.random((720, 8)) > .38
    active[225:325, 1] = True
    tops = np.arange(60, 550)
    expected = []
    for top in tops:
        part = active[max(240, top)+8:min(497, top+size)-8:3]
        longest = max((sum(1 for _ in run) for column in part.T for value, run in groupby(column) if value), default=0)
        expected.append(longest / max(len(part), 1))
    np.testing.assert_array_equal(cr._row_alignments(active, tops, 240, 257, size), expected)
