import cv2
import numpy as np

from pcr_maa.clan_battle_characters import ClanBattleCharacters


def test_list_hint_looks_inside_roi_for_each_portrait_variant():
    rng = np.random.default_rng(17)
    first, second = (rng.integers(16, 240, (56, 88, 3), dtype=np.uint8) for _ in range(2))
    reader = object.__new__(ClanBattleCharacters)
    reader.list_hint_templates = {101: [
        cv2.resize(image, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
        for image in (first, second)]}
    roi = [40, 40, 240, 120]
    frame = np.zeros((240, 360, 3), dtype=np.uint8)
    frame[164:220, 64:152] = second
    assert not reader.may_have_list_portrait(frame, 101, roi)
    frame[64:120, 104:192] = second
    assert reader.may_have_list_portrait(frame, 101, roi)
