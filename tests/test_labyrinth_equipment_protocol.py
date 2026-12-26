"""Account-mode equipment from settings through the real Maa callback and journal.

The character identities in these images are synthetic. No game process, device
or player data is used.
"""
import json
from itertools import count
from types import SimpleNamespace as NS

import cv2
import numpy as np
import pytest
from maa.custom_recognition import CustomRecognition

from pcr_maa import native
from pcr_maa.labyrinth import special_equipment as equipment
from pcr_maa.labyrinth.batch import Batch, BatchStopped, Binding
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.team_execution import MaaTeam
from pcr_maa.preset_execution import Journal
from pcr_maa.replay import SavedImages
from test_labyrinth_equipment_parity import callback, frame, setup_flow


@pytest.mark.parametrize('enabled,size', [(True, (1920, 1080)), (False, (1280, 720))])
def test_protocol_settings_and_owned_native_equipment_round(tmp_path, monkeypatch, enabled, size):
    from pcr_maa.labyrinth import equipment_state
    from test_labyrinth_equipment_reuse import owned_route

    class Members(CustomRecognition):
        def analyze(self, context, argv):
            params = json.loads(argv.custom_recognition_param)
            if (params.get('mode') != 'read' or params.get('roster') != ['1001']
                    or params.get('page') != 'battle' or not params.get('members_only')):
                return None
            return self.AnalyzeResult([0, 0, 1, 1], dict(page='battle', selected=['1001'],
                members=[dict(character_id='1001', trusted=True)], stable=True, boss_tab=None))

    # As in production, Maa scales the device frame to a short side of 720.
    team = frame('team', size=(1280, 720))
    cancel = equipment.ASSETS.parent / 'scene' / 'battle_team_cancel_button.png'
    team[567:640, 857:1037] = cv2.imdecode(np.fromfile(cancel, np.uint8), cv2.IMREAD_COLOR)
    team = cv2.resize(team, size)
    controller = SavedImages([[image] for image in (team, frame(size=size, enabled=False),
        frame('auto', size=size), frame(size=size, enabled=enabled), team)])
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource()
    members = Members()
    assert resource.register_custom_recognition('LabyrinthCharacters', members)
    owner = native.bind(resource, controller)
    settings = Settings.parse(dict(version=1, goals=[dict(guild_id=1, clears=1)],
        strategy=dict(special_equipment_mode='auto_equip', special_equipment_battles=['NORMAL'])))
    journal = Journal(tmp_path / 'journal')
    batch = Batch(settings, NS(), journal, Binding(123, 'offline'))
    route = owned_route(batch)
    sequence = count(2)

    def stamp(**fields):
        return dict(verified=True, frame=next(sequence), binding=batch.binding.payload(), **fields)

    try:
        runtime = equipment.equipment_runtime(owner)
        equipment_state.formation(batch, route, route.nodes[0], 'NORMAL', retry_number=0, fallback=False)
        with journal.locked():
            assert runtime.equip(batch, stamp, 7, 10201, 'NORMAL', ['1001'], page='battle', roster=['1001'])
            # The prior battle result is synthetic. The next formation is
            # read again through the actual callback and SavedImages.
            won = batch.observation(stamp(enter_id=7, block_id=10201, team=['1001'],
                                          battle_finished=True, outcome='won'))
            equipment_state.battle_result(batch, route, route.nodes[0], won)
            equipment_state.formation(batch, route, route.nodes[1], 'NORMAL', retry_number=0, fallback=False)
            previous_captures = controller.frame
            assert not runtime.equip(batch, stamp, 7, 10301, 'NORMAL', ['1001'], page='battle', roster=['1001'])
            assert controller.frame > previous_captures
        rows = [json.loads(row) for row in journal.path.read_text(encoding='utf-8').splitlines()]
        assert [row['state'] for row in rows] == ['in_flight', 'settled'] * 4
        assert [row['equipment_action'] for row in rows[1::2]] == [
            'entry', 'auto', 'auto_confirm', 'equip_confirm' if enabled else 'cancel']
        assert all(row['result']['input_action_verified'] for row in rows[1::2])
        assert not controller.swipes and len(controller.clicks) == 4
        targets = [equipment.RECTS[name] for name in ('battle_team_button', 'auto_button',
            'auto_dialog_confirm_button')]
        targets.append(equipment.RECTS['equip_confirm_enabled'] if enabled else equipment.MAIN_CANCEL)
        for (x, y), target in zip(controller.clicks, targets):
            left, top, width, height = equipment.scaled(target, team)
            assert left <= x < left + width and top <= y < top + height
    finally:
        assert native.wait_job(owner.post_stop(), seconds=10).succeeded


@pytest.mark.parametrize('stage,tap', [
    ('team', 'entry'), ('main', 'auto'), ('auto', 'auto_confirm'),
    ('main', 'equip_confirm'), ('main', 'cancel'),
])
def test_data_connection_overlay_blocks_the_visible_control(stage, tap):
    image = frame(stage, size=(1280, 720))
    assert callback(image, tap, connecting=True) is None
    observed = callback(image, connecting=True).detail
    assert observed['connecting'] and not observed['team_verified'] and observed['stage'] is None


def test_delayed_entry_and_connection_do_not_consume_a_tap_attempt(monkeypatch):
    runtime, _, run, clock, _, _ = setup_flow(monkeypatch)
    original = runtime._run
    calls = count()
    def step(params, *, tap=False):
        if not tap and runtime.stage == 'team' and not runtime.actions and next(calls) == 0:
            clock.now += .2
            return dict(stage=None, team_verified=True, team_stable=True, entry=None), {}
        if runtime.stage == 'auto' and clock.now - runtime.last_action < 2.6:
            assert not tap
            clock.now += .4
            return dict(stage='main', enabled=False), {}
        return original(params, tap=tap)
    runtime._run = step
    assert run() is True
    assert runtime.actions == ['entry', 'auto', 'auto_confirm', 'equip_confirm']


def test_late_main_panel_after_unsent_auto_confirm_retry_gets_fresh_evidence(monkeypatch):
    runtime, batch, run, _, _, _ = setup_flow(monkeypatch, freeze='auto_confirm')
    transaction = batch.transaction
    def race(operation, fields, send):
        if fields.get('equipment_action') == 'auto_confirm' and runtime.actions[-1] == 'auto_confirm':
            runtime.stage = 'second_main'
            try:
                raise native.NativeInputNotSent(dict(input_execution='not_sent'))
            except native.NativeInputNotSent as error:
                raise BatchStopped('native_input_not_sent') from error
        return transaction(operation, fields, send)
    batch.transaction = race
    assert run() is True
    assert runtime.actions == ['entry', 'auto', 'auto_confirm', 'equip_confirm']


@pytest.mark.parametrize('changes,result', [
    ({}, 'confirmed'), (dict(enabled=False), 'unchanged'), (dict(enabled=None), 'skipped'),
    (dict(entry=False), 'skipped'), (dict(freeze='entry'), 'skipped'),
])
def test_only_final_readback_contributes_one_equipment_result_per_team(monkeypatch, changes, result):
    runtime, batch, run, _, _, _ = setup_flow(monkeypatch, kind='BOSS', **changes)
    events = []
    def record(kind, **fields):
        assert runtime.stage == 'team'
        events.append((kind, fields))
    batch.statistics = NS(event=record)
    run(block=30701, tab=2)
    assert run(block=30701, tab=2) is False
    assert events == [('equipment', dict(result=result, block_id=30701, boss_tab=2, team=['1001']))]


def test_shared_resource_never_reuses_an_equipment_round_from_another_batch(monkeypatch):
    runtime, batch, run, _, _, _ = setup_flow(monkeypatch)
    batch.run_id = 'first'
    assert run() and not run()
    batch.run_id = 'second'
    assert run() and not run()
    assert runtime.actions.count('equip_confirm') == 2


@pytest.mark.parametrize('wrong', [
    dict(kind='BOSS', page='battle', boss_tab=1),
    dict(kind='BOSS', page='boss', boss_tab=None),
    dict(kind='BOSS', page='boss', boss_tab=True),
    dict(kind='EX', page='battle', boss_tab=1),
    dict(kind='NORMAL', page='boss', boss_tab=None),
])
def test_invalid_equipment_scope_fails_before_any_capture(monkeypatch, wrong):
    runtime, batch, _, clock, _, _ = setup_flow(monkeypatch)
    with pytest.raises(BatchStopped, match='special_equipment_guard_failed'):
        runtime.equip(batch, lambda **kw: kw, 7, 10201, desired=['1001'], roster=['1001'], **wrong)
    assert clock.now == 100 and not runtime.actions


@pytest.mark.parametrize('kind,num_teams,retry', [
    ('NORMAL', 1, 0), ('NORMAL', 1, 1), ('EX', 1, 0),
    ('BOSS', 1, 0), ('BOSS', 2, 0), ('BOSS', 3, 0),
])
def test_account_challenge_equips_each_nonempty_tab_before_a_single_start(monkeypatch, kind, num_teams, retry):
    from pcr_maa.labyrinth import autoplay, character_recognition, encounters, roles, teams
    from pcr_maa.labyrinth.routes import Node
    from pcr_maa.labyrinth.scene import Scene
    from pcr_maa.labyrinth.timing import Timings
    from test_labyrinth_autoplay import receipt
    from test_labyrinth_team_unfindable113 import Optimizer

    runtime, batch, _, _, _, transactions = setup_flow(monkeypatch, kind=kind, selected=(kind,))
    batch.settings.strategy.boss_mode = 'single'
    batch.timings = Timings()
    batch.observation = lambda value, **kw: value
    events = []
    batch.statistics = NS(event=lambda event, **fields: events.append((event, fields)))
    groups = [[str(1001 + i * 5 + j) for j in range(5)] for i in range(num_teams)]
    slots = groups + [[] for _ in range(3 - num_teams)]
    roster = [unit for group in groups for unit in group]
    boss = kind == 'BOSS'
    tab = [1]
    def read(batch, page, **kwargs):
        assert tuple(kwargs['roster']) == tuple(roster)
        selected = slots[tab[0] - 1]
        return dict(selected=selected, boss_tab=tab[0] if boss else None,
                    members=[dict(trusted=True, character_id=unit) for unit in selected]), receipt()
    def move(self, batch, enter, page, observation, **kwargs):
        tab[0] = kwargs['tab']
        return read(batch, page, roster=roster)[0]
    def dispatch(suffix, params, **kwargs):
        assert suffix == 'StartOnce' and kwargs['input']
        assert runtime.stage == 'team' and runtime.actions.count('equip_confirm') == num_teams
        if boss:
            assert tab[0] == 3 and params['expected_teams'] == slots
        return None, receipt(action=True)
    def plan(*args, **kwargs):
        assert kwargs['requested'] == (3 if num_teams > 1 else 1)
        return teams.Plan(tuple(NS(members=tuple(team)) for team in groups), 1, 'offline')
    monkeypatch.setattr(character_recognition.CharacterNavigation, 'move', move)
    monkeypatch.setattr(roles, 'configured_optimizer', lambda *args: Optimizer(roster))
    monkeypatch.setattr(teams, 'boss_plan', plan)
    monkeypatch.setattr(encounters, 'scan_effective', lambda *args, **kwargs: ())
    monkeypatch.setattr(equipment, 'equipment_runtime', lambda owner: runtime)
    actions = autoplay.MaaRunActions.__new__(autoplay.MaaRunActions)
    block = 30701 if boss else 10201
    actions.batch, actions.tasker, actions.stamp = batch, NS(), lambda **fields: fields
    actions.characters = NS(read=read, run=dispatch)
    actions.runtime = NS(observe=lambda **kwargs: Scene('battle_victory', receipt(), {}))
    actions.combat_kind = kind.lower() + '_challenge'
    actions.owned, actions.role_pending, actions.context_basis = roster, [], {}
    actions.failed_teams, actions.last_failed_team, actions.retry_numbers = {}, {}, {block: retry}
    actions.force_multi_blocks = {block} if num_teams > 1 else set()
    actions._context = lambda *a, **kw: roles.Context(boss=boss)
    route = NS(enter_id=7)
    node = Node(block, 3 if boss else 1, 7 if boss else 2, 1, {'NORMAL':2, 'EX':3, 'BOSS':8}[kind], ())
    actions.prepare_team(route, node, boss=boss)
    assert actions.start_battle(route, node)['outcome'] == 'won'
    assert [fields['team'] for name, fields in events if name == 'equipment'] == groups
    assert [fields['boss_tab'] for name, fields in events if name == 'equipment'] == (
        list(range(1, num_teams + 1)) if boss else [None])
    assert [op for op, _ in transactions] == [
        'special_equipment_entry', 'special_equipment_auto',
        'special_equipment_auto_confirm', 'special_equipment_equip_confirm',
    ] * num_teams + ['battle_start']


@pytest.mark.parametrize('fault', ['equip_confirm', 'cancel', 'wrong_team'])
def test_missing_or_changed_team_after_equipment_blocks_battle(monkeypatch, fault):
    from test_labyrinth_team_unfindable113 import Optimizer
    roster = ['1001']
    runtime, batch, _, _, _, transactions = setup_flow(monkeypatch, enabled=fault != 'cancel', freeze=fault)
    events = []
    batch.statistics = NS(event=lambda kind, **fields: events.append(kind))
    def read(*args, **kwargs):
        return dict(selected=roster, members=[dict(trusted=True, character_id='1001')]), {}
    original = runtime._run
    def profile(params, **kwargs):
        result, receipt = original(params, **kwargs)
        if fault == 'wrong_team' and result and 'equip_confirm' in runtime.actions:
            result.update(team_stable=False, team_verified=False)
        return result, receipt
    runtime._run = profile
    monkeypatch.setattr(equipment, 'equipment_runtime', lambda owner: runtime)
    team = MaaTeam(NS(), lambda **fields: fields, roster=roster, optimizer=Optimizer(roster),
        characters=NS(read=read), combat_kind='NORMAL')
    with pytest.raises(BatchStopped, match='special_equipment_result_unknown'):
        team.prepare(batch, 7, 10201)
    with pytest.raises(BatchStopped, match='team_not_prepared'):
        team.start_once(batch, 7, 10201, None)
    assert not events and not team.prepared and not team.started
    assert len(transactions) == 4 and all(op != 'battle_start' for op, _ in transactions)


def test_boss_replan_does_not_equip_abandoned_teams(monkeypatch):
    from pcr_maa.labyrinth import teams
    from test_labyrinth_team_unfindable113 import setup
    team, characters, _, attempts = setup(monkeypatch, boss=True)
    team.combat_kind = 'BOSS'
    runtime, batch, _, _, _, transactions = setup_flow(monkeypatch, kind='BOSS')
    batch.observation = lambda value, **kw: value
    plans = []
    def plan(optimizer, pool, *args, **kwargs):
        groups = [NS(members=pool[index:index+5]) for index in range(0, len(pool), 5)]
        plans.append(groups)
        return teams.Plan(tuple(groups), 1, 'offline')
    monkeypatch.setattr(teams, 'boss_plan', plan)
    monkeypatch.setattr(equipment, 'equipment_runtime', lambda owner: runtime)
    result = team.prepare_boss(batch, 7, 30701)
    assert len(plans) == 2 and attempts.count(('1003',)) == 1
    assert len(plans[0]) == 3 and len(plans[1]) == 2
    assert characters.tabs[3] == [] and characters.tab == 3
    confirmed = [fields for op, fields in transactions if op == 'special_equipment_equip_confirm']
    assert [fields['boss_tab'] for fields in confirmed] == [1, 2]
    assert [fields['team'] for fields in confirmed] == result['teams']


@pytest.mark.parametrize('fault', ['wrong_role', 'untrusted'])
def test_changed_ordinary_team_stops_before_recording_battle_intent(monkeypatch, fault):
    from test_labyrinth_team_unfindable113 import Optimizer
    runtime, batch, _, _, _, transactions = setup_flow(monkeypatch)
    roster = ['1001']
    def read(*args, **kwargs):
        return dict(selected=roster, members=[dict(trusted=True, character_id='1001')]), {}
    monkeypatch.setattr(equipment, 'equipment_runtime', lambda owner: runtime)
    characters = NS(read=read)
    team = MaaTeam(NS(), lambda **kw: kw, roster=roster, optimizer=Optimizer(roster),
        characters=characters, combat_kind='NORMAL')
    team.prepare(batch, 7, 10201)
    characters.read = lambda *a, **kw: (dict(selected=['1002'] if fault == 'wrong_role' else roster,
        members=[dict(trusted=fault != 'untrusted')]), {})
    with pytest.raises(BatchStopped, match='team_readback_unknown'):
        team.start_once(batch, 7, 10201, None)
    assert all(op != 'battle_start' for op, _ in transactions)


def _boss_entry(tab, *, tap=True, label=None, score=.998, box=(902, 585, 90, 36),
                actual_tab=None, fault=None):
    image = frame('team', size=(1280, 720))
    button = equipment.ASSETS.parent / 'scene' / 'battle_team_cancel_button.png'
    image[567:640, 857:1037] = cv2.imdecode(np.fromfile(button, np.uint8), cv2.IMREAD_COLOR)
    # Only the printed label is mocked. Keep the real adjacent button and equipment icon.
    image[585:621, 902:992] = 250
    if fault == 'dim':
        image //= 2
    elif fault == 'missing_button':
        image[567:640, 857:1037] = 0
    elif fault == 'missing_icon':
        image[572:637, 787:851] = 0
    word = dict(text=label if label is not None else f'队伍{tab-1}', box=list(box), score=score)
    raw = dict(all=[word], filtered=[word], best=word)
    if fault == 'duplicate':
        raw['all'].append(dict(word))
    if fault == 'conflicting_best':
        raw['best'] = dict(word, text='取消')
    calls = []

    def reco(node, actual_image):
        assert actual_image is image
        calls.append(node)
        if node == 'HomeDataConnection':
            return NS(hit=fault == 'connecting')
        if node == equipment.TEAM_GUARD:
            members = [dict(character_id='1001', trusted=fault != 'untrusted')]
            detail = dict(page='boss', selected=['1001'], members=members,
                          stable=fault != 'unstable', boss_tab=actual_tab or tab)
            return NS(hit=True, raw_detail=dict(best=dict(detail=detail)))
        if node == 'LabySpecialEquipmentTeamCancel':
            # On tab 2 the original cancel template misses. On tab 3 its border
            # alone can score just above .70, even with the wrong text.
            return NS(hit=tab == 3, box=[857, 567, 180, 73] if tab == 3 else None)
        assert node == 'LabySpecialEquipmentPreviousTeam'
        if fault == 'missing_receipt':
            return None
        return NS(hit=True, raw_detail=raw, reco_id=0 if fault == 'no_id' else 44, algorithm='OCR')

    params = dict(mode='tap' if tap else 'read', tap='entry', page='boss',
                  boss_tab=tab, expected_selected=['1001'])
    result = equipment.EquipmentRecognition().analyze(NS(tasker=NS(stopping=False), run_recognition=reco),
        NS(image=image, custom_recognition_param=json.dumps(params)))
    return result, calls


@pytest.mark.parametrize('tab', [2, 3])
def test_boss_entry_checks_previous_team_button_on_read_and_again_on_tap(tab):
    result, calls = _boss_entry(tab, tap=False)
    assert result and result.detail['entry'] == [787, 572, 64, 65]
    assert calls.count('LabySpecialEquipmentPreviousTeam') == 1
    result, calls = _boss_entry(tab)
    assert result and list(result.box) == [787, 572, 64, 65]
    assert calls.count('LabySpecialEquipmentPreviousTeam') == 1
    assert _boss_entry(tab, label=f'队伍{tab}')[0] is None


@pytest.mark.parametrize('change', [
    dict(label='取消'), dict(label='队伍3'), dict(label='1'), dict(label='队伍1 '),
    dict(score=.89), dict(score=float('nan')), dict(box=(900, 585, 90, 36)),
    dict(actual_tab=1), dict(fault='missing_receipt'), dict(fault='duplicate'),
    dict(fault='conflicting_best'), dict(fault='no_id'), dict(fault='dim'),
    dict(fault='missing_button'), dict(fault='missing_icon'), dict(fault='untrusted'),
    dict(fault='unstable'), dict(fault='connecting'),
])
def test_boss_second_tab_does_not_tap_without_current_page_and_exact_previous_button(change):
    assert _boss_entry(2, **change)[0] is None


def test_second_and_third_tab_label_does_not_replace_a_missing_first_tab_cancel_button():
    result, calls = _boss_entry(1, label='队伍1')
    assert result is None
    assert 'LabySpecialEquipmentPreviousTeam' not in calls
