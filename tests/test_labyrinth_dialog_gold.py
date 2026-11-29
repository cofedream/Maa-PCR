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
