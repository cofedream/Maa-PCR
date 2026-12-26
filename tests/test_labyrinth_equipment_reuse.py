"""Ordinary-equipment reuse needs the retained protocol run and fresh team."""
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import equipment_state as state
from pcr_maa.labyrinth import special_equipment
from pcr_maa.labyrinth.batch import Batch, BatchStopped, Binding, GameRunSession
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.relics import item_reward_values
from pcr_maa.labyrinth.routes import Node, Route
from test_labyrinth_equipment_parity import setup_flow


def owned_route(batch, types=(2, 2, 2), *, source='protocol', creation='owned'):
    nodes = tuple(Node(10201 + i * 100, 1, i + 2, 1, kind, (10301 + i * 100,))
                  for i, kind in enumerate(types))
    route = Route(7, nodes, nodes, source)
    batch.last_frame = 1
    batch._game_session = GameRunSession(batch.run_id, batch.binding, route, 1, 5, creation,
                                         'a' * 64, nodes[0].block_id, 1, 1)
    batch._game_session_owner = batch._game_owner()
    return route


def reward(text):
    return dict(item_reward_values(text), status='observed', same_frame=True, native={'native_ok': True})


class Battles:
    def __init__(self, monkeypatch, types=(2, 2, 2), *, source='protocol', **params):
        self.runtime, fake, _, _, self.logs, self.transactions = setup_flow(monkeypatch, **params)
        settings = Settings.parse(dict(version=1, goals=[dict(guild_id=1, clears=1)], difficulty=5,
            strategy=dict(special_equipment_mode='auto_equip')))
        self.batch = Batch(settings, NS(), NS(), Binding(123, 'offline'),
                           stopped=lambda: False, log=self.logs.append)
        self.batch.stopped.paused_seconds = 0.
        self.batch.transaction = fake.transaction
        self.events = []
        self.batch.statistics = NS(event=lambda event, **fields: self.events.append((event, fields)),
                                   observation=lambda value: None)
        self.route = owned_route(self.batch, types, source=source)
        self.roles = ['1001', '1002', '1003', '1004', '1005']

    def visit(self, index, *, kind='NORMAL', roles=None, retry=0, fallback=False):
        node = self.route.nodes[index]
        state.formation(self.batch, self.route, node, kind, retry_number=retry, fallback=fallback)
        boss = kind == 'BOSS'
        return self.runtime.equip(self.batch, lambda **kw: kw, 7, node.block_id, kind,
            roles or self.roles, page='boss' if boss else 'battle', roster=self.roles, boss_tab=1 if boss else None)

    def result(self, index, **changes):
        node = self.route.nodes[index]
        value = dict(verified=True, binding=self.batch.binding.payload(), frame=self.batch.last_frame,
                     enter_id=7, block_id=node.block_id, team=list(self.roles), battle_finished=True, outcome='won')
        value.update(changes)
        state.battle_result(self.batch, self.route, node, value)

    def shop(self, index, purchases):
        node = self.route.nodes[index]
        value = dict(verified=True, binding=self.batch.binding.payload(), frame=self.batch.last_frame,
                     enter_id=7, block_id=node.block_id, page='map', purchases=purchases)
        state.shop_result(self.batch, self.route, node, value)


@pytest.mark.parametrize('enabled', [True, False])
def test_verified_ordinary_team_can_reuse_across_known_non_equipment_rewards(monkeypatch, enabled):
    run = Battles(monkeypatch, (2, 4, 6, 1, 2, 2), enabled=enabled)
    assert run.visit(0)
    run.result(0)
    for i, item in enumerate(('阿尔法金币×200', '火属性的随机印记×2', '加速玉饰×1\n高贵紫藤庐×1')):
        state.item_reward(run.batch, run.route, run.route.nodes[i], reward(item))
    assert not run.visit(4, roles=run.roles[::-1])
    run.result(4)
    assert not run.visit(5)
    assert len(run.transactions) == 4
    assert [v['result'] for _, v in run.events] == ['confirmed' if enabled else 'unchanged', 'reused', 'reused']
    assert '沿用' in run.logs[-1]


@pytest.mark.parametrize('changes', [
    dict(verified=False), dict(outcome='revived'), dict(outcome='defeated'),
    dict(battle_finished=False), dict(binding={}), dict(frame=0), dict(block_id=8), dict(team=['1002']),
])
def test_only_a_verified_win_for_the_equipped_team_can_seed_reuse(monkeypatch, changes):
    run = Battles(monkeypatch)
    run.visit(0)
    run.result(0, **changes)
    assert run.visit(1) and run.runtime.actions.count('entry') == 2


@pytest.mark.parametrize('types,options', [
    ((2, 2), dict(roles=['1001'])), ((2, 2), dict(retry=1)), ((2, 2), dict(fallback=True)),
    ((2, 5, 2), {}), ((2, 8, 2), {}), ((2, 3, 2), {}), ((2, 7, 2), {}), ((2, 2, 2), {}),
    ((2, 5), {}), ((2, 3), dict(kind='EX')), ((2, 8), dict(kind='BOSS')),
])
def test_replan_encounter_or_unobserved_battle_and_shop_need_a_full_check(monkeypatch, types, options):
    run = Battles(monkeypatch, types)
    run.visit(0)
    run.result(0)
    assert run.visit(-1, **options) and run.runtime.actions.count('entry') == 2


@pytest.mark.parametrize('fault', ['account', 'run', 'session', 'invalid', 'no_result', 'pause', 'visual'])
def test_cross_owner_or_incomplete_run_cannot_carry_a_team(monkeypatch, fault):
    run = Battles(monkeypatch, source='visual' if fault == 'visual' else 'protocol')
    run.visit(0)
    if fault != 'no_result':
        run.result(0)
    if fault == 'account':
        run.batch.binding = Binding(456, 'offline')
    elif fault == 'run':
        run.batch.run_id = 'second'
    elif fault == 'session':
        run.batch._game_session = replace(run.batch._game_session, creation_operation_id='next')
    elif fault == 'invalid':
        run.batch.invalidate_game_session()
    elif fault == 'pause':
        run.batch.stopped.paused_seconds += 1
    assert run.visit(1) and run.runtime.actions.count('entry') == 2


@pytest.mark.parametrize('actual', [
    None, {}, reward('黎明火轮α赞颂×1'), reward('阿尔法金币×20\n未知物品×1'), reward('阿尔法金币'),
    dict(reward('阿尔法金币×250'), same_frame=False), dict(reward('阿尔法金币×20'), native={}),
    dict(reward('阿尔法金币×500'), signature=['获得道具', '阿尔法金币×500', '未知物品×3']),
])
def test_new_equipment_or_unknown_item_rows_force_recheck(monkeypatch, actual):
    run = Battles(monkeypatch)
    run.visit(0)
    run.result(0)
    state.item_reward(run.batch, run.route, run.route.nodes[0], actual)
    state.item_reward(run.batch, run.route, run.route.nodes[0], reward('阿尔法金币×500'))
    assert run.visit(1) and run.runtime.actions.count('entry') == 2


@pytest.mark.parametrize('change,recheck', [
    (None, False), ({}, False), (dict(name='治疗型职能的选择印记', relic_id=None), False),
    (dict(name='黎明火轮α赞颂', relic_id=None), True), (dict(verified=False), True),
    (dict(inventory_added=False), True), (dict(relic_id=12003), True), (dict(currency='jewels'), True),
    (dict(item_id='7:10601:1:0:11001'), True),
])
def test_only_verified_run_shop_relics_and_imprints_preserve_the_result(monkeypatch, change, recheck):
    run = Battles(monkeypatch, (2, 7, 2))
    run.visit(0)
    run.result(0)
    purchase = dict(verified=True, binding=run.batch.binding.payload(), enter_id=7, inventory_added=True,
                    item_id='7:10301:1:0:11001',
                    currency='run_coins', name='加速玉饰', relic_id=11001)
    run.shop(1, [] if change is None else [dict(purchase, **change)])
    assert run.visit(2) is recheck


def test_reuse_does_not_bypass_team_read_or_missing_entry(monkeypatch):
    run = Battles(monkeypatch)
    run.visit(0)
    run.result(0)
    run.runtime.entry = False
    assert not run.visit(1)
    assert run.events[-1][1]['result'] == 'skipped'
    run.result(1)
    run.runtime.entry = True
    assert run.visit(2) and run.runtime.actions.count('entry') == 2


def test_an_unowned_dialog_is_never_a_reuse_result(monkeypatch):
    run = Battles(monkeypatch)
    run.visit(0)
    run.result(0)
    run.runtime.stage = 'main'
    with pytest.raises(BatchStopped, match='special_equipment_unowned_dialog'):
        run.visit(1)
    assert len(run.events) == 1 and len(run.transactions) == 4


@pytest.mark.parametrize('kind,block_type', [('NORMAL', 2), ('EX', 3), ('BOSS', 8)])
def test_same_block_retry_or_boss_fallback_rechecks_even_if_the_team_did_not_change(monkeypatch, kind, block_type):
    run = Battles(monkeypatch, (block_type,))
    assert run.visit(0, kind=kind)
    run.result(0, outcome='defeated')
    assert run.visit(0, kind=kind, retry=0 if kind == 'BOSS' else 1, fallback=kind == 'BOSS')
    assert run.runtime.actions.count('entry') == 2


def test_new_attempt_does_not_rearm_unknown_final_confirmation(monkeypatch):
    run = Battles(monkeypatch, freeze='equip_confirm')
    with pytest.raises(BatchStopped, match='special_equipment_result_unknown'):
        run.visit(0)
    with pytest.raises(BatchStopped, match='special_equipment_already_attempted'):
        run.visit(0, retry=1)
    run.batch.invalidate_game_session()
    with pytest.raises(BatchStopped, match='special_equipment_already_attempted'):
        run.visit(0, retry=1)
    assert run.runtime.actions.count('equip_confirm') == 1


@pytest.mark.parametrize('strategy', [dict(special_equipment_mode='off'),
    dict(special_equipment_mode='auto_equip', special_equipment_battles=['EX', 'BOSS'])])
def test_disabled_normal_battles_do_not_install_tracking_or_probe_the_owner(monkeypatch, strategy):
    run = Battles(monkeypatch)
    run.batch.settings = Settings.parse(dict(version=1, goals=[dict(guild_id=1, clears=1)], strategy=strategy))
    run.batch.game_session = lambda route: pytest.fail('disabled tracking')
    assert not run.visit(0)
    assert not hasattr(run.batch, '_equipment_battle') and not run.runtime.actions


def test_reuse_does_not_bypass_an_unstable_current_formation(monkeypatch):
    run = Battles(monkeypatch)
    run.visit(0)
    run.result(0)
    original = run.runtime._run
    def unstable(*args, **kwargs):
        observation, receipt = original(*args, **kwargs)
        return dict(observation, team_stable=False), receipt
    run.runtime._run = unstable
    with pytest.raises(BatchStopped, match='special_equipment_timeout'):
        run.visit(1)
    assert len(run.events) == 1 and len(run.transactions) == 4


def test_new_protocol_route_with_the_same_prefix_requires_one_fresh_check(monkeypatch):
    run = Battles(monkeypatch)
    run.visit(0)
    run.result(0)
    run.route = replace(run.route)
    run.batch._game_session = replace(run.batch._game_session, route=run.route)
    assert run.visit(1)
    run.result(1)
    assert not run.visit(2)
    assert [row['result'] for _, row in run.events] == ['confirmed', 'confirmed', 'reused']


def test_ordinary_still_checks_all_members_and_starts_once_per_node(monkeypatch):
    from pcr_maa.labyrinth import autoplay, relics, roles
    from pcr_maa.labyrinth.scene import Scene
    from test_labyrinth_autoplay import receipt
    from test_labyrinth_team_unfindable113 import Optimizer

    run = Battles(monkeypatch)
    starts, reads = [], []
    def read(batch, page, **kwargs):
        reads.append(page)
        return dict(selected=run.roles, boss_tab=None,
                    members=[dict(trusted=True, character_id=unit) for unit in run.roles]), receipt()
    def dispatch(suffix, params, **kwargs):
        assert suffix == 'StartOnce' and kwargs['input']
        starts.append(params['expected_selected'])
        return None, receipt(action=True)
    sequence = iter(range(2, 200))
    def stamp(**fields):
        return dict(verified=True, frame=next(sequence), binding=run.batch.binding.payload(), **fields)
    monkeypatch.setattr(roles, 'configured_optimizer', lambda *args: Optimizer(run.roles))
    monkeypatch.setattr(special_equipment, 'equipment_runtime', lambda owner: run.runtime)
    actions = autoplay.MaaRunActions.__new__(autoplay.MaaRunActions)
    actions.batch, actions.tasker, actions.stamp = run.batch, NS(), stamp
    actions.characters = NS(read=read, run=dispatch)
    actions.runtime = NS(observe=lambda **kwargs: Scene('battle_victory', receipt(), {}))
    actions.combat_kind = 'normal_challenge'
    actions.owned, actions.role_pending, actions.context_basis = run.roles, [], {}
    actions.failed_teams, actions.last_failed_team, actions.retry_numbers = {}, {}, {}
    actions.force_multi_blocks, actions.item_results_seen = set(), set()
    actions._context = lambda *a, **kw: roles.Context()
    known = iter([reward('阿尔法金币×200'), {}])
    monkeypatch.setattr(relics, 'read_item_reward', lambda *a, **kw: next(known))
    for index, node in enumerate(run.route.nodes):
        before = len(reads)
        assert actions.prepare_team(run.route, node)['team'] == run.roles
        assert actions.start_battle(run.route, node)['outcome'] == 'won'
        assert len(reads) - before >= 3
        if index < 2:
            actions.item_scene(Scene('item_reward', receipt(), {}), run.route, node, apply=True)
    assert starts == [run.roles] * 3
    assert [fields['result'] for event, fields in run.events if event == 'equipment'] == [
        'confirmed', 'reused', 'confirmed']
    assert run.runtime.actions.count('entry') == 2
    assert sum(op == 'battle_start' for op, _ in run.transactions) == 3
