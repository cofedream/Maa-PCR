"""A failed formation preflight can retire only an intent that never reached input."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_formation as formation
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.screen_run import run_screen_batch
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_guild_browse_recovery import BINDING, UID


ROSTER = ['1001', '1002']
BASE = dict(scene='team', handler='battle', page='boss', team_mode='boss', tab=3,
            selected=['1001'], list_filter='ALL', roster=ROSTER, roster_complete=True,
            visible=ROSTER, scroll_position=.92, scrollable=True,
            list_signature='a' * 64, frame='b' * 64)
NO_CARDS = dict(BASE, visible=[], list_signature='c' * 64, frame='d' * 64)


class TeamReplay:
    def __init__(self, store, scenario):
        self.store = store
        self.scenario = scenario
        self.observations = []
        self.plans = []
        self.inputs = []
        self.characters = SimpleNamespace(run=self.run)

    def set_progress(self, progress):
        self.progress = progress

    def observe(self):
        index = len(self.observations)
        if index == 1 or index > 1 and self.scenario == 'persistent_missing':
            result = deepcopy(NO_CARDS)
        elif index >= 2:
            result = dict(deepcopy(BASE), list_signature='e' * 64, frame='f' * 64)
        else:
            result = deepcopy(BASE)
        self.observations.append(result['frame'])
        return result

    def choose_action(self, observed, progress, decision):
        action = formation.choose(self, observed, progress, decision)
        if action is not None:
            self.plans.append(action)
        return action

    def dispatch(self, action, before):
        return formation.dispatch(self, action, before)

    def guard(self, page):
        if self.scenario == 'uncertain_read':
            raise BatchStopped('team_readback_unknown')
        if self.scenario == 'changed_selection':
            return dict(NO_CARDS, selected=['1002'])
        if self.scenario == 'same_signature':
            return dict(NO_CARDS, list_signature=BASE['list_signature'])
        if self.scenario == 'native_uncertainty' or len(self.plans) > 1:
            return deepcopy(BASE)
        return deepcopy(NO_CARDS)

    def run(self, suffix, params, *, input):
        assert suffix == 'ToggleOnce' and input and params['role_id'] == '1002'
        self.inputs.append(self.store.pending['id'])
        raise BatchStopped('simulated_input')


@pytest.mark.parametrize('scenario', ['temporary_missing', 'persistent_missing', 'changed_selection',
                                      'same_signature', 'uncertain_read', 'native_uncertainty', 'wrong_binding'])
def test_live_guard_retires_only_the_coherent_no_input_toggle(tmp_path, monkeypatch, scenario):
    settings = Settings((Goal(3, 1),))
    store = ScreenRunStore(tmp_path, BINDING, settings.payload())
    previous = dict(type='formation_tab', page='boss', roster=ROSTER, step=5,
                    tables=[[], [], ROSTER], target_tab=3)
    store.update(dict(last_action=previous, actual_guild_id=3, gold=760))
    game = TeamReplay(store, scenario)
    monkeypatch.setattr(formation, '_read', TeamReplay.guard)
    current = dict(BINDING, device='other-device') if scenario == 'wrong_binding' else BINDING
    now = [0.0]

    def pause(seconds):
        now[0] += max(seconds, 6)
        assert now[0] < 65

    with pytest.raises(BatchStopped) as stopped:
        run_screen_batch(game, None, store, settings, account_id=UID, current_binding=current,
                         checkpoint=lambda: None, clock=lambda: now[0], sleep=pause)
    row = json.loads(store.path.read_bytes())
    assert row['state']['last_action'] == previous and row['state']['gold'] == 760
    journal = row.get('guard_miss_receipts', {})
    if scenario in ('temporary_missing', 'persistent_missing'):
        assert len(journal) == 1
        rejected_id, rejected = next(iter(journal.items()))
        assert rejected['original']['action']['type'] == 'formation_toggle'
        assert rejected['original']['before']['visible'] == ROSTER
        assert rejected['evidence']['reason'] == 'formation_role_not_visible_before_input'
        assert rejected['evidence']['preflight']['visible'] == []
        if scenario == 'temporary_missing':
            assert str(stopped.value) == 'simulated_input'
            assert game.observations == [BASE['frame'], NO_CARDS['frame'], 'f' * 64]
            assert game.inputs == [row['pending']['id']] and row['pending']['id'] != rejected_id
            assert row['pending']['before']['frame'] == 'f' * 64
        else:
            assert str(stopped.value) == 'screen_observation_unknown'
            assert now[0] >= 35 and row['pending'] is None and not game.inputs and len(game.plans) == 1
    else:
        assert not journal and row['pending']['before']['frame'] == BASE['frame']
        assert game.inputs == ([row['pending']['id']] if scenario == 'native_uncertainty' else [])
