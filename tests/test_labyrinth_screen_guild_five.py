"""CN guild-five saved pictures. No live controller is created."""
import os
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa import native
from pcr_maa.labyrinth.screen_port import ScreenGamePort
from pcr_maa.replay import SavedImages


ROOT = Path(__file__).resolve().parents[1]
CARD = ROOT / ('.runtime/clan-nov28/integration/lab/app/.runtime/player-logs/labyrinth/'
               'a3e3a45b99c142f9854ab33b53df2099/image-d5bde00ef16045b1b47bff5c0b73d4e4.png')


def _port(stages, level):
    resource = native.load_resource(ROOT / 'assets/resource')
    controller = SavedImages([[native.read_image(path)] for path in stages])
    tasker = native.bind(resource, controller)
    return ScreenGamePort(tasker, SimpleNamespace(difficulty=level), 'cn-bilibili', lambda: False), controller


@pytest.mark.private_replay
def test_real_guild_five_departure_names_power_instead_of_later_effect(tmp_path, monkeypatch):
    frame = ROOT / ('.runtime/clan-nov28/integration/lab/app/.runtime/labyrinth-work/runs/'
                    '58cf2334e6bf4695ad07f388897a209b/screen-frames/03-opening-c382ba836b93.png')
    if not frame.is_file():
        pytest.skip('private CN difficulty-three guild-five departure reward is unavailable')
    assert sha256(frame.read_bytes()).hexdigest() == '8ee3b17b751989368e1aa3a8337374c54dc6c00cdd7a281ab5825ee137f45309'
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    quote_frame = frame.with_name('02-guild_confirmation-6f78097a909a.png')
    if not quote_frame.is_file():
        pytest.skip('private matching guild-five departure quote is unavailable')
    port, controller = _port([quote_frame, frame], 3)
    action = dict(type='confirm_departure', guild_id=5, difficulty=3)
    state = dict(run_id='offline-departure', guild_id=5, pending_action=action, pending={'action':action})
    try:
        port.set_progress(state)
        quote = port.observe()
        assert quote['scene'] == 'guild_confirmation' and quote['quoted_guild_id'] == 5
        assert quote['ticket_price'] == 1 and quote['handler'] == 'entry'
        controller.stage = 1
        page = port.observe()
        assert page['actual_guild_id'] == 5 and page['opening_step'] == 'departure_reward'
        assert page['departure_relic_name'] == '拉比林斯权能' and page['added_relic_ids'] == [40005]
        assert page['departure_rewards'] == {'mark': 1, 'relic': 1}
        assert not port.reconcile(action, {}, page) and port.reconcile(action, quote, page)
        assert not controller.clicks and not controller.swipes
    finally:
        native.stop_tasker(port.tasker)


@pytest.mark.private_replay
def test_real_list_offers_guild_five_and_requires_difficulty_change(tmp_path, monkeypatch):
    if not CARD.is_file():
        pytest.skip('private CN scrolling list frame is unavailable')
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    port, controller = _port([CARD], 3)
    try:
        progress = dict(run_id='offline-list', guild_id=5)
        port.set_progress(progress)
        page = port.observe()
        assert page['scene'] == 'guild' and page['visible_guild_ids'] == [2, 3, 4, 5]
        assert page['controls']['5'] == [1125,545,64,36] and page['difficulty'] == 2
        assert port.choose_action(page, progress, None)['type'] == 'open_difficulty'
        assert not controller.clicks and not controller.swipes
    finally:
        native.stop_tasker(port.tasker)


@pytest.mark.private_replay
def test_original_guild_five_effect_closes_once_then_yields_a_verified_map(tmp_path, monkeypatch):
    filename = os.environ.get('PCR_GUILD5_EFFECT_FRAME', '')
    if not filename or not Path(filename).is_file():
        pytest.skip('set PCR_GUILD5_EFFECT_FRAME to the November 24 guild-five player failure PNG')
    effect = Path(filename)
    assert sha256(effect.read_bytes()).hexdigest() == 'a90002279da24faac5f716f48f6616f83eb5bfc54a1315cbe05b82db4d4bad8a'
    # A separate CN map fixture exercises the successor; the player supplied the modal only.
    successor = ROOT / '.runtime/clan-nov28/lab-onsite/frames/normalized/guild3-first-win-map-live.png'
    if not successor.is_file():
        pytest.skip('private full CN map successor used by the screen port is unavailable')
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    port, controller = _port([effect, successor], 3)
    grant = dict(type='opening_joined_close', guild_id=5, joined_ids=[106801], await_reward='relic_or_map')
    grant_page = dict(scene='opening', handler='entry', opening_step='joined', guild_id=5, joined_ids=[106801])
    state = dict(run_id='offline-feedback', guild_id=5, actual_guild_id=5, opening_active=True)
    try:
        port.set_progress(dict(state, pending={'id':'grant', 'action':grant}, pending_action=grant))
        item = port.observe()
        assert item['handler'] == 'entry' and item['opening_step'] == 'item_reward'
        assert item['effect_source'] == '拉比林斯之主'
        assert item['items'] == [{'name':'暴击弧弓','quantity':1}] and item['added_relic_ids'] == [13004]
        assert port.reconcile(grant, grant_page, item) and not controller.clicks
        port.set_progress(state)
        close = port.choose_action(item, state, None)
        assert close == dict(type='opening_item_close', guild_id=5)
        assert port.dispatch(close, item)['native_ok']
        port.set_progress(dict(state, pending={'id':'close-item', 'action':close}, pending_action=close))
        after = port.observe()
        assert after['scene'] == 'map' and after['position']
        assert port.reconcile(close, item, after) and not port.reconcile(close, item, item)
        from pcr_maa.labyrinth.screen_run import _advance
        assert _advance(state, close, item, after)['known_relic_ids'] == [13004]
        assert len(controller.clicks) == 1 and not controller.swipes
        x, y = controller.clicks[0]
        assert 496 <= x <= 780 and 602 <= y <= 677
    finally:
        native.stop_tasker(port.tasker)
