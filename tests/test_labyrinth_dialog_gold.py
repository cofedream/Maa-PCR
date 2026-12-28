from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_inventory_gold as hud


@pytest.mark.parametrize('icon,text,offset,expected', [
    (True, '4,380', 0, 4380), (True, '4580', 0, 4580), (True, '0', 0, 0),
    (False, '4580', 0, None), (True, '4.58', 0, None), (True, '4580', -3, None),
])
def test_dialog_balance_requires_icon_and_its_own_same_frame_counter(icon, text, offset, expected):
    image = SimpleNamespace(shape=(720, 1280, 3))
    calls = []
    def recognize(node, frame):
        assert frame is image
        calls.append(node)
        if node == 'LabyScreenMapStatusAlphaCoin':
            return SimpleNamespace(hit=icon)
        assert node == 'LabyScreenMapStatusCoins'
        roi = hud._FIELDS['gold'][2]
        word = dict(text=text, box=[roi[0] + offset, roi[1], 40, 18], score=.96)
        return SimpleNamespace(hit=True, raw_detail={'filtered': [word]}, reco_id=1)
    assert hud.read_dialog_gold(SimpleNamespace(run_recognition=recognize), image) == expected
    assert len(calls) == 1 + icon


@pytest.mark.parametrize('case', [
    'blurred', 'flat', 'wrong_color', 'bright', 'off_position', 'ambiguous',
    'no_anchor', 'outside_hud', 'invalid_balance', 'invalid_score', 'wrong_size', 'bare_map',
])
def test_modal_coin_requires_a_single_dimmed_icon_and_a_separate_number(case):
    import cv2
    import numpy as np
    from pathlib import Path

    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    path = Path(__file__).parents[1] / 'assets/resource/image/labyrinth/map_anchor/alpha_coin.png'
    original = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    icon = cv2.GaussianBlur(original, (0, 0), 1.6)
    if case != 'bright':
        icon = icon // 2
    if case == 'flat':
        icon[:] = (105, 74, 64)
    if case == 'wrong_color':
        icon = icon[:, :, ::-1]
    left = 820 if case == 'outside_hud' else 976
    frame[19:47, left:left + 32] = icon
    if case == 'off_position':
        left += 5
    raw = dict(box=[left, 19, 32, 28], score=.847881)
    if case == 'invalid_score':
        raw['score'] = float('nan')
    if case == 'wrong_size':
        raw['box'][2] -= 1
    candidates = [] if case == 'no_anchor' else [raw] * (2 if case == 'ambiguous' else 1)
    calls = []

    def recognize(node, image):
        assert image is frame
        calls.append(node)
        if node == 'LabyScreenMapStatusAlphaCoin':
            return SimpleNamespace(hit=False, raw_detail=dict(all=candidates, filtered=[], best=None))
        assert node == 'LabyScreenMapStatusCoins'
        word = dict(box=hud._FIELDS['gold'][2], text='3.02' if case == 'invalid_balance' else '3.020', score=.9667)
        return SimpleNamespace(hit=True, raw_detail={'filtered': [word]}, reco_id=2)

    context = SimpleNamespace(run_recognition=recognize)
    if case == 'bare_map':
        assert hud._read_counter(context, frame, 'gold') is None
    else:
        assert hud.read_dialog_gold(context, frame) == (3020 if case == 'blurred' else None)
    assert len(calls) == (2 if case in ('blurred', 'invalid_balance') else 1)
