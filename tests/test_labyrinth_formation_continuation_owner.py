"""Recover interrupted Boss formation and start inputs through the ordinary GUI owner."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth import screen_account, screen_battle
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_port import ScreenGamePort, _handler
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_link_resume import EVIDENCE
from test_labyrinth_relic_area_owner import open_owner


DUMP = EVIDENCE.parent / 'formation-r326'


class TeamPage:
    page = 'team'
    tasker = None
    stop = staticmethod(lambda: False)
    set_progress = ScreenGamePort.set_progress
    reconcile = ScreenGamePort.reconcile
    _prepare = staticmethod(_handler)

    def __init__(self, view):
        self.view = view
        self.observations = []
        self.inputs = []
        self.progress = {}

    def observe(self):
        self.observations.append(self.view.get('tab', self.view['scene']))
        return deepcopy(self.view)

    def dispatch(self, action, before):
        self.inputs.append(action)
        pytest.fail(f'unexpected input while recovering the tab: {action["type"]}')

    def choose_action(self, before, progress, decision):
        pytest.fail('planning started before the original tab was reconciled')


@pytest.fixture
def real_tab():
    ledger = DUMP / 'redacted-checkpoint.json'
    capture = DUMP / 'third-page.json'
    if not ledger.is_file() or not capture.is_file():
        pytest.skip('private R326 Boss team-tab checkpoint or saved third-page observation unavailable')
    data = ledger.read_bytes()
    assert sha256(data).hexdigest() == 'bf7a344705779f8d3762a48ac866a4b6d6aa21fe0f6130bd1e94bdf5633b18f6'
    row = json.loads(data)
    observation = json.loads(capture.read_bytes())['view']
    before = row['pending']['before']
    action = row['pending']['action']
    assert row['revision'] == 326 and row['binding'] == BINDING
    assert before['scene'] == 'team' and before['page'] == 'boss' and before['tab'] == 2
    assert action['type'] == 'formation_tab' and action['target_tab'] == 3
    source = json.loads((DUMP / 'sources.json').read_bytes())
    assert source['before'] == before and source['identity']['matched']
    assert source['identity']['task_id'] == 200000025
    assert [click['task_id'] for click in source['tab_inputs']] == [200000790, 200000972]
    assert source['actual_inputs'][-1]['task_id'] == 200000972 and not source['new_battle_start_task']
    assert observation['tab'] == 3 and observation['roster'] == before['roster']
    assert len(observation['frame']) == 64 and observation['frame'] != before['frame']
    return row, observation


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['confirmed', 'wrong_account', 'wrong_device', 'other_run',
                                  'revision_changed', 'other_intent', 'still_on_page_two'])
def test_owner_rechecks_continuation_and_retires_only_the_original_boss_tab(tmp_path, monkeypatch, real_tab, case):
    row, view = real_tab
    pending = row['pending']
    game = TeamPage(view)
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    checks = []
    read_continuation = screen_account.read_formation_continuation

    def continuation(screen, app_root, directory, server, serial):
        assert screen is game and app_root == owner.root and directory == path.parent
        # The live reader verifies the page against the saved, bound tab input.
        # Inject stale/mismatched evidence only after it completed that first check.
        proof = read_continuation(screen, app_root, directory, server, serial)
        assert proof is not None and proof['observed'] == view and proof['operation_id'] == pending['id']
        if case == 'wrong_account':
            proof['binding']['account_id'] += 1
        elif case == 'wrong_device':
            proof['binding']['device'] += '-other'
        elif case == 'other_run':
            proof['run_id'] = 'e' * 32
        elif case == 'revision_changed':
            proof['revision'] -= 1
        elif case == 'other_intent':
            proof['operation_id'] = 'c' * 32
        elif case == 'still_on_page_two':
            game.view = pending['before']
        checks.append(proof)
        return proof

    monkeypatch.setattr(screen_account, 'read_formation_continuation', continuation)
    game.read_account_id = lambda: pytest.fail('leaving the bound team page to open the profile')
    game.restore_after_identity = lambda *args: pytest.fail('navigating away from the verified formation')

    def inspect():
        current = json.loads(path.read_bytes())
        if current['pending'] is None:
            raise BatchStopped('inspected_tab_acknowledgement')
        assert owner.stop.now() < 100

    monkeypatch.setattr(owner, '_checkpoint', inspect)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_bytes())
    assert len(checks) == 1 and game.inputs == []
    if case != 'confirmed':
        assert saved == row
        if case == 'still_on_page_two':
            assert str(stopped.value) == 'screen_pending_readback_unknown'
            assert game.observations[0] == 3 and set(game.observations[1:]) == {2}
        else:
            assert str(stopped.value) in ('screen_checkpoint_binding_changed', 'screen_old_run_resume_unknown')
            assert game.observations == [3]
        return
    assert str(stopped.value) == 'inspected_tab_acknowledgement' and game.observations == [3, 3]
    assert saved['revision'] == 327 and saved['pending'] is None and saved.keys() == row.keys()
    assert saved['completed'] == row['completed'] and not saved['finished']
    assert saved['state']['last_action'] == pending['action'] and saved['state']['last_before'] == pending['before']
    assert saved['state']['last_after'] == view
    assert not saved['state']['battle_started'] and saved['state']['gold'] == row['state']['gold'] == 420


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['battle', 'boss_summary', 'unchanged_team', 'unknown_animation'])
def test_original_boss_start_is_accounted_only_after_a_visible_battle_or_result(tmp_path, monkeypatch, case):
    audit = EVIDENCE.parent / 'formation-r382'
    screens = EVIDENCE.parent / 'boss-start-r382'
    ledger = audit / 'redacted-checkpoint.json'
    if not ledger.is_file():
        pytest.skip('private R382 Boss-start account-redacted checkpoint unavailable')
    raw = ledger.read_bytes()
    assert sha256(raw).hexdigest() == 'e79e434525b43e20fceec193015c5a81919cf612eef48864de4d25488fdaccd0'
    row = json.loads(raw)
    pending = row['pending']
    before, action = pending['before'], pending['action']
    assert row['revision'] == 382 and row['binding'] == BINDING
    assert action['type'] == 'start_battle' and before['scene'] == 'team' and before['tab'] == 3
    assert sorted(before['selected']) == sorted(action['tables'][2]) and list(map(len, action['tables'])) == [5, 5, 5]
    assert row['state']['battle_started'] is False and row['state']['region'] == 3

    if case == 'unchanged_team':
        view = before
    else:
        file = screens / {'battle': 'battle.json', 'boss_summary': 'victory-pending.json', 'unknown_animation': 'ub.json'}[case]
        if not file.is_file():
            pytest.skip(f'private R382 screen-port observation unavailable: {file.name}')
        replay = json.loads(file.read_bytes())
        assert replay['producer'] == 'ScreenGamePort/SavedImages' and replay['native_task_id'] > 0
        assert replay['clicks'] == replay['swipes'] == []
        view = replay['view']
        assert view['scene'] == ('unknown' if case == 'unknown_animation' else case)
        assert len(view['frame']) == 64 and view['frame'] != before['frame']
        if case == 'boss_summary':
            assert 'WIN' in replay['anchors'] and view['can_advance']

    game = TeamPage(view)
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    # A battle, its animation and the boss-team selector expose no editable
    # profile. Use the ordinary account reader with its native menu probe absent.
    game.page = 'unknown'
    monkeypatch.setattr(screen_account, '_install', lambda _: None)
    monkeypatch.setattr(screen_account, '_click', lambda *_: pytest.fail('unexpected navigation during Boss start'))
    game.restore_after_identity = lambda *_: pytest.fail('leaving the pending battle')

    def inspect():
        saved = json.loads(path.read_bytes())
        if saved['pending'] is None:
            raise BatchStopped('inspected_boss_start')
        assert owner.stop.now() < 100

    monkeypatch.setattr(owner, '_checkpoint', inspect)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_bytes())
    assert game.inputs == [] and game.observations
    if case in ('unchanged_team', 'unknown_animation'):
        assert saved == row and str(stopped.value) != 'inspected_boss_start'
        return
    assert str(stopped.value) == 'inspected_boss_start'
    assert saved['revision'] == 383 and saved['pending'] is None and saved['completed'] == row['completed']
    assert saved.keys() == row.keys() and saved['state']['last_action'] == action
    assert saved['state']['last_before'] == before and saved['state']['last_after'] == view
    assert saved['state']['battle_started'] is True and not saved['finished']
    assert not saved['state'].get('last_boss_victory') and not saved['state'].get('final_boss_victory')
    if case == 'boss_summary':
        # The same screenshot gets a different interpretation after the start
        # was durably acknowledged. The next proposed input is a separate action.
        confirmed = json.loads((screens / 'victory.json').read_bytes())
        after = confirmed['view']
        assert confirmed['input_sha256'] == replay['input_sha256'] and after['frame'] == view['frame']
        assert not view.get('boss_victory_verified') and after['boss_victory_verified'] is True
        assert screen_battle.choose(game, after, saved['state'], None) == {
            'type': 'battle_next', 'stage': 'boss_summary'}
        assert game.inputs == [] and not after.get('final_boss_victory')
