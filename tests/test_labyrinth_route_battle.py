"""Equal-economy forks may use a verified quest, never the opening filter."""
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import route_battle as rb, score_planning as scoring
from pcr_maa.labyrinth.battle_runtime import _MARKS
from pcr_maa.labyrinth.battle_search import Unavailable
from pcr_maa.labyrinth.routes import Policy, select_route
from test_labyrinth_score_planning import _map


ROSTER = tuple(range(100101, 100701, 100))
POLICY = Policy(mode='smart_score', score_screening='smart', score_action='opening',
                area3_bosses=(), area5_bosses=(), target_score=50000, min_ex_battles=1)


class Models:
    problem = ''

    def __init__(self):
        self.calls = []
        self.workers = 0
        self.scores = {101: (.55, 40), 102: (.85, 29)}
        quests = {q: dict(quest_id=q, quest_type=2, area=1, limit_time=90) for q in self.scores}
        self.catalog = NS(version='offline', rows=dict(quests=quests, relics={420: {}}, units=dict.fromkeys(ROSTER)))

    def run_bounded(self, fn, deadline):
        self.workers += 1
        assert 0 < deadline - rb.monotonic() <= .201
        return fn()

    def mark_stacks_for_relics(self, relics):
        assert relics == [420]
        return [0, 1, 0, 0, 0]

    def affinities(self, context, units):
        return [{u: (u, -u) for u in units}] * 2

    def evaluate_batch(self, context, teams):
        assert all(len(t) == 5 and set(t) <= set(context['owned_unit_ids']) for t in teams)
        self.calls.append(context)
        win, seconds = self.scores[context['quest_id']]
        return [[dict(p_win=win + extra, win_remaining_seconds=90 - seconds) for _ in teams]
                for extra in (0, .01)]


def fork(*, delayed=False, merged=False, first_kind=2, ids=(101, 102)):
    columns = ([(first_kind, first_kind)] if delayed else []) + [(3, 3)]
    full = []
    for node in _map(columns, difficulty=5):
        if node.area == 1 and node.block_type == 3:
            node = replace(node, quest_id=ids[node.row - 1])
        if delayed and not merged and node.block_id in (10201, 10202):
            node = replace(node, next_ids=(10300 + node.row,))
        full.append(node)
    route = select_route(42, tuple(full), 5, replace(POLICY, mode='score'))
    assert route.nodes[1].block_id == 10201
    return route


def state(route, models, offset=1):
    data = dict(models=models, difficulty=5, block_id=route.nodes[offset - 1].block_id, enter_id=route.enter_id,
                owned=tuple(str(u // 100) for u in ROSTER), relic_ids=(420,),
                stacks=dict(zip(_MARKS, (0, 1, 0, 0, 0))), gold=1000, revive_available=False, boss_mode='single')
    return dict(inventory_verified=True, gold_verified=True, units=len(ROSTER), relics=1, gold=1000,
                guild_id=1, enhance_node_ids=[11, 21, 31], route_battle=data)


@pytest.mark.parametrize('delayed', [False, True])
def test_same_economic_path_retains_both_exact_encounters_only_after_start(delayed):
    route, models = fork(delayed=delayed), Models()
    data = state(route, models)
    baseline, plain = scoring.plan_score(route, 5, POLICY, state=data, offset=0)
    assert baseline is route and plain['evaluated'] == 1 and not models.workers
    assert plain['expected_score'] < 48000 and not plain['changed']
    old, prior = scoring.plan_score(route, 5, POLICY, offset=1, state=dict(data, route_battle={}))
    chosen, report = scoring.plan_score(route, 5, POLICY, offset=1, state=data)
    assert old is route and chosen.nodes[1].block_id == 10202
    assert chosen.nodes[0] is route.nodes[0] and chosen.nodes[-1] is route.nodes[-1]
    assert report['expected_score'] == prior['expected_score'] and report['gain'] == 0
    assert report['battle_win_delta'] == pytest.approx(.30) and report['battle_seconds_saved'] == 11
    assert rb.verified_switch(report) and report['changed']
    assert [r['quest_id'] for r in models.calls] == [101, 102] and models.workers == 1


@pytest.mark.parametrize('settings', [
    dict(ids=(None, None)), dict(ids=(101, None)), dict(ids=(101, 101)),
    dict(delayed=True, merged=True), dict(delayed=True, first_kind=7),
])
def test_no_unknown_redundant_premature_or_post_shop_inference(settings):
    route, models = fork(**settings), Models()
    chosen, report = scoring.plan_score(route, 5, POLICY, offset=1, state=state(route, models))
    assert chosen is route and not report['changed'] and not models.workers


@pytest.mark.parametrize('change', [
    dict(gold_verified=False), dict(inventory_verified=False), dict(conflict=True),
    dict(units=5), dict(relics=2), dict(gold=2000),
])
def test_untrusted_or_mismatched_readback_cannot_decide_a_fork(change):
    route, models = fork(), Models()
    chosen, report = scoring.plan_score(route, 5, POLICY, offset=1, state=dict(state(route, models), **change))
    assert chosen is route and report['route_battle_reason'] == 'inventory_unverified'
    assert not models.workers


@pytest.mark.parametrize('change', [
    dict(enter_id=19), dict(block_id=10102), dict(difficulty=1), dict(models=None),
    dict(owned=ROSTER[:-1] + (ROSTER[0],)), dict(stacks={}), dict(relic_ids=(421,)),
    dict(revive_available=True), dict(owned=ROSTER[:-1] + (1,)),
])
def test_stale_or_incomplete_model_context_never_selects_a_route(change):
    route, models = fork(), Models()
    data = state(route, models)
    data['route_battle'].update(change)
    chosen, report = scoring.plan_score(route, 5, POLICY, offset=1, state=data)
    assert chosen is route and not rb.verified_switch(report)
    assert report['route_battle_reason'] and not models.calls


@pytest.mark.parametrize('new,changed', [
    ((.56, 39), False), ((.54, 13), False), ((.55, 35), True), ((.60, 46), True), ((.61, 46), True),
    ((float('nan'), 35), False), ((.85, -1), False), ((.85, 91), False),
])
def test_require_a_meaningful_gain_without_sacrificing_probability(new, changed):
    route, models = fork(), Models()
    models.scores[102] = new
    chosen, report = scoring.plan_score(route, 5, POLICY, offset=1, state=state(route, models))
    assert (chosen is not route) == changed and rb.verified_switch(report) == changed


def test_alternate_must_pass_the_full_score_projection_again(monkeypatch):
    route, models = fork(), Models()
    original = scoring.project_score

    def drift(candidate, *args, **kwargs):
        row = original(candidate, *args, **kwargs)
        if candidate.nodes[1].block_id == 10202:
            row['expected_score'] -= 1
        return row

    monkeypatch.setattr(scoring, 'project_score', drift)
    chosen, report = scoring.plan_score(route, 5, POLICY, offset=1, state=state(route, models))
    assert chosen is route and report['route_battle_reason'] == 'economy_changed'
    assert not rb.verified_switch(report)


def test_failing_second_model_call_cannot_adopt_partial_scores(monkeypatch):
    route, models = fork(), Models()
    original = models.evaluate_batch

    def attempt(context, teams):
        if context['quest_id'] == 102:
            raise Unavailable('model_timeout')
        return original(context, teams)
    monkeypatch.setattr(models, 'evaluate_batch', attempt)
    chosen, report = scoring.plan_score(route, 5, POLICY, offset=1, state=state(route, models))
    assert chosen is route and report['route_battle_reason'] == 'model_timeout'
    assert len(models.calls) == 1 and not rb.verified_switch(report)


def test_each_fork_uses_current_money_and_roster_without_a_stale_cache():
    route, models = fork(), Models()
    data = state(route, models)
    scoring.plan_score(route, 5, POLICY, offset=1, state=data)
    data.update(gold=0, units=5)
    data['route_battle'].update(gold=0, owned=ROSTER[:5])
    scoring.plan_score(route, 5, POLICY, offset=1, state=data)
    assert [(v['alpha_rupee'], len(v['owned_unit_ids'])) for v in models.calls] == [
        (1000, 6), (1000, 6), (0, 5), (0, 5)]


def test_post_purchase_relic_and_mark_change_are_recomputed_together(monkeypatch):
    route, models = fork(), Models()
    data = state(route, models)
    initial, first = scoring.plan_score(route, 5, POLICY, offset=1, state=data)
    assert initial is not route and rb.verified_switch(first)
    models.catalog.rows['relics'][421] = {}
    marks = [0, 1, 0, 0, 2]
    monkeypatch.setattr(models, 'mark_stacks_for_relics', lambda items: marks if items == [420, 421] else [])
    models.scores[102] = (.4, 35)
    data.update(gold=220, relics=2, owned_relic_ids=(420, 421))
    data['route_battle'].update(gold=220, relic_ids=(420, 421), stacks=dict(zip(_MARKS, marks)))
    after, report = scoring.plan_score(route, 5, POLICY, offset=1, state=data)
    assert after is route and report['route_battle_reason'] == 'no_battle_gain'
    assert len(models.calls) == 4 and models.calls[0]['relic_ids'] == [420]
    assert all(v['relic_ids'] == [420, 421] and v['mark_stacks'] == marks and v['alpha_rupee'] == 220
               for v in models.calls[2:])


@pytest.mark.parametrize('delta,seconds', [(-.01, 10), (float('inf'), 0), (.1, float('nan')), (True, 0), (.01, -6)])
def test_bare_or_nonfinite_switch_claim_never_permits_a_change(delta, seconds):
    claim = dict(reason='battle_advantage', gain=0, battle_comparison='verified', complete=True,
                 offset=1, changed=True, battle_quest_before=101, battle_quest_after=102,
                 battle_win_delta=delta, battle_seconds_saved=seconds)
    assert not rb.verified_switch(claim)


@pytest.mark.parametrize('changed', [
    dict(complete=False), dict(changed=False), dict(reason='unchanged'), dict(gain=-1),
    dict(gain=1), dict(gain=False), dict(battle_comparison='unknown'), dict(offset=0),
    dict(battle_quest_before=102), dict(battle_quest_after=None), dict(battle_quest_after=True),
])
def test_only_complete_distinct_same_score_live_comparisons_can_switch(changed):
    claim = dict(reason='battle_advantage', gain=0, battle_comparison='verified', complete=True,
                 offset=1, changed=True, battle_quest_before=101, battle_quest_after=102,
                 battle_win_delta=.1, battle_seconds_saved=-.1)
    assert rb.verified_switch(claim) and not rb.verified_switch(dict(claim, **changed))


@pytest.mark.parametrize('alter,reason', [
    (dict(quest_type=1), 'quest_context_mismatch'),
    (dict(quest_id=111), 'quest_context_mismatch'),
    (dict(area=2), 'quest_context_mismatch'),
])
def test_invalid_second_quest_drops_the_complete_comparison(alter, reason):
    route, models = fork(), Models()
    models.catalog.rows['quests'][102].update(alter)
    chosen, report = scoring.plan_score(route, 5, POLICY, offset=1, state=state(route, models))
    assert chosen is route and report['route_battle_reason'] == reason


@pytest.mark.parametrize('case', ['single', 'multi', 'disallowed', 'wrong_wave'])
def test_boss_fork_obeys_player_filter_wave_identity_and_multi_team_mode(case):
    route, models = fork(), Models()
    origin, first = route.nodes[-2:]
    prefix = replace(origin, next_ids=(first.block_id, first.block_id + 1))
    first = replace(first, quest_id=770531601)
    alternate = replace(first, row=2, block_id=first.block_id + 1, quest_id=770531801)
    route = replace(route, nodes=route.nodes[:-2] + (prefix, first),
                    full_map=route.full_map[:-2] + (prefix, first, alternate))
    offset = len(route.nodes) - 1
    models.scores = {first.quest_id: (.5, 41), alternate.quest_id: (.8, 32)}
    for q in models.scores:
        models.catalog.rows['quests'][q] = dict(
            quest_id=q, wave_group_id=q, enemy_ids=[q], reward_id=553, is_difficulty5_boss=True,
            bucket='boss_5f_d5', area=5, quest_type=3, limit_time=90)
    config = replace(POLICY, area5_bosses=(302501,)) if case == 'disallowed' else POLICY
    data = state(route, models, offset)
    if case == 'multi':
        data['route_battle']['boss_mode'] = 'multi'
    if case == 'wrong_wave':
        models.catalog.rows['quests'][alternate.quest_id]['enemy_ids'] = [first.quest_id]
    chosen, report = scoring.plan_score(route, 5, config, offset=offset, state=data)
    if case == 'single':
        assert rb.verified_switch(report) and chosen.nodes[-1] == alternate
        assert chosen.nodes[:offset] == route.nodes[:offset]
    else:
        assert chosen is route and not rb.verified_switch(report)
        if case == 'wrong_wave':
            assert report['route_battle_reason'] == 'quest_context_mismatch'
        else:
            assert not models.workers


def test_completion_after_deadline_is_ignored_even_with_both_predictions(monkeypatch):
    route, models = fork(), Models()
    now = [0.]
    monkeypatch.setattr(rb, 'monotonic', lambda: now[0])
    def late(fn, deadline):
        results = fn()
        now[0] = deadline
        return results
    monkeypatch.setattr(models, 'run_bounded', late)
    chosen, report = scoring.plan_score(route, 5, POLICY, offset=1, state=state(route, models))
    assert len(models.calls) == 2 and chosen is route and not rb.verified_switch(report)
    assert report['route_battle_reason'] == 'model_timeout'


def test_probe_cannot_exceed_its_horizon_or_work_budget(monkeypatch):
    route, models = fork(delayed=True), Models()
    data = state(route, models)
    with monkeypatch.context() as patch:
        patch.setattr(rb, '_HORIZON', 1)
        assert scoring.plan_score(route, 5, POLICY, offset=1, state=data)[0] is route
    monkeypatch.setattr(rb, '_MAX_STATES', 1)
    chosen, report = scoring.plan_score(route, 5, POLICY, offset=1, state=data)
    assert chosen is route and report['route_battle_reason'] == 'battle_budget'
    assert not models.workers


def test_bound_inventory_score_owner_switches_only_the_current_suffix(tmp_path):
    from pcr_maa.database import DATABASE_SNAPSHOT
    from pcr_maa.labyrinth.batch import Batch, Binding, GameRunSession
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.preset_execution import Journal
    route, models = fork(), Models()
    binding = Binding(1, 'offline')
    lines = []
    config = Settings((Goal(5, 1),), difficulty=5, policy=POLICY)
    batch = Batch(config, NS(), Journal(tmp_path), binding, log=lines.append)
    handle = GameRunSession(batch.run_id, binding, route, 5, 5, 'created', 'map', 10101, 1, 0)
    batch._game_session = handle
    batch._game_session_owner = batch._game_owner()
    batch.last_frame = 0
    batch.score.opening = route
    db = NS(version='offline')
    batch._battle_support = NS(models=models, database=db)
    observation = dict(inventory_verified=True, gold_verified=True, units=6, relics=1, gold=1000)
    actions = NS(batch=batch, enter_id=42, owned=[str(u // 100) for u in ROSTER],
                 owned_relic_ids={420}, score_observation=((42, 10101), observation),
                 stacks=state(route, models)['route_battle']['stacks'], stack_conflicts=set(), role_pending=[])
    actions.battle_planner = NS(models=models, used_revive=False, known_relics=set(),
                                actions=actions, status=batch._battle_support)
    token = DATABASE_SNAPSHOT.set(db)
    try:
        selected, retry = batch.score.replan(handle, route, [10101], actions)
        assert retry is None and selected.nodes[1].block_id == 10202
        assert batch.game_session(selected) == replace(handle, route=selected)
        assert batch.score.changes == 1 and batch.journal.events() == []
        assert batch.score.report['gain'] == 0 and batch.score.report['battle_comparison'] == 'verified'
        assert models.workers == 1
        # A repeated map confirmation cannot trigger another search or reroute.
        repeated, retry = batch.score.replan(batch.game_session(selected), selected, [10101], actions)
        assert repeated is selected and retry is None and models.workers == 1
    finally:
        DATABASE_SNAPSHOT.reset(token)
