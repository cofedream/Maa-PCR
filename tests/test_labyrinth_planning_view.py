"""Plan once from a verified receipt and still submit every input through its fresh guard."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_map, screen_run
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.scene import Scene, perform_scene_action
from pcr_maa.labyrinth.screen_port import ScreenGamePort, _handler
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from pcr_maa.labyrinth.timing import Timings
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_joined_resume import arrival, checkpoint
from test_labyrinth_second_battle_resume import second_battle


class PlanningPort(ScreenGamePort):
    """Keep the production chooser/dispatcher and replace the Maa task boundary."""
    def __init__(self, monkeypatch, settings, views, *, changed=False):
        self.settings, self.views = settings, views
        self.stop = lambda: False
        self.reads, self.guards, self.clicks, self.plans = [], [], [], []
        self.progress, self._latest, self._issued = {}, None, None
        self._observations_since_history_trim = 0
        self.last_game_view = None
        pipeline = {}

        def install(nodes):
            pipeline.update(nodes)
            return True

        resource = SimpleNamespace(override_pipeline=install, get_node_data=lambda _: {
            'recognition': 'OCR', 'expected': ['挑战'], 'action': 'DoNothing'})
        self.tasker = SimpleNamespace(stopping=False, resource=resource)
        self.runtime = SimpleNamespace(
            timings=Timings(), perform=lambda scene, action: perform_scene_action(self.tasker, scene, action))
        reader = SimpleNamespace(expected=None)
        monkeypatch.setattr(screen_map, '_reader', lambda port: reader)

        def native_guard(tasker, name, *, reset_hits, require_input=False):
            assert tasker is self.tasker and reset_hits == (name,)
            self.guards.append(name)
            # A new native guard sees the current page, independently of the planner's receipt.
            if name == screen_map._MOVE:
                assert require_input
                original, target = reader.expected
                fresh = deepcopy(self.last_game_view['map'])
                if changed:
                    fresh['edges'] = []
                safe = screen_map._corresponding_target(original, target, fresh) is not None
            else:
                assert name == 'LabySceneActionOnce'
                assert require_input and pipeline[name]['max_hit'] == 1
                assert pipeline[name]['all_of'] == [
                    'LabyNormalChallengeButton', 'LabyScreenChallengeMapButton', 'LabyScreenChallengePage']
                assert resource.get_node_data('LabyNormalChallengeButton')['recognition'] == 'OCR'
                assert pipeline[name]['box_index'] == 0
                guard = pipeline['LabyScreenChallengePage']['custom_recognition_param']
                assert guard['kind'] == 'normal_challenge' and guard['control_logical'] == 'BATTLE_CHALLENGE_BUTTON'
                fresh_scene = 'map' if changed else self.last_game_view['scene']
                safe = fresh_scene == guard['kind'] and self.last_game_view['can_challenge']
            if not safe:
                raise BatchStopped('native_guard_rejected')
            self.clicks.append(name)
            raise BatchStopped('inspected_input')

        monkeypatch.setattr(screen_map.native, 'run', native_guard)

    def _prepare(self, name):
        return _handler(name)

    def observe(self):
        page = deepcopy(self.views[min(len(self.reads), len(self.views) - 1)])
        self.reads.append(page['frame'])
        control = dict(anchor='BATTLE_CHALLENGE_BUTTON', box=[900, 550, 100, 52], score=.99)
        self.last_scene = Scene(page['scene'], {}, {'controls': {'BATTLE_CHALLENGE_BUTTON': control}})
        self.last_game_view = deepcopy(page)
        self._latest = deepcopy(page)
        return page

    def choose_action(self, view, saved, decision):
        if view['scene'] in ('shop', 'joined'):
            action = view['candidate_actions'][0]
        else:
            action = super().choose_action(view, saved, decision)
        self.plans.append((view['frame'], action))
        return action

    def dispatch(self, action, view):
        if action['type'] in ('move', 'enter_challenge'):
            return super().dispatch(action, view)
        assert view == self._latest
        self.clicks.append(action['type'])
        raise BatchStopped('inspected_input')


def run_case(root, monkeypatch, row, views, *, baseline=False, changed=False):
    root.mkdir()
    path = root / 'current.json'
    path.write_text(json.dumps(row), encoding='utf-8')
    settings = Settings.parse(row['settings'])
    store = ScreenRunStore(root, BINDING, row['settings'])
    now, archive = [0.0], []
    with monkeypatch.context() as patch:
        if baseline:
            patch.setattr(screen_run, '_planning_view', lambda *args, **kwargs: None)
        port = PlanningPort(patch, settings, views, changed=changed)
        with pytest.raises(BatchStopped) as stop:
            screen_run.run_screen_batch(port, None, store, settings, account_id=UID, current_binding=BINDING,
                checkpoint=lambda: None, clock=lambda: now[0], sleep=lambda dt: now.__setitem__(0, now[0] + dt),
                observe_frame=lambda page: archive.append(page['frame']))
    assert archive == port.reads  # Reusing a frame cannot create a second observation in feedback.
    return port, json.loads(path.read_text(encoding='utf-8')), str(stop.value)


def challenge():
    row = checkpoint()
    row['pending'].update(action={'type': 'confirm_move', 'kind': 'normal'},
        before={'scene': 'move_confirmation', 'handler': 'map', 'frame': '9' * 64,
                'node_kind': 'normal', 'move_target_verified': True})
    return row, [dict(scene='normal_challenge', handler='battle', frame=k * 64,
                      can_challenge=True, quest_id=1100101) for k in 'ab']


@pytest.mark.parametrize('stage', ['challenge', 'landed'])
@pytest.mark.parametrize('changed', [False, True])
def test_cached_plan_uses_the_same_next_action_and_fresh_input_guard(tmp_path, monkeypatch, stage, changed):
    row, views = (challenge() if stage == 'challenge' else
                  (checkpoint(), [arrival(), arrival()]))
    if stage == 'landed':
        views[1]['frame'] = views[1]['map']['frame_sha256'] = 'f' * 64
        views[1]['map_read_id'] += 1
    old, old_store, old_status = run_case(tmp_path / 'old', monkeypatch, row, views, baseline=True, changed=changed)
    new, new_store, status = run_case(tmp_path / 'new', monkeypatch, row, views, changed=changed)
    assert new.reads == old.reads[:1] and len(old.reads) == 2
    assert status == old_status == ('native_guard_rejected' if changed else 'inspected_input')
    assert old_store['pending']['action'] == new_store['pending']['action']
    assert old.plans[-1][1] == new.plans[-1][1] == new_store['pending']['action']
    assert new.plans[-1][0] == new_store['pending']['before']['frame'] == new.reads[-1]
    assert len(old.guards) == len(new.guards) == 1 and old.clicks == new.clicks
    assert len(new.clicks) == (0 if changed else 1)


def test_inventory_proposal_on_the_recent_map_reobserves_before_opening(tmp_path, monkeypatch):
    row, first = checkpoint(), arrival()
    # An explicit reward verification requires an inventory read for this route.
    row['state']['verify_joined_inventory'] = True
    row['state']['owned_relic_ids'] = []
    second = deepcopy(first)
    second['frame'] = second['map']['frame_sha256'] = 'e' * 64
    second['map_read_id'] += 1
    port, saved, status = run_case(tmp_path / 'bag', monkeypatch, row, [first, second])
    assert status == 'inspected_input' and port.reads == [first['frame'], second['frame']]
    assert port.clicks == ['inventory_relics_open'] and saved['pending']['before']['frame'] == second['frame']


def test_an_unchanged_challenge_after_the_click_cannot_rearm_the_button(tmp_path, monkeypatch):
    row, pages = challenge()
    row['pending'].update(action=dict(type='enter_challenge', challenge_kind='normal_challenge', quest_id=1100101),
                          before=pages[0])
    port, saved, reason = run_case(tmp_path / 'unchanged', monkeypatch, row, pages)
    assert reason == 'screen_pending_readback_unknown' and saved == row
    assert not port.plans and not port.guards and not port.clicks


def test_virtual_map_readback_from_inventory_cannot_become_a_planning_frame(monkeypatch):
    row, observed = checkpoint(), arrival()
    port = PlanningPort(monkeypatch, Settings.parse(row['settings']), [observed])
    real = port.observe()
    assert screen_run._planning_view(port, real, landed=True) == real
    assert screen_run._planning_view(port, dict(real, owned_unit_ids=row['state']['owned_unit_ids']), landed=True) is None


def test_verified_move_prompt_goes_straight_to_the_guarded_confirmation(tmp_path, monkeypatch):
    row = checkpoint()
    origin = row['state'].pop('move_target')['map']
    before = dict(scene='map', handler='map', frame=origin['frame_sha256'], map=origin)
    row['pending'].update(action=dict(type='move', target=1, kind='normal'), before=before)
    pages = [dict(scene='move_confirmation', handler='map', frame=k * 64, node_kind='normal',
                  move_target_verified=True) for k in 'ab']
    port, store, outcome = run_case(tmp_path / 'move', monkeypatch, row, pages)
    assert outcome == 'inspected_input' and port.clicks == ['confirm_move']
    assert port.reads == [pages[0]['frame']] and store['pending']['before'] == pages[0]


@pytest.mark.parametrize('complete,missing,expected_reads', [(True, True, 1), (False, True, 2), (True, False, 2)])
def test_only_formation_edits_plan_from_a_settled_complete_team(tmp_path, monkeypatch, complete, missing, expected_reads):
    row = checkpoint()
    roles = sorted(str(uid // 100) for uid in row['state']['owned_unit_ids'])
    target = roles[:2] if missing else roles[:1]
    before = dict(scene='team', handler='battle', frame='1' * 64, team_mode='battle', page='battle',
                  roster=roles, roster_complete=complete, tab=None, list_filter='ALL', selected=[], visible=roles)
    action = dict(type='formation_toggle', step=1, tables=[target], role=roles[0], adding=True,
                  page='battle', roster=roles)
    row['state']['battle_started'] = False
    row['pending'].update(action=action, before=before)
    pages = [dict(before, frame=k * 64, selected=roles[:1]) for k in 'ab']
    port, store, outcome = run_case(tmp_path / 'edit', monkeypatch, row, pages)
    assert outcome == 'inspected_input'
    assert len(port.reads) == expected_reads
    assert port.clicks == ['formation_toggle' if missing else 'start_battle']
    assert store['pending']['before']['frame'] == port.reads[-1]


def test_team_edit_still_reads_and_rejects_a_changed_tab_before_input(monkeypatch):
    from pcr_maa.labyrinth import screen_formation
    before = dict(scene='team', handler='battle', frame='1' * 64, page='boss', roster_complete=True,
                  tab=1, roster=['1015'], selected=[], list_filter='ALL')
    port = PlanningPort(monkeypatch, Settings.parse(checkpoint()['settings']), [before])
    seen = port.observe()
    assert screen_run._planning_view(port, seen, settled='formation_tab') is seen
    assert screen_run._planning_view(port, seen, settled='formation_scroll') is None
    assert screen_run._planning_view(port, seen, settled='formation_filter') is None
    monkeypatch.setattr(screen_formation, '_read', lambda *args: dict(seen, tab=2))
    with pytest.raises(BatchStopped, match='screen_team_changed_before_input'):
        screen_formation.dispatch(port, dict(page='boss', roster=['1015'], type='formation_tab'), seen)
    assert not port.clicks


@pytest.mark.parametrize('scene', ['shop', 'joined'])
def test_popups_and_shop_do_not_supply_cached_action_authority(tmp_path, monkeypatch, scene):
    row = checkpoint()
    if scene == 'shop':
        original = deepcopy(row['state']['move_target']['map'])
        original['nodes'][1]['kind'] = 'shop'
        before = dict(scene='map', handler='map', map=original, frame=original['frame_sha256'])
        row['pending'].update(action=dict(type='move', kind='shop', target=1), before=before)
        page = dict(scene='shop', handler='shop', shop_state='shop', candidate_actions=[dict(type='shop_exit')])
    else:
        page = deepcopy(row['pending']['before'])
        row['pending'].update(action=row['state']['last_action'], before=row['state']['last_before'])
    pages = [dict(page, frame=k * 64) for k in 'cd']
    port, saved, status = run_case(tmp_path / 'popup', monkeypatch, row, pages)
    assert status == 'inspected_input' and port.reads == [p['frame'] for p in pages]
    assert saved['pending']['before']['frame'] == pages[-1]['frame']
    assert port.clicks == [page['candidate_actions'][0]['type']]


@pytest.mark.private_replay
@pytest.mark.parametrize('repeat', [False, True])
def test_actual_second_battle_needs_two_independent_readbacks_before_the_next_move(
        tmp_path, monkeypatch, second_battle, repeat):
    row, _, views = second_battle
    if repeat:
        views = [views[0]]
    port, saved, status = run_case(tmp_path / 'battle', monkeypatch, row, views)
    if repeat:
        assert status == 'screen_pending_readback_unknown' and saved == row
        assert not port.guards and not port.plans and not port.clicks
    else:
        receipt = saved['state']['joined_receipt']
        assert receipt['landing']['arrival_reads'] == [v['map_read_id'] for v in views[:2]]
        assert port.reads == [v['frame'] for v in views[:2]] and receipt['map_frame'] == port.reads[-1]
        assert status == 'inspected_input' and len(port.clicks) == 1 and saved['pending']['action']['type'] == 'move'
