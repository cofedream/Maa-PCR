"""A confirmed EX battle can resume on its real victory screen without starting a second fight."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_account
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.scene import Scene
from pcr_maa.labyrinth.screen_port import ScreenGamePort
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_formation_continuation_owner import TeamPage
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_link_resume import EVIDENCE
from test_labyrinth_relic_area_owner import open_owner


class ResultScreen(TeamPage):
    choose_action = ScreenGamePort.choose_action
    dispatch = ScreenGamePort.dispatch

    def __init__(self, view):
        super().__init__(view)
        self._latest = None
        self.last_scene = Scene(view['scene'], {}, {})
        self.runtime = SimpleNamespace(perform=self.perform)

    def _checkpoint(self):
        pass

    def observe(self):
        self.observations.append(self.view['scene'])
        self._latest = deepcopy(self.view)
        return deepcopy(self.view)

    def perform(self, scene, action):
        self.inputs.append((scene.kind, action))
        raise BatchStopped('inspected_ordinary_win_button')


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['visible_win', 'another_account', 'new_pending'])
def test_confirmed_ex_battle_owner_resumes_on_its_own_win_screen(tmp_path, monkeypatch, case):
    root = EVIDENCE.parent
    ledger, screen = root / 'battle-wait-r426/redacted-checkpoint.json', root / 'ordinary-battle-r426/victory.json'
    if not ledger.is_file() or not screen.is_file():
        pytest.skip('private R426 confirmed start or ScreenGamePort observation of its WIN screen unavailable')
    raw = ledger.read_bytes()
    assert sha256(raw).hexdigest() == '45c9ae6e3ce398250a0197590b4ca4fe81e3b4c9ff38a6f871822150b7e7ef2c'
    row = json.loads(raw)
    before = row['state']
    assert row['revision'] == 426 and row['pending'] is None and row['binding'] == BINDING
    assert before['last_action']['type'] == 'start_battle' and before['battle_started'] is True
    assert before['last_before']['scene'] == 'team' and before['last_after']['scene'] == 'battle'
    assert before['challenge_kind'] == 'ex_challenge' and (before['region'], before['gold']) == (4, 3110)
    replay = json.loads(screen.read_bytes())
    assert replay['producer'] == 'ScreenGamePort/SavedImages'
    win = replay['view']
    assert win['scene'] == 'battle_victory' and win['battle_result_stage'] == 'win' and win['can_advance']
    assert not win.get('boss_victory_verified') and win['frame'] != before['last_after']['frame']
    next_action = dict(type='battle_next', stage='win')
    game = ResultScreen(win)
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    if case == 'another_account':
        owner.request.account_id = BINDING['account_id'] + 1
    if case == 'new_pending':
        read = screen_account.read_formation_continuation
        def changed(*args):
            proof = read(*args)
            assert proof['revision'] == 426 and proof['operation_id'] is None
            # Another legitimate owner has already recorded the next button.
            store = ScreenRunStore(path.parent, BINDING, row['settings'])
            store.begin(next_action, win)
            return proof
        monkeypatch.setattr(screen_account, 'read_formation_continuation', changed)
    game.read_account_id = lambda: pytest.fail('navigating away from the confirmed current battle')
    game.restore_after_identity = lambda *_: pytest.fail('re-entering the current game')
    monkeypatch.setattr(owner, '_checkpoint', lambda: None)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_bytes())
    if case == 'another_account':
        assert str(stopped.value) == 'screen_account_unverified' and saved == row and not game.inputs
        return
    assert saved['revision'] == 427 and saved['pending']['before'] == win
    assert saved['pending']['action'] == next_action and saved['state']['last_action'] == before['last_action']
    assert saved['state']['battle_started'] and saved['completed'] == row['completed'] and not saved['finished']
    if case == 'new_pending':
        assert str(stopped.value) == 'screen_old_run_resume_unknown' and not game.inputs
    else:
        assert str(stopped.value) == 'inspected_ordinary_win_button'
        assert game.inputs == [('battle_victory', 'settlement_next')]
