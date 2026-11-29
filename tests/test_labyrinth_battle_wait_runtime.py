"""A confirmed fight survives a long full-screen skill, even if the battle HUD disappears."""
import pytest

from pcr_maa.labyrinth import screen_battle
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.screen_run import run_screen_batch
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore


class BattleFrames:
    def __init__(self, scenario):
        self.scenario = scenario
        self.elapsed = 0
        self.reads = 0
        self.inputs = []

    def set_progress(self, value):
        self.progress = value

    def observe(self):
        self.reads += 1
        frame = f'{self.reads:064x}'
        if self.scenario == 'victory' and self.elapsed >= 50:
            return dict(scene='battle_victory', handler='battle', frame=frame,
                        can_advance=True, battle_result_stage='win')
        if self.scenario == 'menu':
            return dict(scene='shop', handler='shop', frame=frame)
        if self.scenario == 'intermittent_hud' and int(self.elapsed / 12) % 2:
            return dict(scene='battle', handler='battle', frame=frame)
        return dict(scene='unknown', frame=frame)

    def sleep(self, seconds):
        self.elapsed += seconds
        assert self.elapsed < 310, 'visual changes kept extending the same fight'

    def choose_action(self, view, progress, decision):
        if view.get('handler') == 'battle':
            return screen_battle.choose(self, view, progress, decision)
        return None

    def dispatch(self, action, view):
        self.inputs.append((action, view['scene']))
        raise BatchStopped('inspect_victory_input')


@pytest.mark.parametrize('scenario', ['victory', 'unknown', 'intermittent_hud', 'menu', 'cancel'])
def test_wait_after_the_game_acknowledges_the_battle_start(tmp_path, scenario):
    settings = Settings((Goal(5, 1),), difficulty=3, reroll=False)
    binding = dict(server='cn-bilibili', device='test-device', account_id=123456789)
    store = ScreenRunStore(tmp_path, binding, settings.payload())
    squad = ['1001', '1002', '1003', '1004', '1005']
    move = dict(kind='ex', target=2,
                map=dict(current=1, region=4, nodes=[
                    dict(id=1, kind=None, box=[215, 362, 149, 166]),
                    dict(id=2, kind='ex', box=[566, 85, 149, 167])]),
                encounter=dict(kind='ex', scene='ex_challenge', frame='c' * 64))
    start = dict(type='start_battle', page='battle', tables=[squad], roster=squad)
    store.update(dict(actual_guild_id=5, entry_tickets=43, region=4, total_areas=5,
                      challenge_kind='ex_challenge', challenge_region=4, challenge_total_areas=5, move_target=move,
                      battle_started=True, last_action=start,
                      last_before=dict(scene='team', handler='battle', team_mode='battle', page='battle',
                                       selected=squad, frame='a' * 64),
                      last_after=dict(scene='battle', handler='battle', frame='b' * 64)))
    assert store.pending is None
    port = BattleFrames(scenario)

    def checkpoint():
        if scenario == 'cancel' and port.elapsed >= 42:
            raise BatchStopped('player_stopped')

    with pytest.raises(BatchStopped) as stopped:
        run_screen_batch(port, None, store, settings, account_id=binding['account_id'], current_binding=binding,
                         checkpoint=checkpoint, clock=lambda: port.elapsed, sleep=port.sleep)

    assert store.state['last_action'] == start and store.state['battle_started'] is True
    if scenario == 'victory':
        assert str(stopped.value) == 'inspect_victory_input'
        assert 50 <= port.elapsed < 51
        assert port.inputs == [(dict(type='battle_next', stage='win'), 'battle_victory')]
        assert store.pending['action'] == port.inputs[0][0]
        return
    assert not port.inputs and store.pending is None
    if scenario == 'cancel':
        assert str(stopped.value) == 'player_stopped' and 42 <= port.elapsed < 42.5
        return
    assert str(stopped.value) == 'screen_observation_unknown'
    deadline = 35 if scenario == 'menu' else 300
    assert deadline <= port.elapsed < deadline + .5
