"""Score consent, identity and run-wide accounting. No device or network."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth.batch import Batch, BatchStopped
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.records import RunRecord
from pcr_maa.labyrinth.routes import Policy, Node, Route
from pcr_maa.labyrinth.score_budget import ScoreBudget
from pcr_maa.labyrinth.score_run import score_reason, map_assets, strategy_key
from pcr_maa.preset_execution import Journal
from test_labyrinth import Port
from test_labyrinth_protocol_planning import summaries


def settings(*, goals=None, **changes):
    params = dict(mode='smart_score', target_score=45000, score_action='opening')
    params.update(changes)
    return Settings.parse(dict(version=1, difficulty=1, goals=goals or [dict(guild_id=1, clears=1)], route=params))


def historical_settings(**changes):
    # Archived forecast fixtures still replay their original scoring rules.
    # Player settings always use the current single opening filter.
    params = dict(mode='smart_score', target_score=45000, score_action='opening')
    params.update(changes)
    return Settings((Goal(1, 1),), difficulty=1, policy=Policy(**params))


class Maps(Port):
    active = False
    defeated_left = 0

    def top(self):
        if self.active:
            return self.observe(enter_id=self.enter_id, guild_id=self.guild,
                                difficulty=self.difficulty, fresh_start=False)
        return super().top()

    def enter(self, guild, difficulty, oid):
        self.active = True
        return super().enter(guild, difficulty, oid)

    def play(self, route, batch):
        if self.defeated_left:
            self.defeated_left -= 1
            return self.observe(enter_id=route.enter_id, guild_id=self.guild, difficulty=self.difficulty,
                                outcome='defeated', clear_verified=False, failure_verified=True)
        self.active = False
        return super().play(route, batch)

    def resume_failed_run(self, enter_id):
        assert enter_id == self.enter_id

    def retire(self, enter_id, oid):
        assert self.active and enter_id == self.enter_id
        self.active = False
        return super().retire(enter_id, oid)


def run(root, config, port=None, **kwargs):
    port = port or Maps()
    lines = []
    batch = Batch(config, port, Journal(root), port.binding, log=lines.append, **kwargs)
    outcome = batch.run()
    data = (root / 'runs' / batch.run_id / 'events.jsonl').read_text(encoding='utf-8')
    return outcome, [json.loads(v) for v in data.splitlines()], lines


@pytest.mark.parametrize('target', [0, 40000, 45000, 50000, 39801, 999999])
@pytest.mark.parametrize('action', ['hint', 'opening', 'continuous'])
def test_score_settings_round_trip_and_legacy_switch_veto(action, target):
    s = settings(score_action=action, target_score=target)
    assert s.reroll is (action != 'hint' and target > 0)
    assert s.policy.target_score == (target or 12000)
    assert s.policy.score_screening == 'smart'
    assert s.policy.score_action == ('opening' if s.reroll else 'hint')
    assert Settings.parse(s.payload()) == s
    assert Settings.parse(dict(s.payload(), reroll=False)).reroll is False
    assert dict(s.payload()['route'], mode='value') != Settings((Goal(1, 1),)).payload()['route']
    with pytest.raises(ValueError, match='invalid_route_policy'):
        Settings.parse(dict(s.payload(), route=dict(s.payload()['route'], mode='score')))


@pytest.mark.parametrize('field,value', [
    ('score_action', None), ('score_action', 'auto'), ('score_screening', 'probability'),
    ('score_min_probability', 0), ('score_min_probability', 101), ('score_min_probability', 5.0),
    ('score_max_rerolls', True), ('score_max_rerolls', -1), ('score_max_rerolls', 10000),
    ('score_ticket_limit', 0), ('score_ticket_limit', False), ('score_ticket_limit', 10001),
    ('score_time_limit', 59), ('score_time_limit', 86_401), ('score_time_limit', 60.0),
    ('score_estimate_filter', 'true'), ('score_estimate_filter', 1), ('min_ex_battles', 17),
])
def test_budget_and_permission_inputs_are_explicit(field, value):
    with pytest.raises(ValueError):
        settings(**{field: value})


def report(**overrides):
    base = dict(complete=True, offset=0, target_score=44000, confirmed_score=0,
                expected_score=39800, upper_score=41800, map_expected_score=39800,
                map_upper_score=42000, map_upper_certified=False, samples=0)
    return dict(base, **overrides)


def test_protect_known_39800_to_44000_counterexample_and_better_unselected_paths():
    policy = historical_settings(target_score=44000, score_estimate_filter=True).policy
    assert score_reason(policy, report()) == 'upper_unknown'
    assert score_reason(policy, report(complete=False)) == 'incomplete'
    assert score_reason(policy, report(target_score=100)) == 'incomplete'
    assert score_reason(policy, report(map_upper_score=44000)) == 'possible'
    assert score_reason(policy, report(map_upper_certified=True)) == 'upper_below'
    assert score_reason(policy, report(confirmed_score=44000)) == 'target_met'
    assert score_reason(policy, report(confirmed_score=45000)) == 'target_met'
    higher = replace(policy, target_score=44001)
    low = report(target_score=44001)
    assert score_reason(higher, low) == 'estimate_low'
    assert score_reason(higher, dict(low, offset=2)) == 'upper_unknown'
    assert score_reason(higher, dict(low, map_expected_score=39801)) == 'upper_unknown'
    assert score_reason(higher, dict(low, map_upper_score=44001)) == 'possible'
    assert score_reason(replace(higher, score_estimate_filter=False), low) == 'upper_unknown'


def test_strict_requires_all_paths_and_uses_unrounded_upper_not_raw_hit_rate():
    policy = historical_settings(target_score=44000, score_estimate_filter=True, score_screening='strict').policy
    assert score_reason(policy, report()) == 'probability_unknown'
    row = report(samples=80, probability_percent=0., probability_upper_percent=4.6,
                 map_probability_upper_percent=5.)
    assert score_reason(policy, row) == 'upper_unknown'
    assert score_reason(policy, dict(row, map_probability_upper_percent=4.99999)) == 'probability_low'
    for key, value in (('probability_percent', False), ('samples', 29), ('samples', 0),
                       ('map_probability_upper_percent', None), ('map_probability_upper_percent', float('nan')),
                       ('map_probability_upper_percent', -1), ('probability_upper_percent', 8)):
        assert score_reason(policy, dict(row, **{key: value})) == 'probability_unknown'


@pytest.mark.parametrize('changes', [
    dict(score_action='hint', score_estimate_filter=True), dict(score_max_rerolls=0),
    # This D1 fixture predicts 5,100. Old controls never change the current
    # opening rule; a qualifying map can start even without enhancement data.
    dict(score_ticket_limit=1, target_score=6100), dict(score_estimate_filter=False, target_score=6100),
    dict(target_score=0), dict(score_screening='strict', target_score=6100),
])
def test_no_automatic_retirement_without_consent_evidence_or_spare_budget(tmp_path, changes):
    config = settings(**dict(dict(score_estimate_filter=True), **changes))
    port = Maps()
    result, rows, lines = run(tmp_path, config, port)
    assert result['batch_complete'] and port.enters == 1 and port.retires == 0
    assert not any(r['stage'] in ('score_retry', 'score_retired') for r in rows)
    assert any('智能冲分' in s for s in lines)
    assert not any('开图上限' in s or '用券上限' in s for s in lines)
    item, = summaries(tmp_path)
    assert item['mode'] == 'smart_score' and item['outcome'] == 'cleared'
    assert item['smart_score']['probability_percent'] is None


def test_cross_goal_budget_and_final_playable_map_not_discarded(tmp_path):
    from pcr_maa.labyrinth.snapshots import OpeningSnapshot
    from test_labyrinth import handoff_map_nodes

    # First D1 map predicts 5,100. Both following maps add an EX in area 2,
    # reaching exactly 6,200, the minimum required for a 7,200 target.
    config = settings(goals=[dict(guild_id=1, clears=1), dict(guild_id=2, clears=1)],
                      target_score=7200, score_ticket_limit=1, score_max_rerolls=1)
    config = replace(config, max_attempts=1)

    class Enhanced(Maps):
        def score_enhancements(self, enter_id):
            return ()

        def read_opening(self, enter_id):
            if self.enters == 1:
                return super().read_opening(enter_id)
            nodes = [replace(n, block_type=3) if n.block_id == 20201 else n for n in handoff_map_nodes()]
            snapshot = OpeningSnapshot.read(self.binding.account_id, enter_id,
                dict(enter_id=enter_id, guild_id=self.guild, difficulty=self.difficulty),
                dict(guild_id=self.guild, block_id=0, map_list=[n.payload() for n in nodes]))
            return self.observe(**snapshot.payload())

    port = Enhanced()
    result, rows, _ = run(tmp_path, config, port)
    assert result['completed'] == {1: 1, 2: 1} and result['batch_complete']
    assert port.enters == 3 and port.retires == 1
    assert [r['tickets'] for r in rows if r['stage'] == 'score_ticket'] == [1, 2, 3]
    assert [r['reason'] for r in rows if r['stage'] == 'score_retired'] == ['smart_low']
    assert sorted((r['outcome'], r['estimated_score']) for r in summaries(tmp_path)) == [
        ('cleared', 6200), ('cleared', 6200), ('score_retired', 5100)]
    intents = {r['operation_id']: r['operation'] for r in Journal(tmp_path).events() if r['state'] == 'in_flight'}
    for row in rows:
        if row['stage'] in ('score_ticket', 'score_retry', 'score_retired'):
            assert intents[row['operation_id']] == ('enter' if row['stage'] == 'score_ticket' else 'retire')


def test_smart_score_can_screen_past_one_hundred_without_spending_the_last_map(tmp_path):
    config = settings(score_screening='smart', min_ex_battles=1, score_max_rerolls=101, score_ticket_limit=1)
    port = Maps()
    result, rows, _ = run(tmp_path, config, port)
    assert (result['outcome'], port.enters, port.retires) == ('score_filter_reroll_limit', 102, 101)
    assert port.active and sum(row['stage']=='score_retired' for row in rows)==101


def test_maximum_screening_budget_round_trips_and_remains_bounded():
    config = settings(score_screening='smart', score_max_rerolls=9999, score_ticket_limit=10000)
    assert Settings.parse(config.payload()).policy == config.policy
    budget = ScoreBudget(config, lambda: 0)
    budget.tickets, budget.rerolls = 9999, 9998
    budget.check_retry()
    budget.rerolls += 1
    with pytest.raises(BatchStopped, match='score_reroll_limit'):
        budget.check_retry()
    budget.check_entry()
    budget.tickets += 1
    # A required new goal can still start after 9,999 retries.
    budget.check_entry()


def test_hard_filter_keeps_last_map_when_retry_count_exhausted(tmp_path):
    port = Maps()
    result, rows, _ = run(tmp_path, settings(min_ex_battles=1, score_max_rerolls=1, score_ticket_limit=1), port)
    assert (result['outcome'], port.enters, port.retires) == ('score_filter_reroll_limit', 2, 1)
    assert port.active and result['completed'] == {1: 0}
    assert [r['reason'] for r in rows if r['stage'] == 'score_retired'] == ['hard_filter']


def test_failed_attempt_is_not_a_score_rejection(tmp_path):
    port = Maps()
    port.defeated_left = 3
    config = settings(goals=[dict(guild_id=1, clears=1, mode='attempts')], target_score=5100)
    result, rows, _ = run(tmp_path, config, port)
    assert result['batch_complete'] and (port.enters, port.retires) == (1, 0)
    assert [r['stage'] for r in rows] == ['started', 'score_ticket', 'failed', 'finished']
    assert summaries(tmp_path)[0]['outcome'] == 'failed'


def test_repeated_defeats_share_reroll_limit(tmp_path):
    port = Maps()
    port.defeated_left = 3
    result, rows, _ = run(tmp_path, settings(target_score=5100, score_max_rerolls=1, score_ticket_limit=5), port)
    assert (result['outcome'], port.enters, port.retires) == ('score_reroll_limit', 2, 1)
    assert [r['reason'] for r in rows if r['stage'] == 'score_retired'] == ['defeated']
    assert result['completed'] == {1: 0}


def test_score_batch_rejects_active_run_appearing_after_preparation(tmp_path):
    port = Maps()
    port.active, port.enter_id, port.guild, port.difficulty = True, 42, 1, 1
    result, rows, _ = run(tmp_path, settings(score_estimate_filter=True), port, keep_old_run=False)
    assert result['outcome'] == 'restart_state_changed'
    assert (port.enters, port.retires) == (0, 0)
    assert not any(r['stage'] == 'score_ticket' for r in rows)


def test_enter_timeout_leaves_ticket_reserved_and_never_retries(tmp_path):
    port = Maps(unknown_enter=True)
    result, rows, _ = run(tmp_path, settings(), port)
    assert not result['batch_complete'] and port.enters == 1 and port.retires == 0
    reservation, = [row for row in rows if row['stage'] == 'score_ticket']
    last = Journal(tmp_path).last_event()
    assert last['state'] == 'in_flight' and reservation['operation_id'] == last['operation_id']
    second, _, _ = run(tmp_path, settings(), port, resume=True)
    assert second['outcome'] == 'blocked_in_flight' and port.enters == 1


def test_legacy_deadline_does_not_block_new_enter_or_retire(tmp_path):
    port = Maps()
    port.score_started_at = 40.
    config = settings(score_time_limit=60, min_ex_battles=1, score_max_rerolls=1)
    outcome, _, _ = run(tmp_path / 'startup', config, port, clock=lambda: 100.)
    assert (outcome['outcome'], port.enters, port.retires) == ('score_filter_reroll_limit', 2, 1)
    moment = [0.]

    class Expire(Maps):
        def top(self):
            if self.active:
                moment[0] = 60.
            return super().top()

    port = Expire()
    outcome, rows, _ = run(tmp_path / 'screen', config, port, clock=lambda: moment[0])
    assert outcome['outcome'] == 'score_filter_reroll_limit'
    assert (port.enters, port.retires) == (2, 1) and port.active
    assert sum(r['stage'] == 'score_retry' for r in rows) == 1


@pytest.mark.parametrize('fault', ['none', 'ticket', 'time', 'rerolls', 'missing', 'pending'])
def test_ready_resume_keeps_allowance_across_process_lifetime(tmp_path, fault):
    port = Maps()
    config = settings(score_max_rerolls=1, score_ticket_limit=1, score_time_limit=90)
    record = RunRecord(tmp_path, 'a'*32, port.binding)
    record.append('started', settings=config.payload())
    budget = ScoreBudget(config, lambda: 15., 0.)
    budget.attach(record, None)
    budget.reserve(1)
    record.append('cleared', enter_id=50, guild_id=1, difficulty=1, frame=9, completed={1: 1})
    saved = budget.snapshot()
    if fault == 'ticket':
        saved['tickets'] = 0
    if fault == 'time':
        saved['elapsed_ms'] = 0
    if fault == 'rerolls':
        saved['rerolls'] = True
    if fault == 'missing':
        saved = None
    if fault == 'pending':
        record.append('score_retry', operation_id='b'*32, guild_id=1, enter_id=50, reason='estimate_low',
                      elapsed_ms=15000, tickets=1, rerolls=1)
        record.append('failed', enter_id=51, guild_id=1, difficulty=1, frame=10, completed={1: 1},
                      failed={1: 1}, outcome='failed_max_retry')
    record.checkpoint(config.payload(), 'ready', {1: 1}, {1: int(fault == 'pending')}, score_budget=saved)
    saved = RunRecord.recover(tmp_path, port.binding, config.payload())
    assert saved and saved['run_id'] == record.run_id
    restored = ScoreBudget(config, lambda: 20., 0.)
    if fault == 'none':
        restored.attach(record, saved)
        assert restored.tickets == 1 and restored.elapsed_ms() >= 35000
        restored.reserve(1)
        assert restored.tickets == 2 and restored.rerolls == 0
    else:
        with pytest.raises(BatchStopped, match='score_budget_unknown'):
            restored.attach(record, saved)


def test_asset_conflict_drops_balance_and_stale_hud_cannot_certify():
    node = Node(10201, 1, 2, 1, 7, ())
    route = Route(1, (node,), (node,), 'protocol')
    owner = SimpleNamespace(owned=['1047', '1035'], shop_balance=((1, 10201), 0),
                            score_observation=((1, 10201), dict(gold=3000, gold_verified=True)))
    state = map_assets(owner, route, node)
    assert state['conflict'] and not state['gold_verified'] and 'gold' not in state
    assert state['units'] == 2 and state['jun_owned']
    state = map_assets(owner, replace(route, enter_id=2), node)
    assert not state.get('inventory_verified') and 'gold' not in state


def test_history_does_not_change_with_budget_and_separates_gameplay():
    config = settings()
    other = settings(score_time_limit=9000, score_screening='strict', score_ticket_limit=40)
    assert strategy_key(config) == strategy_key(other)
    assert strategy_key(config) != strategy_key(replace(config, buy_relics=False))
    assert strategy_key(config) != strategy_key(settings(min_ex_battles=2))
    old_shop = replace(config.strategy, shop_planning='adaptive', area3_shop_min_relic_rarity=3,
                       refresh_from_area=1)
    assert strategy_key(config) != strategy_key(replace(config, strategy=old_shop))
    assert strategy_key(config) == strategy_key(replace(config, strategy=replace(
        old_shop, shop_planning='legacy')))
    limited = replace(config.strategy, shop_refresh_limit=1)
    assert strategy_key(config) != strategy_key(replace(config, strategy=limited))


def test_clear_would_meet_target_despite_negative_historical_residuals():
    policy = historical_settings(target_score=44000, score_screening='strict').policy
    row = report(samples=80, probability_percent=0., probability_upper_percent=4.6,
                 map_probability_upper_percent=4.6, map_upper_score=45000,
                 upper_score=44000, expected_score=44000, conservative_score=44000)
    assert score_reason(policy, row) == 'possible'
    assert score_reason(policy, dict(row, conservative_score=41000,
                                     map_conservative_score=44000)) == 'possible'


def test_autoplay_checks_first_fork_of_new_area_and_discards_old_coordinates(tmp_path):
    from test_labyrinth_autoplay import make, route_for, receipt
    from pcr_maa.labyrinth.score_run import ScoreRun

    # Real controller loop and DAG solver, two possible steps straight after
    # the area transfer. The incumbent traverses a NORMAL, the new one an EX.
    r = route_for([1, 6, 1, 2, 6, 1, 8], [1, 1, 2, 2, 2, 3, 3])
    path = list(r.nodes)
    path[2] = replace(path[2], next_ids=(20201, 20202))
    path[-1] = replace(path[-1], quest_id=770300401)
    fork = replace(path[3], block_id=20202, row=2, block_type=3)
    route = replace(r, nodes=tuple(path), full_map=tuple(path) + (fork,))
    pages = [('map', dict(area=1)), ('relic_reward', {}), ('area_transition', {}),
             ('map', dict(area=2)), ('ex_challenge', {}), ('team', {}), ('battle_victory', {}),
             ('map', dict(area=2)), ('relic_reward', {}), ('area_transition', {}),
             ('map', dict(area=3)), ('boss_challenge', {}), ('team', {}), ('battle_victory', {}),
             ('final_clear', {}), ('home', {})]
    runner, batch, _, navigator, actions = make(tmp_path, route, pages)
    batch.settings = settings(score_action='hint')
    batch.score = ScoreRun(batch)
    batch.score.opening = route
    calibrated, fresh, lines = [], [], []
    batch.log = lines.append
    previous_owner = batch.game_session(route)
    old_locate = navigator.locate

    def locate(candidate, node):
        fresh.append((candidate, node))
        return old_locate(candidate, node)

    def calibrate(candidate, node, *, navigator=None):
        assert navigator is not None
        calibrated.append(node.block_id)
        actions.score_observation = ((candidate.enter_id, node.block_id),
                                     dict(units=10, relics=5, gold=0, inventory_verified=True, gold_verified=True))
        return dict(status='target_observed'), receipt(73)

    navigator.locate = locate
    actions.calibrate_map = calibrate
    result = runner.play(route, batch)
    assert result['clear_verified'] and result['confirmed_nodes'] == [10101, 10201, 20101, 20202, 20301, 30101, 30201]
    assert calibrated == [10101, 20101, 20202, 30101]
    assert batch.score.report['inventory_verified'] and batch.score.report['offset'] == 6
    assert batch.score.changes == 1 and any('201' in line or '20202' in line for line in lines)
    assert len(fresh) == 1 and fresh[0][0].nodes[3] == fork and fresh[0][1].block_id == 20101
    assert previous_owner is not batch.game_session(runner.route)
    with pytest.raises(BatchStopped, match='game_session_unknown'):
        batch.require_game_session(previous_owner, route)


@pytest.mark.parametrize('left,right,expected', [
    ([1, 31, 41], ['41', '31', 1], (31, 41)),
    ([], [], ()), ([1, 2], [1, 2], ()), (None, [], None),
    ([True, 21], [1, 21], None), (['11', '21'], [11, 2], None),
    ([11, 21], [11, 21, 31], None), ([0, 31], [0, 31], None),
    ([11, 21, 31, 41], [11, '21', 31, 41], (11, 21, 31, 41)),
    ([21, 2**32], [21, 2**32], None), ('11', '11', None),
    ([11, None], [11, None], None), ([11, 21.0], [11, 21.0], None),
])
def test_same_session_enhancement_lists_are_all_or_unknown(left, right, expected):
    from pcr_maa.labyrinth.acquisition import _score_enhancements

    assert _score_enhancements(dict(labyrinth_enhance_node_list=left),
                               dict(labyrinth_enhance_node_list=right)) == expected


def test_opening_uses_only_economic_upgrades_fetched_for_current_enter(tmp_path):
    class Enhanced(Maps):
        def score_enhancements(self, enter_id):
            assert enter_id == self.enter_id and self.active
            return 11, 21, 31, 41

    config = settings(score_action='hint')
    a = tmp_path / 'unknown'
    b = tmp_path / 'known'
    run(a, config)
    result, _, lines = run(b, config, Enhanced())
    original, = summaries(a)
    improved, = summaries(b)
    assert result['batch_complete'] and any('商店折扣' in line for line in lines)
    assert improved['estimated_score'] == original['estimated_score'] + 200
    assert improved['smart_score']['strategy_key'] != original['smart_score']['strategy_key']


def test_resume_does_not_charge_startup_twice_or_charge_an_active_pause(tmp_path):
    from datetime import datetime, timedelta

    config = settings(score_time_limit=60)
    record = RunRecord(tmp_path, 'c' * 32, Maps().binding)
    record.append('started', settings=config.payload())
    saved = ScoreBudget(config, lambda: 20., 0.).snapshot()
    start = datetime.fromisoformat(saved['at']) + timedelta(seconds=5)
    active = [20.]
    resumed = ScoreBudget(config, lambda: active[0], 0., start)
    resumed.attach(record, dict(score_budget=saved))
    assert resumed.elapsed_ms() == 45000
    resumed.check_time()
    active[0] = 35.
    resumed.check_time()
    assert resumed.elapsed_ms() == 60000
    active[0] = -1.
    with pytest.raises(BatchStopped, match='score_budget_unknown'):
        resumed.check_time()


@pytest.mark.parametrize('loss', ['units', 'relics', 'gold', 'conflict'])
def test_missing_or_regressing_assets_cannot_trigger_strict_retirement(tmp_path, monkeypatch, loss):
    from pcr_maa.labyrinth import score_run
    from pcr_maa.labyrinth.batch import GameRunSession
    from test_labyrinth import handoff_map_nodes
    from pcr_maa.labyrinth.routes import select_route

    port = Maps()
    config = historical_settings(score_action='continuous', score_screening='strict')
    route = select_route(23, handoff_map_nodes(), 1, config.policy)
    batch = Batch(config, port, Journal(tmp_path), port.binding)
    handle = GameRunSession(batch.run_id, batch.binding, route, 1, 1, 'created', 'certified', 10101, 1, 0)
    batch._game_session = handle
    batch._game_session_owner = batch._game_owner()
    batch.last_frame = 0
    score = batch.score
    score.opening = route
    score.high_water.update(units=12, relics=3)
    hud = dict(units=12, relics=3, gold=12000, gold_verified=True, inventory_verified=True)
    if loss == 'gold':
        del hud['gold']
        hud['gold_verified'] = False
    elif loss in ('units', 'relics'):
        hud[loss] -= 1
    key = route.enter_id, route.nodes[0].block_id
    actions = SimpleNamespace(score_observation=(key, hud))
    if loss == 'conflict':
        actions.shop_balance = key, 900
    model = report(samples=80, probability_percent=0., probability_upper_percent=4.6,
                   map_probability_upper_percent=4.6, offset=1, target_score=config.policy.target_score,
                   ex_battles=0, conservative_score=23000)
    monkeypatch.setattr(score_run, 'plan_score', lambda *args, **kwargs: (route, model))
    kept, reason = score.replan(handle, route, [10101], actions)
    assert reason is None and kept is route and score.report['reason'] == 'probability_unknown'
    assert score.report['probability_percent'] is None and score.report['probability_upper_percent'] is None
