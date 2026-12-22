"""Skip the large dialog body only after two verified OCR misses."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa.labyrinth import shop_execution as shop


def miss():
    return NS(reco_id=9, hit=False, raw_detail=dict(all=[], best=None, filtered=[]))


def hit(key):
    x, y, _, _ = shop._READS[key][1]
    text = '购买确认' if key == 'DialogTitle' else '确认'
    return NS(hit=True, raw_detail={'filtered': [dict(text=text, score=.99, box=[x, y, 22, 12])]})


@pytest.mark.parametrize('fault', [
    'neither', 'title', 'button', 'null_title', 'null_button', 'incomplete', 'invalid_id', 'bad_title',
])
def test_only_two_clean_misses_can_omit_body(fault):
    seen = []
    responses = {'DialogTitle': miss(), 'Confirm': miss()}
    if fault == 'title':
        responses['DialogTitle'] = hit('DialogTitle')
    if fault == 'button':
        responses['Confirm'] = hit('Confirm')
    if fault == 'null_title':
        responses['DialogTitle'] = None
    if fault == 'null_button':
        responses['Confirm'] = None
    if fault == 'incomplete':
        del responses['Confirm'].raw_detail['best']
    if fault == 'invalid_id':
        responses['DialogTitle'].reco_id = 0
    if fault == 'bad_title':
        responses['DialogTitle'].raw_detail['all'].append({'text': None})

    def recognize(node, image, *args):
        key = node.removeprefix('LabyShopRead_')
        seen.append(key)
        return responses.get(key)

    argv = NS(image=np.zeros((720, 1280, 3), dtype=np.uint8), custom_recognition_param='{}')
    result = shop.ShopRecognition().analyze(NS(run_recognition=recognize), argv)
    assert result.box is None
    assert seen.count('DialogBody') == int(fault != 'neither')
    assert seen.count('DialogTitle') == seen.count('Confirm') == 1
    if fault == 'neither':
        assert result.detail['words']['DialogBody'] == []
        assert result.detail['dialog_body_skipped'] is True
