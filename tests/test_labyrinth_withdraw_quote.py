from hashlib import sha256
from pathlib import Path

import pytest

from pcr_maa import native
from pcr_maa.labyrinth.screen_withdraw_quote import read_withdraw_quote, read_withdraw_button
from pcr_maa.replay import SavedImages


def test_saved_no_reward_retreat_quote_and_other_pages():
    captures = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-onsite/frames/normalized'
    path = captures / 'withdraw-old-no-reward-confirmed-before.png'
    if not path.is_file():
        pytest.skip('requires the player’s November 28 no-reward retreat confirmation frame')
    quote = native.read_image(path)
    missing_forfeit = quote.copy()
    missing_forfeit[231:263, 489:784] = 255
    wrong_amount = quote.copy()
    wrong_amount[333:360, 884:941] = 255
    home = native.read_image(captures / 'withdraw-old-no-reward-confirmed.png')
    map_frame = native.read_image(captures / 'withdraw-old-no-reward-prompt-before.png')
    wrong_button = map_frame.copy()
    wrong_button[650:674, 869:956] = wrong_button[650:674, 1101:1188]
    frames = [quote, missing_forfeit, wrong_amount, home, map_frame, wrong_button]
    replay = SavedImages([[frame] for frame in frames])
    resource = native.load_resource(cpu_only=True)
    tasker = native.bind(resource, replay)
    try:
        result = read_withdraw_quote(tasker, quote)
        assert result and (result['tickets_before'], result['tickets_after']) == (42, 43)
        assert result['frame'] == sha256(quote.tobytes()).hexdigest()
        x, y, width, height = result['confirm_box']
        assert x <= 787 < x + width and y <= 495 < y + height
        assert read_withdraw_quote(tasker, home) is None
        assert read_withdraw_button(tasker, quote) is None
        for stage, image in enumerate(frames[1:], start=1):
            replay.stage = stage
            assert read_withdraw_quote(tasker, image) is None
            button = read_withdraw_button(tasker, image)
            if image is map_frame:
                assert button and button['frame'] == sha256(image.tobytes()).hexdigest()
                x, y, w, h = button['withdraw_box']
                assert x <= 908 < x + w < 1030 and y <= 649 < y + h
            else:
                assert button is None
        assert not replay.clicks and not replay.swipes
    finally:
        native.stop_tasker(tasker)
