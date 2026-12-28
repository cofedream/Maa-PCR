"""Actual bounded search with synthetic Tower outputs. No account, runtime model or UI."""
from copy import deepcopy
from time import monotonic

import pytest

from pcr_maa.labyrinth.battle_boss import search_trio
from pcr_maa.labyrinth.battle_search import Unavailable
from test_labyrinth_battle_selection import formation, select


def multi(*, size=19, retry=0, difficulty=5):
    c = formation(boss=True, size=size, retry=retry, difficulty=difficulty)
    c.scored = []
    for i, row in enumerate(c.rows['units'].values()):
        row.update(talent_id=i % 5 + 1, role_id=i % 8 + 1, atk_type=i % 2 + 1)
    c.models.run_bounded = lambda work, deadline: work()
    c.models.affinities = lambda ctx, units: [{u: (i, -i) for i, u in enumerate(units)}] * 2

    def score(ctx, batch):
        assert ctx == c.ctx and ctx is not c.ctx and ctx['owned_unit_ids'] is not c.ctx['owned_unit_ids']
        assert 0 < len(batch) <= 64
        c.scored.extend(batch)
        results = [dict(damage_ratio=.6 + min(team) / 1e6, p_win=.7, p_wipe=.2, p_timeout=.1,
                        p_win_epistemic_std=.05, bucket=c.rows['quests'][ctx['quest_id']]['bucket'])
                   for team in batch]
        return results, deepcopy(results)
    c.models.evaluate_batch = score
    return c


@pytest.mark.parametrize('difficulty', (2, 3, 4))
def test_lower_difficulty_boss_trio_uses_actual_catalog_bucket(difficulty):
    c = multi(size=16, difficulty=difficulty)
    plan = select(c, requested=3)
    assert c.scored and len(plan.teams) == 3
    assert len(set().union(*(t.members for t in plan.teams))) == 15
    assert c.selector.last['source'] == 'model' and 'p_win' not in c.selector.last


@pytest.mark.parametrize('changes', [
    dict(difficulty=1), dict(difficulty=2), dict(difficulty=True), dict(difficulty=5),
    dict(area=3), dict(quest_id=770530602), dict(quest_id=770530601.0),
])
def test_mismatched_boss_never_reaches_scoring(changes):
    c = multi(size=16, difficulty=3)
    with pytest.raises(Unavailable, match='boss_difficulty_mismatch'):
        search_trio(c.models, {**c.ctx, **changes}, (), monotonic() + 10)
    assert not c.scored


@pytest.mark.parametrize('size', [15, 19, 32, 64])
def test_full_roster_disjoint_trio_confirmed_on_second_batch(size):
    c = multi(size=size)
    plan = select(c, requested=3)
    assert plan is not None and plan.safe_count == 1
    decision = c.selector.last
    assert decision['source'] == 'model' and decision['estimated_only']
    assert 'joint_win_probability' not in decision and 'observed_win_rate' not in decision
    assert 0 < decision['candidates'] == len(c.scored) - 3 <= 4096
    assert len(set(c.scored)) == decision['candidates']
    assert set().union(*c.scored) == set(c.long)
    assert decision['portfolio_comparisons'] > 0
    assert [list(t.members) for t in plan.teams] == decision['teams']
    assert len(set().union(*(t.members for t in plan.teams))) == 15
    assert sorted(c.scored[-3:]) == sorted(tuple(int(uid) * 100 + 1 for uid in team.members)
                                         for team in plan.teams)


def test_multi_retry_never_reuses_any_failed_team_including_discarded_single_attempts():
    c = multi(size=15, retry=1)
    failed = [c.roster[i:i + 5] for i in (0, 5, 10)]
    c.team.failed_teams = tuple(failed)
    c.live.update(failed_teams=failed, prior_losses=[c.roster[2:7]])
    plan = select(c, requested=3)
    assert plan is not None and c.selector.last['excluded'] == 4
    assert not {tuple(c.long[i:i+5]) for i in (0, 5, 10, 2)}.intersection(c.scored)
    assert len(set().union(*(t.members for t in plan.teams))) == 15


def test_lead_must_pass_the_host_safety_gate():
    c = multi(size=15)
    c.rules.eligible = lambda team, ctx: False
    assert select(c, requested=3) is None
    assert c.selector.last['reason'] == 'first_frontline_unqualified'
    assert not c.chars.inputs


def test_low_headcount_and_deadline_cannot_return_partial_teams():
    c = multi(size=14)
    assert select(c, requested=3) is None
    assert c.selector.last['reason'] == 'need_15_to_64_units'
    assert not c.scored
    c = multi(size=15)
    with pytest.raises(Unavailable, match='model_timeout'):
        search_trio(c.models, c.ctx, (), monotonic() - 1)
    assert not c.scored


@pytest.mark.parametrize('fault,reason', [
    ('bucket', 'unexpected_model_bucket'), ('nan', 'invalid_model_value'),
    ('late', 'prediction_readback_changed'), ('dead', 'onnx_run_failed'),
])
def test_bad_or_inconsistent_view_rejects_every_team(fault, reason):
    c = multi(size=15)
    evaluate = c.models.evaluate_batch
    def invalid(ctx, batch):
        repeated = set(batch) <= set(c.scored)
        first, second = evaluate(ctx, batch)
        if fault == 'bucket':
            first[0]['bucket'] = 'other_ex'
        elif fault == 'nan':
            second[0]['p_wipe'] = float('nan')
        elif fault == 'late' and repeated:
            # One view changed, yet the lower of the two win values is unchanged.
            second[0].update(p_win=.75, p_timeout=.05)
        elif fault == 'dead':
            raise ValueError('onnx_run_failed')
        return first, second
    c.models.evaluate_batch = invalid
    assert select(c, requested=3) is None
    assert c.selector.last['source'] == 'rules' and c.selector.last['reason'] == reason
    assert 'teams' not in c.selector.last


@pytest.mark.parametrize('advantage', [False, True])
def test_trios_spread_tanks_when_close_but_keep_a_decisive_pair(advantage):
    c = multi(size=15)
    tanks = set(c.long[:3])
    for uid, row in c.rows['units'].items():
        row['role_id'] = 7 if uid in tanks else 3
    original = c.models.evaluate_batch

    def score(ctx, teams):
        views = original(ctx, teams)
        for rows in views:
            for row, team in zip(rows, teams, strict=True):
                pair = set(c.long[:2]) <= set(team)
                row['damage_ratio'] = .6 + ((.38 if advantage else .001) if pair else 0.)
        return views

    c.models.evaluate_batch = score
    teams, _ = search_trio(c.models, c.ctx, (), monotonic() + 10)
    assert len(set().union(*teams)) == 15
    if advantage:
        assert any(set(c.long[:2]) <= set(t) for t in teams)
    else:
        assert [len(tanks.intersection(team)) for team in teams] == [1, 1, 1]
