"""One local result per started smart-score goal, including unsuccessful attempts.

The journal is authoritative. These summaries are for measurement only.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json

from .protocol import _game_day
from .run_statistics import _number, _optional, _partition, _publish, _unlinked


class GoalStatistics:
    def __init__(self, batch):
        self.batch = batch
        self.row = None

    @_optional
    def start(self, guild):
        batch = self.batch
        budget = batch.score.budget
        ordinal = batch.completed[guild] + 1
        key = sha256(f'{batch.run_id}:{guild}:{ordinal}'.encode()).hexdigest()[:32]
        if self.row and self.row['goal_id'] == key:
            return
        self.folder = _partition(batch.journal.directory, batch.binding.account_id) / 'goals'
        if not _unlinked(self.folder):
            return
        self.row = None
        path = self.folder / (key + '.json')
        if path.is_file() and _unlinked(path):
            # Resuming a ready checkpoint continues the same target after a
            # verified withdrawal. A retry never adds another denominator.
            row = json.loads(path.read_bytes())
            if row['goal_id'] == key and row['outcome'] == 'pending':
                self.row = row
                return
        cfg = batch.settings
        first = not any(batch.completed.values())
        elapsed = 0 if first else budget.elapsed_ms()
        count = sum(g.clears for g in cfg.goals)
        self.row = dict(
            version=1, goal_id=key, guild_id=guild, difficulty=cfg.difficulty,
            goal_count=count, ordinal=ordinal, target=cfg.policy.settlement_min_score,
            max_rerolls=cfg.policy.score_max_rerolls, max_restarts=cfg.policy.restart_limit,
            day=_game_day(), begin_ms=elapsed, phase='screening', since=elapsed,
            screening_ms=0, handoff_ms=0, playing_ms=0, restart_ms=0,
            initial_entries=budget.tickets, initial_rerolls=budget.rerolls, initial_restarts=budget.restarts,
            played=0, defeats=0, withdrawals=0, refunds=0, before=None, after=None,
            settled_score=None, conditional_score=None, outcome='pending', four_upgrades=None)
        self._save()

    def _save(self):
        r = self.row
        budget = self.batch.score.budget
        now = datetime.now(timezone.utc)
        r.update(updated_at=now.isoformat(), duration_ms=max(0, budget.elapsed_ms()-r['begin_ms']),
                 entries=budget.tickets-r['initial_entries'], rerolls=budget.rerolls-r['initial_rerolls'],
                 restarts=budget.restarts-r['initial_restarts'])
        _publish(self.folder, now, r, key=r['goal_id'])

    @_optional
    def phase(self, name):
        r = self.row
        if not r:
            return
        now = self.batch.score.budget.elapsed_ms()
        r[r['phase']+'_ms'] += max(0, now-r['since'])
        r.update(phase=name, since=now)
        if name == 'playing':
            r['played'] += 1
            self._save()

    @_optional
    def upgrades(self, nodes):
        if self.row and nodes is not None:
            self.row['four_upgrades'] = {11, 21, 31, 41}.issubset(nodes)
            self.row['income_nodes'] = sorted({11, 21, 31, 41}.intersection(nodes))

    @_optional
    def observe(self, value):
        r = self.row
        if not r:
            return
        if value.get('fresh_start') is True and value.get('enter_id') == 0:
            balance = _number(value.get('passports'), 0, 99)
            if self.batch.score.budget.tickets == r['initial_entries']:
                r['before'] = balance
            r['after'] = balance
        refund = value.get('refund')
        if (type(refund) is dict and refund.get('enter_id') == value.get('enter_id')
                and _number(refund.get('after'), 0, 99) is not None and refund.get('after') == refund.get('expected')):
            r['refunds'] += 1
            r['after'] = refund['after']

    @_optional
    def defeat(self):
        if self.row:
            self.row['defeats'] += 1

    @_optional
    def retired(self, reason):
        if self.row:
            self.row['withdrawals'] += 1
            if reason in ('defeated', 'settlement_low'):
                self.phase('screening')
                self._save()

    @_optional
    def finish(self, outcome, score=None, *, stop=None):
        r = self.row
        if not r:
            return
        self.phase('finished')
        r['settled_score'] = score if outcome == 'cleared' else None
        r['conditional_score'] = self.batch.score.final_score
        r['outcome'] = outcome if outcome in (
            'cleared', 'defeated', 'stopped', 'score_opening_below_floor', 'score_restart_limit',
            'score_reroll_limit', 'score_filter_reroll_limit', 'score_final_refund_unverified', 'passport_unverified',
            'score_final_unverified', 'kept_existing_run', 'opening_not_matching', 'score_opening_unverified'
        ) else 'unknown'
        r['unstarted'] = max(0, r['goal_count'] - sum(self.batch.completed.values())
                             - int(outcome not in ('cleared', 'defeated')))
        if stop:
            r['stop'] = stop
        elif outcome in ('cleared', 'defeated'):
            r['unstarted'] = 0
        r['net_tickets'] = None
        if (r['day'] == _game_day() and r['before'] is not None and r['after'] is not None
                and outcome == 'cleared' and r['before'] - r['after'] in (0, 1)):
            r['net_tickets'] = r['before'] - r['after']
        self._save()
        self.row = None
