"""Replay two independent historical game screens with the normal character input guards."""
import os
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa import native
from pcr_maa.labyrinth.screen_port import ScreenGamePort
from pcr_maa.replay import SavedImages


_ROOT = Path(__file__).resolve().parents[1]
_NAMES = ('first-role-reward-select-before.png', 'invite-opening-after.png')
_OPENING_JOINED = {105901, 107501, 135101}


@pytest.fixture
def role_replay(tmp_path, monkeypatch):
    directory = Path(os.getenv('MAA_PCR_ROLE_FRAME_DIR', _ROOT.parent / 'evidence/opening-sample'))
    paths = [directory / name for name in _NAMES]
    if not all(path.is_file() for path in paths):
        pytest.skip('private role-choice and opening-joined screenshots are not distributed')
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    owner = native.load_resource()
    controller = SavedImages([[native.read_image(path)] for path in paths])
    tasker = native.bind(owner, controller)
    try:
        port = ScreenGamePort(tasker, SimpleNamespace(strategy=None), 'cn', lambda: False)
        port.runtime._scene_probe_kinds = ('role_reward', 'joined')
        yield port, controller
    finally:
        assert tasker.post_stop().wait().succeeded


def test_select_one_visible_reward_and_reject_an_unrelated_acquisition(role_replay):
    port, controller = role_replay
    before = port.observe()
    assert before['scene'] == 'unit_choice' and before['remaining'] == 1
    assert before['choices'] == [
        {'choice_num': slot, 'unit_id': uid} for slot, uid in enumerate((121501, 124901, 127901), 1)]
    select = port.choose_action(before, {}, None)
    assert select['type'] == 'select_unit'
    assert not controller.clicks
    port.dispatch(select, before)
    assert len(controller.clicks) == 1 and not controller.swipes
    # The next raw frame is from the opening party. None of its three characters
    # was on the reward page, so it cannot settle our choice.
    port.set_progress({'pending': {'action': select}, 'pending_action': select})
    after = port.observe()
    assert after['scene'] == 'joined' and set(after['added_unit_ids']) == _OPENING_JOINED
    assert not port.reconcile(select, before, after)
    assert len(controller.clicks) == 1


def test_independent_opening_group_acquisition_can_close_once(role_replay):
    port, controller = role_replay
    controller.stage = 1
    before = port.observe()
    assert before['scene'] == 'joined' and set(before['added_unit_ids']) == _OPENING_JOINED
    close = port.choose_action(before, {}, None)
    assert close['type'] == 'close_joined'
    port.dispatch(close, before)
    assert len(controller.clicks) == 1 and not controller.swipes
    assert not port.reconcile(close, before, before)


def test_r56_joined_read_sees_real_map_after_close_and_sends_no_input(tmp_path, monkeypatch):
    from pcr_maa.labyrinth import screen_encounters
    from pcr_maa.labyrinth.batch import BatchStopped

    default = (_ROOT / '.runtime/clan-nov28/integration/lab/app/.runtime/player-logs/labyrinth'
               / '23b638c34f814eaea3210ede8393d695/image-4bbbfb62b8de46c5941d9a30e26771be.png')
    path = Path(os.getenv('MAA_PCR_JOINED_TRANSITION_FRAME', default))
    if not path.is_file():
        pytest.skip('R56 close-joined failure frame is in the private player log')
    assert hashlib.sha256(path.read_bytes()).hexdigest() == 'd74ef7caeba1b4928d27deaa207be9141fcc81293290048366c9acb24f4bf2d4'
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'r56-native')
    owner = native.load_resource()
    controller = SavedImages([[native.read_image(path)]])
    tasker = native.bind(owner, controller)
    try:
        port = ScreenGamePort(tasker, SimpleNamespace(strategy=None), 'cn', lambda: False)
        # The prior classifier task saw the closing popup. Its separate portrait task
        # actually received this map frame, and must never infer a new joined party.
        port.last_scene = SimpleNamespace(kind='joined')
        action = dict(type='close_joined', unit_ids=[130901])
        before = dict(scene='joined', handler='encounters', added_unit_ids=[130901], candidate_actions=[action])
        port.set_progress(dict(pending=dict(action=action, before=before), pending_action=action))
        with pytest.raises(BatchStopped, match='game_session_readback_unknown'):
            screen_encounters.observe(port, port.last_scene)
        assert not port.reconcile(action, before, dict(scene='unknown'))
        with pytest.raises(BatchStopped, match='game_session_readback_unknown'):
            screen_encounters.dispatch(port, action, before)
        assert not controller.clicks and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded


def test_r67_real_joined_party_after_fire_imprints_closes_once(tmp_path, monkeypatch):
    import json
    from pcr_maa.labyrinth.batch import BatchStopped

    root = _ROOT / '.runtime/clan-nov28'
    default = (root / 'integration/lab/app/.runtime/player-logs/labyrinth'
               / 'a439c6f84edd4ea59ee22443106b1a33/image-ed441908e4f745e183baf73b3a40da15.png')
    frame = Path(os.getenv('MAA_PCR_R67_FRAME', default))
    record = Path(os.getenv('MAA_PCR_R67_RECORD', root / 'lab-onsite/audit/guild5-close_ticket-r67-private.json'))
    if not (record.is_file() and frame.is_file()):
        pytest.skip('R67 ticket ledger and original player screenshot are private')
    assert hashlib.sha256(frame.read_bytes()).hexdigest() == 'ebc0c6d47299789105e9ef7e1d71a41919ea456086abb8207e2996ad9b821826'
    pending = json.loads(record.read_text(encoding='utf-8'))['pending']
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'r67-native')
    owner = native.load_resource()
    controller = SavedImages([[native.read_image(frame)]])
    tasker = native.bind(owner, controller)
    try:
        port = ScreenGamePort(tasker, SimpleNamespace(strategy=None), 'cn', lambda: False)
        port.set_progress(dict(pending=pending, pending_action=pending['action']))
        joined = port.observe()
        assert joined['scene'] == 'joined' and joined['added_unit_ids'] == [181001, 101701, 109401]
        assert port.reconcile(pending['action'], pending['before'], joined)
        grant = joined['link_grant']
        assert (grant['element'], grant['count'], grant['unit_ids']) == ('火', 3, joined['added_unit_ids'])
        assert grant['source_frame'] == pending['before']['frame']
        port.set_progress(dict(last_after=joined, last_action=pending['action']))
        current = port.observe()
        assert current['link_grant'] == grant
        close = port.choose_action(current, port.progress, None)
        assert close == dict(type='close_joined', unit_ids=[181001, 101701, 109401])
        assert not controller.clicks
        port.dispatch(close, current)
        with pytest.raises(BatchStopped, match='screen_action_stale'):
            port.dispatch(close, current)
        assert len(controller.clicks) == 1 and not controller.swipes
        (tmp_path / 'r67-joined-readback.json').write_text(json.dumps({
            'scene': joined['scene'], 'frame': joined['frame'], 'added_unit_ids': joined['added_unit_ids'],
            'link_grant': grant, 'close': close, 'offline_clicks': len(controller.clicks),
        }, ensure_ascii=False), encoding='utf-8')
    finally:
        assert tasker.post_stop().wait().succeeded
