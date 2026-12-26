"""Exercise the protocol owner, real guard and formation lifecycle without a live controller."""
from contextlib import contextmanager
from dataclasses import replace
from itertools import count
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa.database import DATABASE_SNAPSHOT
from pcr_maa.preset_execution import Journal
from pcr_maa.labyrinth import (
    autoplay, battle_enemy, battle_inference, battle_inventory, battle_relics,
    battle_runtime as br, battle_search, character_recognition, encounters,
    relics, roles, score_run, team_execution,
)
from pcr_maa.labyrinth.batch import Batch, BatchStopped, Binding, GameRunSession
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.routes import Node, Route
from pcr_maa.labyrinth.scene import Scene
from test_labyrinth_battle_selection import formation


def settings(difficulty=5, **strategy):
    return Settings.parse(dict(version=1, difficulty=difficulty, goals=[dict(guild_id=5, clears=1)],
                               strategy=strategy, route=dict(mode='smart_score', target_score=50000)))


def test_default_flag_preserves_original_payload_and_separates_only_active_history():
    stock = settings()
    assert stock.strategy.use_battle_model is True
    assert settings(use_battle_model=True).payload() == stock.payload()
    assert 'use_battle_model' not in stock.payload()['strategy']
    off = settings(use_battle_model=False)
    assert off.payload()['strategy']['use_battle_model'] is False
    assert Settings.parse(off.payload()) == off
    assert score_run.strategy_key(stock) == score_run.strategy_key(off)
    active = br.Support(models=object())
    assert active.history_key and br.Support(fallback='runtime').history_key is None
    assert score_run.strategy_key(stock, battle_profile=active.history_key) != score_run.strategy_key(stock)
    for invalid in [0, 1, None, 'false']:
        with pytest.raises(ValueError):
            settings(use_battle_model=invalid)


@pytest.mark.parametrize('level,game,enabled,reason', [
    (1, False, True, 'unsupported'), (5, False, True, 'unsupported'),
    (5, True, False, 'disabled'), (2, True, False, 'disabled')
])
def test_no_initialization_without_opt_in_and_account_owner(monkeypatch, level, game, enabled, reason):
    monkeypatch.setattr(br, '_load', lambda: pytest.fail('model should not load'))
    b = NS(settings=settings(level, use_battle_model=enabled), port=NS(game=object() if game else None),
           emit_log=lambda _: None)
    assert br.support(b).fallback == reason


@pytest.mark.parametrize('issue,reason', [
    ('missing', 'not_installed'), ('version', 'database'), ('hash', 'database'), ('path', 'database'),
    ('facts', 'database'), ('model_files_missing', 'not_installed'), ('model_files_unreadable', 'unreadable'),
    ('catalog_database_mismatch', 'database'), ('catalog_incompatible', 'database'),
    ('catalog_unavailable', 'database'), ('stale', 'database'),
    ('model_timeout', 'timeout'), ('onnxruntime_unavailable', 'runtime'),
    ('onnx_telemetry_disable_failed', 'runtime'), ('exception', 'runtime'), ('', ''),
])
def test_pinned_snapshot_and_one_load_per_batch(tmp_path, monkeypatch, issue, reason):
    db = NS(version='old' if issue == 'version' else '202612240001',
            sha256='bad' if issue == 'hash' else 'a' * 64, facts=issue != 'facts',
            path='' if issue == 'path' else str(tmp_path / 'db'))
    monkeypatch.setattr(battle_inference, 'DEFAULT_ROOT', tmp_path)
    private = tmp_path / 'models' / 'limingjie' / battle_inference.RELEASE
    if issue != 'missing':
        private.mkdir(parents=True)
    calls, messages = [], []

    def make(folder, *, snapshot):
        assert folder == private
        calls.append(snapshot)
        if issue == 'exception':
            raise RuntimeError('not a player log')
        return NS(problem='' if issue == 'stale' else issue,
                  catalog=NS(version='202612111840' if issue == 'stale' else db.version))

    monkeypatch.setattr(battle_search, 'ModelPair', make)
    b = NS(settings=settings(), port=NS(game=object()), emit_log=messages.append, checkpoint=lambda: None)
    token = DATABASE_SNAPSHOT.set(db)
    try:
        s = br.support(b)
        assert s is br.support(b)
        assert s.fallback == reason and bool(s.models) == (not reason)
        assert calls == ([] if issue in ('missing', 'version', 'hash', 'path', 'facts') else [db])
        assert len(messages) == 1 and 'not a player log' not in messages[0]
        assert s.database is (None if issue else db)
        if issue == 'model_files_unreadable':
            assert '无法读取模型' in messages[0] and '未安装' not in messages[0]
        if not issue:
            assert db.version in messages[0] and s.model_source == 'private'
            assert s.history_key != br.Support(models=s.models, database=NS(version=db.version, sha256='b'*64)).history_key
    finally:
        DATABASE_SNAPSHOT.reset(token)


def test_model_directory_permission_failure_is_not_reported_as_uninstalled(monkeypatch, tmp_path):
    directory = tmp_path / 'models'
    monkeypatch.setattr(battle_inference, 'DEFAULT_ROOT', tmp_path)
    old = type(directory).lstat

    def denied(path, *args, **kwargs):
        if path == directory:
            raise PermissionError('private account path')
        return old(path, *args, **kwargs)

    monkeypatch.setattr(type(directory), 'lstat', denied)
    assert br._load().fallback == 'unreadable'


@pytest.mark.parametrize('problem,reason', [
    ('', ''), ('model_unverified', 'bundled_model_invalid'), ('model_files_missing', 'bundled_model_invalid'),
    ('model_files_unreadable', 'bundled_model_invalid'), ('invalid_bundle_path', 'bundled_model_invalid'),
    ('catalog_unavailable', 'database'), ('onnxruntime_unavailable', 'runtime'),
])
def test_bundled_model_keeps_its_priority_for_the_batch(monkeypatch, tmp_path, problem, reason):
    monkeypatch.setattr(battle_inference, 'DEFAULT_ROOT', tmp_path)
    directory = tmp_path / 'assets' / 'labyrinth' / 'model' / battle_inference.RELEASE
    directory.mkdir(parents=True)
    (tmp_path / 'models' / 'limingjie' / battle_inference.RELEASE).mkdir(parents=True)
    db = NS(version='202612240001', sha256='a' * 64, facts=True, path='fixture.db')
    calls, messages = [], []

    def make(folder, *, snapshot):
        calls.append((folder, snapshot))
        return NS(problem=problem, catalog=NS(version=snapshot.version))

    monkeypatch.setattr(battle_search, 'ModelPair', make)
    batch = NS(settings=settings(), port=NS(game=object()), emit_log=messages.append, checkpoint=lambda: None)
    token = DATABASE_SNAPSHOT.set(db)
    try:
        status = br.support(batch)
        assert br.support(batch) is status and calls == [(directory, db)]
        assert status.fallback == reason and bool(status.models) == (not problem)
        assert ('完整解压' in messages[0]) == (reason == 'bundled_model_invalid')
        if not problem:
            assert status.model_source == 'bundled' and '内置' in messages[0]
    finally:
        DATABASE_SNAPSHOT.reset(token)


def test_malformed_asset_directory_blocks_legacy_lookup_and_inference(tmp_path, monkeypatch):
    monkeypatch.setattr(battle_inference, 'DEFAULT_ROOT', tmp_path)
    (tmp_path / 'assets').write_bytes(b'not a folder')
    (tmp_path / 'models' / 'limingjie' / battle_inference.RELEASE).mkdir(parents=True)
    monkeypatch.setattr(battle_search, 'ModelPair', lambda *a, **kw: pytest.fail('unexpected private inference'))
    assert br._load().fallback == 'bundled_model_invalid'


class Pause:
    paused_seconds = 0.
    change_in_defer = False

    def __call__(self):
        return False

    @contextmanager
    def defer(self):
        if self.change_in_defer:
            self.paused_seconds += 1
        yield


@pytest.fixture
def case(monkeypatch, tmp_path, request):
    level = getattr(request, 'param', 5)
    area = 2 if level == 1 else 5
    c = formation(area=area, difficulty=level)
    db = NS(version='test')
    token = DATABASE_SNAPSHOT.set(db)
    seq = count(1)
    c.settings = settings(level)
    c.rows['relics'] = {12001: {}}
    c.models.mark_stacks_for_relics = lambda ids: list(c.ctx['mark_stacks'])
    c.status = br.Support(models=c.models, database=db)
    c.owner = NS(controller=object())
    c.notes = []

    def stamp(**fields):
        return dict(binding=c.batch.binding.payload(), verified=True, frame=next(seq), **fields)

    c.game = NS(stamp=stamp, tasker=c.owner)
    c.batch = Batch(c.settings, NS(game=c.game), Journal(tmp_path / 'log'), Binding(13, 'offline'),
                    stopped=Pause(), log=c.notes.append)
    c.batch._battle_support = c.status
    c.base = Node(area * 10000 + 301, area, 3, 1, 6, (c.key[1],))
    c.node = Node(c.key[1], area, 4, 1, 3, ())
    c.route = Route(7, (c.base, c.node), (c.base, c.node), 'protocol')
    b = c.batch
    c.session = b._game_session = GameRunSession(b.run_id, b.binding, c.route, 5, level, 'a'*32, 'b'*64,
                                                  c.base.block_id, area, -1)
    b._game_session_owner = b._game_owner()
    a = c.actions = autoplay.MaaRunActions.__new__(autoplay.MaaRunActions)
    c.hud = dict(units=len(c.roster), relics=1, inventory_verified=True, gold=900, gold_verified=True)
    vars(a).update(batch=b, tasker=c.owner, stamp=stamp, owned=list(c.roster), enter_id=7, role_pending=[],
                   stacks=dict(zip(br._MARKS, c.ctx['mark_stacks'])), owned_relic_ids={12001}, stack_conflicts=set(),
                   score_observation=((7, c.base.block_id), c.hud), combat_kind='ex_challenge', context_basis={},
                   retry_numbers={}, failed_teams={}, last_failed_team={}, force_multi_blocks=set(),
                   characters=c.chars, encounter=c.combat.encounter, encounter_targets=1,
                   effective_ids=c.live['effective_ids'], runtime=NS())
    r = c.runner = c.game.runner = autoplay.AutoplayRunner(c.owner, stamp, actions=a)
    r.route = c.route
    r.started = True
    r.cursor = autoplay.RunCursor(node_finished=True)
    r.confirmed_nodes = [c.base.block_id]
    r.moves = set()
    c.planner = a.battle_planner = br.BattlePlanner(a, c.status)
    c.scans = []
    c.captures = []

    def evidence(tasker, stamp_arg, batch, route, target, scene, models, **kw):
        assert tasker is c.owner and batch is b and route is c.route and target is c.node and models is c.models
        c.captures.append(kw)
        return dict(quest_id=c.ctx['quest_id'], observed_enemy=c.probe)

    def read(*args, **kw):
        kw['check_owner']()
        c.scans.append(kw['expected_count'])
        return (12001,)

    monkeypatch.setattr(battle_inventory, 'read_relics', read)
    monkeypatch.setattr(battle_relics, 'can_scan_guild', lambda models, guild_id: guild_id == 5)
    monkeypatch.setattr(battle_enemy, 'capture_enemy', evidence)
    monkeypatch.setattr(roles, 'configured_optimizer', lambda strategy: c.rules)
    monkeypatch.setattr(team_execution, 'load_optimizer', lambda: c.rules)
    c.detail = object()

    def read_ex(self, batch, enter, block, *, model=False):
        assert model and (enter, block) == c.key
        return dict(strategy=c.combat.encounter, target_count=1, model_detail=c.detail)

    monkeypatch.setattr(encounters.MaaEncounter, '__init__', lambda *_args, **_kw: None)
    monkeypatch.setattr(encounters.MaaEncounter, 'observe_ex', read_ex)
    monkeypatch.setattr(encounters, 'scan_effective', lambda *args, **kw: (c.roster[:1], True)
                        if kw.get('with_status') else c.roster[:1])
    try:
        yield c
    finally:
        DATABASE_SNAPSHOT.reset(token)


def stage(c):
    return c.planner.before_move(c.runner, c.route, c.base, c.node)


def arrive(c):
    assert not stage(c) and c.planner.inventory == (12001,)
    c.runner.cursor = autoplay.RunCursor(index=1)
    c.runner.confirmed_nodes.append(c.node.block_id)
    c.actions.observe_encounter(Scene('ex_challenge', {}, {}), c.node)
    assert c.captures[0]['detail'] is c.detail


def prepare(c):
    arrive(c)
    c.chars.tabs[1] = list(c.roster[-5:])
    result = c.actions.prepare_team(c.route, c.node)
    assert result['team'] == list(c.roster[-5:])
    assert c.planner.summary['selection'] == 'model'
    assert c.planner.summary['identity'] == 'panels_only'
    assert len(c.calls) == 1 and c.calls[0][0] == c.ctx and c.calls[0][-1] == 1024
    return result


@pytest.mark.parametrize('case', range(1, 6), indirect=True)
def test_protocol_owner_uses_accepted_difficulty_in_model_request(case):
    prepare(case)
    ctx = case.calls[0][0]
    assert ctx['difficulty'] == case.session.difficulty == case.batch.settings.difficulty
    assert ctx['area'] == case.node.area and not case.rules.calls


def test_accept_only_complete_inventory_and_cache_within_this_run(case):
    c = case
    c.actions.owned_relic_ids.clear()
    assert stage(c) and c.scans == [1]
    assert not stage(c) and c.planner.inventory == (12001,) and c.scans == [1]
    c.actions.stacks['弱体'] += 1
    assert stage(c) and c.planner.inventory is None
    assert c.scans == [1, 1]
    assert br.BattlePlanner(c.actions, c.status).known_relics == frozenset()


def test_missing_guild_icons_skip_futile_page_but_allow_complete_ledger(case):
    c = case
    c.batch._game_session = replace(c.session, guild_id=6)
    c.actions.owned_relic_ids.clear()
    assert not stage(c) and not c.scans and c.planner.inventory is None
    c.actions.owned_relic_ids.add(12001)
    assert not stage(c) and c.planner.inventory == (12001,)


@pytest.mark.parametrize('change', [
    lambda c: c.hud.pop('units'), lambda c: c.hud.pop('relics'), lambda c: c.hud.update(units=True),
    lambda c: c.hud.update(units=12), lambda c: c.hud.update(relics=33),
    lambda c: c.hud.update(gold_verified=False), lambda c: c.hud.update(gold=-1),
    lambda c: c.hud.update(conflict=True), lambda c: c.hud.update(inventory_verified=False),
    lambda c: c.batch.score.high_water.update(relics=2),
    lambda c: setattr(c.actions, 'score_observation', ((7, 50201), c.hud)),
    lambda c: setattr(c.actions, 'shop_balance', ((7, 50301), 901)),
    lambda c: c.actions.owned.__setitem__(0, c.roster[-1]), lambda c: c.actions.role_pending.append('1011'),
    lambda c: c.rows['units'].pop(c.long[0]), lambda c: c.actions.stack_conflicts.add('守备'),
])
def test_incomplete_absolute_counters_and_roster_never_open_inventory(case, change):
    change(case)
    assert not stage(case) and case.planner.inventory is None and not case.scans
    assert not case.calls and case.planner.fallback == 'inventory'


def test_normal_fight_does_not_use_model_or_collect_inventory(case):
    c = case
    node = replace(c.node, block_type=2)
    assert not c.planner.before_move(c.runner, c.route, c.base, node)
    assert c.planner.bind(c.route, node, 'NORMAL') is None
    c.planner.prepared(node, {})
    assert not c.calls and not c.scans and not c.planner.summary


def test_skipped_or_unreadable_effective_card_cannot_be_promoted_to_complete(case, monkeypatch):
    c = case
    arrive(c)
    monkeypatch.setattr(encounters, 'scan_effective', lambda *args, **kw: (c.roster[:1], False))
    c.chars.tabs[1] = list(c.roster[:5])
    c.actions.prepare_team(c.route, c.node)
    assert c.planner.summary == dict(selection='rules', fallback='effective')
    assert not c.calls and c.rules.calls and not c.chars.inputs


@pytest.mark.parametrize('untrusted', [False, True])
def test_effective_scan_reports_unsafe_cards_but_legacy_result_is_unchanged(monkeypatch, untrusted):
    roster = ('1001', '1002')
    ob = dict(page='battle', filter='EFFECTIVE_EFFECT',
              cards=[dict(character_id=u, trusted=(i == 0 or not untrusted), box=[82 + 141*i, 162, 130, 130])
                     for i,u in enumerate(roster)])
    chars = NS(read=lambda *a, **k: (ob, {}))
    monkeypatch.setattr(character_recognition, 'formation_complete', lambda x: True)
    monkeypatch.setattr(character_recognition.CharacterNavigation, 'move', lambda *a, **k: dict(filter='ALL'))
    args = chars, NS(observation=lambda *a, **k: None), lambda **kw: kw, 7, 50401
    legacy = encounters.scan_effective(*args, page='battle', roster=roster)
    ids, complete = encounters.scan_effective(*args, page='battle', roster=roster, with_status=True)
    assert ids == legacy == (roster[:1] if untrusted else roster)
    assert complete is (not untrusted)


@pytest.mark.parametrize('change', [
    lambda c: c.runner.confirmed_nodes.pop(), lambda c: setattr(c.runner.cursor, 'index', 0),
    lambda c: setattr(c.runner.cursor, 'pending', 50401), lambda c: setattr(c.runner.cursor, 'clear_observed', True),
    lambda c: setattr(c.game, 'runner', NS()), lambda c: setattr(c.owner, 'controller', object()),
    lambda c: setattr(c.batch, '_game_session', replace(c.session)),
    lambda c: setattr(c.batch, 'settings', settings()), lambda c: c.hud.update(gold=880),
    lambda c: c.actions.owned.reverse(), lambda c: c.actions.retry_numbers.update({50401: 1}),
    lambda c: c.actions.failed_teams.update({50401: {c.roster[:5]}}),
    lambda c: c.actions.stacks.update({'加速': 0}), lambda c: setattr(c.batch.stopped, 'paused_seconds', 2.),
    lambda c: setattr(c.actions, 'effective_ids', ()), lambda c: setattr(c.planner, 'selection_start', -1000.),
    lambda c: setattr(c.actions, 'battle_planner', None), lambda c: DATABASE_SNAPSHOT.set(NS(version='test')),
])
def test_changed_context_after_model_selection_blocks_start_before_intent(case, change):
    c = case
    prepare(c)
    change(c)
    with c.batch.journal.locked(), pytest.raises(BatchStopped):
        c.actions.start_battle(c.route, c.node)
    assert not c.chars.inputs and c.batch.journal.last_event() is None
    assert getattr(c.batch, '_battle_guard', None) is None


def test_pause_in_defer_stops_before_the_journal_or_click(case):
    c = case
    prepare(c)
    c.batch.stopped.change_in_defer = True
    with c.batch.journal.locked(), pytest.raises(BatchStopped, match='battle_model_context_changed'):
        c.actions.start_battle(c.route, c.node)
    assert not c.chars.inputs and c.batch.journal.last_event() is None
    assert c.batch._battle_guard is None


@pytest.mark.parametrize('operation', ['model_relic_open', 'model_relic_scroll', 'model_relic_close'])
@pytest.mark.parametrize('reason', ['pause', 'block', 'count'])
def test_inventory_checks_after_defer_before_any_intent(case, monkeypatch, operation, reason):
    c = case
    c.actions.owned_relic_ids.clear()
    clicks = []

    def visit(*args, **kwargs):
        kwargs['check_owner']()
        c.batch.stopped.change_in_defer = reason == 'pause'
        fields = dict(enter_id=7, block_id=50301 if reason != 'block' else 50401,
                      area=5, relic_count=1 if reason != 'count' else 2)
        c.batch.transaction(operation, fields, clicks.append)

    monkeypatch.setattr(battle_inventory, 'read_relics', visit)
    with c.batch.journal.locked(), pytest.raises(BatchStopped, match='battle_model_context_changed'):
        stage(c)
    assert not clicks and c.batch.journal.last_event() is None
    assert c.batch._battle_guard is None


def test_excludes_previous_defeats_even_after_retry_reset_and_clears_attempt(case):
    c = case
    prepare(c)
    sent = []
    receipt = dict(tasker_inited=True, native_ok=True, task_id=5, nodes=[dict(completed=True)])

    def send(name, params, *, input):
        assert name == 'StartOnce' and input
        sent.append(params['expected_selected'])
        return {}, receipt

    c.chars.run = send
    c.actions.runtime.observe = lambda **kwargs: Scene('battle_defeat', receipt, {})
    with c.batch.journal.locked():
        result = c.actions.start_battle(c.route, c.node)
        assert result['outcome'] == 'defeated' and sent == [list(c.roster[-5:])]
        with pytest.raises(BatchStopped, match='battle_already_attempted'):
            c.actions.start_battle(c.route, c.node)
    assert len(sent) == 1
    c.actions.record_defeat(c.route, c.node)
    assert c.planner.enemy is c.planner.selector is None
    assert c.planner.bind(c.route, c.node, 'EX') is None
    c.actions.failed_teams.clear()
    c.actions.last_failed_team.clear()
    c.actions.observe_encounter(Scene('ex_challenge', {}, {}), c.node)
    c.chars.tabs[1] = list(c.roster[:5])
    c.actions.prepare_team(c.route, c.node)
    assert tuple(c.long[-5:]) in c.calls[-1][1]
    assert c.planner.summary['selection'] == 'rules'
    assert len(c.captures) == 2 and c.planner.summary['fallback'] == 'selection'


def test_invalid_bundle_preserves_history_reason_and_actionable_log(case, tmp_path):
    messages = []
    planner = br.BattlePlanner(NS(batch=NS(emit_log=messages.append)), br.Support(fallback='bundled_model_invalid'))
    planner.prepared(case.node, {})
    assert '完整解压' in messages[-1]
    stats = case.batch.statistics
    stats.begin(tmp_path, 13, 5, 5, case.route, case.settings.policy)
    stats.event('formation', block_id=50401, teams=[list(case.roster[:5])], **planner.summary)
    event = stats._record['events'][-1]
    assert event['selection'] == 'rules' and event['fallback'] == 'runtime'


def test_owner_reports_only_safe_summary_fields_and_checks_readback(case, tmp_path):
    c = case
    result = prepare(c)
    stats = c.batch.statistics
    stats.begin(tmp_path, 13, 5, 5, c.route, c.settings.policy)
    assert stats._record is not None
    stats.event('formation', block_id=50401, teams=[result['team']], **c.planner.summary,
                path='private', win_probability=0.97, account_id=13)
    first = stats._record['events'][-1]
    assert first['selection'] == 'model' and first['candidates'] == 1
    assert {'path', 'win_probability', 'account_id', 'fallback'}.isdisjoint(first)
    for reason in ('effective', 'unreadable'):
        stats.event('formation', block_id=50401, teams=[result['team']], selection='rules', fallback=reason)
        assert stats._record['events'][-1]['fallback'] == reason
    stats.event('formation', block_id=50401, teams=[result['team']], selection='rules', fallback='private')
    assert 'fallback' not in stats._record['events'][-1]
    with pytest.raises(BatchStopped, match='battle_model_context_changed'):
        c.planner.prepared(c.node, dict(team=list(c.roster[:5])))


def test_diagonal_stroke_is_part_of_the_upper_loop_of_a_nine():
    # Synthetic 720p HUD. The two top strokes touch diagonally at the left.
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    x, y, _, _ = relics.MAP_TEMPLATE_DIGIT_ROIS[2]
    glyph = ('  ####  ', ' #    # ', '##    ##', '##    ##', '##    ##', ' #    ##',
             '  ######', '      ##', '      ##', '      ##', ' #    ##', '  ##### ')
    for dy, row in enumerate(glyph):
        for dx, pixel in enumerate(row):
            if pixel == '#':
                image[y + 3 + dy, x + dx] = 240
    mask, count = relics._map_digit_mask(image, 2)
    assert count == 1 and mask.shape == (76, 48, 3)
    assert mask[4 * 6 + 2, 4 * 2 + 2, 0] < 60
    assert mask[4 * 6 + 2, 4 * 5 + 2, 0] > 200



@pytest.mark.parametrize('level', range(1, 6))
@pytest.mark.parametrize('mode', ['smart_score', 'stable', 'fast', 'value', 'template', 'score'])
def test_model_switch_is_independent_of_route(level, mode, monkeypatch):
    cfg = Settings.parse(dict(version=1, difficulty=level, route=dict(mode=mode),
                              goals=[dict(guild_id=5, clears=1)]))
    model = br.Support(models=object())
    monkeypatch.setattr(br, '_load', lambda: model)
    notes = []
    b = NS(settings=cfg, port=NS(game=object()), emit_log=notes.append, checkpoint=lambda: None)
    assert br.support(b) is model and b.settings.policy.mode == mode
    assert f'难度 {level}' in notes[0] and ('参考' in notes[0]) == (level < 5)
    assert 'use_battle_model' not in b.settings.payload()['strategy']
    assert Settings.parse(b.settings.payload()) == cfg


@pytest.mark.parametrize('issue', ['hole', 'lost_row', 'jump', 'stuck', 'short', 'complete'])
def test_scrollable_effective_filter_does_not_stop_at_fifteen_cards(monkeypatch, issue):
    roster = tuple(str(i) for i in range(1001, 1031))

    def view(offset, n, pos):
        cards = [dict(character_id=u, trusted=True, box=[82 + 141 * (i % 8), 162 + 146 * (i // 8), 130, 130])
                 for i, u in enumerate(roster[offset:offset+n])]
        return dict(page='battle', filter='EFFECTIVE_EFFECT', cards=cards,
                    scrollbar=dict(visible=True, can_scroll=True, position=pos))

    initial = view(0, 15, 0.)
    head = view(0, 16, .5 if issue == 'stuck' else 0.)
    tail = view(16 if issue == 'jump' else 8, 14, .94 if issue == 'short' else 1.)
    if issue == 'hole':
        head['cards'].pop(9)
    if issue == 'lost_row':
        tail['cards'][-1]['box'][1] += 150
    calls = []

    def edge(*args, **kwargs):
        calls.append('up')
        return head

    def scroll(*args, **kwargs):
        calls.append('down')
        return iter((head, tail))

    monkeypatch.setattr(character_recognition.CharacterNavigation, 'edge', edge)
    monkeypatch.setattr(character_recognition.CharacterNavigation, 'scroll_views', scroll)
    monkeypatch.setattr(character_recognition.CharacterNavigation, 'move', lambda *a, **kw: dict(filter='ALL'))
    ids, valid = encounters.scan_effective(NS(read=lambda *a, **kw: (initial, {})),
        NS(observation=lambda *a, **kw: None), lambda **kw: kw, 7, 50401,
        page='battle', roster=roster, with_status=True)
    assert calls == ['up', 'down']
    assert valid is (issue == 'complete')
    if valid:
        assert ids == roster[:22]


@pytest.mark.parametrize('late,limit', [(False, 80), (True, 80), (False, 10)])
def test_inventory_does_not_reuse_location_or_spend_map_wait_and_respects_run_limit(case, monkeypatch, late, limit):
    c = case
    now, events = [0.], []
    locations = iter((['target_not_visible'] if late else []) +
                     ['target_observed', 'target_not_visible', 'target_observed'])
    receipt = dict(tasker_inited=True, native_ok=True, task_id=1,
                   nodes=[dict(completed=True, action=dict(name='Stub', success=True))])

    def locate(*args):
        events.append(next(locations))
        return dict(status=events[-1]), receipt

    def scan(*args, **kwargs):
        events.append('inventory')
        now[0] += 16
        return (12001,)

    def preview(*args):
        events.append('preview')
        return receipt

    def wait(*args):
        events.append('poll')
        now[0] += 1

    c.actions.owned_relic_ids.clear()
    monkeypatch.setattr(battle_inventory, 'read_relics', scan)
    monkeypatch.setattr(autoplay.native, 'active_now', lambda: now[0])
    monkeypatch.setattr(autoplay, '_poll_pause', wait)
    c.runner.navigator = NS(locate=locate, preview=preview)
    c.runner._node_transition_readback = lambda *a: Scene('ex_challenge', receipt, {})
    token = autoplay.native.RUN_DEADLINE.set(limit)
    try:
        with c.batch.journal.locked():
            if limit < 16:
                with pytest.raises(BatchStopped, match='route_target_not_visible'):
                    c.runner._move(c.batch, c.route, Scene('map', receipt, {}))
                assert events == ['target_observed', 'inventory']
                assert c.batch.journal.last_event() is None
            else:
                page = c.runner._move(c.batch, c.route, Scene('map', receipt, {}))
                assert page.kind == 'ex_challenge'
                assert events == (['target_not_visible', 'poll'] if late else []) + [
                    'target_observed', 'inventory', 'target_not_visible', 'poll', 'target_observed', 'preview']
                assert c.runner.cursor.index == 1 and c.runner.cursor.pending is None
    finally:
        autoplay.native.RUN_DEADLINE.reset(token)


def test_single_to_multi_rules_fallback_does_not_reselect_defeated_party(case, monkeypatch):
    from pcr_maa.labyrinth import teams

    c = case
    node = Node(50801, 5, 8, 1, 8, (), 770531601)
    past = tuple(c.roster[:5])
    old = {past, tuple(c.roster[1:6]), tuple(c.roster[2:7])}
    c.planner.losses[node.block_id] = old
    c.actions.force_multi_blocks.add(node.block_id)
    c.actions.combat_kind = 'boss_challenge'
    c.chars.boss = True
    # Direct return to the team editor. There is no fresh challenge evidence.
    assert c.planner.enemy is None
    assert not c.actions.retry_numbers and not c.actions.failed_teams
    alternate = (c.roster[0], *c.roster[2:6])
    groups = [alternate, (c.roster[1], *c.roster[6:10]), c.roster[10:15]]
    c.chars.tabs = {i: list(t) for i, t in enumerate(groups, 1)}
    planned = []

    def plan(optimizer, pool, context, **kwargs):
        assert set(kwargs['excluded']) == old and kwargs['requested'] == 3
        planned.append(True)
        return teams.Plan(tuple(NS(members=t) for t in groups), 1, 'safe_with_supplements')

    def move(*args, tab, **kwargs):
        c.chars.tab = tab
        return c.chars.view()

    monkeypatch.setattr(teams, 'boss_plan', plan)
    monkeypatch.setattr(character_recognition.CharacterNavigation, 'move', move)
    result = c.actions.prepare_team(c.route, node, boss=True)
    assert planned == [True] and result['teams'] == [list(t) for t in groups]
    assert all(tuple(t) not in old for t in result['teams'])
    assert c.actions.team.retry_number == 0 and not c.actions.team.failed_teams
    assert not c.chars.inputs and c.planner.summary['selection'] == 'rules'
