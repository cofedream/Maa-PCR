from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_battle as battle
from pcr_maa.labyrinth.batch import BatchStopped


def observe(kind, *, controls=(), anchors=(), progress=None, **payload):
    calls = []
    scene = SimpleNamespace(kind=kind, payload={
        'controls': dict.fromkeys(controls, {}), 'anchors': dict.fromkeys(anchors, {}), **payload,
    })
    runtime = SimpleNamespace(perform=lambda source, operation: calls.append((source.kind, operation)))
    port = SimpleNamespace(progress=progress or {}, last_scene=scene, runtime=runtime)
    return port, battle.observe(port, scene), calls


@pytest.mark.parametrize('kind,mode', [
    ('normal_challenge', 'battle'), ('ex_challenge', 'battle'), ('boss_challenge', 'boss'),
])
def test_challenge_requires_recognized_button_and_matching_team(kind, mode, monkeypatch):
    port, before, calls = observe(kind, controls=['BATTLE_CHALLENGE_BUTTON'])
    monkeypatch.setattr(battle, '_enter_normal_challenge',
                        lambda owner, page: calls.append((page.kind, 'challenge')))
    action = battle.choose(port, before, port.progress, None)
    battle.dispatch(port, action, before)
    assert calls == [(kind, 'challenge')]
    assert battle.reconcile(action, before, {'scene': 'team', 'team_mode': mode})
    for after in ({'scene': 'team'}, {'scene': 'team', 'team_mode': 'unreadable'}, before):
        assert not battle.reconcile(action, before, after)
    port.last_scene = SimpleNamespace(kind='map')
    with pytest.raises(BatchStopped, match='screen_battle_action_changed'):
        battle.dispatch(port, action, before)
    assert calls == [(kind, 'challenge')]
    port, before, _ = observe(kind)
    assert battle.choose(port, before, port.progress, None) is None


@pytest.mark.parametrize('outcome', ['clicked', 'recognition_miss', 'input_started', 'other_entry'])
def test_normal_challenge_uses_current_text_bounds_and_paired_native_proof(monkeypatch, outcome):
    from pcr_maa import native

    port, before, _ = observe('normal_challenge', controls=['BATTLE_CHALLENGE_BUTTON'])
    nodes, runs = {}, []
    def install(pipeline):
        nodes.update(pipeline)
        return True

    port.tasker = SimpleNamespace(resource=SimpleNamespace(override_pipeline=install))
    port.runtime.timings = SimpleNamespace(measure=lambda _: nullcontext())
    entry = 'LabySceneActionOnce'
    proof = dict(source='native_task_events', complete=True, task_id=12, started=True, finished=True,
                 recognition_failed=True, action_started=outcome == 'input_started', non_input_actions=[],
                 entry=entry if outcome != 'other_entry' else 'OtherAction')
    actions = ([dict(name=entry, completed=True, action=dict(name=entry, success=True))]
               if outcome == 'clicked' else [])
    receipt = dict(native_ok=outcome == 'clicked', tasker_inited=True, task_id=12,
                   native_evidence=proof, nodes=actions)

    def run(owner, name, *, reset_hits, require_input):
        assert owner is port.tasker and reset_hits == (entry,) and require_input
        runs.append(name)
        return native.require_native_input(receipt, (name,), proof_entry=name)

    monkeypatch.setattr(native, 'run', run)
    action = battle.choose(port, before, port.progress, None)
    if outcome == 'clicked':
        assert battle.dispatch(port, action, before) is receipt
    elif outcome == 'recognition_miss':
        with pytest.raises(native.NativeInputNotSent) as rejected:
            battle.dispatch(port, action, before)
        assert rejected.value.receipt is receipt and receipt['input_execution'] == 'not_sent'
    else:
        with pytest.raises(RuntimeError, match='outcome unknown'):
            battle.dispatch(port, action, before)
        assert 'input_execution' not in receipt
    assert runs == [entry]
    node = nodes[entry]
    assert node['all_of'][node['box_index']] == 'LabyNormalChallengeButton'
    assert node['action'] == 'Click' and node['max_hit'] == 1
    assert all(nodes[key]['action'] == 'DoNothing' for key in node['all_of'][1:])
    assert nodes['LabyScreenChallengePage']['custom_recognition_param']['kind'] == 'normal_challenge'


def test_unowned_or_ongoing_battle_waits_without_input():
    for kind in ('battle', 'battle_defeat', 'battle_victory', 'boss_summary'):
        port, before, calls = observe(kind, controls=['next'])
        assert battle.choose(port, before, port.progress, None) is None
        assert not calls
    port, before, _ = observe('battle', progress={'battle_started': True})
    assert battle.choose(port, before, port.progress, None) is None


def test_ex_identity_is_bound_to_the_challenge_that_displayed_the_enemy(monkeypatch):
    from pcr_maa.labyrinth import screen_quest
    seen = []

    def read_quest(port, scene, region):
        seen.append((scene.kind, region))
        return 770312201

    monkeypatch.setattr(screen_quest, 'observe_quest_id', read_quest)
    port, _, _ = observe('ex_challenge', controls=['BATTLE_CHALLENGE_BUTTON'],
                         progress={'region': 3, 'actual_difficulty': 5})
    assert not seen
    port.decision_enabled = True
    port._single_ex_quests = {(3, '幽灵领主'): {770312201}}
    before = battle.observe(port, port.last_scene)
    assert seen == [('ex_challenge', 3)]
    action = battle.choose(port, before, port.progress, None)
    assert action['quest_id'] == before['quest_id'] == 770312201
    assert (action['encounter_id'], action['target_count']) == ('ghost_lord', 1)
    assert battle.reconcile(action, before, {'scene': 'team', 'team_mode': 'battle'})
    assert not battle.reconcile(dict(action, quest_id=770312202), before, {'scene': 'team', 'team_mode': 'battle'})
    assert not battle.reconcile(dict(action, target_count=5), before, {'scene': 'team', 'team_mode': 'battle'})
    port.progress['actual_difficulty'] = 4
    assert 'quest_id' not in battle.observe(port, port.last_scene)
    assert len(seen) == 1


def test_victory_next_requires_new_stage_on_same_page():
    progress = {'battle_started': True}
    port, win, calls = observe('battle_victory', controls=['next'], anchors=['WIN'], progress=progress)
    action = battle.choose(port, win, progress, None)
    battle.dispatch(port, action, win)
    assert calls == [('battle_victory', 'settlement_next')]
    assert not battle.reconcile(action, win, win)
    _, items, _ = observe('battle_victory', controls=['next'], anchors=['BATTLE_RESULT_REWARD_BANNER'])
    assert battle.reconcile(action, win, items)
    assert not battle.reconcile({'type': 'battle_next', 'stage': 'items'}, items, win)
    assert battle.reconcile(action, win, {'scene': 'item_reward'})
    assert not battle.reconcile(action, win, {'scene': 'labyrinth_home'})


def test_revival_only_advances_verified_result_to_its_rewards():
    progress = {'battle_started': True}
    port, before, calls = observe('battle_defeat', controls=['REVIVE_NEXT'], progress=progress,
                                  battle_failure_layout='two_button')
    action = battle.choose(port, before, progress, None)
    battle.dispatch(port, action, before)
    assert calls == [('battle_defeat', 'advance_revived_battle')]
    assert battle.reconcile(action, before, {'scene': 'item_reward'})
    assert not battle.reconcile(action, before, {'scene': 'map'})
    for layout, controls in (('two_button', ['RETRY']), ('ordinary', ['REVIVE_NEXT'])):
        port, before, calls = observe('battle_defeat', controls=controls, progress=progress,
                                      battle_failure_layout=layout)
        with pytest.raises(BatchStopped, match='screen_battle_defeated'):
            battle.choose(port, before, progress, None)
        assert not calls


@pytest.mark.parametrize('challenge,area,total,started,win,expected', [
    ('boss_challenge', 3, 3, True, True, True), ('boss_challenge', 5, 5, True, True, True),
    ('boss_challenge', 3, 5, True, True, False), ('normal_challenge', 3, 3, True, True, False),
    ('boss_challenge', 3, 3, False, True, False), ('boss_challenge', 3, 3, True, False, False),
    ('boss_challenge', None, None, True, True, False),
])
def test_final_boss_needs_known_area_owned_challenge_and_win(challenge, area, total, started, win, expected):
    progress = {'challenge_kind': challenge, 'challenge_region': area, 'challenge_total_areas': total,
                'battle_started': started}
    _, observed, _ = observe('battle_victory', progress=progress,
                             anchors=['WIN'] if win else ['BATTLE_RESULT_REWARD_BANNER'])
    assert observed.get('final_boss_victory', False) is expected
    assert observed.get('boss_victory_verified', False) is (challenge == 'boss_challenge' and started and win)


def test_missing_boss_title_requires_owned_start_and_native_button():
    from pcr_maa.labyrinth.scene import Scene

    key = 'BATTLE_RESULT_BOSS_SUMMARY_NEXT_BUTTON'
    button = dict(anchor=key, box=[900, 610, 120, 50], score=.94)
    scene = Scene('unknown', {}, dict(source='maa', same_frame=True, clear_verified=False,
                                      anchors={key: button}, controls={'next': button}))
    progress = dict(challenge_region=3, challenge_total_areas=3, challenge_kind='boss_challenge',
                    last_action={'type': 'start_battle'}, battle_started=True)
    calls = []
    port = SimpleNamespace(progress=progress, last_scene=scene,
                           tasker=SimpleNamespace(controller=SimpleNamespace(cached_image=None)),
                           runtime=SimpleNamespace(perform=lambda s, op: calls.append((s.kind, op))))
    before = battle.observe(port, scene)
    assert before['scene'] == 'boss_summary' and before['final_boss_victory']
    action = battle.choose(port, before, progress, None)
    battle.dispatch(port, action, before)
    assert calls == [('boss_summary', 'settlement_next')]
    port.progress = dict(progress, last_action={'type': 'close_reward'})
    assert battle.observe(port, scene) is None
    port.progress = dict(progress, challenge_kind='normal_challenge')
    assert battle.observe(port, scene) is None
    port.progress = dict(progress, last_action={}, battle_started=False, pending_action={'type': 'start_battle'})
    pending = battle.observe(port, scene)
    assert pending['scene'] == 'boss_summary' and 'final_boss_victory' not in pending


def test_native_normal_challenge_click_then_same_intent_guard_on_team_frame(tmp_path, monkeypatch):
    """Recheck a reused normal-challenge observation against the actual click frame."""
    from hashlib import sha256
    from pathlib import Path
    from pcr_maa import native
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    root = Path(__file__).resolve().parents[1]
    old = Path('.runtime/limingjie-integration-20261003/candidate-r28-source/.runtime/labyrinth-work/'
               'runs/2d46ab5973cf40939df7243cfc63bf8e/acceptance-ending/screen.png')
    normal = next((base / old for base in (root, Path.home() / 'Projects/pcr-agent-maa')
                   if (base / old).is_file()), None)
    team = root / ('.runtime/clan-nov28/integration/lab/app/.runtime/labyrinth-work/runs/'
                   'db8c7dc68b664ddea558edfc54ac20ea/screen-frames/05-team-49215bf4d9e4.png')
    if normal is None or not team.is_file():
        pytest.skip('private October normal challenge and November guild 5 team frames required')
    assert sha256(normal.read_bytes()).hexdigest() == 'e9e6020fadba3047643c347fdbb19c7b0b04d30064b4945ef750860629f1f7ea'
    assert sha256(team.read_bytes()).hexdigest() == '992dfbaeb8ab78b89deeb25761be0df83946183b0bdac75d7f7360fa617a1760'
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    controller = SavedImages([[native.read_image(normal)], [native.read_image(team)]])
    resource = native.load_resource(cpu_only=True)
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings((Goal(5, 1),)), 'cn-bilibili', lambda: False)
        observed = port.observe()
        assert observed['scene'] == 'normal_challenge' and observed['can_challenge']
        action = port.choose_action(observed, port.progress, None)
        sent = port.dispatch(action, observed)
        assert sent['native_ok'] and len(controller.clicks) == 1
        x, y = controller.clicks[0]
        assert 1028 <= x <= 1143 and 580 <= y <= 641
        # Emulate the single use of a prior planning observation when the page
        # has already become the actual guild 5 team selection. No device I/O.
        assert controller.stage == 1
        controller.stage = 0
        controller.frame = 0
        observed = port.observe()
        assert observed['scene'] == 'normal_challenge'
        controller.stage = 1
        controller.frame = 0
        action = port.choose_action(observed, port.progress, None)
        with pytest.raises(native.NativeInputNotSent) as miss:
            port.dispatch(action, observed)
        raw = miss.value.receipt
        proof = raw.get('paired_native_evidence') or raw['native_evidence']
        assert raw['input_execution'] == 'not_sent'
        assert proof['entry'] == 'LabySceneActionOnce' and proof['task_id'] == raw['task_id'] > 0
        assert proof['complete'] and proof['recognition_failed'] and not proof['action_started']
        assert len(controller.clicks) == 1 and not controller.swipes
    finally:
        assert native.stop_tasker(tasker)['idle']


def test_r326_boss_tabs_survive_empty_team_and_diamond_prefix(tmp_path, monkeypatch):
    from pathlib import Path
    from pcr_maa import native
    from pcr_maa.labyrinth import scene
    from pcr_maa.replay import SavedImages

    app = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/integration/lab/app/.runtime'
    runs = app / 'labyrinth-work/runs'
    frames = [
        (runs / 'ff30dc75b01a4dd5b43c2c9b02f1fdda/screen-frames/05-team-11dbf8a1c2a3.png', '队伍1'),
        (app / ('player-logs/labyrinth/5b1e7c0d63404f62b139e8f935f582fd/'
                'image-25b496b1b20d4f7db11340f4af55403c.png'), '队伍3'),
        (runs / 'db8c7dc68b664ddea558edfc54ac20ea/screen-frames/05-team-49215bf4d9e4.png', None),
    ]
    if any(not path.is_file() for path, _ in frames):
        pytest.skip('private R326 first/third Boss tab and ordinary team frames required')
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    controller = SavedImages([[native.read_image(path)] for path, _ in frames])
    resource = native.load_resource(cpu_only=True)
    tasker = native.bind(resource, controller)
    try:
        runtime = scene.MaaSceneRuntime(tasker)
        for index, (_, expected_label) in enumerate(frames):
            controller.stage = index
            controller.frame = 0
            observed = runtime.observe(probe_kinds=tuple(scene._RULES))
            assert observed.kind == 'team'
            assert (observed.payload.get('team_mode') == 'boss') == (expected_label is not None)
            assert observed.payload.get('member_label') == expected_label
        assert not controller.clicks and not controller.swipes
    finally:
        assert native.stop_tasker(tasker)['idle']


def test_r382_pending_start_reads_real_boss_battle_and_area_three_victory(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    from pcr_maa import native
    from pcr_maa.labyrinth.config import Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.labyrinth.screen_run import _advance, _observe
    from pcr_maa.replay import SavedImages

    archive = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-onsite'
    journal = archive / 'audit/guild5-start_battle-r382-private.json'
    frames = [archive / 'frames/normalized' / ('guild5-r382-' + name + '.png')
              for name in ('boss-after-start', 'live-boss-in-fight', 'boss-next-observation', 'boss-result')]
    if not all(p.is_file() for p in (journal, *frames)):
        pytest.skip('private R382 guild 5 start receipt, animation, Boss HUD and result frames required')
    row = json.loads(journal.read_text(encoding='utf-8-sig'))
    saved, pending = row['state'], row['pending']
    assert row['revision'] == 382 and pending['action']['type'] == 'start_battle'
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(cpu_only=True)
    controller = SavedImages([[native.read_image(p)] for p in frames])
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings.parse(row['settings']), 'cn-bilibili', lambda: False)
        read = lambda: _observe(port, saved, pending, row['binding']['account_id'])
        assert read()['scene'] == 'unknown'
        controller.stage, controller.frame = 1, 0
        battle = read()
        assert (battle['scene'], battle['boss_hp'], battle['boss_max_hp']) == ('battle', 49540648, 65000000)
        assert port.reconcile(pending['action'], pending['before'], battle)
        saved = _advance(saved, pending['action'], pending['before'], battle)
        pending = None
        controller.stage, controller.frame = 2, 0
        battle = read()
        assert (battle['scene'], battle['boss_hp'], battle['timer']) == ('battle', 3833759, '0:42')
        controller.stage, controller.frame = 3, 0
        result = read()
        assert result['scene'] == 'boss_summary' and result['boss_victory_verified']
        assert not result.get('final_boss_victory')
        assert not controller.clicks and not controller.swipes
    finally:
        assert native.stop_tasker(tasker)['idle']


def test_r426_owned_ex_combat_and_single_party_win(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    from pcr_maa import native
    from pcr_maa.labyrinth.config import Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.labyrinth.screen_run import _observe
    from pcr_maa.replay import SavedImages

    archive = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28'
    source = archive / ('integration/lab/app/.runtime/player-logs/labyrinth/'
                        '7e0178425ebf4b4d92e789613677e859/image-c4408f01e385452da1b6eb9bfe4b3e5a.png')
    second = archive / 'lab-onsite/frames/normalized/guild5-r426-region-four-battle.png'
    victory = archive / 'lab-onsite/frames/normalized/guild5-r426-normal-result-original.png'
    journal = archive / 'lab-onsite/audit/guild5-none-r426-private.json'
    if not all(p.is_file() for p in (source, second, victory, journal)):
        pytest.skip('private R426 island whale combat, single-party win and journal required')
    row = json.loads(journal.read_text(encoding='utf-8-sig'))
    saved = row['state']
    assert row['revision'] == 426 and saved['challenge_kind'] == 'ex_challenge'
    assert saved['last_action']['type'] == 'start_battle' and saved['battle_started'] is True
    frame = native.read_image(source)
    next_frame = native.read_image(second)
    no_health = next_frame.copy()
    no_health[52:84, 688:927] = 0
    no_controls = no_health.copy()
    no_controls[514:596, 1170:1275] = 0
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    controller = SavedImages([[f] for f in (frame, next_frame, no_health,
                                            no_controls, native.read_image(victory))])
    resource = native.load_resource(cpu_only=True)
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings.parse(row['settings']), 'cn-bilibili', lambda: False)

        def read(index, state=saved):
            from hashlib import sha256
            controller.stage, controller.frame = index, 0
            view = _observe(port, state, None, row['binding']['account_id'])
            original = {0: ('battle', source), 1: ('battle-next', second), 4: ('victory', victory)}.get(index)
            if state is saved and original:
                label, path = original
                receipt = dict(producer='ScreenGamePort/SavedImages', view=view, raw_scene=port.last_scene.kind,
                               input_sha256=sha256(path.read_bytes()).hexdigest(),
                               native_task_id=port.last_scene.native.get('task_id'), clicks=controller.clicks)
                (tmp_path / (label + '.json')).write_text(json.dumps(receipt, ensure_ascii=False), encoding='utf-8')
            return view

        views = [read(0)]
        assert views[0]['scene'] == 'battle'
        # This brighter frame also matches the existing combat menu template.
        hud = battle._battle_hud(port, port.last_scene)
        assert (hud['timer'], hud['boss_hp'], hud['boss_max_hp']) == ('1:11', 35937167, 45000000)
        views.extend(read(i) for i in range(1, 5))
        assert (views[1]['scene'], views[1]['timer'], views[1]['boss_hp'], views[1]['boss_max_hp']) == (
            'battle', '1:02', 20179666, 45000000)
        assert views[2]['scene'] == 'battle' and views[2]['auto_control_visible']
        assert views[3]['scene'] == 'unknown'
        assert views[4]['scene'] == 'battle_victory' and 'boss_victory_verified' not in views[4]
        action = port.choose_action(views[4], saved, None)
        assert action == {'type': 'battle_next', 'stage': 'win'}
        assert read(1, dict(saved, last_action={}, battle_started=False))['scene'] == 'unknown'
        (tmp_path / 'r426-views.json').write_text(json.dumps(views, ensure_ascii=False), encoding='utf-8')
        assert not controller.clicks and not controller.swipes
    finally:
        assert native.stop_tasker(tasker)['idle']
