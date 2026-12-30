"""Protocol summaries remain distinct from the authoritative transaction journal."""
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

import pytest

from pcr_maa.labyrinth import run_statistics as stats
from pcr_maa.labyrinth.batch import Batch, BatchStopped
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.routes import Node, Policy, select_route
from pcr_maa.preset_execution import Journal
from test_labyrinth import Port, handoff_map_nodes
from test_labyrinth_autoplay import make, route_for, sequence


ACCOUNT = 98765432111111111
TEAM = ['1075', '1351', '1059']


def begin(folder, account=ACCOUNT, *, clock=lambda: 0, difficulty=5, mode='score', estimate=50600):
    record = stats.RunStatistics(clock=clock)
    route = route_for([1, 3, 7, 8])
    record.begin(folder, account, 1, difficulty, route, Policy(mode=mode, target_score=52000),
                 summary={'estimated_score': estimate, 'secret': 'not-public'})
    return record


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def observed(frame, **fields):
    return dict(verified=True, frame=frame, binding={'account_id': ACCOUNT, 'device_id': 'not-public'},
                enter_id=99, native={'image': 'not-public'}, operation_id='not-public', **fields)


def test_real_record_contract_does_not_copy_private_fields(tmp_path):
    clock = [20.]
    record = begin(tmp_path, clock=lambda: clock[0])
    record.event('roster', roles=TEAM, player_id=ACCOUNT)
    record.event('node', block_id=10201)
    record.event('equipment', block_id=10201, result='unchanged', team=TEAM)
    record.event('equipment', block_id=10201, result='not-public', team=TEAM)
    record.event('formation', block_id=10401, teams=[TEAM, ['1001', '1002']])
    record.event('not-public', unused='not-public')
    record.event('roster', roles=['not-public'])
    record.event('shop', block_id=10301, action='save', balance=7900, reserved=3000,
                 slot=0, price=500, estimated_base_points=400, token='not-public')
    record.transaction('event_choose', dict(enter_id=99, block_id=10201, event_id=1101,
                       choice_id=11012, url='not-public'), observed(1, input_action_verified=True))
    record.transaction('purchase', dict(enter_id=99, price=500, item_id='not-public'),
                       observed(2, input_action_verified=True))
    record.observation(observed(3, inventory_added=True, currency='run_coins', price=500,
                                item_id='not-public', name='not-public', mark='守备', bonus=2))
    record.observation(observed(4, block_id=10301, refresh_verified=True, currency='run_coins', price=300))
    record.observation(observed(5, imprints_obtained=True, element='风', quantity=3, name='not-public'))
    record.observation(observed(6, inventory_added=True, role_id='not-public', roles_joined=TEAM))
    record.score(53200)
    record.score(53200)
    clock[0] += 153.125
    path = record.finish('cleared')
    assert record.finish('unknown') is None
    assert path.parent == tmp_path / 'statistics' / sha256(f'laby-stats-v1:{ACCOUNT}'.encode()).hexdigest()
    assert re.fullmatch(r'[0-9]{8}T[0-9]{12}Z-[0-9a-f]{32}\.json', path.name)
    payload = read(path)
    ended = datetime.strptime(payload['ended_at'], '%Y-%m-%dT%H:%M:%S.%fZ')
    assert path.name.startswith(ended.strftime('%Y%m%dT%H%M%S%fZ-'))
    assert payload['version'] == 1 and payload['mode'] == 'score'
    assert payload['outcome'] == 'cleared' and payload['duration_ms'] == 153125
    assert (payload['target_score'], payload['estimated_score'], payload['settled_score']) == (52000, 50600, 53200)
    assert [n['block_type'] for n in payload['route']] == [1, 3, 7, 8]
    assert [entry['kind'] for entry in payload['events']] == [
        'roster', 'node', 'equipment', 'formation', 'shop', 'input', 'input', 'purchase', 'refresh', 'reward', 'reward']
    assert payload['events'][3]['teams'] == [TEAM, ['1001', '1002']]
    assert payload['events'][4]['slot'] == 0 and payload['events'][5]['choice_id'] == 11012
    assert payload['events'][4]['estimated_base_points'] == 400
    assert payload['events'][7]['mark'] == '守备'
    assert payload['events'][-1]['roles'] == TEAM
    assert not payload['events_truncated'] and path.stat().st_size < 262144
    assert not list(path.parent.glob('*.tmp'))
    text = path.read_text(encoding='utf-8')
    for private in ('not-public', str(ACCOUNT), 'binding', 'native', 'enter_id', 'operation_id', 'item_id', 'account_id'):
        assert private not in text


def test_only_verified_business_readbacks_count_once_and_ex_means_map_ex(tmp_path):
    record = begin(tmp_path)
    start = observed(1, input_action_verified=True)
    record.transaction('battle_start', dict(enter_id=99, block_id=10201, team=TEAM), start)
    record.transaction('purchase', dict(enter_id=99, price=1000), start)
    record.transaction('special_equipment_equip_confirm', dict(enter_id=99, block_id=10201, team=TEAM), start)
    record.transaction('retry_battle', dict(enter_id=99, block_id=10201, retry=1), dict(start, verified=False))
    lost = observed(2, block_id=10201, battle_finished=True, outcome='defeated', team=TEAM)
    for row in (dict(lost, verified=False), dict(lost, binding={'account_id': ACCOUNT+1}),
                dict(lost, enter_id=98), lost, lost):
        record.observation(row)
    record.transaction('retry_battle', dict(enter_id=99, block_id=10201, retry=1),
                       observed(3, input_action_verified=True))
    record.observation(observed(4, block_id=10201, battle_finished=True, outcome='won', team=TEAM))
    record.observation(observed(5, block_id=10401, battle_finished=True, outcome='won'))
    record.observation(observed(6, block_id=10201, battle_finished=True, outcome='revived'))
    record.observation(observed(7, block_id=10201, battle_finished=True, outcome='not-public'))
    record.observation(observed(8, block_id=10201, battle_finished=False, outcome='won'))
    record.observation(observed(9, block_id=99999, battle_finished=True, outcome='won'))
    data = read(record.finish('unknown'))
    assert (data['battles'], data['ex_wins'], data['retries']) == (4, 1, 1)
    assert {entry['kind'] for entry in data['events']} == {'input', 'battle'}
    assert [e['outcome'] for e in data['events'] if e['kind'] == 'battle'] == ['defeated', 'won', 'won', 'revived']


@pytest.mark.parametrize('outcome, readings, expected', [
    ('cleared', [None, True, -1, 0, 120, 52010, 52000.0, '52000', 1000000], None),
    ('cleared', [52000, 52200], None),
    ('cleared', [52000, None], 52000),
    ('failed', [52000], None),
    ('unknown', [52000], None),
    ('anything', [52000], None),
])
def test_score_is_optional_and_never_proves_success(tmp_path, outcome, readings, expected):
    record = begin(tmp_path, estimate=True, mode='value')
    for value in readings:
        record.score(value)
    data = read(record.finish(outcome))
    assert data['settled_score'] == expected
    assert data['estimated_score'] is None and data['target_score'] == 0
    assert data['outcome'] == ('unknown' if outcome == 'anything' else outcome)


def test_account_and_server_isolation_and_no_effect_from_malformed_inputs(tmp_path):
    record = stats.RunStatistics()
    record.score(50000)
    record.observation(None)
    record.transaction(None, {}, {})
    record.event('shop', block_id=123)
    assert record.finish('cleared') is None
    for bad in (True, 0, -1, None, '42'):
        assert begin(tmp_path, bad).finish('cleared') is None
    paths = [begin(directory, account).finish('cleared') for directory, account in (
        (tmp_path/'ledger', ACCOUNT), (tmp_path/'ledger', ACCOUNT + 1),
        (tmp_path/'servers/cn-mumu/ledger', ACCOUNT))]
    assert len({p.parent for p in paths}) == 3
    assert paths[0].parent.name == paths[2].parent.name
    assert paths[0].parent.name != paths[1].parent.name
    assert all(list(path.parent.iterdir()) == [path] for path in paths)


def test_capped_history_does_not_truncate_totals(tmp_path):
    record = begin(tmp_path)
    for frame in range(stats._MAX_EVENTS + 8):
        record.observation(observed(frame, block_id=10201, battle_finished=True, outcome='defeated'))
    path = record.finish('failed')
    data = read(path)
    assert len(data['events']) == stats._MAX_EVENTS and data['events_truncated']
    assert data['battles'] == stats._MAX_EVENTS + 8 and path.stat().st_size <= 262144


def test_anonymous_graph_replays_all_choices_and_omits_enter_and_account(tmp_path):
    # The unchosen branch is essential for comparing strategies on the same opening.
    nodes = list(handoff_map_nodes())
    nodes[0] = replace(nodes[0], next_ids=(10201, 10202))
    nodes.append(Node(10202, 1, 2, 2, 3, (10301,)))
    policy = Policy(mode='score', min_ex_battles=1, target_score=52000)
    route = select_route(66666666, nodes, 1, policy)
    assert 10202 in {n.block_id for n in route.nodes}
    record = stats.RunStatistics()
    record.begin(tmp_path, ACCOUNT, 3, 1, route, policy, summary={
        'route_estimates': {'score': 12000, 'stable': 11000, 'fast': True, 'unexpected': 22222}})
    path = record.finish('unknown')
    data = read(path)
    assert data['route_estimates'] == {'score': 12000, 'stable': 11000}
    assert data['route_policy']['min_ex_battles'] == 1 and data['route_policy']['target_score'] == 52000
    assert len(data['map_list']) == len(data['route']) + 1
    assert all(set(n) == {'block_id', 'block_type', 'area', 'column', 'row', 'next_block_id_list', 'quest_id'}
               for n in data['map_list'])
    assert '66666666' not in path.read_text() and str(ACCOUNT) not in path.read_text()
    replay = [Node.parse(node) for node in data['map_list']]
    params = data['route_policy']
    for key in ('area3_bosses', 'area5_bosses'):
        params[key] = tuple(params[key])
    assert select_route(1, replay, 1, Policy(**params)).nodes == route.nodes
    stable = select_route(1, replay, 1, replace(policy, mode='stable', min_ex_battles=0))
    assert 10201 in {n.block_id for n in stable.nodes}


@pytest.mark.parametrize('case', ('too_many', 'unknown_link', 'duplicate', 'huge', 'excess_file'))
def test_unusable_optional_graph_does_not_lose_current_summary(tmp_path, monkeypatch, case):
    route = route_for([1, 3, 8])
    if case == 'too_many':
        route = replace(route, full_map=route.full_map * 100)
    if case == 'unknown_link':
        route = replace(route, full_map=route.full_map + (Node(10401, 1, 4, 1, 7, (12345,)),))
    if case == 'duplicate':
        route = replace(route, full_map=route.full_map * 2)
    if case == 'huge':
        monkeypatch.setattr(stats, '_MAX_REPLAY', 100)
    if case == 'excess_file':
        monkeypatch.setattr(stats, '_MAX_FILE', 800)
    record = stats.RunStatistics()
    record.begin(tmp_path, ACCOUNT, 1, 1, route, Policy(), summary={
        'route_estimates': {'stable': 'oops', 'fast': 0, 'score': 1000000}})
    record.score(11300)
    data = read(record.finish('cleared'))
    assert data['settled_score'] == 11300 and len(data['route']) == 3
    assert {'map_list', 'route_policy', 'route_estimates'}.isdisjoint(data)


def test_failed_atomic_publish_cannot_create_a_partial_record(tmp_path, monkeypatch):
    record = begin(tmp_path)
    def fail(*_args):
        raise PermissionError('not-public')
    monkeypatch.setattr(stats.os, 'replace', fail)
    assert record.finish('cleared') is None and record.finish('unknown') is None
    assert not any(path.is_file() for path in tmp_path.rglob('*'))


def test_partition_link_is_rejected_before_mkdir(tmp_path, monkeypatch):
    real = Path.is_junction
    monkeypatch.setattr(Path, 'is_junction', lambda path: path.name == 'statistics' or real(path))
    assert begin(tmp_path).finish('cleared') is None
    assert not list(tmp_path.iterdir())


class _ReceiptPort(Port):
    def __init__(self, outcomes):
        super().__init__()
        self.outcomes = iter(outcomes)

    def play(self, route, batch):
        batch.statistics.score(11400)
        outcome = next(self.outcomes)
        if outcome == 'stopped':
            raise BatchStopped('stopped')
        return self.observe(enter_id=route.enter_id, guild_id=self.guild, difficulty=self.difficulty,
                            outcome=outcome, clear_verified=outcome == 'cleared', failure_verified=outcome == 'defeated')

    def resume_failed_run(self, enter_id):
        assert enter_id == self.enter_id


def test_batch_commits_three_independent_results_without_touching_other_counters(tmp_path):
    port = _ReceiptPort(('defeated', 'cleared', 'stopped'))
    batch = Batch(Settings((Goal(1, 2),), difficulty=1), port, Journal(tmp_path), port.binding)
    result = batch.run()
    assert result['outcome'] == 'stopped' and result['completed'] == {1: 1} and batch.failed == {1: 1}
    rows = [read(p) for p in (tmp_path/'statistics').glob('*/*.json')]
    assert len(rows) == 3 and {r['outcome']: r['settled_score'] for r in rows} == {
        'cleared': 11400, 'failed': None, 'unknown': None}
    assert all(r['estimated_score'] > 0 for r in rows)
    assert port.enters == 3 and port.retires == 1
    stages = [json.loads(line)['stage'] for line in
              (tmp_path/'runs'/batch.run_id/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    assert stages == ['started', 'failed', 'cleared', 'adapter_error', 'finished']


def test_unwritable_history_does_not_block_batch_or_ledger(tmp_path):
    (tmp_path/'statistics').write_text('unchanged', encoding='utf-8')
    port = _ReceiptPort(('cleared', 'cleared'))
    batch = Batch(Settings((Goal(1, 2),), difficulty=1), port, Journal(tmp_path), port.binding)
    result = batch.run()
    assert result['batch_complete'] and result['completed'] == {1: 2}
    assert (tmp_path/'statistics').read_text(encoding='utf-8') == 'unchanged'
    assert [e['state'] for e in batch.journal.events()] == ['in_flight', 'settled'] * 2


def test_unresolved_retry_is_never_counted_or_replayed_on_later_launch(tmp_path):
    class UncertainPort(Port):
        def play(self, route, batch):
            boss = next(node for node in route.nodes if node.block_type == 8)
            expected = dict(enter_id=route.enter_id, block_id=boss.block_id, team=TEAM)
            batch.transaction('battle_start', expected, lambda oid: self.observe(
                operation_id=oid, **expected, input_action_verified=True))
            batch.observation(self.observe(**expected, battle_finished=True, outcome='defeated'), **expected)

            def unresolved(_operation_id):
                raise BatchStopped('battle_result_unknown')

            batch.transaction('retry_battle', dict(expected, retry=1), unresolved)
            pytest.fail('an unresolved retry must stop the batch')

    journal, port, settings = Journal(tmp_path), UncertainPort(), Settings((Goal(1, 1),), difficulty=1)
    first = Batch(settings, port, journal, port.binding).run()
    assert first['outcome'] == 'battle_result_unknown' and first['completed'] == {1: 0}
    before = journal.events()
    assert before[-1]['state'] == 'in_flight' and before[-1]['operation'] == 'retry_battle'
    [path] = (tmp_path/'statistics').glob('*/*.json')
    data = read(path)
    assert (data['outcome'], data['battles'], data['retries']) == ('unknown', 1, 0)
    assert [row.get('operation') for row in data['events'] if row['kind'] == 'input'] == ['battle_start']
    second = Batch(settings, port, journal, port.binding).run()
    assert second['outcome'] == 'blocked_in_flight' and port.enters == 1
    assert journal.events() == before
    assert list((tmp_path/'statistics').glob('*/*.json')) == [path] and read(path) == data


def test_score_and_victory_do_not_replace_return_to_top_verification(tmp_path):
    class MissingTopPort(_ReceiptPort):
        def top(self):
            if self.enters:
                return self.observe(enter_id=self.enter_id, fresh_start=False)
            return super().top()

    port = MissingTopPort(('cleared',))
    result = Batch(Settings((Goal(1, 1),), difficulty=1), port, Journal(tmp_path), port.binding).run()
    assert result['outcome'] == 'observation_unknown' and result['completed'] == {1: 0}
    [path] = (tmp_path/'statistics').glob('*/*.json')
    data = read(path)
    assert data['outcome'] == 'unknown' and data['settled_score'] is None


def test_autoplay_only_collects_total_after_a_won_final_boss(tmp_path):
    route = route_for([1, 8])
    pages = sequence([1, 8], confirm=True)
    pages[-2:-1] = [('score_result', dict(settled_score=42300)), ('final_clear', dict(settled_score=11400))]
    runner, batch, runtime, _, _ = make(tmp_path, route, pages)
    batch._begin_statistics(route, 1)
    result = runner.play(route, batch, roles=TEAM)
    assert result['clear_verified'] is True
    payload = read(batch.statistics.finish('cleared'))
    assert payload['settled_score'] == 11400
    assert [e['block_id'] for e in payload['events'] if e['kind'] == 'node'] == [10101, 10201]
    assert runtime.inputs.count('settlement_next') == 3


def test_real_coins_and_inferred_time_only_compare_against_the_last_adopted_team(tmp_path):
    record = begin(tmp_path)
    for block, killer in [(10201, None), (10401, 2)]:
        record.event('formation', block_id=block, teams=[TEAM], selection='model',
                     simulation='adopted', coins=1310, remaining=64.75)
        record.event('battle_income', block_id=block, income=1350, inferred_seconds=60, inferred_team=killer)
    record.event('formation', block_id=10201, teams=[TEAM], selection='model', simulation='timeout')
    record.event('battle_income', block_id=10201, income=1305, inferred_seconds=57)
    ex, boss, fallback = [row for row in record._record['events'] if row['kind'] == 'battle_income']
    assert ex['gold_error'] == 40 and ex['time_error'] == -4.75
    assert boss['inferred_team'] == 2 and 'time_error' not in boss
    assert 'gold_error' not in fallback and 'time_error' not in fallback
