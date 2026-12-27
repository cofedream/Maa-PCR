"""Goal metrics don't convert an opening, withdrawal or unreadable score into a clear."""
import json

import pytest

from pcr_maa.labyrinth.batch import Batch
from pcr_maa.labyrinth.run_statistics import _partition
from pcr_maa.preset_execution import Journal
from test_labyrinth_score_run import Maps, settings, run


class Scoring(Maps):
    stock = 5
    scores = (50000,)

    def top(self):
        return dict(super().top(), passports=self.stock)

    def score_enhancements(self, enter):
        return (11, 21, 31, 41)

    def retire(self, enter_id, oid):
        receipt = super().retire(enter_id, oid)
        return dict(receipt, refund=dict(enter_id=enter_id, after=self.stock, expected=self.stock))

    def play(self, route, batch):
        if not self.defeated_left:
            for score in self.scores:
                batch.statistics.score(score)
            self.stock -= 1
        return super().play(route, batch)


def goals(folder, port):
    path = _partition(folder, port.binding.account_id) / 'goals'
    return [json.loads(file.read_bytes()) for file in path.glob('*.json')]


def profile(**options):
    values = dict(target_score=5100, score_max_restarts=2, score_max_rerolls=100)
    return settings(**dict(values, **options))


def test_defeat_then_clear_is_one_goal_and_one_net_ticket(tmp_path):
    port = Scoring()
    port.defeated_left = 1
    result, _, _ = run(tmp_path, profile(), port)
    assert result['batch_complete']
    row, = goals(tmp_path, port)
    assert row['outcome'] == 'cleared' and row['played'] == 2
    assert row['entries'] == 2 and row['rerolls'] == 0 and row['restarts'] == 1
    assert row['withdrawals'] == row['refunds'] == row['defeats'] == 1
    assert row['net_tickets'] == 1 and row['four_upgrades']
    assert row['settled_score'] == 50000 and row['conditional_score'] is None
    runs = [json.loads(f.read_bytes()) for f in _partition(tmp_path, port.binding.account_id).glob('*.json')]
    assert {r['goal_id'] for r in runs} == {row['goal_id']}
    assert {r['attempt'] for r in runs} == {1, 2}
    assert 'binding' not in row and 'account_id' not in row and 'device_id' not in row


@pytest.mark.parametrize('scores', [(), (50000, 49000)])
def test_absent_or_contradictory_score_never_counts_as_zero(tmp_path, scores):
    port = Scoring()
    port.scores = scores
    result, _, _ = run(tmp_path, profile(), port)
    row, = goals(tmp_path, port)
    assert result['batch_complete'] and row['outcome'] == 'cleared' and row['settled_score'] is None


def test_budget_exhaustion_includes_unplayed_target_only_once(tmp_path):
    port = Scoring()
    config = profile(goals=[dict(guild_id=1, clears=3)], min_ex_battles=1, score_max_rerolls=2)
    result, _, _ = run(tmp_path, config, port)
    row, = goals(tmp_path, port)
    assert result['outcome'] == row['outcome'] == 'score_filter_reroll_limit'
    assert row['played'] == 0 and row['entries'] == 3 and row['withdrawals'] == row['refunds'] == 2
    assert row['net_tickets'] is None and row['unstarted'] == 2 and row['settled_score'] is None


def test_different_clears_have_unique_targets_and_local_budgets(tmp_path):
    port = Scoring()
    port.defeated_left = 1
    result, _, _ = run(tmp_path, profile(goals=[dict(guild_id=1, clears=2)]), port)
    assert result['batch_complete']
    first, second = sorted(goals(tmp_path, port), key=lambda g: g['ordinal'])
    assert first['goal_id'] != second['goal_id'] and first['restarts'] == 1 and second['restarts'] == 0
    assert first['net_tickets'] == second['net_tickets'] == 1
    assert first['unstarted'] == second['unstarted'] == 0


def test_stopped_before_readback_is_retained_as_unknown(tmp_path):
    port = Scoring(unknown_enter=True)
    result, _, _ = run(tmp_path, profile(), port)
    row, = goals(tmp_path, port)
    assert not result['batch_complete'] and row['outcome'] == 'unknown'
    assert row['net_tickets'] is None and row['settled_score'] is None and row['played'] == 0


def test_ready_recovery_continues_a_pending_goal_without_duplicate(tmp_path):
    port = Scoring()
    first = Batch(profile(), port, Journal(tmp_path), port.binding)
    first.score.goal.start(1)
    first.score.goal.phase('handoff')
    first.score.goal.phase('playing')
    second = Batch(profile(), port, Journal(tmp_path), port.binding)
    second.run_id = first.run_id
    second.score.goal.start(1)
    row, = goals(tmp_path, port)
    assert row['played'] == second.score.goal.row['played'] == 1
    assert row['outcome'] == 'pending'
