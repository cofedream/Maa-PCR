"""The R190 guild event granted two characters and then a separate 200-coin bonus."""
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from pcr_maa import native
from pcr_maa.labyrinth.screen_event_battle import event_bonus_source, matches_bonus, verified_direct_join
from pcr_maa.labyrinth.screen_event_battle_trace import read_event_battle
from pcr_maa.labyrinth.screen_event_gold import direct_event_offer
from pcr_maa.labyrinth.screen_port import ScreenGamePort
from pcr_maa.replay import SavedImages


_SITE = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28'
_ORIGIN = dict(type='event_select', event_id=1101, choice_id=11011)
_UNITS = [104701, 133101]


@contextmanager
def _screen(paths, temp, monkeypatch):
    images = []
    for path in paths:
        frame = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert frame is not None, path
        images.append([cv2.resize(frame, (1280, 720), interpolation=cv2.INTER_AREA)])
    monkeypatch.setattr(native, 'RUNTIME', temp / 'native')
    resource = native.load_resource()
    controller = SavedImages(images)
    owner = native.bind(resource, controller)
    try:
        yield ScreenGamePort(owner, SimpleNamespace(strategy=None), 'cn', lambda: False), controller
    finally:
        assert owner.post_stop().wait().succeeded


@pytest.mark.private_replay
def test_september_reference_frame_quotes_tanks_and_healers_independently(tmp_path, monkeypatch):
    site = Path(os.getenv('MAA_PCR_DIRECT_EVENT_REPLAY_DIR', _SITE))
    reference = site / 'lab-event-replay/frames/event-guild-tank-healer-20260913.png'
    if not reference.is_file():
        pytest.skip('private September guild-event choice screenshot missing')
    with _screen([reference], tmp_path, monkeypatch) as (port, controller):
        offer = port.observe()
        assert offer['scene'] == 'event' and offer['event_id'] == 1101
        quotes = {a['choice_id']: direct_event_offer(offer, a) for a in offer['candidate_actions']}
        assert set(quotes) == {11011, 11012}
        for choice_id, label in ((11011, '坦克'), (11012, '治疗')):
            quote = quotes[choice_id]
            assert quote['offer_frame'] == offer['frame'] and quote['choice_id'] == choice_id
            assert quote['event_id'] == 1101 and quote['amount'] == 200 and quote['imprint_count'] == 2
            assert label in quote['offer_description']
        assert quotes[11011]['role_type'] != quotes[11012]['role_type']
        assert direct_event_offer(dict(offer, frame='0' * 64), _ORIGIN) is None
        from pcr_maa.labyrinth.screen_event_choice import reconcile
        assert reconcile(_ORIGIN, offer, dict(scene='joined', added_unit_ids=_UNITS))
        assert not reconcile(_ORIGIN, offer, dict(scene='joined', added_unit_ids=[104701, 131701]))
        unaffordable = deepcopy(offer)
        candidate = next(opt for opt in unaffordable['options'] if opt['choice_id'] == 11011)
        candidate.update(condition_type=1, condition_value=201)
        from pcr_maa.labyrinth.screen_event_choice import choose
        assert choose(port, unaffordable, {'gold': 200}, None) != _ORIGIN
        assert not controller.clicks


@pytest.mark.private_replay
def test_r190_direct_recruit_before_gold_uses_original_choice_receipt(tmp_path, monkeypatch):
    site = Path(os.getenv('MAA_PCR_DIRECT_EVENT_REPLAY_DIR', _SITE))
    sample, app = site / 'lab-onsite', site / 'integration/lab/app'
    paths = [sample / 'frames/normalized' / f'guild5-zone2-event-{name}.png'
             for name in ('option', 'visible-offer', 'post-role')]
    ledger = sample / 'audit/guild5-close_joined-r190-private.json'
    if not all(p.is_file() for p in [ledger, *paths]) or not (app / '.runtime/player-logs/labyrinth').is_dir():
        pytest.skip('private R190 original checkpoint, event logs or game screenshots missing')
    store = SimpleNamespace(**json.loads(ledger.read_text(encoding='utf-8')))
    progress = deepcopy(store.state)
    assert store.revision == 190 and progress['last_action'] == _ORIGIN
    assert progress['gold'] == 6180 and progress.get('battle_started') is not True
    assert store.pending['action'] == dict(type='close_joined', unit_ids=_UNITS)
    assert store.pending['before']['added_unit_ids'] == progress['last_after']['added_unit_ids'] == _UNITS
    # The legacy checkpoint has button identities but cannot supply the original card's description.
    assert direct_event_offer(progress['last_before'], _ORIGIN) is None
    record = read_event_battle(app, store, store.binding, checkpoint=lambda: None)
    assert record['event_kind'] == 'direct_recruit' and record['unit_ids'] == _UNITS
    assert record['event_id'] == 1101 and record['choice_id'] == 11011
    assert record['amount'] == 200 and record['imprint_count'] == 2 and '坦克' in record['offer_description']
    assert record['source']['operation_id'] == store.pending['id']
    assert record['joined_frame'] == progress['last_after']['frame']
    assert not any(record.get(key) for key in ('challenge_frame', 'start_frame', 'win_frame'))
    assert event_bonus_source(progress) is None
    assert verified_direct_join(progress, store.pending) is None
    progress['move_target']['event_battle'] = record
    assert event_bonus_source(progress) == _ORIGIN
    assert verified_direct_join(progress, store.pending) == _UNITS
    wrong_team = deepcopy(progress)
    wrong_team['move_target']['event_battle']['unit_ids'] = [104701, 131701]
    assert verified_direct_join(wrong_team, store.pending) is None
    assert event_bonus_source(dict(progress, battle_started=True)) is None
    with _screen(paths, tmp_path, monkeypatch) as (port, controller):
        intro = port.observe()
        assert intro['scene'] != 'event' and direct_event_offer(intro, _ORIGIN) is None
        port.set_progress(progress)
        controller.stage, controller.frame = 1, 0
        joined = port.observe()
        assert joined['scene'] == 'joined' and joined['added_unit_ids'] == _UNITS
        assert joined['gold'] == 6180 and joined['joined_read_id'] > 0
        assert not controller.clicks
        close_joined = port.choose_action(joined, progress, None)
        assert close_joined == store.pending['action']
        port.set_progress(dict(progress, pending=dict(action=close_joined, before=joined), pending_action=close_joined))
        assert port.dispatch(close_joined, joined)['native_ok']
        award = port.observe()
        assert award['scene'] == 'event_gold_obtained' and award['event_source'] == _ORIGIN
        assert award['items'] == [dict(name='阿尔法金币', quantity=200)]
        assert award['signature'] == ['获得道具', '阿尔法金币×200'] and award['amount'] == 200
        assert award['result_read_id'] > 0 and award['result_frame'] == award['frame']
        assert award['gold'] == 6380 == joined['gold'] + award['amount']
        assert matches_bonus(progress, award)
        for changed in (dict(gold=6379), dict(items=[dict(name='玛那', quantity=200)]),
                        dict(items=[dict(name='阿尔法金币', quantity=300)])):
            assert not matches_bonus(progress, dict(award, **changed))
        wrong = dict(close_joined, unit_ids=[104701, 131701])
        assert not port.reconcile(wrong, joined, award)
        assert port.reconcile(close_joined, joined, award) and len(controller.clicks) == 1
        port.set_progress(dict(progress, last_action=close_joined, last_before=joined, last_after=award))
        close = port.choose_action(award, port.progress, None)
        assert close == dict(type='close_event_gold', amount=200)
        assert port.dispatch(close, award)['native_ok'] and len(controller.clicks) == 2
        assert not port.reconcile(close, award, award)
        assert not controller.swipes
