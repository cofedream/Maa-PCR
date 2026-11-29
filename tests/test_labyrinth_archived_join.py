from copy import deepcopy
import json
from pathlib import Path
from shutil import copyfile

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_archived_join import _failure, _native_guard, prepare_archived_join
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / '.runtime/clan-nov28'
APP = SITE / 'integration/lab/app'
PLAYER_ID = '23b638c34f814eaea3210ede8393d695'
OWNER_ID = 'c8eb82dccf3a4621ae5c9a549cb8f80f'


def original(tmp_path):
    archive = SITE / 'lab-onsite/audit/close_joined-r56-private.json'
    if not archive.is_file():
        pytest.skip('Private November 28 post-battle checkpoint unavailable')
    copyfile(archive, tmp_path / 'current.json')
    row = json.loads(archive.read_text(encoding='utf-8'))
    config = dict(row['settings'], difficulty=3, goals=[dict(guild_id=5, clears=1, mode='attempts')])
    store = ScreenRunStore(tmp_path, row['binding'], config, reconcile_joined_only=True)
    return store


@pytest.mark.private_replay
def test_original_failure_recognition_and_close_match_same_pending_joined_frame(tmp_path):
    store = original(tmp_path)
    player = APP / '.runtime/player-logs/labyrinth' / PLAYER_ID
    sdk = APP / '.runtime/labyrinth-work/runs' / OWNER_ID / 'native/maa'
    if not player.is_dir() or not sdk.is_dir():
        pytest.skip('Private November 28 matching original player and owner SDK logs unavailable')
    failure = _failure(player, store)
    assert failure['failure_task'] == 200002282 and failure['close_task'] == 200002200
    assert _native_guard(sdk, failure, {store.state['last_after']['frame']})
    assert not _native_guard(sdk, failure, {'c' * 64})
    assert not _native_guard(sdk, dict(failure, failure_task=200002281), {store.state['last_after']['frame']})


@pytest.mark.private_replay
def test_same_gui_original_failure_png_recovers_after_switch_without_touching_the_old_checkpoint(tmp_path, monkeypatch):
    from pcr_maa import native

    store = original(tmp_path)
    if not (APP / '.runtime/player-logs/labyrinth' / PLAYER_ID).is_dir():
        pytest.skip('Private November 28 original GUI failure image unavailable')
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'replay-native')
    before = (tmp_path / 'current.json').read_bytes()
    state, receipt = prepare_archived_join(APP, store, store.binding, checkpoint=lambda: None)
    assert receipt['unit_ids'] == [130901] and receipt['gold_after'] == 2770
    assert state['owned_unit_ids'] == [102501, 114501, 130801, 130901]
    assert receipt['archived_source']['owner_run'] == OWNER_ID
    assert receipt['archived_source']['gui_run'] == PLAYER_ID
    assert receipt['map_frame'] == '6bcfdf03bc51c532ef53339f64db228b7729012f0955e8e449032bfe4771984e'
    assert state['last_after']['map']['current'] == receipt['observed_current']
    assert (tmp_path / 'current.json').read_bytes() == before
    wrong = deepcopy(store.binding)
    wrong['account_id'] += 1
    with pytest.raises(BatchStopped, match='screen_pending_readback_unknown'):
        prepare_archived_join(APP, store, wrong, checkpoint=lambda: None)
    assert (tmp_path / 'current.json').read_bytes() == before
