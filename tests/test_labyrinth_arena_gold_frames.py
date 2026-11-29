"""Read the three CN arena-event frames and replay the guarded reward close."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa import native
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_event_battle import event_bonus_source, matches_bonus, track_event_battle
from pcr_maa.labyrinth.screen_event_gold import arena_offer
from pcr_maa.labyrinth.screen_port import ScreenGamePort
from pcr_maa.replay import SavedImages


_ROOT = Path(__file__).resolve().parents[1]
_SAMPLE = _ROOT / '.runtime/clan-nov28/lab-onsite'


def test_arena_battle_separates_joined_balance_and_event_bonus(tmp_path, monkeypatch):
    sample = Path(os.getenv('MAA_PCR_ARENA_REPLAY_DIR', _SAMPLE))
    names = ('offer', 'result-actual', 'map-or-grant')
    paths = [sample / 'frames/normalized' / f'guild5-first-event-{name}.png' for name in names]
    ledger = sample / 'audit/guild5-close_joined-r104-private.json'
    history = sample / 'observe/guild5nov28/checkpoints.jsonl'
    if not all(path.is_file() for path in [*paths, ledger, history]):
        pytest.skip('the three private CN arena frames and original R104 ledger/checkpoints are not distributed')
    snapshot = json.loads(ledger.read_text(encoding='utf-8'))
    rows = [json.loads(line)['checkpoint'] for line in history.read_text(encoding='utf-8').splitlines() if line]
    checkpoints = {row['revision']: row for row in rows}
    progress = snapshot['state']
    move = progress['move_target']
    assert snapshot['revision'] == 104 and snapshot['pending']['action'] == dict(type='close_joined', unit_ids=[131701])
    assert progress['gold'] == checkpoints[92]['gold'] == 3570
    assert [(checkpoints[r]['before_scene'], checkpoints[r]['last_action'], checkpoints[r]['scene']) for r in
            (93, 95, 97, 101, 103)] == [
        ('event', 'event_select', 'normal_challenge'), ('normal_challenge', 'enter_challenge', 'team'),
        ('team', 'start_battle', 'battle_victory'), ('battle_victory', 'battle_next', 'unit_choice'),
        ('unit_choice', 'select_unit', 'joined')]
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    images = [native.read_image(path) for path in paths]
    controller = SavedImages([[frame] for frame in images])
    resource = native.load_resource()
    owner = native.bind(resource, controller)
    try:
        port = ScreenGamePort(owner, SimpleNamespace(strategy=None), 'cn', lambda: False)
        offer = port.observe()
        assert offer['scene'] == 'event' and offer['event_id'] == 1105
        quotes = {a['choice_id']: arena_offer(offer, a) for a in offer['candidate_actions']}
        assert quotes == {uid: dict(event_id=1105, choice_id=uid, offer_frame=offer['frame'], amount=amount,
                                     challenge_kind=kind) for uid, amount, kind in
                          ((11051, 200, 'normal_challenge'), (11052, 300, 'ex_challenge'))}
        origin = dict(type='event_select', event_id=1105, choice_id=11051)
        assert arena_offer(dict(offer, frame='0' * 64), origin) is None

        # Run the same recorder as a newly selected event. The original GUI battle
        # took place between these captures; only its archived frame IDs are available.
        assert 'event_battle' not in move
        track_event_battle(progress, origin, offer, {'scene': checkpoints[93]['scene']}, progress)
        evidence = progress['move_target']['event_battle']
        selected = next(control for control in offer['controls'] if control['choice_id'] == 11051)
        assert evidence['offer_description'] == selected['arena_ocr']['description']
        assert evidence['amount'] == 200 and evidence['offer_frame'] == offer['frame']
        evidence.update(challenge_frame=checkpoints[95]['before_frame'], start_frame=checkpoints[97]['before_frame'],
                        win_frame=checkpoints[101]['before_frame'])
        assert event_bonus_source(progress) == origin
        port.set_progress(progress)
        controller.stage, controller.frame = 1, 0
        joined = port.observe()
        assert joined['scene'] == 'joined' and joined['added_unit_ids'] == [131701]
        assert joined['gold'] == 4380 and joined['joined_read_id'] > 0
        assert not controller.clicks
        track_event_battle(progress, progress['last_action'], progress['last_before'], joined, progress)
        assert progress['move_target']['event_battle']['gold_before_bonus'] == joined['gold']
        close_joined = port.choose_action(joined, progress, None)
        assert close_joined == snapshot['pending']['action']
        port.set_progress(dict(progress, pending=dict(action=close_joined, before=joined), pending_action=close_joined))
        assert port.dispatch(close_joined, joined)['native_ok']

        result = port.observe()
        assert result['scene'] == 'event_gold_obtained' and result['event_source'] == origin
        assert result['signature'] == ['获得道具', '阿尔法金币×200']
        assert result['items'] == [dict(name='阿尔法金币', quantity=200)] and result['amount'] == 200
        assert result['gold'] == 4580 == joined['gold'] + result['amount']
        assert result['result_read_id'] > 0 and result['result_frame'] == result['frame']
        assert matches_bonus(progress, result)
        assert not matches_bonus(progress, dict(result, gold=3570 + result['amount']))
        assert not matches_bonus(progress, dict(result, items=[dict(name='阿尔法金币', quantity=300)]))
        assert port.reconcile(close_joined, joined, result)
        assert len(controller.clicks) == 1

        port.set_progress(dict(progress, last_action=close_joined, last_before=joined, last_after=result))
        close_gold = port.choose_action(result, port.progress, None)
        assert close_gold == dict(type='close_event_gold', amount=200)
        # The offer and joined popup have no collectible coin row or matching close guard.
        controller.stage, controller.frame = 1, 0
        with pytest.raises((BatchStopped, native.NativeInputNotSent)):
            port.dispatch(close_gold, result)
        assert len(controller.clicks) == 1
        controller.stage, controller.frame = 2, 0
        result = port.observe()
        close_gold = port.choose_action(result, port.progress, None)
        assert port.dispatch(close_gold, result)['native_ok']
        assert len(controller.clicks) == 2 and not controller.swipes
        # This capture ends on the reward dialog. Its illuminated map counters are not a map receipt.
        assert not port.reconcile(close_gold, result, result)
    finally:
        assert owner.post_stop().wait().succeeded
