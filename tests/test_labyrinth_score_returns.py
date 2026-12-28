"""Offline wallet observations and conservative route review. No live game or account."""
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import event_pool
from pcr_maa.labyrinth.batch import Binding, GameRunSession
from pcr_maa.labyrinth.score_economy import battle_payout, project_score
from pcr_maa.labyrinth.score_planning import plan_score
from pcr_maa.labyrinth.score_returns import NormalReturns, preview
from test_labyrinth_score_economy import path
from test_labyrinth_score_planning import _map, _baseline, _policy


def snapshot(gold=2000, units=4, **changes):
    data = dict(guild_id=5, enhance_node_ids=(11, 21, 31), units=units, relics=3,
                gold=gold, inventory_verified=True, gold_verified=True,
                shop_strategy=dict(shop_planning='adaptive', shop_refresh_limit=2,
                                   refresh_min_balance=900, refresh_from_area=5))
    data.update(changes)
    return data


class Replay:
    def __init__(self, route=None, *, guild=5, enhancements=(11, 21, 31)):
        self.route = route or path('1222276', '16', '18', '16', '18')
        self.state = snapshot(guild_id=guild, enhance_node_ids=enhancements)
        binding = Binding(1, 'offline')
        session = GameRunSession('run', binding, self.route, guild, 5, 'start', '0'*64, 10101, 1, 1)
        self.batch = NS(run_id='run', binding=binding, settings=NS(difficulty=5), last_frame=1,
                        stopped=NS(paused_seconds=0.), _game_session=session)
        self.returns = NormalReturns(self.batch)
        assert not self.observe(1)

    def observe(self, offset, **updates):
        self.state.update(updates)
        return self.returns.observe(self.route, offset, self.state)

    def result(self, index, **updates):
        self.batch.last_frame += 1
        node = self.route.nodes[index]
        receipt = dict(verified=True, binding=self.batch.binding.payload(), frame=self.batch.last_frame,
                       enter_id=self.route.enter_id, block_id=node.block_id, battle_finished=True, outcome='won')
        receipt.update(updates)
        self.returns.record(self.route, node, receipt)

    def win(self, index, delta, **updates):
        self.result(index, **updates)
        return self.observe(index+1, gold=self.state['gold'] + delta, units=self.state['units'] + 1)


def test_shop_income_tracks_real_ex_and_normal_wins_separately():
    replay = Replay(path('122337', '16', '18', '16', '18'))
    replay.win(1, 820)
    replay.win(2, 770)
    replay.result(3)
    replay.observe(4, units=7, relics=4, gold=4570)
    assert replay.returns.shop_pace(replay.route, 4) == {2: 62}
    replay.result(4)
    hint = replay.observe(5, units=8, relics=5, gold=5490)
    assert hint == dict(normal_samples=2, normal_remaining_seconds=62, ex_samples=2, ex_remaining_seconds=55)
    # 980 and 920 represent 68 and 62 seconds after removing the EX bonus.
    assert replay.returns.shop_pace(replay.route, 5) == {2: 62, 3: 55}
    assert not replay.returns.shop_pace(replay.route, 4)
    replay.batch.run_id = 'other'
    assert not replay.returns.shop_pace(replay.route, 5)


def test_ex_income_reaches_the_next_shop_display_and_history_without_changing_the_reference():
    from pcr_maa.labyrinth.run_statistics import _forecast_fields
    from pcr_maa.labyrinth.score_run import describe

    route = path('12233', '133', '18', '16', '136378')
    state = snapshot(13770, 36, relics=19, enhance_node_ids=(11, 21, 31, 41),
                     ex_samples=4, ex_remaining_seconds=58, normal_samples=2, normal_remaining_seconds=65)
    offset = len(route.nodes) - 5
    row = preview(route, 5, offset, state)
    # Two EX wins, no ordinary fights. Each adds 13 × 10 × 1.5 coins.
    assert (row['next_shop_gold'], row['pace_shop_gold']) == (16020, 16410)
    assert 'normal_samples' not in row
    reference = project_score(route, 5, offset, state)
    assert project_score(route, 5, offset, state, ex_preview=58) == dict(
        reference, **{k: v for k, v in row.items() if not k.startswith('ex_')})
    report = dict(state, forecast_version=1, offset=offset, ex_battles=6, target_score=50000,
                  samples=0, rerolls=45, tickets=46, expected_score=reference['expected_score'])
    report.update(row)
    report.pop('normal_samples')
    report.pop('normal_remaining_seconds')
    saved = _forecast_fields(report)
    assert saved['ex_samples'] == 4 and saved['ex_remaining_seconds'] == 58
    assert '4 场极难战实收推算，下家商店前约 16,410 金币' in describe(saved, '途中')
    assert 'pace_score' not in _forecast_fields(dict(report, ex_samples=1))
    assert 'pace_score' not in _forecast_fields(dict(report, gold_verified=False))
    for change in (dict(ex_samples=1), dict(ex_samples=5), dict(ex_remaining_seconds=True),
                   dict(ex_remaining_seconds=45), dict(revived_blocks=[10201]), dict(gold_verified=False)):
        assert not preview(route, 5, offset, dict(state, **change))
    for invalid in (True, 0, 45, 91):
        assert project_score(route, 5, offset, state, ex_preview=invalid) == reference


def test_use_both_payouts_but_recheck_ex_after_an_unknown_event():
    state = snapshot(13770, 36, relics=19, enhance_node_ids=(11, 21, 31, 41),
                     ex_samples=4, ex_remaining_seconds=58, normal_samples=2, normal_remaining_seconds=65)
    route = path('12233', '133', '18', '16', '12378')
    row = preview(route, 5, len(route.nodes) - 4, state)
    assert (row['next_shop_gold'], row['pace_shop_gold']) == (15570, 16065)
    assert row['normal_samples'] == 2 and row['ex_samples'] == 4
    route = path('12233', '133', '18', '16', '135378')
    assert not preview(route, 5, len(route.nodes) - 5, state)
    assert preview(route, 5, len(route.nodes) - 3, state)['ex_samples'] == 4


def test_verified_gold_on_both_sides_and_only_before_the_next_eligible_shop(monkeypatch):
    # Same business node types and balances as a D5 replay. The arena paid
    # 970, but neither its bonus nor its fight belongs in a normal sample.
    replay = Replay(path('125246', '1426346', '1264378', '14352367', '12636378'))
    assert not replay.win(1, 820)
    assert not replay.win(2, 970)
    hint = replay.win(3, 810)
    assert hint == dict(normal_samples=2, normal_remaining_seconds=63)
    actual = dict(replay.state, **hint)
    paced = preview(replay.route, 5, 4, actual)
    with monkeypatch.context() as without_draws:
        without_draws.setattr(event_pool, 'ROOTS', {})
        control = project_score(replay.route, 5, 4, actual)
        old_pace = preview(replay.route, 5, 4, actual)
    assert old_pace == dict(**hint, next_shop_block_id=30601,
                            next_shop_gold=7000, pace_shop_gold=7360, pace_score=47400)
    before = project_score(replay.route, 5, 4, replay.state)
    assert before['no_event_score'] == control['expected_score'] == 47400
    # The one future draw is in area 4, after the next shop. It adds 306
    # expected points directly. Reserving for the final four relics allows
    # one additional area-four imprint, worth another 200 points.
    ledger = before['economy']
    assert before['remaining_events'] == 1 and ledger['event_gold'] == 1063
    direct = int(200 * ledger['event_units'] + 400 * ledger['event_relics'])
    assert direct == 306 and before['shop_score'] - control['shop_score'] == 200
    assert before['expected_score'] == before['no_event_score'] + direct + 200
    assert ledger['shops'][1]['prices'] == [900] and control['economy']['shops'][1]['prices'] == []
    assert paced == dict(old_pace, pace_score=old_pace['pace_score'] + direct + 400)
    assert paced['pace_score'] - before['expected_score'] == 200
    assert before == project_score(replay.route, 5, 4, actual)
    assert before['economy']['gold'] == actual['gold'] == 4600
    assert not replay.observe(4)  # Duplicate events cannot add a sample.


@pytest.mark.parametrize('change', [
    dict(verified=1), dict(binding={}), dict(block_id=30301), dict(enter_id=True), dict(frame=2),
    dict(frame=100), dict(battle_finished=False), dict(outcome='defeated'), dict(outcome='revived')])
def test_unconfirmed_or_misbound_fight_never_contributes(change):
    replay = Replay()
    assert not replay.win(1, 820)
    assert not replay.win(2, 810, **change)
    assert replay.win(3, 700) == dict(normal_samples=2, normal_remaining_seconds=60)


@pytest.mark.parametrize('first', ['defeated', 'revived', 'won'])
def test_retry_or_duplicate_result_never_gets_credit(first):
    replay = Replay()
    assert not replay.win(1, 810)
    replay.result(2, outcome=first)
    assert not replay.win(2, 810)
    assert replay.win(3, 700)['normal_samples'] == 2


@pytest.mark.parametrize('change', [
    dict(gold_verified=False), dict(gold_verified=1), dict(gold=True), dict(gold=10_000_000),
    dict(inventory_verified=False), dict(units=None), dict(relics=0), dict(conflict=True),
    dict(pending_rewards=True), dict(enhance_node_ids=None), dict(enhance_node_ids=(41, 41)),
    dict(enhance_node_ids=(41, 77)), dict(guild_id=False), dict(revived_blocks={10201})])
def test_ambiguous_wallet_drops_this_observation_and_its_successor(change):
    replay = Replay()
    replay.win(1, 800)
    replay.result(2)
    state = snapshot(3600, 6)
    assert not replay.returns.observe(replay.route, 3, dict(state, **change))
    assert not preview(replay.route, 5, 3, dict(state, **change, normal_samples=2, normal_remaining_seconds=60))
    replay.result(3)
    assert not replay.returns.observe(replay.route, 4, snapshot(4430, 7))


@pytest.mark.parametrize('delta', [-10, 0, 1, 810 + 1, 910])
def test_only_exact_positive_game_payments_are_accepted(delta):
    replay = Replay()
    assert not replay.win(1, 810)
    assert not replay.win(2, delta)


@pytest.mark.parametrize('guild,enhancements,first,second', [
    (5, (), 820, 810), (5, (41,), 1230, 1215),
    (9, (), 574, 567), (9, (41,), 861, 850)])
def test_guild_and_victory_coin_modifiers_are_only_applied_once(guild, enhancements, first, second):
    replay = Replay(guild=guild, enhancements=enhancements)
    assert not replay.win(1, first)
    hint = replay.win(2, second)
    assert hint['normal_remaining_seconds'] == 63
    row = preview(replay.route, 5, 3, dict(replay.state, **hint))
    for field, seconds in [('next_shop_gold', 45), ('pace_shop_gold', 63)]:
        assert row[field] == 2000 + first + second + 2 * battle_payout(seconds, guild, enhancements)


@pytest.mark.parametrize('change', ['pause', 'session', 'visual', 'foreign_guild', 'difficulty', 'enhancements'])
def test_ordinary_results_cannot_cross_an_owner_or_economy_change(change):
    replay = Replay()
    replay.win(1, 810)
    session = replay.batch._game_session
    if change == 'pause':
        replay.batch.stopped.paused_seconds = 1.
    if change == 'session':
        replay.batch._game_session = replace(session, creation_operation_id='other')
    if change == 'visual':
        replay.route = replace(replay.route, source='visual')
        replay.batch._game_session = replace(session, route=replay.route)
    if change == 'foreign_guild':
        replay.state['guild_id'] = 3
    if change == 'difficulty':
        replay.batch.settings.difficulty = 4
    if change == 'enhancements':
        replay.state['enhance_node_ids'] = ()
    assert not replay.win(2, 810)


@pytest.mark.parametrize('units,relics', [(5, 3), (7, 3), (6, 4)])
def test_changed_inventory_must_be_compatible_with_one_normal_reward(units, relics):
    replay = Replay()
    replay.win(1, 820)
    replay.result(2)
    assert not replay.observe(3, gold=3630, units=units, relics=relics)


def test_replan_with_identical_prefix_can_still_count_next_ordinary_result():
    replay = Replay()
    replay.win(1, 810)
    replay.route = replace(replay.route)
    replay.batch._game_session = replace(replay.batch._game_session, route=replay.route)
    assert replay.win(2, 820)['normal_samples'] == 2


def test_no_budget_change_without_a_reachable_normal_fight_before_the_next_shop():
    data = snapshot(1350, 10, normal_samples=2, normal_remaining_seconds=65)
    for route in (path('12276', '12', '18', '16', '18'), path('12226', '12', '18', '16', '18')):
        assert not preview(route, 5, 3, data)
    route = path('12226', '16', '18', '127', '1278')
    row = preview(route, 5, 3, data)
    # Imprints make the fourth-area shop usable. Its preview excludes the
    # final-area normal fight, which takes place after this wallet read.
    assert row['next_shop_block_id'] == 40301
    assert row['pace_shop_gold'] == 1350 + 2 * 650 + 1850
    assert row['next_shop_gold'] == 1350 + 2 * 450 + 1850
    assert not preview(route, 5, 3, dict(data, buy_relics=False))
    assert not preview(route, 4, 3, data)
    assert not preview(route, 5, 0, data)


def test_only_first_shop_leg_uses_observed_pace():
    route = path('12226', '16', '1278', '126', '1278')
    data = snapshot(1080, 20, normal_samples=2, normal_remaining_seconds=63)
    row = preview(route, 5, 3, data)
    # Two ordinary fights before the first visit, two afterwards. Extra
    # income from the first leg carries forward, the faster rate does not.
    assert (row['next_shop_block_id'], row['next_shop_gold'], row['pace_shop_gold']) == (30301, 1980, 2340)
    reference = project_score(route, 5, 3, data)
    assert reference['expected_score'] == 24000
    assert row['pace_score'] == project_score(route, 5, 3, dict(data, gold=1080 + 360))['expected_score'] == 24200
    assert project_score(route, 5, 3, dict(data, gold=1080 + 720))['expected_score'] == 24400


def _fork(gold):
    graph = _map(((2,), (2,), (2, 6), (2,), (7,)), difficulty=5)
    route = _baseline(graph, difficulty=5)
    relic = next(n for n in graph if n.area == 1 and n.column == 4 and n.block_type == 6)
    route = replace(route, nodes=route.nodes[:3] + (relic,) + route.nodes[4:])
    policy = _policy(score_screening='smart', target_score=50000)
    state = snapshot(gold, 20, enhance_node_ids=(11, 21, 31, 41),
                     shop_strategy=dict(shop_planning='adaptive'))
    return route, policy, state


def test_pace_can_veto_a_marginal_switch_but_never_raise_a_score_bound():
    route, policy, state = _fork(680)
    selected, reference = plan_score(route, 5, policy, offset=3, state=state)
    assert selected.nodes[3].block_type == 2 and reference['gain'] == 400
    pace = dict(state, normal_samples=2, normal_remaining_seconds=63)
    kept, report = plan_score(route, 5, policy, offset=3, state=pace)
    assert kept is route and report['reason'] == 'pace_hold' and report['gain'] == 0
    assert report['pace_gain'] == 200 and report['pace_score'] == 28400 and report['expected_score'] == 28200
    assert report['map_upper_score'] == reference['map_upper_score'] and not report['map_upper_certified']
    assert report['probability_percent'] is None and not report['changed']
    assert report['evaluated'] == reference['evaluated']


@pytest.mark.parametrize('gold,seconds,gain,should_switch', [(590, 63, 200, False), (680, 46, 400, True)])
def test_pace_alone_cannot_select_a_new_route(gold, seconds, gain, should_switch):
    route, policy, state = _fork(gold)
    normal = next(n for n in route.full_map if n.area == 1 and n.column == 4 and n.block_type == 2)
    alternative = replace(route, nodes=route.nodes[:3] + (normal,) + route.nodes[4:])
    paced = dict(state, normal_samples=2, normal_remaining_seconds=seconds)
    assert (project_score(alternative, 5, 3, state)['expected_score']
            - project_score(route, 5, 3, state)['expected_score']) == gain
    assert preview(alternative, 5, 3, paced)['pace_score'] - preview(route, 5, 3, paced)['pace_score'] == 400
    selected, report = plan_score(route, 5, policy, offset=3, state=paced)
    assert report['changed'] is should_switch
    assert selected.nodes == (alternative.nodes if should_switch else route.nodes)


@pytest.mark.parametrize('bonus,team,seconds', [(2300, 1, 75), (1400, 2, 34), (0, 3, 72), (2300, None, 0)])
def test_boss_payout_across_start_does_not_train_normal_pace(bonus, team, seconds):
    route = path('12', '13', '18', '12', '18')
    replay = Replay(route, enhancements=(41,))
    rows = []
    replay.batch.statistics = NS(event=lambda kind, **row: rows.append((kind, row)))
    replay.win(1, 900)
    replay.observe(3)
    replay.result(3)
    assert not replay.observe(5, gold=4250, units=6, relics=4)
    delta = battle_payout(seconds, 5, (41,), fixed=bonus)
    replay.result(5)
    assert not replay.observe(7, gold=4250+delta, units=8, relics=5)
    assert [row[1]['income'] for row in rows] == [900, 1350, delta]
    assert rows[1][1]['inferred_seconds'] == 60
    assert rows[2] == ('battle_income', dict(block_id=30201, income=delta, inferred_team=team,
                                            inferred_seconds=seconds if team else None))
    assert replay.win(7, 600)['normal_samples'] == 2


def test_boss_income_requires_a_single_isolated_win():
    route = path('12', '13', '18', '12', '18')
    replay = Replay(route)
    rows = []
    replay.batch.statistics = NS(event=lambda *args, **kw: rows.append(kw))
    replay.observe(5)
    replay.result(5)
    assert not replay.observe(8, gold=4700, units=6, relics=4)
    assert rows == []
