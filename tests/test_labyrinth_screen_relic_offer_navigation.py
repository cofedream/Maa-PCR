from copy import deepcopy
from contextlib import contextmanager
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_account, screen_entry, screen_relic_offer_navigation as navigation
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_relic_offer_resume import matches_offer
from test_labyrinth_screen_relic_offer_resume import PRIVATE_CHECKPOINT, checkpoint


_LAB = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-onsite'
_FRAMES = Path(os.environ.get('PCR_LABYRINTH_ACCOUNT_RECOVERY_FRAMES', _LAB / 'frames/normalized'))
_CARDS = _FRAMES / 'guild5-r195-relic-map-preview-before.png'
_MAP = _FRAMES / 'guild5-r195-relic-map-preview.png'
_HOME = _FRAMES / 'guild5-r195-relic-pause-home.png'
_ANIMATION = _FRAMES / 'guild5-r195-relic-resumed-unchosen.png'
_DIFFERENT = Path(__file__).with_name('data') / 'labyrinth-relic-offer-20261108.png'


@contextmanager
def saved_port(paths, tmp_path, monkeypatch):
    from pcr_maa import native
    from pcr_maa.labyrinth.config import Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    for path in (*paths, PRIVATE_CHECKPOINT):
        if not path.is_file():
            pytest.skip(f'private R195 replay input unavailable: {path.name}')
    row = json.loads(PRIVATE_CHECKPOINT.read_bytes())
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    controller = SavedImages([[native.read_image(path)] for path in paths])
    resource = native.load_resource(cpu_only=True)
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings.parse(row['settings']), row['binding']['server'], lambda: False)
        state = row['state']
        port.relic_offer_context = {'state': state}
        assert port.progress == {}
        screen_account._install(tasker)
        seen = port.observe()
        assert matches_offer(state, seen)
        yield port, controller, state, seen
    finally:
        stopped = native.stop_tasker(tasker)
        assert stopped['idle'] and stopped['stop_completed']


@pytest.mark.private_replay
def test_r195_relic_map_button_and_left_arrow_end_on_active_42_ticket_home(tmp_path, monkeypatch):
    from pcr_maa.labyrinth.scene import Scene

    with saved_port([_CARDS, _MAP, _HOME], tmp_path, monkeypatch) as (port, controller, state, _):
        assert navigation.visit_preview(port, {'state': state}) == 'labyrinth_home'
        assert len(controller.clicks) == 2 and not controller.swipes
        (x, y), (back_x, back_y) = controller.clicks
        assert 1117 <= x < 1129 and 36 <= y < 51
        assert 5 <= back_x < 78 and 12 <= back_y < 72
        screen_entry.prepare(port)
        home = screen_entry.observe(port, Scene('home', {}, {}))
        assert home['run_active'] is True and home['ticket_count'] == 42


@pytest.mark.private_replay
@pytest.mark.parametrize('replacement', ['different_relics', 'role_choices', 'sliding_cards'])
def test_map_click_rechecks_all_three_slots_on_the_dispatch_frame(tmp_path, monkeypatch, replacement):
    from pcr_maa import native

    if replacement == 'role_choices':
        stage = Path(os.getenv('MAA_PCR_ROLE_FRAME_DIR', '')) / 'first-role-reward-select-before.png'
        if not stage.is_file():
            stage = (Path(__file__).resolve().parents[1] / '.runtime/limingjie-integration-20261003'
                     / 'evidence/client-resume-live/resume-active-after.png')
    else:
        stage = _DIFFERENT if replacement == 'different_relics' else _ANIMATION
    with saved_port([_CARDS, stage], tmp_path, monkeypatch) as (port, controller, state, seen):
        # The remembered observation and checkpoint still match. Only the actual dispatch frame changed.
        controller.stage = 1
        controller.frame = 0
        with pytest.raises(native.NativeInputNotSent):
            navigation._open_map(port, state, seen)
        assert not controller.clicks and not controller.swipes


def test_changed_offer_fails_before_building_an_input_node():
    state = checkpoint()['state']
    seen = deepcopy(state['last_after'])
    seen['candidate_actions'][0]['name'] = '不同的遗物'
    with pytest.raises(BatchStopped, match='screen_old_run_resume_unknown'):
        navigation._open_map(SimpleNamespace(), state, seen)


@pytest.mark.parametrize('ticket_count,changed_offer,expected_clicks', [(42, False, 1), (42, True, 1), (41, False, 0)])
def test_only_original_active_admission_and_same_cards_allow_return(monkeypatch, ticket_count, changed_offer, expected_clicks):
    state = checkpoint()['state']
    home = dict(scene='labyrinth_home', handler='entry', frame='d' * 64, ticket_count=ticket_count, run_active=True)
    cards = deepcopy(state['last_after'])
    if changed_offer:
        cards['candidate_actions'][1]['name'] = '不同的遗物'
    observations = iter([home, cards])
    port = SimpleNamespace(observe=lambda: next(observations), set_progress=lambda _: None, stop=lambda: False,
                           tasker=SimpleNamespace())
    clicks = []
    monkeypatch.setattr(screen_entry, 'dispatch', lambda port, action, before: clicks.append(action))
    if ticket_count == 42 and not changed_offer:
        screen_account.restore_after_identity(port, state, None)
    else:
        with pytest.raises(BatchStopped, match='screen_old_run_resume_unknown'):
            screen_account.restore_after_identity(port, state, None)
    assert clicks == [{'type': 'continue_labyrinth'}] * expected_clicks
