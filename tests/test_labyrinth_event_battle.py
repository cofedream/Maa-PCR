"""Detached event forecasts only, including owner binding and two-view inference."""

from types import SimpleNamespace as NS

import pytest

from pcr_maa.database import DATABASE_SNAPSHOT
from pcr_maa.labyrinth import event_battle as eb
from pcr_maa.labyrinth.battle_runtime import _MARKS
from pcr_maa.labyrinth.battle_search import Unavailable

UNITS = (100101, 100201, 100301, 100401, 100501, 100601)


class Pair:
    problem = ''

    def __init__(self):
        quests = {}
        for area in range(1, 6):
            for kind, count in ((1, 36), (2, 14 if area >= 4 else 12), (3, 5)):
                for i in range(count):
                    qid = area * 1000 + kind * 100 + i
                    bucket = 'normal' if kind == 1 else ('robot_ex' if i < 6 else
                              'other_ex' if i < 12 else 'special_dual_ex')
                    quests[qid] = dict(area=area, quest_id=qid, wave_total_hp=count - i,
                                       bucket=bucket, quest_type=kind, limit_time=90)
        self.catalog = NS(version='fixture', rows=dict(quests=quests, units=dict.fromkeys(UNITS)))
        self.calls = []
        self.rankings = []
        self.deadlines = []
        self.failure = None

    def mark_stacks_for_relics(self, relic_ids):
        assert relic_ids == [77, 50002]
        return [1, 2, 3, 4, 5]

    def run_bounded(self, fn, deadline):
        self.deadlines.append(deadline)
        return fn()

    def affinities(self, context, units):
        self.rankings.append(context['quest_id'])
        assert units == list(UNITS)
        return [{u: (float(u), -float(u)) for u in units}] * 2

    def evaluate_batch(self, context, groups):
        qid = context['quest_id']
        row = self.catalog.rows['quests'][qid]
        self.calls.append((context, groups))
        assert row['area'] == context['area'] and context['db_version'] == self.catalog.version
        assert context['mark_stacks'] == [1, 2, 3, 4, 5]
        assert all(len(set(g)) == 5 and set(g) <= set(context['owned_unit_ids']) for g in groups)
        if self.failure and row['quest_type'] == 2:
            raise Unavailable(self.failure)
        base = .8 if row['quest_type'] == 1 else .4
        return tuple([{'p_win': base + (0 if UNITS[0] in g else .05) + delta,
                       'win_remaining_seconds': 70 + time_delta} for g in groups]
                     for delta, time_delta in ((.1, 7), (0, 0)))


def inputs(**options):
    data = dict(models=Pair(), area=1, difficulty=5, owned=UNITS, relic_ids=[77, 50002],
                stacks=dict(zip(_MARKS, (1, 2, 3, 4, 5))), gold=321, revive_available=True)
    return {**data, **options}


def test_known_quest_uses_bound_team_and_low_view_win_and_elapsed_time():
    data = inputs(team=UNITS[:5], quest_ids={11051: 1101, 11052: 1201})
    result = eb.estimate_event_battles([11051, 11052, 11053, 11072, True], **data)
    assert result == {11051: eb.BattleRisk(.8, 'nn_team_quest', '', 1, 20),
                      11052: eb.BattleRisk(.4, 'nn_team_quest', '', 1, 20)}
    pair = data['models']
    assert len(pair.deadlines) == 1 and not pair.rankings
    assert [c['quest_id'] for c, _ in pair.calls] == [1101, 1201]
    assert all(groups == (UNITS[:5],) for _, groups in pair.calls)


@pytest.mark.parametrize('area,event', [(1, 1105), (2, 1109), (3, 1113), (4, 1113), (4, 1117), (5, 1117)])
def test_pool_uses_current_region_and_only_real_waves_including_all_ex(area, event):
    data = inputs(area=area)
    opts = (event * 10 + 1, event * 10 + 2)
    a, b = eb.estimate_event_battles(opts, **data).values()
    assert a.win_probability == pytest.approx(.85) and b.win_probability == pytest.approx(.45)
    assert a.source == b.source == 'nn_candidate_pool'
    assert a.samples == 5 and b.samples == (14 if area >= 4 else 12)
    pair = data['models']
    assert len(pair.rankings) == (4 if area >= 4 else 3)
    assert len(pair.deadlines) == 1
    ids = {ctx['quest_id'] for ctx, _ in pair.calls}
    expected = [k for k, r in pair.catalog.rows['quests'].items()
                if r['area'] == area and r['quest_type'] == 2]
    assert set(expected) <= ids and len(ids) == 5 + len(expected)
    assert all(ctx['area'] == area and ctx['alpha_rupee'] == 321 for ctx, _ in pair.calls)


def test_single_legal_team_uses_no_affinity_and_flags_cross_difficulty():
    data = inputs(owned=[str(uid // 100) for uid in UNITS[:5]], difficulty=3)
    risk = eb.estimate_event_battles([11051], **data)[11051]
    assert risk.reason == 'trained_on_difficulty_5' and risk.source == 'nn_candidate_pool'
    assert not data['models'].rankings


@pytest.mark.parametrize('options,reason', [
    (dict(models=None), 'model_unavailable'), (dict(unavailable_reason='model_disabled'), 'model_disabled'),
    (dict(difficulty=True), 'area_mismatch'), (dict(area=4, difficulty=1), 'area_mismatch'),
    (dict(area=None), 'area_mismatch'), (dict(owned=UNITS[:4]), 'inventory_unverified'),
    (dict(owned=UNITS + UNITS[:1]), 'invalid_roster_or_team'),
    (dict(team=UNITS[:4]), 'inventory_unverified'),
    (dict(team=(*UNITS[:4], 999999)), 'invalid_roster_or_team'),
    (dict(team=(*UNITS[:4], UNITS[0])), 'invalid_roster_or_team'),
    (dict(owned=UNITS[1:], team=UNITS[:5]), 'invalid_roster_or_team'),
    (dict(gold=True), 'inventory_unverified'), (dict(gold=None), 'inventory_unverified'),
    (dict(gold=-1), 'inventory_unverified'), (dict(revive_available=None), 'inventory_unverified'),
    (dict(relic_ids=None), 'inventory_unverified'), (dict(relic_ids=[77]), 'inventory_unverified'),
    (dict(relic_ids=[77, 77, 50002]), 'inventory_unverified'),
    (dict(stacks=None), 'inventory_unverified'), (dict(stacks={}), 'inventory_unverified'),
    (dict(stacks=dict.fromkeys(_MARKS, 1)), 'mark_stacks_mismatch'),
    (dict(quest_ids={11051: None}), 'quest_mismatch'), (dict(quest_ids={11051: 2100}), 'quest_mismatch'),
    (dict(quest_ids={11051: 1200}), 'quest_mismatch'), (dict(quest_ids={11051: 1300}), 'quest_mismatch'),
    (dict(quest_ids={11051: 9999}), 'quest_mismatch'),
    (dict(deadline=0), 'model_timeout'), (dict(deadline=float('nan')), 'invalid_deadline'),
])
def test_missing_or_conflicting_inputs_never_turn_into_model_predictions(options, reason):
    data = inputs(**options)
    results = eb.estimate_event_battles([11051, 11052], normal_win_rate=88, extreme_win_rate=42, **data)
    assert results == {11051: eb.BattleRisk(.88, 'settings', reason, 0),
                       11052: eb.BattleRisk(.42, 'settings', reason, 0)}
    if data['models']:
        assert not data['models'].calls


@pytest.mark.parametrize('failure', ['model_timeout', 'model_busy', 'onnx_run_failed'])
def test_partial_comparison_never_mixes_prediction_and_settings(failure):
    data = inputs()
    data['models'].failure = failure
    out = eb.estimate_event_battles([11051, 11052], **data)
    assert len(data['models'].calls) == 6
    assert all(v.source == 'settings' and v.reason == failure for v in out.values())


@pytest.mark.parametrize('deadline,expected', [(None, 7.25), (7.13, 7.13), (9., 7.25)])
def test_both_branches_share_the_shorter_deadline(deadline, expected, monkeypatch):
    monkeypatch.setattr(eb, 'time', NS(monotonic=lambda: 7.))
    data = inputs()
    eb.estimate_event_battles([11051, 11052], deadline=deadline, **data)
    assert data['models'].deadlines == [expected]


def test_elapsed_budget_exits_between_quests_without_more_work(monkeypatch):
    times = iter((7., 7., 7., 7.26))
    monkeypatch.setattr(eb, 'time', NS(monotonic=lambda: next(times)))
    data = inputs()
    results = eb.estimate_event_battles([11051, 11052], **data)
    assert len(data['models'].calls) == 1
    assert all(v.reason == 'model_timeout' for v in results.values())


def test_weighted_probability_and_win_time_are_conditional(monkeypatch):
    # 36 normal waves, first four strata of 7 and last stratum of 8.
    outcomes = iter(((0., 90.), (0., 90.), (0., 90.), (.5, 10.), (1., 20.)))
    monkeypatch.setattr(eb, '_predict', lambda *_: next(outcomes))
    risk = eb.estimate_event_battles([11051], **inputs())[11051]
    assert risk.win_probability == pytest.approx((7 * .5 + 8) / 36)
    assert risk.win_seconds == pytest.approx((7 * .5 * 10 + 8 * 20) / (7 * .5 + 8))


def test_no_arena_does_not_touch_model_and_invalid_rates_are_not_silent():
    assert eb.estimate_event_battles([23161, 33162, 11071, 11053, None], models=object()) == {}
    with pytest.raises(ValueError, match='invalid_event_win_rate'):
        eb.estimate_event_battles([11051], normal_win_rate=True)


@pytest.fixture
def owner():
    db = NS(version='fixture')
    token = DATABASE_SNAPSHOT.set(db)
    try:
        models = Pair()
        settings = NS(difficulty=5, strategy=NS(use_battle_model=True))
        status = NS(models=models, database=db)
        batch = NS(settings=settings, _battle_support=status)
        base = NS(block_id=10101, area=1, next_ids=(10201,))
        node = NS(block_id=10201, area=1, block_type=5)
        route = NS(nodes=(base, node), source='protocol', enter_id=123)
        observation = dict(units=6, relics=2, gold=321, inventory_verified=True, gold_verified=True)
        a = NS(owned=[str(u // 100) for u in UNITS], team=object(), role_pending=[], batch=batch,
               enter_id=123, stack_conflicts=set(), owned_relic_ids={77},
               stacks=inputs()['stacks'], score_observation=((123, 10101), observation))
        a.battle_planner = NS(actions=a, known_relics={50002}, used_revive=False, models=models, status=status)
        yield a, route, node
    finally:
        DATABASE_SNAPSHOT.reset(token)


def test_owner_detaches_current_inventory_and_ignores_prior_team(owner):
    a, route, node = owner
    snapshot = eb.battle_inputs(a, route, node)
    assert snapshot['relic_ids'] == (77, 50002) and snapshot['revive_available'] is True
    assert 'team' not in snapshot and snapshot['gold'] == 321
    a.battle_planner.used_revive = True
    assert eb.battle_inputs(a, route, node)['revive_available'] is False
    a.owned.clear()
    a.owned_relic_ids.clear()
    a.stacks.clear()
    a.score_observation[1].clear()
    assert eb.estimate_event_battles([11051], **snapshot)[11051].source == 'nn_candidate_pool'


@pytest.mark.parametrize('alter,reason', [
    (lambda a, r, n: setattr(a.battle_planner, 'models', None), 'model_unavailable'),
    (lambda a, r, n: setattr(a.batch.settings.strategy, 'use_battle_model', False), 'model_disabled'),
    (lambda a, r, n: setattr(a.batch, '_battle_support', NS()), 'model_binding_changed'),
    (lambda a, r, n: setattr(a.battle_planner, 'actions', object()), 'model_binding_changed'),
    (lambda a, r, n: setattr(a.battle_planner.status, 'database', NS(version='fixture')), 'model_binding_changed'),
    (lambda a, r, n: setattr(a, 'enter_id', 124), 'map_binding_changed'),
    (lambda a, r, n: setattr(n, 'block_type', 3), 'map_binding_changed'),
    (lambda a, r, n: setattr(r.nodes[0], 'next_ids', ()), 'map_binding_changed'),
    (lambda a, r, n: setattr(r, 'source', 'screen'), 'map_binding_changed'),
    (lambda a, r, n: setattr(a, 'score_observation', ((123, 10102), a.score_observation[1])), 'inventory_unverified'),
    (lambda a, r, n: a.score_observation[1].update(gold_verified=False), 'inventory_unverified'),
    (lambda a, r, n: a.score_observation[1].update(relics=3), 'inventory_unverified'),
    (lambda a, r, n: a.score_observation[1].update(units=7), 'inventory_unverified'),
    (lambda a, r, n: a.role_pending.append('1007'), 'inventory_unverified'),
    (lambda a, r, n: a.stack_conflicts.add('守备'), 'inventory_unverified'),
])
def test_owner_never_uses_stale_or_partial_inventory(owner, alter, reason):
    a, route, node = owner
    alter(a, route, node)
    assert eb.battle_inputs(a, route, node) == {'unavailable_reason': reason}


def test_multiple_arena_ids_share_the_same_evaluations_for_identical_area_samples():
    data = inputs(area=4)
    result = eb.estimate_event_battles((11131, 11132, 11171, 11172), **data)
    assert result[11131] is result[11171] and result[11132] is result[11172]
    assert len(data['models'].calls) == 19


def test_bad_quest_key_is_not_treated_as_permission_to_sample_another_enemy():
    risk = eb.estimate_event_battles([11051], **inputs(quest_ids={'11051': 1100}))[11051]
    assert risk.source == 'settings' and risk.reason == 'quest_mismatch'


def test_unloaded_pair_is_never_initialized_by_event_planning():
    risk = eb.estimate_event_battles([11051], **inputs(models=object()))[11051]
    assert risk.reason == 'model_unavailable'


def test_bad_probability_in_either_view_cancels_both_estimates(monkeypatch):
    def invalid(context, groups):
        row = dict(p_win=.5, win_remaining_seconds=5.)
        return [row] * len(groups), [dict(row, p_win=float('nan'))] * len(groups)
    data = inputs()
    monkeypatch.setattr(data['models'], 'evaluate_batch', invalid)
    result = eb.estimate_event_battles([11051, 11052], **data)
    assert all(v.reason == 'invalid_model_value' and v.source == 'settings' for v in result.values())


def test_single_quest_adapter_requires_the_callers_own_model_boundary():
    pair = Pair()
    ctx = dict(db_version='fixture', owned_unit_ids=list(UNITS), quest_id=1101, area=1,
               mark_stacks=[1, 2, 3, 4, 5])
    quest = pair.catalog.rows['quests'][1101]
    assert eb.predict_quest(pair, ctx, (), quest) == pytest.approx((.85, 20))
    assert eb.predict_quest(pair, ctx, UNITS[:5], quest) == pytest.approx((.8, 20))
    assert not pair.deadlines


def test_direct_inventory_cannot_use_another_node_or_a_matching_copy(owner):
    a, route, node = owner
    current = route.nodes[0]
    assert 'area' not in eb.verified_inventory(a, route, current)
    assert eb.verified_inventory(a, route, NS(**vars(current))) == {'unavailable_reason': 'map_binding_changed'}
    assert eb.verified_inventory(a, route, node) == {'unavailable_reason': 'inventory_unverified'}
