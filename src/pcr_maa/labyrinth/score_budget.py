"""Run-wide safety caps for smart score. The protocol has no ticket balance ACK.

Every fresh ENTER costs one reservation. Neither an empty TOP nor an assumed
refund restores that allowance. Only a verified retirement can start a retry.
A separate counter for rejections avoids manufacturing attempts or defeats.
"""
from datetime import datetime, timezone
import json
import math
from uuid import uuid4

from ..character.catalog import BatchStopped


REJECTIONS = ('upper_below', 'probability_low')
OPENING_REJECTIONS = (*REJECTIONS, 'estimate_low', 'smart_low')
RETRY_REASONS = (*OPENING_REJECTIONS, 'hard_filter', 'defeated')


def _unknown():
    raise BatchStopped('score_budget_unknown')


def _elapsed(clock, start):
    delta = clock() - start
    if not math.isfinite(delta) or delta < 0:
        _unknown()
    return math.ceil(delta * 1000)


class ScoreBudget:
    def __init__(self, settings, clock, started_at=None, started_utc=None):
        self.policy = settings.policy
        self.automatic = settings.reroll is True and self.policy.score_action != 'hint'
        self.start = clock() if started_at is None else started_at
        self.clock = clock
        self.started_utc = started_utc if started_utc is not None else datetime.now(timezone.utc)
        self.tickets = self.rerolls = self.previous_ms = 0
        self.record = None
        self.pending = None

    def elapsed_ms(self):
        return self.previous_ms + _elapsed(self.clock, self.start)

    def attach(self, record, recovered):
        self.record = record
        if recovered is None:
            return
        # A READY checkpoint is the only supported resume boundary. Rebuild
        # the allowance from the durable operation sequence and cross-check
        # the snapshot. During downtime use wall time conservatively.
        try:
            rows = [json.loads(line) for line in record.path.read_text(encoding='utf-8').splitlines()]
            saved = recovered['score_budget']
            seen = set()
            last_ms = 0
            pending = None
            for row in rows:
                stage = row['stage']
                if stage == 'score_retired':
                    if not pending or pending != (row['operation_id'], row['enter_id'], row['reason']):
                        _unknown()
                    pending = None
                    continue
                if stage not in ('score_ticket', 'score_retry'):
                    if pending:
                        _unknown()
                    continue
                key = row['operation_id']
                if (pending or type(key) is not str or len(key) != 32 or key in seen
                        or any(c not in '0123456789abcdef' for c in key)):
                    _unknown()
                seen.add(key)
                if stage == 'score_ticket':
                    self.tickets += 1
                else:
                    if row['reason'] not in RETRY_REASONS or not self.automatic:
                        _unknown()
                    self.rerolls += 1
                    pending = key, row['enter_id'], row['reason']
                if (type(row['elapsed_ms']) is not int or row['elapsed_ms'] < last_ms
                        or not self._matches(row)):
                    _unknown()
                last_ms = row['elapsed_ms']
            if (pending or not self._matches(saved) or type(saved['elapsed_ms']) is not int
                    or saved['elapsed_ms'] < last_ms):
                _unknown()
            # The active clock already includes this invocation's startup.
            downtime = (self.started_utc - datetime.fromisoformat(saved['at'])).total_seconds()
            if downtime < 0:
                _unknown()
            self.previous_ms = saved['elapsed_ms'] + math.ceil(downtime * 1000)
        except (TypeError, ValueError, KeyError, OSError, OverflowError, AttributeError):
            raise BatchStopped('score_budget_unknown') from None

    def _matches(self, row):
        return (type(row['tickets']) is int and type(row['rerolls']) is int
                and row['tickets'] == self.tickets <= self.policy.score_ticket_limit
                and row['rerolls'] == self.rerolls <= self.policy.score_max_rerolls)

    def snapshot(self):
        if self.pending is not None:
            _unknown()
        return dict(tickets=self.tickets, rerolls=self.rerolls, elapsed_ms=self.elapsed_ms(),
                    at=datetime.now(timezone.utc).isoformat())

    def check_time(self):
        if self.elapsed_ms() >= self.policy.score_time_limit * 1000:
            raise BatchStopped('score_time_limit')

    def check_entry(self):
        self.check_time()
        if self.tickets >= self.policy.score_ticket_limit:
            raise BatchStopped('score_ticket_limit')

    def check_retry(self):
        self.check_entry()
        if not self.automatic or self.rerolls >= self.policy.score_max_rerolls:
            raise BatchStopped('score_reroll_limit')

    def reserve(self, guild_id, *, enter_id=None, reason=None):
        """Persist before constructing the corresponding journal intent."""
        if self.record is None or self.pending is not None:
            _unknown()
        key = uuid4().hex
        fields = {}
        if enter_id is None:
            self.check_entry()
            self.tickets += 1
            stage = 'score_ticket'
        else:
            if reason not in RETRY_REASONS or type(enter_id) is not int or enter_id <= 0:
                _unknown()
            self.check_retry()
            self.rerolls += 1
            stage = 'score_retry'
            fields = dict(enter_id=enter_id, reason=reason)
            self.pending = key, enter_id, reason
        self.record.append(stage, guild_id=guild_id, operation_id=key, tickets=self.tickets,
                           rerolls=self.rerolls, elapsed_ms=self.elapsed_ms(), **fields)
        return key

    def retired(self, guild_id, enter_id, key, reason):
        if self.pending != (key, enter_id, reason):
            _unknown()
        self.record.append('score_retired', guild_id=guild_id, operation_id=key,
                           enter_id=enter_id, reason=reason)
        self.pending = None
