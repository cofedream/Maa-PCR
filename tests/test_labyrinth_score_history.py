"""Offline forecasts generated through the same typed writer as a protocol batch."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile, copytree

import pytest

from pcr_maa.labyrinth import run_statistics as stats
from pcr_maa.labyrinth import score_history as history
from pcr_maa.labyrinth.batch import Batch, BatchStopped
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.routes import Node, Policy, Route
from pcr_maa.labyrinth.score_run import strategy_key
from pcr_maa.preset_execution import Journal
from test_labyrinth import Port, handoff_map_nodes


ACCOUNT = 98765432111111111
KEY = sha256(b'synthetic-policy').hexdigest()
POLICY = Policy(mode='smart_score', target_score=11200, score_action='continuous',
                score_screening='strict', score_min_probability=3, score_max_rerolls=5,
                score_ticket_limit=6, score_time_limit=1800)
EMPTY = dict(probability_percent=None, probability_upper_percent=None, samples=0, clear_percent=None)
NO_CALIBRATION = dict(samples=0, nearby_samples=0, adjustment=0, upside=0)


def routes(enter=987654321000, difficulty=1):
    nodes = list(handoff_map_nodes(difficulty=difficulty))
    nodes[0] = replace(nodes[0], next_ids=(10201, 10202))
    extra = Node(10202, 1, 2, 2, 3, (10301,))
    route = Route(enter, tuple(nodes), (*nodes, extra), 'protocol')
    alternate = replace(route, nodes=(nodes[0], extra, *nodes[2:]))
    return route, alternate


def report(offset=0, expected=11000, **changes):
    fields = dict(forecast_version=1, strategy_key=KEY, reason='possible', ex_battles=0,
                  conservative_score=9400, expected_score=expected, upper_score=13200,
                  confirmed_score=0, target_score=11200, upper_certified=False,
                  probability_percent=None, probability_upper_percent=None, samples=0,
                  rerolls=1, tickets=2, route_changes=0, offset=offset)
    return {**fields, **changes}


def store(folder, enter, *, outcome='cleared', total=11300, account=ACCOUNT, guild=1,
          difficulty=1, strategy=KEY, expected=11000, switch=False, truncate=False):
    route, alternate = routes(enter, difficulty)
    recorder = stats.RunStatistics()
    recorder.begin(folder, account, guild, difficulty, route, POLICY)
    recorder.forecast(route, report(expected=expected, strategy_key=strategy))
    recorder.event('node', block_id=10101)
    if switch:
        route = alternate
    recorder.forecast(route, report(1, 10500, strategy_key=strategy, ex_battles=int(switch)))
    for node in route.nodes[1:]:
        recorder.event('node', block_id=node.block_id)
    recorder.observation(dict(binding=dict(account_id=account), enter_id=enter, verified=True, frame=1,
                              battle_finished=True, block_id=route.nodes[-1].block_id,
                              outcome='defeated' if outcome == 'failed' else 'won'))
    if truncate:
        for _ in range(stats._MAX_EVENTS):
            recorder.event('equipment', block_id=route.nodes[-1].block_id, result='unchanged')
    recorder.score(total)
    path = recorder.finish(outcome)
    assert path is not None
    return path


def load(folder, account=ACCOUNT, guild=1, difficulty=1, strategy=KEY):
    return history.load_history(folder, account, guild, difficulty, strategy_key=strategy)


def assess(folder, *, offset=0, ex=0):
    return load(folder).assess(11000, ex, offset, 11200)


def test_smart_score_preserves_opening_and_records_only_chosen_changes(tmp_path):
    route, alternate = routes()
    rec = stats.RunStatistics()
    rec.begin(tmp_path, ACCOUNT, 1, 1, route, POLICY, summary={'estimated_score': 50000})
    rec.forecast(route, report(strategy_key=KEY.upper(), samples=30, probability_percent=40,
                               calibrated_score=11500, calibration_samples=30, calibration_nearby=0,
                               probability_upper_percent=58.4, extra='not-public'))
    rec.event('node', block_id=10101)
    rec.forecast(alternate, report(1, 11600, ex_battles=1, reason='route_changed', route_changes=90))
    rec.event('node', block_id=10202)
    rec.event('equipment', block_id=10202, result='reused', team=['1075', '1351'])
    rec.event('equipment', block_id=10201, result='confirmed')
    rec.observation(dict(binding=dict(account_id=ACCOUNT), enter_id=route.enter_id, verified=True, frame=2,
                         battle_finished=True, block_id=10202, outcome='won'))
    rec.forecast(alternate, report(2, 11800, ex_battles=1, reason='retained', confirmed_score=1000))
    rec.score(11700)
    path = rec.finish('cleared')
    raw = path.read_text(encoding='utf-8')
    data = json.loads(raw)
    assert all(s not in raw for s in ('not-public', str(ACCOUNT), str(route.enter_id)))
    assert data['route_policy']['score_action'] == 'continuous'
    assert not {'score_time_limit', 'score_ticket_limit'}.intersection(data['route_policy'])
    assert data['ex_wins'] == 1 and data['settled_score'] == 11700
    assert data['smart_score']['probability_percent'] == 40 and data['smart_score']['strategy_key'] == KEY
    assert data['estimated_score'] == data['smart_score']['expected_score'] == 11000
    assert data['last_smart_score']['expected_score'] == 11800 and data['last_smart_score']['route_changes'] == 1
    assert data['opening_route'][1]['block_id'] == 10201 and data['route'][1]['block_id'] == 10202
    assert [e['result'] for e in data['events'] if e['kind'] == 'equipment'] == ['reused']
    [change] = [e for e in data['events'] if e['kind'] == 'route_change']
    assert (change['from_block_id'], change['to_block_id']) == (10201, 10202)
    assert change['remaining'] == [n.block_id for n in alternate.nodes[1:]]
    assert [e['offset'] for e in data['events'] if e['kind'] == 'forecast'] == [0, 1, 2]
    assert assess(tmp_path)['samples'] == assess(tmp_path, ex=1, offset=1)['samples'] == 1
    # The next prediction must use (11,700 - 11,000), never the previous personalized 11,500.
    assert load(tmp_path).calibration(0, 0)['adjustment'] == 140


def test_hud_totals_require_independent_trust_and_explicit_zero_is_retained(tmp_path):
    route, _ = routes()
    rec = stats.RunStatistics()
    rec.begin(tmp_path, ACCOUNT, 1, 1, route, POLICY)
    rec.forecast(route, report(units=20, relics=9, gold=3000, gold_verified=1, theoretical_score=16000))
    rec.forecast(route, report(1, units=21, relics=1000, gold=0, inventory_verified=True, gold_verified=True))
    rec.forecast(route, report(2, units=21, relics=0, gold=True, inventory_verified=True, gold_verified=True))
    rec.forecast(route, report(3, units=22, relics=1, gold=3000, inventory_verified=True, gold_verified=True))
    rec.forecast(route, report(3, units=22, relics=1, gold=3000, inventory_verified=True, gold_verified=True,
                               rerolls=2, reason='probability_low'))
    data = json.loads(rec.finish('score_retired').read_bytes())
    first, second, third, last = (e for e in data['events'] if e['kind'] == 'forecast')
    assert not first['inventory_verified'] and not first['gold_verified']
    assert first['theoretical_score'] == 16000 and first['upper_score'] == 13200
    assert data['last_smart_score']['theoretical_score'] is None
    assert {'gold', 'units', 'relics'}.isdisjoint(first)
    assert second['gold_verified'] and second['gold'] == 0 and 'units' not in second
    assert third['inventory_verified'] and third['relics'] == 0 and 'gold' not in third
    assert (last['units'], last['relics'], last['gold']) == (22, 1, 3000)
    assert data['last_smart_score']['rerolls'] == 2 and data['smart_score']['rerolls'] == 1


def test_changed_identity_prefix_map_and_unconnected_routes_are_rejected(tmp_path):
    route, alternate = routes()
    rec = stats.RunStatistics()
    rec.begin(tmp_path, ACCOUNT, 1, 1, route, POLICY)
    rec.forecast(route, report())
    rec.event('node', block_id=10101)
    for candidate in (replace(alternate, enter_id=1), replace(alternate, source='visual'),
                      replace(alternate, full_map=alternate.full_map[:-1]),
                      replace(alternate, nodes=(*alternate.nodes[:2], *alternate.nodes[3:])),
                      replace(alternate, nodes=alternate.nodes[:2]),
                      replace(alternate, nodes=(*alternate.nodes[:2], *alternate.nodes[1:]))):
        rec.forecast(candidate, report(1, ex_battles=sum(n.block_type == 3 for n in candidate.nodes)))
    for bad in (dict(offset=True), dict(offset=-1), dict(offset=900), dict(forecast_version=True),
                dict(strategy_key='0'*64), dict(target_score=2), dict(ex_battles=0)):
        rec.forecast(alternate, report(**{'offset': 1, 'ex_battles': 1, **bad}))
    rec.event('node', block_id=10201)
    rec.forecast(alternate, report(1, ex_battles=1))
    rec.forecast(alternate, report(2, ex_battles=1))
    rec.forecast(route, report(2, 11600))
    rec.forecast(route, report(2, 50000))
    rec.forecast(route, report(1, 88000))
    rec.forecast(route, report(2, 11600, reason='reroll_limit', rerolls=2))
    data = json.loads(rec.finish('unknown').read_bytes())
    assert data['route'] == data['opening_route']
    assert data['last_smart_score']['expected_score'] == 11600
    assert data['last_smart_score']['reason'] == 'reroll_limit' and data['last_smart_score']['rerolls'] == 2
    assert [e['offset'] for e in data['events'] if e['kind'] == 'forecast'] == [0, 2]
    assert all(e['kind'] != 'route_change' for e in data['events'])


@pytest.mark.parametrize('extra', [
    dict(samples=29, probability_percent=1, probability_upper_percent=4),
    dict(samples=80, probability_percent=8, probability_upper_percent=4),
    dict(samples=80, probability_percent=True, probability_upper_percent=4),
    dict(samples=80, probability_percent=float('nan'), probability_upper_percent=12),
    dict(samples=80, probability_percent=1, probability_upper_percent=float('inf')),
])
def test_invalid_odds_and_untyped_labels_never_reach_history(tmp_path, extra):
    route, _ = routes()
    rec = stats.RunStatistics()
    rec.begin(tmp_path, ACCOUNT, 1, 1, route, POLICY)
    rec.forecast(route, report(reason='secret_token', strategy_key='not-a-key', **extra))
    rec.score(11300)
    data = json.loads(rec.finish('score_retired').read_bytes())
    assert data['outcome'] == 'score_retired' and data['settled_score'] is None
    assert data['smart_score']['probability_percent'] is None
    assert data['smart_score']['probability_upper_percent'] is None
    assert data['smart_score']['reason'] == 'incomplete' and 'strategy_key' not in data['smart_score']
    assert assess(tmp_path) == EMPTY


def test_minimum_independent_games_same_stage_residuals_and_real_defeats(tmp_path):
    for i in range(1, 30):
        store(tmp_path, i, outcome='cleared' if i <= 20 else 'failed', total=11300 if i <= 10 else 10900)
    assert assess(tmp_path) == dict(EMPTY, samples=29)
    store(tmp_path, 30, outcome='failed')
    current = load(tmp_path)
    opening = current.assess(11000, 0, 0, 11200)
    assert opening == pytest.approx(dict(probability_percent=100/3, probability_upper_percent=51.21994835545615,
                                         samples=30, clear_percent=200/3))
    # A later forecast for the same 30 games uses its own forecast residual, not the final estimate at opening.
    later = current.assess(11000, 0, 1, 11200)
    assert later == pytest.approx(dict(probability_percent=200/3, probability_upper_percent=80.76950191632386,
                                       samples=30, clear_percent=200/3))
    assert current.assess(10600, 0, 0, 11200)['probability_percent'] == 0
    assert current.assess(80000, 0, 0, 11200)['probability_percent'] == pytest.approx(200/3)
    assert current.assess(11000, 0, 0, 0)['probability_percent'] is None
    assert current.assess(11000, 1, 0, 11200) == current.assess(11000, 0, 3, 11200) == EMPTY


def test_all_hit_interval_is_never_below_its_point_estimate():
    for n in range(30, history._MAX_GAMES + 1):
        assert history._wilson_upper(n, n) == 100.0
        assert 0 < history._wilson_upper(0, n) < 100.0


def test_calibration_uses_only_verified_clears_at_the_same_progress(tmp_path):
    store(tmp_path, 1, total=12000, switch=True)
    store(tmp_path, 1, total=18000)  # Duplicate result for the same game.
    store(tmp_path, 2, outcome='failed')
    store(tmp_path, 3, outcome='score_retired')
    store(tmp_path, 4, outcome='unknown')
    store(tmp_path, 5, strategy='0'*64)
    store(tmp_path, 6, guild=2)
    store(tmp_path, 7, account=ACCOUNT+1)
    store(tmp_path, 8, difficulty=5, total=51200)
    current = load(tmp_path)
    assert current.calibration(0, 0) == dict(samples=1, nearby_samples=0, adjustment=200, upside=200)
    assert current.calibration(1, 1) == dict(samples=1, nearby_samples=0, adjustment=300, upside=300)
    nearby = current.calibration(1, 0)
    assert nearby['samples'] == 0 and nearby['nearby_samples'] == 1
    assert 0 < nearby['adjustment'] == nearby['upside'] < 300
    assert current.calibration(0, 2) == current.calibration(2, 1) == NO_CALIBRATION
    # Probability groups still include verified defeats and never borrow wins.
    assert current.assess(11000, 0, 0, 11200) == dict(EMPTY, samples=2)
    assert current.assess(10500, 0, 1, 11200) == dict(EMPTY, samples=1)


def test_calibration_resists_outliers_and_requires_repeat_evidence_for_extra_headroom():
    current = history.ScoreHistory()
    current._residuals[0, 6] = [900000]
    assert current.calibration(0, 6) == dict(samples=1, nearby_samples=0, adjustment=400, upside=400)
    current._residuals[0, 6] = [900000, -5000]
    assert current.calibration(0, 6) == dict(NO_CALIBRATION, samples=2)
    current._residuals[0, 6] = [-1000, -1000, 900000]
    negative = current.calibration(0, 6)
    assert -1000 < negative['adjustment'] < 0 and negative['upside'] == 0
    current._residuals[0, 6] = [100, 4500, 5200, 900000]
    assert current.calibration(0, 6) == dict(samples=4, nearby_samples=0, adjustment=1000, upside=5200)
    current._residuals[0, 6] = [800000] * 30
    result = current.calibration(0, 6)
    assert 0 < result['adjustment'] <= 2000 and result['upside'] == 6000
    assert current.assess(40000, 6, 0, 50000)['probability_percent'] == 100
    assert current._residuals[0, 6] == [800000] * 30


def test_calibration_caps_combined_adjacent_groups_and_excludes_missing_scores():
    current = history.ScoreHistory()
    current._residuals = {(2, 4): [1400] * 101, (2, 5): [2000], (2, 6): [-9000] * 102,
                          (2, 7): [-9000] * 25, (1, 5): [-9000] * 25}
    result = current.calibration(2, 5)
    assert (result['samples'], result['nearby_samples']) == (1, 203)
    assert 0 < result['adjustment'] == result['upside'] < 400
    current._incomplete.add((2, 6))
    assert current.calibration(2, 5)['nearby_samples'] == 101
    current._incomplete.add((2, 5))
    assert current.calibration(2, 5) == NO_CALIBRATION
    for offset, ex in ((-1, 5), (True, 5), (2, None), (2, 4.0), (2, 1001)):
        assert current.calibration(offset, ex) == NO_CALIBRATION


def test_calibration_has_no_evidence_after_a_revived_ex(tmp_path):
    _, route = routes()
    rec = stats.RunStatistics()
    rec.begin(tmp_path, ACCOUNT, 1, 1, route, POLICY)
    rec.forecast(route, report(ex_battles=1))
    rec.event('node', block_id=10101)
    rec.event('node', block_id=10202)
    battle = dict(binding=dict(account_id=ACCOUNT), enter_id=route.enter_id, verified=True, frame=1,
                  battle_finished=True, block_id=10202, outcome='revived')
    rec.observation(battle)
    rec.forecast(route, report(2, ex_battles=1))
    for node in route.nodes[2:]:
        rec.event('node', block_id=node.block_id)
    rec.observation(dict(battle, frame=2, block_id=route.nodes[-1].block_id, outcome='won'))
    rec.score(12000)
    assert rec.finish('cleared')
    current = load(tmp_path)
    assert current.calibration(0, 1)['samples'] == 1
    assert current.calibration(2, 1) == current.calibration(2, 0) == NO_CALIBRATION


def test_partial_duplicates_recoveries_and_isolated_partitions_never_inflate_sample_size(tmp_path):
    root = tmp_path/'ledger'
    other = tmp_path/'servers'/'cn-mumu'/'ledger'
    first = store(root, 100, outcome='failed')
    store(root, 100, outcome='cleared')
    store(root, 101, outcome='score_retired')
    store(root, 102, outcome='unknown')
    store(root, 103, strategy=None)
    store(root, 104, difficulty=5, total=51200)
    store(root, 105, account=ACCOUNT+1)
    store(root, 106, guild=2)
    store(root, 107, strategy='0'*64)
    store(root, 108, switch=True)
    copyfile(first, first.with_name(first.name[:-37] + '1'*32 + '.json'))
    assert assess(root) == dict(EMPTY, samples=2)
    assert assess(root, offset=1) == assess(root, offset=1, ex=1) == dict(EMPTY, samples=1)
    assert load(root, strategy=KEY.upper()).assess(11000, 0, 0, 11200)['samples'] == 2
    for options in (dict(account=True), dict(guild=True), dict(difficulty=False), dict(strategy='not-a-key')):
        assert load(root, **options).assess(11000, 0, 0, 11200) == EMPTY
    copytree(root, other)
    assert assess(other) == EMPTY
    store(other, 100)
    assert assess(other) == dict(EMPTY, samples=1)
    assert assess(root) == dict(EMPTY, samples=2)


@pytest.mark.parametrize('case', ['edited', 'missing', 'oversized', 'damaged_index', 'short_index', 'linked', 'truncated'])
def test_never_select_only_successful_files_from_an_incomplete_index(tmp_path, monkeypatch, case):
    store(tmp_path, 1)
    failure = store(tmp_path, 2, outcome='failed', truncate=case == 'truncated')
    [index] = list((failure.parent/'.history').glob('*.idx'))
    if case == 'edited':
        failure.write_bytes(failure.read_bytes().replace(b'"failed"', b'"cleared"'))
    if case == 'missing':
        failure.unlink()
    if case == 'oversized':
        failure.write_bytes(b' '*(stats._MAX_FILE + 1))
    if case == 'damaged_index':
        index.write_text('not-json', encoding='utf-8')
    if case == 'short_index':
        data = json.loads(index.read_bytes())
        data['entries'].pop()
        index.write_bytes(stats._encode(data))
    if case == 'linked':
        real = Path.is_junction
        monkeypatch.setattr(Path, 'is_junction', lambda p: p == failure or real(p))
    assert assess(tmp_path) == EMPTY
    assert load(tmp_path).calibration(0, 0) == NO_CALIBRATION


def test_unreadable_total_and_unknown_projection_cannot_bias_retirement(tmp_path):
    for i in range(1, 31):
        store(tmp_path, i, outcome='failed')
    eligible = assess(tmp_path)
    assert eligible == pytest.approx(dict(probability_percent=0, probability_upper_percent=11.351339317396876,
                                          samples=30, clear_percent=0))
    store(tmp_path, 31, expected=None)
    assert assess(tmp_path) == dict(EMPTY, samples=30)
    assert load(tmp_path).calibration(0, 0) == NO_CALIBRATION
    assert assess(tmp_path, offset=1)['samples'] == 31
    store(tmp_path, 32, total=None)
    assert assess(tmp_path, offset=1) == dict(EMPTY, samples=31)
    assert load(tmp_path).calibration(1, 0) == NO_CALIBRATION


def test_actual_planner_receives_same_stage_history_and_preserves_the_original_estimate(tmp_path):
    from pcr_maa.labyrinth.score_planning import plan_score

    for i in range(1, 31):
        store(tmp_path, i, outcome='failed')
    history = load(tmp_path)
    nodes = handoff_map_nodes()
    opening, first = plan_score(Route(100, nodes, nodes, 'protocol'), 1, POLICY, history=history)
    assert first['samples'] == 30 and first['probability_percent'] == 0
    assert first['probability_upper_percent'] == pytest.approx(11.351339317396876)
    rec = stats.RunStatistics()
    rec.begin(tmp_path, ACCOUNT, 1, 1, opening, POLICY)
    rec.forecast(opening, dict(first, strategy_key=KEY, rerolls=0, tickets=1))
    rec.event('node', block_id=10101)
    hud = dict(units=3, relics=1, gold=0, inventory_verified=True, gold_verified=True)
    actual, update = plan_score(opening, 1, POLICY, offset=1, state=hud, history=history)
    rec.forecast(actual, dict(update, **hud, reason='estimate_low', strategy_key=KEY, rerolls=1, tickets=1))
    data = json.loads(rec.finish('score_retired').read_bytes())
    assert data['estimated_score'] == first['expected_score']
    assert data['last_smart_score']['reason'] == 'estimate_low'
    assert data['last_smart_score']['expected_score'] == update['expected_score']
    assert data['last_smart_score']['samples'] == 30 and data['last_smart_score']['gold'] == 0
    assert data['route_policy']['score_estimate_filter'] is False
    assert assess(tmp_path)['samples'] == 30


class _ScoredPort(Port):
    active = False
    lose_confirmation = False

    def top(self):
        if self.active:
            return self.observe(enter_id=self.enter_id, guild_id=self.guild,
                                difficulty=self.difficulty, fresh_start=False)
        return super().top()

    def enter(self, guild, difficulty, oid):
        self.active = True
        return super().enter(guild, difficulty, oid)

    def retire(self, enter_id, oid):
        if self.lose_confirmation:
            raise BatchStopped('retire_unverified')
        self.active = False
        return super().retire(enter_id, oid)

    def play(self, route, batch):
        self.active = False
        batch.statistics.score(11300)
        return super().play(route, batch)


def test_strict_batch_keeps_an_opening_despite_zero_hits_with_a_wide_interval(tmp_path):
    port = _ScoredPort()
    settings = Settings((Goal(1, 1),), difficulty=1, policy=replace(POLICY, target_score=45000))
    key = strategy_key(settings)
    for i in range(101, 131):
        store(tmp_path, i, outcome='failed', account=port.binding.account_id, strategy=key)
    result = Batch(settings, port, Journal(tmp_path), port.binding).run()
    assert result['batch_complete'] and port.enters == 1 and port.retires == 0
    rows = [json.loads(p.read_bytes()) for p in (tmp_path/'statistics').glob('*/*.json')]
    [new] = [r for r in rows if r['settled_score'] == 11300]
    assert new['smart_score']['samples'] == 30 and new['smart_score']['probability_percent'] == 0
    assert new['smart_score']['probability_upper_percent'] == pytest.approx(11.351339317396876)
    assert new['smart_score']['reason'] != 'probability_low'
    assert load(tmp_path, port.binding.account_id, strategy=key).assess(11000, 0, 0, 11200)['samples'] == 31


@pytest.mark.parametrize('lose_confirmation', [False, True])
def test_batch_separates_verified_retirement_from_missing_receipt_and_completion(tmp_path, lose_confirmation):
    port = _ScoredPort()
    port.lose_confirmation = lose_confirmation
    policy = replace(POLICY, target_score=45000, score_screening='normal', score_estimate_filter=True,
                     score_max_rerolls=1, score_ticket_limit=2)
    settings = Settings((Goal(1, 1, mode='attempts'),), difficulty=1, policy=policy)
    journal = Journal(tmp_path)
    result = Batch(settings, port, journal, port.binding).run()
    rows = [json.loads(p.read_bytes()) for p in (tmp_path/'statistics').glob('*/*.json')]
    samples = load(tmp_path, port.binding.account_id, strategy=strategy_key(settings)).assess(11000, 0, 0, 11200)
    if lose_confirmation:
        assert result['outcome'] == 'retire_unverified' and result['completed'] == {1: 0}
        assert [row['outcome'] for row in rows] == ['unknown'] and samples == EMPTY
        assert journal.last_event()['state'] == 'in_flight' and port.enters == 1
    else:
        assert result['batch_complete'] and result['completed'] == {1: 1}
        assert port.enters == 2 and port.retires == 1 and samples['samples'] == 1
        assert sorted(r['outcome'] for r in rows) == ['cleared', 'score_retired']
        [retired] = [r for r in rows if r['outcome'] == 'score_retired']
        assert retired['smart_score']['reason'] == 'estimate_low'
        assert retired['smart_score']['rerolls'] == 0 and retired['last_smart_score']['rerolls'] == 1
        assert retired['settled_score'] is None and retired['route_policy']['score_estimate_filter'] is True


def test_rolling_window_does_not_select_by_outcome_and_respects_directory_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(history, '_MAX_GAMES', 30)
    store(tmp_path, 1)
    for i in range(2, 32):
        store(tmp_path, i, outcome='failed')
    assert assess(tmp_path)['clear_percent'] == 0
    index = next(tmp_path.rglob('*.idx'))
    assert len(json.loads(index.read_bytes())['entries']) == 30
    with monkeypatch.context() as patch:
        real = history.os.replace
        def replace_file(temp, path):
            if path == index:
                raise PermissionError('index denied')
            return real(temp, path)
        patch.setattr(history.os, 'replace', replace_file)
        result = store(tmp_path, 32)
        assert result.is_file() and not list(index.parent.glob('*.tmp'))
        assert assess(tmp_path) == EMPTY
    store(tmp_path, 33, outcome='failed')
    assert assess(tmp_path)['clear_percent'] == pytest.approx(100/30)
    assert not list(index.parent.glob('*.pending'))
    assert history.ScoreHistory().assess(None, None, None, None) == EMPTY
    assert history.ScoreHistory().assess(1000, 0, False, 2000) == EMPTY
