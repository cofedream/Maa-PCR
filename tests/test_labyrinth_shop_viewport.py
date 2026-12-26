"""Shop scroll geometry locates OCR windows only. No controller or game inputs."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from pcr_maa.labyrinth import shop_viewport as viewport


def _shelf(suffix='after-'):
    path = Path(__file__).parent / 'data' / f'labyrinth-shop-relics-{suffix}20261108.png'
    return cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)


def _track(frame, length, offset):
    # Translate a public fixture's real blue thumb against its grey track.
    thumb = cv2.resize(frame[151:511, 1212:1228], (16, length))
    frame[151:567, 1212:1228] = frame[540:541, 1212:1228]
    frame[151 + offset:151 + offset + length, 1212:1228] = thumb


def _lower(length, shifts):
    # Place one full public Buy control in each requested column. No template
    # should be inferred for a missing neighbour or the partly visible top row.
    frame = _shelf()
    _track(frame, length, 416 - length)
    for slot, delta in shifts.items():
        x = 56 + slot * 384
        y = 320 + delta
        frame[y:y+61, x:x+372] = frame[320:381, x:x+372]
    return frame


@pytest.mark.parametrize('suffix,expected', [
    ('', 'top'), ('after-', 'top'), ('confirm-', 'unknown'), ('complete-', 'unknown'),
])
def test_actual_shelf_and_modal_frames_never_have_lower_button_targets(suffix, expected):
    frame = _shelf(suffix)
    assert viewport.shop_scroll_position(frame) == expected
    assert viewport.lower_row_offsets(frame) == {}
    # The after frame already has a seal in row two. It cannot sell out
    # the first row, or count as a bottom read before the swipe.
    assert viewport.top_sold_slots(frame) == set()
    assert viewport.lower_sold_slots(frame) == set()


@pytest.mark.parametrize('length', [244, 360])
@pytest.mark.parametrize('position', ['top', 'middle', 'bottom'])
def test_two_and_three_row_scroll_positions(length, position):
    frame = _shelf()
    _track(frame, length, {'top': 0, 'middle': (416 - length) // 2, 'bottom': 416 - length}[position])
    assert viewport.shop_scroll_position(frame) == position
    assert viewport.lower_row_offsets(frame) == {}


@pytest.mark.parametrize('length,shifts', [
    (360, {0: 178}), (360, {1: 180, 2: 180}), (244, {0: 184, 1: 184, 2: 184}),
])
def test_only_observed_buy_buttons_assign_their_own_ocr_offsets(length, shifts):
    frame = _lower(length, shifts)
    assert viewport.lower_row_offsets(frame) == shifts
    _track(frame, length, 15)
    assert viewport.lower_row_offsets(frame) == {}


def test_dark_button_can_be_located_but_still_fails_existing_luma_gate():
    frame = _lower(360, {1: 178})
    window = frame[498:559, 617:812]
    window[:] = window // 2
    assert viewport.lower_row_offsets(frame) == {1: 178}
    assert cv2.cvtColor(window, cv2.COLOR_BGR2GRAY).mean() < 145


def test_disagreeing_rows_incomplete_button_and_missing_template_are_not_guessed(monkeypatch):
    assert viewport.lower_row_offsets(_lower(244, {0: 170, 1: 184})) == {}
    frame = _lower(360, {1: 178})
    frame[523:560, 617:812] = 0
    assert viewport.lower_row_offsets(frame) == {}
    monkeypatch.setattr(viewport, '_buy_template', lambda: None)
    assert viewport.lower_row_offsets(_lower(244, {1: 184})) == {}


def test_broken_thumb_blank_track_and_non_normalized_frames_never_authorize_scroll():
    frame = _shelf()
    frame[260:270, 1218:1223] = frame[540:541, 1218:1223]
    assert viewport.shop_scroll_position(frame) == 'unknown'
    frame[151:567, 1218:1223] = 250
    assert viewport.shop_scroll_position(frame) == 'absent'
    for bad in (None, frame[:660], frame[:, :, 0], frame.astype(np.float32)):
        assert viewport.shop_scroll_position(bad) == 'unknown'
        assert viewport.lower_row_offsets(bad) == {}
        assert viewport.lower_sold_slots(bad) == set()
        assert viewport.top_sold_slots(bad) == set()


@pytest.mark.parametrize('shift,slots', [(178, (2,)), (184, (0, 1)), (186, (0, 1, 2))])
def test_complete_stamp_is_independent_of_buy_template_and_applies_only_to_its_row(shift, slots):
    # A real, complete seal is visible in the clipped second row of this
    # public post-purchase frame. Shift it to each endpoint in isolation.
    stamp = _shelf()[401:579, 824:1196]
    bottom = _lower(244, {})
    # Clear the original, unscrolled stamp before placing the translated row.
    bottom[325:579, 824:1196] = 170
    top = _shelf()
    for slot in slots:
        x = 56 + slot * 384
        top[147:325, x:x+372] = stamp
        bottom[147+shift:325+shift, x:x+372] = stamp
    assert viewport.top_sold_slots(top) == set(slots)
    assert viewport.lower_sold_slots(bottom) == set(slots)
    assert viewport.top_sold_slots(bottom) == set()
    assert viewport.lower_sold_slots(top) == set()
    _track(bottom, 244, 75)
    assert viewport.lower_sold_slots(bottom) == set()


def test_no_button_or_bright_red_item_or_banner_without_the_stamp_is_not_sold():
    frame = _lower(360, {})
    assert viewport.lower_row_offsets(frame) == {}
    assert viewport.lower_sold_slots(frame) == set()
    # Relic art, a red field resembling the banner, and a real seal with
    # its upper ring removed must all be rejected.
    frame[392:495, 190:293] = _shelf()[210:313, 67:170]
    frame[430:472, 561:691] = [118, 81, 239]
    frame[325:579, 824:1196] = 170
    frame[331:509, 824:1196] = _shelf()[401:579, 824:1196]
    frame[387:417, 950:1070] = 170
    assert viewport.lower_sold_slots(frame) == set()


@pytest.mark.parametrize('complete,action,allowed', [
    (False, 'buy', False), (False, 'refresh', False),
    (True, 'buy', True), (True, 'refresh', False),
])
def test_last_frame_rechecks_the_whole_lower_row_and_never_refreshes_there(complete, action, allowed):
    import json
    from types import SimpleNamespace as NS
    from pcr_maa.labyrinth import shop_execution as shop

    positions = {s: 184 for s in (range(3) if complete else (0,))}
    frame = _lower(244, positions)
    x, y, w, h = shop.REFRESH_BUTTON_RECT
    frame[y:y+h, x:x+w] = 200
    fields = dict(Currency='持有阿尔法金币', Balance='3400', Refresh='用300更新')
    for slot in positions:
        fields.update({f'Name{slot}': '攻击型职能的随机印记', f'Price{slot}': '780',
                       f'Buy{slot}': '购买'})

    def read(node, image, override=None):
        name = node.removeprefix('LabyShopRead_')
        if name not in fields:
            return None
        box = override[node]['roi'] if override else shop._READS[name][1]
        return NS(hit=True, raw_detail={'filtered': [dict(text=fields[name], box=box, score=.99)]})

    guard = dict(state='shop')
    if action == 'buy':
        box = list(shop._READS['Buy0'][1])
        box[1] += positions[0]
        guard.update(name=fields['Name0'], price=780, slot=0, purchase_balance=3400,
                     purchase_box=box, viewport='bottom')
    else:
        guard.update(refresh_balance=3400, price=300)
    result = shop.ShopRecognition().analyze(
        NS(run_recognition=read), NS(image=frame, custom_recognition_param=json.dumps(guard)))
    assert result.detail['viewport'] == 'bottom' and result.detail['balance'] == 3400
    assert result.detail['refresh_allowed'] is True
    assert result.detail['items'][0]['purchasable'] is True
    assert (result.detail['stock_state'] == 'unknown') is (not complete)
    assert (result.box is not None) is allowed
