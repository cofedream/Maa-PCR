"""The background worker sees values, never a device or permission to act."""
from dataclasses import replace
from threading import Event
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import autoplay
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.battle_work import BattleWork, Match, ordinary_pool, prefer
from pcr_maa.labyrinth.calculator import Trial
from pcr_maa.labyrinth.routes import Route
from pcr_maa.labyrinth.scene import Scene
from pcr_maa.labyrinth.shop_budget import Stop
from test_labyrinth_battle_runtime import case, arrive, stage
from test_labyrinth_battle_selection import formation, select


class Local:
    def __init__(self):
        self.calls = []
        self.closed = self.cancelled = False

    def open(self):
        pass

    def compare(self, quest, ctx, teams, enhancements, guild, *, equip=False):
        waves = quest if isinstance(quest, tuple) else (quest,)
        ids = tuple(w['quest_id'] for w in waves)
        assert ctx['quest_id'] in ids
        self.calls.append((ids, tuple(teams), ctx['alpha_rupee'], enhancements))
        n = 3*len(waves)
        return [Trial(team, n, n, 43+i, 2., 500+50*i) for i, team in enumerate(teams)]

    def cancel(self):
        self.cancelled = True

    def close(self):
        self.closed = True


def match(c, **params):
    return replace(Match(('run', 1), c.ctx, 'EX', 5, (11, 21, 31, 41), 'smart_score',
                         1, frozenset()), **params)


@pytest.fixture
def worker():
    work = BattleWork(Local())
    work.warming.result(2)
    yield work
    work.close()
    assert work.calculator.closed and work.calculator.cancelled


def test_hidden_normal_uses_three_samples_and_keeps_verified_team(case, worker, tmp_path):
    c = case
    c.node = replace(c.node, block_type=2)
    c.route = c.runner.route = Route(7, (c.base, c.node), (c.base, c.node), 'protocol')
    c.session = c.batch._game_session = replace(c.session, route=c.route)
    c.actions.combat_kind = 'normal_challenge'
    c.planner.work = c.batch.battle_work = worker
    c.batch.port.battle_enhancements = lambda enter_id: (11, 21, 31, 41)
    for i in range(6):
        c.rows['quests'][i+1] = dict(quest_id=i+1, quest_type=1, area=5, wave_total_hp=10+i)
    c.chars.tabs[1] = list(c.roster[:5])
    c.planner.previous = tuple(c.long[:5])
    assert ordinary_pool(c.models, 5) == (2, 4, 6)
    assert not stage(c)
    c.runner.cursor = autoplay.RunCursor(index=1)
    c.runner.confirmed_nodes.append(c.node.block_id)
    c.actions.observe_encounter(Scene('normal_challenge', {}, {}), c.node)
    worker.current.simulation.result(2)
    result = c.actions.prepare_team(c.route, c.node)
    assert result['team'] == list(c.roster[:5])
    assert not c.captures and len(c.calls) == 1
    assert [row[0] for row in worker.calculator.calls] == [(2, 4, 6)]
    summary = c.planner.summary
    assert summary['identity'] == 'normal_pool' and summary['precomputed']
    assert summary['simulated'] == 2 and summary['trials'] == 18 and summary['wins'] == 9
    stats = c.batch.statistics
    stats.begin(tmp_path, 13, 5, 5, c.route, c.settings.policy)
    stats.event('formation', block_id=c.node.block_id, teams=[result['team']], **summary)
    assert stats._record['events'][-1].items() >= summary.items()
    c.batch.port.battle_enhancements = lambda enter_id: (11, 31, 41)
    with pytest.raises(BatchStopped):
        c.planner.selector.check_current()


def test_ex_uses_verified_roster_without_repeating_filter_or_ranking(case, worker, monkeypatch):
    from pcr_maa.labyrinth import encounters
    monkeypatch.setattr(encounters, 'scan_effective', lambda *a, **kw: pytest.fail('redundant filter'))
    c = case
    c.planner.work = worker
    c.batch.port.battle_enhancements = lambda enter_id: ()
    arrive(c)
    first = worker.current
    first.simulation.result(2)
    c.chars.tabs[1] = list(c.roster[-5:])
    c.actions.prepare_team(c.route, c.node)
    assert c.planner.summary['precomputed'] and c.planner.summary['simulation'] == 'adopted'
    assert [q[2] for q in c.calls] == [()]
    assert not c.actions.effective_ids and c.actions.context_basis['effective_ids'] == 'model_full_roster'


@pytest.mark.parametrize('different', [False, True])
def test_multi_target_wave_needs_matching_protocol_and_active_screen(worker, different):
    c = formation(boss=True, area=3, single=True)
    qid = c.ctx['quest_id']
    c.live['observed_enemy'] = dict(identity='protocol_wave', enter_id=c.key[0], block_id=c.key[1],
                                    server_quest_id=qid+int(different), challenge='boss_challenge')
    c.selector.work = worker
    c.selector.match = lambda ctx, n, rejected, effective, held: match(c, kind='BOSS', effective=effective)
    assert bool(select(c)) == (not different)
    assert len(worker.calculator.calls) == (not different)


@pytest.mark.parametrize('field', ['context', 'scope', 'rejected', 'guild', 'enhancements', 'mode'])
def test_new_state_discards_queue(worker, field):
    c = formation()
    first = match(c)
    job = worker.prepare(c.models, first)
    job.simulation.result(2)
    values = dict(context=dict(c.ctx, alpha_rupee=800), scope=('run', 2), rejected=frozenset({tuple(c.long[:5])}),
                  guild=8, enhancements=(11,), mode='stable')
    second = replace(first, **{field: values[field]})
    groups, info = worker.decide(c.models, second)
    assert job.cancelled.is_set() and groups == (tuple(c.long[-5:]),)
    assert len(c.calls) == 2 and not info['precomputed'] and info['simulation'] == 'adopted'
    assert len(worker.calculator.calls) == 2


@pytest.mark.parametrize('reason', ['failed', 'timeout', 'enhancements', 'no_win'])
def test_optional_failure_keeps_r3(worker, reason):
    c = formation()
    def simulate(quest, ctx, teams, *args, **kwargs):
        if reason == 'failed':
            raise ValueError('invalid_result')
        if reason == 'timeout':
            raise TimeoutError
        return [Trial(t, 0, 3, 0, 0, 0) for t in teams]
    worker.calculator.compare = simulate
    groups, info = worker.decide(c.models, match(c, enhancements=None if reason=='enhancements' else (11,)))
    assert info['simulation'] == reason and groups == (tuple(c.long[-5:]),)


def test_no_wait_for_cold_assets_and_cancel_on_close():
    c = formation()
    stop = Event()
    calculator = Local()
    calculator.open = lambda: stop.wait(5)
    calculator.cancel = stop.set
    work = BattleWork(calculator)
    try:
        _, info = work.decide(c.models, match(c))
        assert info['simulation'] == 'warming' and not stop.is_set()
    finally:
        work.close()
    assert calculator.closed and stop.is_set() and not calculator.calls


def test_switch_only_for_real_basket_gain_or_sufficient_time():
    c = formation()
    current, change = tuple(c.long[:5]), tuple(c.long[-5:])
    m = match(c, current=current, kind='NORMAL', shops=((Stop(5, 0),), 100, 0))
    before, after = Trial(current, 3, 3, 35, 1, 270), Trial(change, 3, 3, 42, 1, 290)
    assert prefer(m, [before, after]) == before
    enough = replace(after, coins=300)  # 900 + 300 can buy the first imprint
    assert prefer(m, [before, enough]) == enough
    assert prefer(m, [before, replace(enough, wins=2)]) == before
    assert prefer(replace(m, mode='fast', swap_seconds=9), [before, enough]) == before
    assert prefer(replace(m, mode='fast', swap_seconds=3), [before, after]) == after


@pytest.mark.parametrize('defeat', [True, False])
def test_only_a_confirmed_loss_can_reuse_a_predicted_retry(case, worker, defeat):
    c = case
    c.planner.work = worker
    c.batch.port.battle_enhancements = lambda enter_id: (11, 21)
    arrive(c)
    c.chars.tabs[1] = list(c.roster[-5:])
    c.actions.prepare_team(c.route, c.node)
    receipt = dict(tasker_inited=True, native_ok=True, task_id=5, nodes=[dict(completed=True)])
    sent = []
    def send(name, params, *, input):
        assert name == 'StartOnce' and input
        sent.append(params['expected_selected'])
        return {}, receipt

    def observe(**kwargs):
        pending = worker.current
        assert pending.match.retry == 1
        assert pending.match.rejected == frozenset([tuple(c.long[-5:])])
        assert not c.actions.failed_teams and not c.planner.losses and not c.actions.retry_numbers
        pending.simulation.result(2)
        return Scene('battle_defeat' if defeat else 'battle_victory', receipt, {})

    c.chars.run = send
    c.actions.runtime.observe = observe
    with c.batch.journal.locked():
        c.actions.start_battle(c.route, c.node)
    assert sent == [list(c.roster[-5:])]
    if defeat:
        job = worker.current
        c.actions.record_defeat(c.route, c.node)
        c.actions.retry_numbers[c.node.block_id] = 1
        c.actions.observe_encounter(Scene('ex_challenge', {}, {}), c.node)
        assert worker.current is job
    else:
        assert worker.current is None and not c.actions.failed_teams


@pytest.mark.parametrize('gap', ['marks', 'gold', 'relics', 'effective', 'ex_panel', 'conflict'])
def test_r3_ignores_previous_filter_and_only_simulates_confirmed_inputs(case, worker, monkeypatch, gap):
    from pcr_maa.labyrinth import battle_enemy, battle_inventory, encounters
    c = case
    c.planner.work = worker
    c.batch.port.battle_enhancements = lambda enter_id: (11, 21, 31)
    if gap == 'marks':
        c.actions.stack_conflicts.add('守备')
        c.models.mark_stacks_for_relics = lambda ids: [0, 0, 0, 0, 1]
    elif gap == 'gold':
        c.hud.pop('gold')
        c.hud['gold_verified'] = False
    elif gap == 'relics':
        c.hud['relics'] = 2
        monkeypatch.setattr(battle_inventory, 'read_relics', lambda *args, **kwargs: None)
    elif gap == 'effective':
        monkeypatch.setattr(encounters, 'scan_effective', lambda *a, **kw: pytest.fail('redundant filter'))
        c.actions.effective_ids = (c.roster[0],)  # Never reuse a previous encounter's filter.
    else:
        reason = 'enemy_panel_unreadable' if gap == 'ex_panel' else 'enemy_not_full'
        monkeypatch.setattr(battle_enemy, 'capture_enemy', lambda *args, **kw: dict(reason=reason))
    assert stage(c) is (gap == 'relics')
    c.runner.cursor = autoplay.RunCursor(index=1)
    c.runner.confirmed_nodes.append(c.node.block_id)
    c.actions.observe_encounter(Scene('ex_challenge', {}, {}), c.node)
    c.chars.tabs[1] = list(c.roster[-5:])
    if gap == 'conflict':
        assert not c.planner.enemy and not c.calls
        return
    c.actions.prepare_team(c.route, c.node)
    assert c.planner.summary['selection'] == 'model'
    assert c.planner.summary['identity'] == ('ex_pool' if gap == 'ex_panel' else 'panels_only')
    assert 'R3' in c.notes[-1]
    if gap == 'effective':
        assert c.calls[-1][2] == () and not c.actions.effective_ids
        assert c.planner.summary['simulation'] == 'adopted'
        return
    assert c.planner.summary['simulation'] == 'partial'
    assert not worker.calculator.calls
    if gap == 'gold':
        assert c.calls[-1][0]['alpha_rupee'] == 0
    if gap == 'marks':
        assert c.calls[-1][0]['mark_stacks'][4] == 1
    if gap == 'relics':
        assert c.planner.inventory == (12001,) and not c.planner.known_relics
    c.actions.owned.reverse()
    with pytest.raises(BatchStopped):
        c.planner.selector.check_current()


@pytest.mark.parametrize('kind', ['normal_challenge', 'ex_challenge'])
def test_typed_event_uses_r3_only_after_challenge(case, worker, monkeypatch, kind):
    from pcr_maa.labyrinth import event_context
    monkeypatch.setattr(event_context, 'protocol_forecast', lambda *args: NS(battle={}))
    c = case
    c.planner.work = worker
    c.batch.port.battle_enhancements = lambda enter_id: ()
    c.node = replace(c.node, block_type=5)
    c.route = c.runner.route = Route(7, (c.base, c.node), (c.base, c.node), 'protocol')
    c.session = c.batch._game_session = replace(c.session, route=c.route)
    c.actions.combat_kind = kind
    for i in range(6):
        c.rows['quests'][i+1] = dict(quest_id=i+1, quest_type=1, area=5, wave_total_hp=10+i)
    assert not stage(c) and worker.current is None
    c.runner.cursor = autoplay.RunCursor(index=1)
    c.runner.confirmed_nodes.append(c.node.block_id)
    c.actions.observe_encounter(Scene(kind, {}, {}), c.node)
    c.chars.tabs[1] = list(c.roster[-5:])
    c.actions.prepare_team(c.route, c.node)
    assert c.planner.summary['selection'] == 'model'
    assert c.planner.summary['simulation'] == 'partial'
    assert not worker.calculator.calls and not c.captures


@pytest.mark.parametrize('online', [True, False])
def test_r3_lead_survives_legacy_vanguard_veto(worker, online):
    c = formation(boss=True, single=True)
    c.rules.eligible = lambda group, ctx: False
    c.selector.work = worker
    c.selector.match = lambda ctx, n, rejected, effective, held: match(
        c, kind='BOSS', estimate='' if online else 'inventory')
    assert select(c)
    assert c.selector.last['teams'] == [list(c.roster[-5:])]
    assert c.selector.last['simulation'] == ('adopted' if online else 'partial')


@pytest.mark.parametrize('owned', [True, False])
def test_protocol_boss_direct_return_uses_a_full_disjoint_trio_after_loss(worker, owned):
    from test_labyrinth_battle_boss import multi
    c = multi(size=15)
    c.batch.settings.strategy.boss_mode = 'single'
    c.live['observed_enemy'] = dict(identity='protocol_retry', enter_id=c.key[0], block_id=c.key[1],
                                    server_quest_id=c.ctx['quest_id'], challenge='team')
    c.live['prior_losses'] = [c.roster[:5]] if owned else []
    c.selector.work = worker
    c.selector.match = lambda ctx, n, rejected, effective, held: match(
        c, requested=n, kind='BOSS', rejected=rejected)
    plan = select(c, requested=3)
    if not owned:
        assert not plan and not worker.calculator.calls
        return
    assert c.selector.last['source'] == 'model'
    assert len(plan.teams) == 3 and set().union(*(t.members for t in plan.teams)) == set(c.roster)
    assert list(c.roster[:5]) not in c.selector.last['teams']


@pytest.mark.parametrize('size', [6, 9, 10, 13, 14])
def test_short_boss_roster_keeps_r3_and_only_last_reserve_can_be_partial(worker, size):
    from test_labyrinth_battle_boss import multi
    c = multi(size=size)
    c.selector.work = worker
    c.selector.match = lambda ctx, n, rejected, effective, held: match(
        c, requested=n, kind='BOSS', rejected=rejected, estimate='inventory')
    plan = select(c, requested=3)
    assert c.selector.last['source'] == 'model'
    assert c.selector.last['simulation'] == 'partial'
    assert [len(t.members) for t in plan.teams] == [min(5, size-i) for i in range(0, size, 5)]
    assert set().union(*(t.members for t in plan.teams)) == set(c.roster)
    assert list(plan.teams[0].members) == list(c.roster[-5:])


def test_equal_simulated_wins_break_double_tank_hold_but_a_real_win_is_first():
    first, other = (1,2,3,4,5), (2,3,4,5,6)
    units = {u:dict(role_id=7 if u in (1,2) else 1) for u in range(1,7)}
    request = match(formation(), current=first, kind='NORMAL')
    old = Trial(first, 9, 9, 48, 2, 740)
    new = Trial(other, 9, 9, 55, 2, 800)
    assert prefer(request, [old, new], units) is new
    assert prefer(request, [old, replace(new, wins=8)], units) is old


def test_relogin_changes_real_training_even_while_inventory_stays_the_same(worker):
    c = formation()
    worker.calculator.training = object()
    pending = worker.prepare(c.models, match(c))
    pending.simulation.result(2)
    worker.calculator.training = object()
    _, result = worker.decide(c.models, match(c))
    assert pending.cancelled.is_set() and not result['precomputed'] and len(c.calls) == 2


def test_unfinished_request_never_holds_up_the_next_encounter(worker):
    c = formation()
    entered, release = Event(), Event()
    def loading(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return []
    worker.calculator.compare = loading
    before = worker.prepare(c.models, match(c))
    assert entered.wait(2)
    try:
        groups, result = worker.decide(c.models, match(c, scope=('next', 2)))
        assert groups and before.cancelled.is_set() and not before.simulation.done()
        assert result['simulation'] == 'busy'
    finally:
        release.set()


def test_probe_never_selects_or_delays_a_real_team(case, worker):
    wait, started = Event(), Event()
    def probe(quest):
        started.set()
        wait.wait(3)
        return [Trial((123,), 1, 1, 90, 0, 1500)]
    worker.calculator.probe = probe
    worker.prime(NS(catalog=NS(rows={'quests': {770110101: {'area': 1}}})))
    assert started.wait(1)
    try:
        groups, report = worker.decide(case.models, match(case))
        assert report['simulation'] == 'busy' and (123,) not in groups
    finally:
        wait.set()
    worker.draining.result(2)
    _, report = worker.decide(case.models, match(case))
    assert report['simulation'] == 'adopted' and report['samples'] == 3


def test_cache_owned_by_clan_uses_r3_without_waiting_or_probing(case):
    from pcr_maa.clan_calculator_runtime import CacheBusy
    calc = Local()
    def occupied():
        raise CacheBusy('occupied')
    calc.open = occupied
    worker = BattleWork(calc)
    try:
        with pytest.raises(CacheBusy):
            worker.warming.result(1)
        _, report = worker.decide(case.models, match(case))
        assert report['simulation'] == 'busy' and not calc.calls
    finally:
        worker.close()


def test_ex_variant_uses_observed_strength_for_r3_but_keeps_the_real_block(case, worker, monkeypatch):
    from pcr_maa.labyrinth import battle_enemy
    c = case
    c.planner.work = worker
    c.batch.port.battle_enhancements = lambda enter_id: (11, 21, 31)
    local, sample = c.ctx['quest_id'], 770420101
    c.rows['quests'][sample] = dict(c.rows['quests'][local], area=4, quest_id=sample)
    monkeypatch.setattr(battle_enemy, 'capture_enemy', lambda *a, **kw: dict(
        reason='enemy_stats_mismatch', quest_id=None, observed_enemy=None, ex_sample=(local, sample)))
    assert not stage(c)
    c.runner.cursor = autoplay.RunCursor(index=1)
    c.runner.confirmed_nodes.append(c.node.block_id)
    c.actions.observe_encounter(Scene('ex_challenge', {}, {}), c.node)
    assert c.planner.enemy and c.planner.enemy['quest_id'] == local
    c.chars.tabs[1] = list(c.roster[-5:])
    c.actions.prepare_team(c.route, c.node)
    assert c.planner.summary['selection'] == 'model' and c.planner.summary['simulation'] == 'partial'
    assert not worker.calculator.calls and not c.rules.calls
    assert c.calls[-1][0] == dict(c.ctx, area=4, quest_id=sample)
    assert c.planner._current()['context'] == c.ctx
    assert c.planner.enemy['observed_enemy']['block_id'] == c.node.block_id
    assert '同阵容' in c.notes[-1] and 'R3' in c.notes[-1]
