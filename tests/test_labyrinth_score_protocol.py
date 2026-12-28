"""Synthetic protocol phase changes, with no device, account or network calls."""
import io
import json
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth.acquisition import ProtocolAcquisitionPort
from pcr_maa.labyrinth.batch import Batch, BatchStopped, Binding
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.owned_runtime import (
    ConfigurationError, OwnedRuntime, StopSignal, parse_request,
)
from pcr_maa.labyrinth.protocol import ProtocolFailure
from pcr_maa.labyrinth.restart import prepare_restart
from pcr_maa.labyrinth.routes import Policy, select_route
from pcr_maa.preset_execution import Journal
from test_labyrinth import map_nodes
from test_labyrinth_restart_policy import Port, pending, request
from test_labyrinth_legacy_checkpoint import request_body


POLICY = Policy(mode='smart_score', target_score=45000, score_action='continuous')
PLAN = Settings((Goal(1, 1),), difficulty=5, policy=POLICY)
BINDING = Binding(123, 'synthetic')
TOP = dict(enter_id=175, guild_id=1, difficulty=5)
BLOCK = 502


class Client:
    def __init__(self):
        self.session_generation = object()
        self.phase, self.logged_in = 'protocol', True
        self.auth = NS(viewer_id=BINDING.account_id)
        self.calls = []
        self.nodes = [node.payload() for node in map_nodes(5)]
        self.active, self.enter_id, self.played = True, 175, False
        self.mutate = lambda kind, value: None

    async def top(self):
        self.calls.append('top')
        data = dict(TOP, enter_id=self.enter_id) if self.active else dict(enter_id=0)
        self.mutate('top', data)
        return data

    async def enter(self, guild, difficulty):
        self.calls.append('enter')
        self.active, self.enter_id, self.played = True, 174 + self.calls.count('enter'), False
        return dict(enter_id=self.enter_id, map_list=self.nodes)

    async def resume(self, enter_id):
        assert enter_id == self.enter_id
        self.calls.append('resume')
        # RESUME need not carry enter_id or difficulty. Its order may differ.
        value = dict(guild_id=1, block_id=BLOCK if self.played else 0,
                     map_list=[dict(node) for node in reversed(self.nodes)])
        self.mutate('resume', value)
        return value

    async def suspend_for_game(self):
        self.phase, self.logged_in, self.auth.viewer_id = 'game', False, 0
        return True

    async def resume_protocol(self):
        self.calls.append('login')
        self.played = True
        self.phase, self.logged_in, self.auth.viewer_id = 'protocol', True, BINDING.account_id
        self.session_generation = object()
        self.mutate('login', {})
        return True

    async def retire(self, enter_id):
        assert enter_id == self.enter_id
        self.calls.append('retire')
        self.mutate('retire', {})
        self.active = False
        return True

    def close(self):
        self.phase, self.logged_in = 'closed', False


def adapter(client, existing=False):
    """Simulate the invitation transition; do not allocate a device or run OCR."""
    port = ProtocolAcquisitionPort(client, NS(), BINDING)
    prefix = 'observed' if existing else 'created'
    def restore(snapshot, owner, *, creation):
        local = port.stamp()
        return port.stamp(position_basis=prefix + '_opening_invitation_map_start',
                          start_source=prefix + '_invitation_map_sequence',
                          initial_map_area=1, initial_map_frame=local['frame'],
                          initial_map_native=dict(native_ok=True),
                          game_account_id=BINDING.account_id, game_area=1,
                          enter_id=snapshot.enter_id, game_current_block_id=snapshot.initial_start_block_id,
                          protocol_map_sha256=snapshot.fingerprint, protocol_current_block_id=0)

    port._invitation = lambda *args: ('1001', '1002', '1003')
    port.game.restore_opening = restore
    port.game.verify_start_handoff = lambda *args: True
    return port


def session(*, settings=PLAN, existing=False, approve=True, fields=None):
    client = Client()
    port = adapter(client, existing)
    if existing:
        receipt = port.observe_existing_opening(1, 5, 'observed')
    else:
        receipt = port.enter(1, 5, 'created')
        port.read_opening(175)
    event = dict(state='settled', binding=BINDING.payload(), operation='existing_opening' if existing else 'enter',
                 operation_id=receipt['operation_id'], result=receipt)
    route = select_route(175, port.openings[175].nodes, 5)
    batch = NS(binding=BINDING, port=port, settings=settings, last_frame=port.sequence,
               journal=NS(any_event=lambda predicate: predicate(event)), validations=[])

    def play(actual_route, owner):
        value = port.stamp(**TOP, source='maa', current_block_id=BLOCK,
                           outcome='score_retire_requested', clear_verified=False,
                           failure_verified=False, score_retire_block_id=BLOCK,
                           score_retire_reason='upper_below', final_boss_won=False,
                           terminal_clear_observed=False,
                           confirmed_nodes=[n.block_id for n in route.nodes[:-1]])
        value.update(fields or {})
        return value

    def validate(actual_route, decision):
        assert actual_route is route
        assert decision['game_frame'] == decision['frame'] - 1
        batch.validations.append(decision)
        return approve

    batch.validate_score_retire = validate
    port.game.play = play
    batch.last_frame = port.handoff(route, batch)['frame']
    client.calls.clear()
    return client, port, batch, route


@pytest.mark.parametrize('cursor_changed', [True, False])
def test_real_score_decision_to_verified_retire_next_entry_and_settlement(tmp_path, cursor_changed):
    """Use the real planner, owner receipts, budget and journal, with a synthetic wire and game."""
    settings = replace(PLAN, policy=replace(POLICY, target_score=18500,
        score_max_rerolls=1, score_ticket_limit=2), max_attempts=1)
    client = Client()
    client.active = False
    port = adapter(client)
    journal = Journal(tmp_path)
    batch = Batch(settings, port, journal, BINDING)
    decisions = []

    def mutate(kind, value):
        if cursor_changed and kind == 'resume' and client.played:
            value['block_id'] += 1

    def play(route, owner):
        handle = owner.game_session(route)
        visited = [node.block_id for node in route.nodes[:-1]]
        assert visited[-1] == BLOCK
        assets = dict(inventory_verified=True, units=4, relics=8, gold=0, gold_verified=True)
        if route.enter_id == 176:
            assets.update(units=7, relics=11)
        actions = NS(score_observation=((route.enter_id, BLOCK), assets))
        selected, reason = owner.score.replan(handle, route, visited, actions)
        decisions.append((route.enter_id, reason, owner.score.report['map_upper_certified']))
        if reason:
            raw = port.stamp(**TOP, source='maa', current_block_id=BLOCK, confirmed_nodes=visited,
                             outcome='score_retire_requested', clear_verified=False, failure_verified=False)
            return owner.score.request_retire(selected, raw, reason)
        client.active = False
        owner.statistics.score(18800)
        return port.stamp(enter_id=route.enter_id, guild_id=1, difficulty=5, source='maa',
                          outcome='cleared', clear_verified=True, failure_verified=False)

    client.mutate = mutate
    port.game.play = play
    try:
        result = batch.run()
    finally:
        port.close()
    events = [json.loads(line) for line in (tmp_path/'runs'/result['run_id']/'events.jsonl').read_bytes().splitlines()]
    assert decisions[0] == (175, 'upper_below', True), (result, events)
    rows = journal.events()
    assert all(row['state'] == 'settled' for row in rows[1::2])
    assert not any(row['stage'] == 'failed' for row in events)
    if cursor_changed:
        assert result['outcome'] == 'score_retire_unverified' and result['completed'] == {1: 0}
        assert client.calls.count('enter') == 1 and 'retire' not in client.calls
        assert batch.score.budget.rerolls == 0 and batch.score.budget.tickets == 1
        assert [row['operation'] for row in rows[::2]] == ['enter']
        return
    assert result['batch_complete'] and result['completed'] == {1: 1}, (result, events)
    assert decisions[1:] == [(176, None, True)]
    assert client.calls.count('enter') == 2 and client.calls.count('retire') == 1
    assert batch.score.budget.rerolls == 1 and batch.score.budget.tickets == 2
    assert [row['operation'] for row in rows[::2]] == ['enter', 'retire', 'enter']
    assert [e['operation_id'] for e in events if e['stage'] in ('score_ticket', 'score_retry')] == [
        row['operation_id'] for row in rows[::2]]
    assert [(e['stage'], e['enter_id']) for e in events if e['stage'] in ('score_retired', 'cleared')] == [
        ('score_retired', 175), ('cleared', 176)]
    files = [json.loads(p.read_bytes()) for p in (tmp_path/'statistics').glob('*/*.json')]
    assert sorted((row['outcome'], row['settled_score']) for row in files) == [
        ('cleared', 18800), ('score_retired', None)]


@pytest.mark.parametrize('reason', ['upper_below', 'probability_low'])
def test_score_resume_uses_fresh_session_then_bound_readback_once(reason):
    settings = replace(PLAN, policy=replace(POLICY, score_screening='strict'))
    client, port, batch, route = session(settings=settings, fields=dict(score_retire_reason=reason))
    try:
        decision = port.play(route, batch)
        assert batch.validations == [decision] and not client.calls
        assert port.resume_score_run(175, BLOCK) is True
        assert client.calls == ['login', 'top', 'resume', 'top']
        assert port.retire(175, 'once')['operation_id'] == 'once'
        assert port.top()['fresh_start'] is True
        with pytest.raises(BatchStopped):
            port.retire(175, 'twice')
        assert client.calls == ['login', 'top', 'resume', 'top', 'retire', 'top']
    finally:
        port.close()


@pytest.mark.parametrize('change', [
    dict(score_action='hint'), dict(score_action='opening'), dict(target_score=0),
    dict(score_max_rerolls=0), dict(mode='score'),
])
def test_score_permission_requires_automatic_current_policy(change):
    client, port, batch, route = session(settings=replace(PLAN, policy=replace(POLICY, **change)))
    with pytest.raises(BatchStopped):
        port.play(route, batch)
    assert port.closed and not client.calls


@pytest.mark.parametrize('options', [
    dict(existing=True), dict(approve=False), dict(approve=1),
    dict(settings=replace(PLAN, reroll=False)), dict(fields=dict(source='protocol')),
    dict(fields=dict(score_retire_block_id=501)), dict(fields=dict(score_retire_block_id=True)),
    dict(fields=dict(score_retire_block_id=990, current_block_id=990)),
    dict(fields=dict(score_retire_block_id=503, current_block_id=503, confirmed_nodes=[503])),
    dict(fields=dict(final_boss_won=True)), dict(fields=dict(terminal_clear_observed=True)),
    dict(fields=dict(confirmed_nodes=[501])), dict(fields=dict(confirmed_nodes=[])),
    dict(fields=dict(game_frame=0)),
    dict(fields=dict(clear_verified=True)), dict(fields=dict(failure_verified=True)),
    dict(fields=dict(guild_id=True)), dict(fields=dict(frame=999)),
    dict(fields=dict(score_retire_reason='probability_low')),
    dict(fields=dict(score_retire_reason='estimate_below')),
])
def test_forged_retirement_is_never_a_terminal_or_reconnect(options):
    client, port, batch, route = session(**options)
    with pytest.raises(BatchStopped):
        port.play(route, batch)
    with pytest.raises(BatchStopped):
        port.resume_score_run(175, BLOCK)
    assert port.closed and not client.calls


@pytest.mark.parametrize('fault', [
    'enter', 'block', 'no_play', 'wrong_phase', 'new_game', 'new_client_session',
    'old_frame', 'ack_missing', 'ack_revoked', 'denied', 'clear_reconnect', 'defeat_reconnect',
])
def test_retirement_permit_is_local_to_one_owner_and_decision(fault):
    client, port, batch, route = session()
    if fault == 'ack_missing':
        port._creation_acks.clear()
    if fault == 'denied':
        del batch.validate_score_retire
    with pytest.raises(BatchStopped):
        if fault != 'no_play':
            port.play(route, batch)
        if fault == 'old_frame':
            port.stamp()
        if fault == 'ack_revoked':
            port._creation_acks.clear()
        if fault == 'new_client_session':
            client.session_generation = object()
        if fault == 'new_game':
            port.game = NS()
        if fault == 'wrong_phase':
            client.phase = 'protocol'
        if fault == 'clear_reconnect':
            port.top()
        if fault == 'defeat_reconnect':
            port.resume_failed_run(175)
        port.resume_score_run(999 if fault == 'enter' else 175, BLOCK+1 if fault == 'block' else BLOCK)
    assert not client.calls and port.closed


@pytest.mark.parametrize('fault', [
    'account', 'old_session', 'no_session', 'session_changed', 'new_enter', 'missing_guild',
    'difficulty', 'top_type', 'second_top', 'resume_guild', 'resume_difficulty', 'resume_enter',
    'cursor', 'cursor_type', 'map_difference', 'map_partial', 'map_invalid', 'network',
])
def test_readback_must_bind_identity_generation_map_and_exact_cursor(fault):
    client, port, batch, route = session()
    port.play(route, batch)
    generation = client.session_generation

    def mutate(kind, value):
        if kind == 'login':
            if fault == 'account':
                client.auth.viewer_id = 124
            if fault in ('old_session', 'no_session'):
                client.session_generation = generation if fault == 'old_session' else None
        elif kind == 'top':
            if fault == 'new_enter' or fault == 'second_top' and client.calls.count('top') == 2:
                value['enter_id'] = 174
            elif fault == 'missing_guild':
                del value['guild_id']
            elif fault == 'top_type':
                value['guild_id'] = True
            elif fault == 'difficulty':
                value['difficulty'] = 4
        elif kind == 'resume':
            if fault == 'session_changed':
                client.session_generation = object()
            elif fault == 'resume_guild':
                value['guild_id'] = 2
            elif fault == 'resume_difficulty':
                value['difficulty'] = 4
            elif fault == 'resume_enter':
                value['enter_id'] = 174
            elif fault == 'cursor':
                value['block_id'] += 1
            elif fault == 'cursor_type':
                value['block_id'] = float(BLOCK)
            elif fault == 'map_difference':
                value['map_list'][0]['row'] = 2
            elif fault == 'map_partial':
                value['map_list'].pop()
            elif fault == 'map_invalid':
                value['map_list'] = None
            elif fault == 'network':
                raise ProtocolFailure('network_failed')

    client.mutate = mutate
    with pytest.raises((BatchStopped, ProtocolFailure)):
        port.resume_score_run(175, BLOCK)
    with pytest.raises(BatchStopped):
        port.retire(175, 'invalid')
    assert client.calls.count('login') == 1 and 'retire' not in client.calls and port.closed


@pytest.mark.parametrize('fault', ['replay', 'other_id', 'top', 'generation', 'frame', 'lost_ack'])
def test_qualified_resume_is_consumed_before_the_single_retire_call(fault):
    client, port, batch, route = session()
    port.play(route, batch)
    port.resume_score_run(175, BLOCK)

    def lost(kind, value):
        if kind == 'retire':
            raise ProtocolFailure('network_failed')

    with pytest.raises((BatchStopped, ProtocolFailure)):
        if fault == 'replay':
            port.resume_score_run(175, BLOCK)
        if fault == 'top':
            port.top()
        if fault == 'generation':
            client.session_generation = object()
        if fault == 'frame':
            port.stamp()
        if fault == 'lost_ack':
            client.mutate = lost
        port.retire(176 if fault == 'other_id' else 175, 'invalid')
    with pytest.raises(BatchStopped):
        port.retire(175, 'replay')
    assert client.calls.count('retire') == int(fault == 'lost_ack') and port.closed


def test_lost_score_retire_preserves_the_unsettled_intent_and_blocks_replay(tmp_path):
    client, port, owner, route = session()
    port.play(route, owner)
    port.resume_score_run(175, BLOCK)
    journal = Journal(tmp_path)
    batch = Batch(PLAN, port, journal, BINDING)

    def lose_response(kind, value):
        assert kind == 'retire'
        raise ProtocolFailure('network_failed')

    client.mutate = lose_response
    with journal.locked():
        with pytest.raises(ProtocolFailure, match='network_failed'):
            batch.transaction('retire', dict(enter_id=175), lambda oid: port.retire(175, oid))
        intent = journal.last_event()
        assert intent['state'] == 'in_flight' and intent['enter_id'] == 175
        with pytest.raises(BatchStopped, match='blocked_in_flight'):
            batch.transaction('retire', dict(enter_id=175), lambda oid: port.retire(175, oid))
        assert journal.last_event() == intent
    assert client.calls.count('retire') == 1 and port.closed


def test_score_request_forces_fresh_start_and_rejects_screen(tmp_path):
    body = request_body(tmp_path)
    body['settings'] = replace(PLAN, policy=replace(POLICY, score_action='hint',
        area3_bosses=(), area5_bosses=()), reroll=False).payload()
    with pytest.raises(ConfigurationError):
        parse_request(body)
    body.update(access_mode='protocol', account_id=123, keep_old_run=False,
                credentials=dict(username='synthetic', password='synthetic'))
    for old in (False, True):
        assert parse_request(dict(body, keep_old_run=old, credentials=body["credentials"].copy())).keep_old_run is False


@pytest.mark.parametrize('unknown', [True, False])
@pytest.mark.parametrize('legacy', [True, False])
def test_new_start_discards_existing_run_before_opening(tmp_path, unknown, legacy):
    journal, port = Journal(tmp_path), Port()
    value = replace(request(legacy), settings=PLAN)
    assert value.keep_old_run is False
    if unknown:
        pending(journal)
    prepare_restart(value, port, journal, StopSignal(io.StringIO()), lambda _: None)
    assert [row[:2] for row in port.calls] == [('top', 169), ('retire', 169), ('top', 0)]
    if unknown:
        assert journal.last_event()['state'] == 'historical_unknown'
        assert journal.last_event()['replay_forbidden']


def test_score_start_without_active_run_and_unconfirmed_retirement(tmp_path):
    value = replace(request(), settings=PLAN)
    empty = Port(enter=0)
    prepare_restart(value, empty, Journal(tmp_path), StopSignal(io.StringIO()), lambda _: None)
    assert empty.calls == [('top', 0)]
    active = Port(failure='still_active')
    with pytest.raises(BatchStopped, match='restart_retire_unknown'):
        prepare_restart(value, active, Journal(tmp_path), StopSignal(io.StringIO()), lambda _: None)
    assert [row[0] for row in active.calls] == ['top', 'retire']


def test_discard_different_guild_does_not_charge_new_screening_budget(tmp_path):
    from test_labyrinth_score_run import Maps, run, settings
    port = Maps()
    port.active, port.enter_id, port.guild, port.difficulty = True, 175, 3, 5
    config = settings(score_screening='smart', score_max_rerolls=0, score_ticket_limit=1)
    prepare_restart(replace(request(), settings=config), port, Journal(tmp_path),
                    StopSignal(io.StringIO()), lambda _: None)
    outcome, rows, _ = run(tmp_path, config, port, require_fresh_start=True)
    assert outcome['batch_complete'] and (port.retires, port.enters) == (1, 1)
    assert [r['tickets'] for r in rows if r['stage'] == 'score_ticket'] == [1]


@pytest.mark.parametrize('stage', ['authenticating', 'ready', 'opening', 'retiring', 'playing'])
def test_transient_failure_cannot_restart_a_score_batch(tmp_path, stage):
    owner = OwnedRuntime(replace(request(), settings=PLAN), StopSignal(io.StringIO()),
                         lambda _: None, root=tmp_path)
    attempts = []

    def attempt(*args):
        attempts.append(stage)
        owner._progress(dict(stage=stage))
        return dict(outcome='network_failed', batch_complete=False), stage != 'authenticating'

    owner._protocol_attempt = attempt
    assert owner._protocol_retry_loop('cn-bilibili', Journal(tmp_path), None)['outcome'] == 'network_failed'
    assert attempts == [stage]


def test_effective_start_time_includes_owner_setup_and_uses_same_clock(tmp_path, monkeypatch):
    from pcr_maa.labyrinth import batch
    from test_labyrinth_owned_startup import runtime

    owner, _, _ = runtime(tmp_path, monkeypatch)
    owner.request = replace(owner.request, settings=PLAN)
    owner._prepare_animation_setting = lambda server: None
    owner._run_batch = lambda *args: OwnedRuntime._run_batch(owner, *args)
    owner.stop.now = lambda: 123.0
    owner._prepare_restart = lambda journal: setattr(owner.stop, 'now', lambda: 149.0)
    seen = []

    def run_batch(settings, port, *args, **kwargs):
        seen.append((port.score_started_at, kwargs['clock'](), kwargs['keep_old_run'], kwargs['require_fresh_start']))
        return NS(run=lambda: dict(outcome='stopped', batch_complete=False))

    monkeypatch.setattr(batch, 'Batch', run_batch)
    assert owner.run()['outcome'] == 'stopped'
    assert seen == [(123.0, 149.0, False, True)]


@pytest.mark.parametrize('case,outcome,entries,withdrawals', [
    ('unqualified', 'score_final_refund_unverified', 1, 0),
    ('no_minimum', 'complete', 1, 0),
    ('no_budget', 'score_restart_limit', 1, 0),
    ('lost_refund', 'passport_unverified', 1, 1),
    ('incomplete_wins', 'score_final_unverified', 1, 0),
    ('two_restarts', 'complete', 3, 2),
    ('all_low', 'score_restart_limit', 3, 2),
    ('equality', 'complete', 1, 0),
    ('unexpected_score', 'score_settlement_mismatch', 1, 0),
    ('unreadable', 'score_settlement_unverified', 1, 0),
])
def test_five_area_final_checkpoint_through_receipts_and_shared_budgets(
        tmp_path, case, outcome, entries, withdrawals):
    from pcr_maa.labyrinth.servers import get_server
    from test_labyrinth_score_economy import path
    from test_labyrinth_score_goals import settings as limits
    # Use the real channel policy with a synthetic transport and wallet.
    client = Client()
    client.server = get_server('cn-mumu' if case == 'unqualified' else 'cn-bilibili')
    client.active = False
    client.passports = 4
    nodes = path('123446', '1232364', '1234678', '14353247', '12646578').nodes
    client.nodes = [n.payload() for n in nodes]
    block = nodes[-2].block_id
    goals = 2 if case in ('unexpected_score', 'unreadable') else 1
    config = replace(limits(score_max_rerolls=0, score_max_restarts=0 if case == 'no_budget' else 2,
                            settlement_min_score=0 if case == 'no_minimum' else 50000,
                            area3_bosses=[], area5_bosses=[]),
                     goals=(Goal(1, goals),))
    port = adapter(client)
    port.score_enhancements = lambda enter_id: (11, 21, 31, 41)
    batch = Batch(config, port, Journal(tmp_path), BINDING)

    def mutate(kind, value):
        if kind == 'resume' and client.played:
            value['block_id'] = block
        if kind == 'retire':
            if case == 'lost_refund':
                raise ProtocolFailure('passport_unverified')
            client.passports += 1
            client.refund = dict(enter_id=client.enter_id, expected=4, after=client.passports)

    def play(route, owner):
        client.passports -= 1
        reached = case in ('equality', 'unexpected_score', 'unreadable') or (
            case == 'two_restarts' and route.enter_id == 177)
        visited = [n.block_id for n in route.nodes[:-1]]
        if case != 'incomplete_wins':
            owner.score.won_blocks.update(n.block_id for n in nodes[:-1] if n.block_type in (2, 3, 8))
        assets = dict(inventory_verified=True, units=43+reached, relics=27, gold=0, gold_verified=True)
        actions = NS(score_observation=((route.enter_id, block), assets))
        chosen, reason = owner.score.replan(owner.game_session(route), route, visited, actions)
        if reason:
            raw = port.stamp(enter_id=route.enter_id, guild_id=1, difficulty=5, source='maa',
                             current_block_id=block, confirmed_nodes=visited,
                             outcome='score_retire_requested', clear_verified=False, failure_verified=False)
            return owner.score.request_retire(chosen, raw, reason)
        owner.score.before_final_boss(chosen)
        assert owner.score.final_score == (49800 if case == 'no_minimum' else 50000)
        client.active = False
        if case != 'unreadable':
            owner.statistics.score(49800 if case in ('unexpected_score', 'no_minimum') else 50000)
        return port.stamp(enter_id=route.enter_id, guild_id=1, difficulty=5, source='maa',
                          outcome='cleared', clear_verified=True, failure_verified=False)

    client.mutate = mutate
    port.game.play = play
    try:
        result = batch.run()
    finally:
        port.close()
    assert result['outcome'] == outcome, (result, client.calls, batch.score.final_score)
    assert (client.calls.count('enter'), client.calls.count('retire')) == (entries, withdrawals)
    assert batch.score.budget.rerolls == 0
    row, = [json.loads(p.read_bytes()) for p in (tmp_path/'statistics').glob('*/goals/*.json')]
    assert row['played'] == entries
    if case == 'no_minimum':
        assert row['settled_score'] == row['conditional_score'] == 49800
        assert row['restarts'] == row['withdrawals'] == 0 and row['net_tickets'] == 1
    if case == 'two_restarts':
        assert row['restarts'] == row['refunds'] == row['withdrawals'] == 2
        assert row['net_tickets'] == 1 and row['settled_score'] == 50000
    if goals == 2:
        assert row['outcome'] == 'cleared' and row['unstarted'] == 1 and row['stop'] == outcome
        assert row['settled_score'] == (None if case == 'unreadable' else 49800)
        assert result['completed'] == {1: 1}
