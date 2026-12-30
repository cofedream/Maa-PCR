"""Count only additional attempts while recording all ENTERs for reconciliation.

Retries are journaled against either a verified retirement or an uncertain
ENTER reconciled to a fresh empty account by the caller. Elapsed time and
entry counts are diagnostics only.
"""
from datetime import datetime, timezone
import json
import math
from uuid import uuid4

from ..character.catalog import BatchStopped
from .config import valid_guild_id


REJECTIONS = ('upper_below', 'probability_low', 'settlement_low')
OPENING_REJECTIONS = ('upper_below', 'probability_low', 'estimate_low', 'smart_low')
RETRY_REASONS = (*OPENING_REJECTIONS, 'hard_filter', 'defeated', 'settlement_low')
WHOLE_RUN = ('defeated', 'settlement_low')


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
        self.tickets = self.rerolls = self.restarts = self.previous_ms = 0
        self.record = None
        self.pending = None
        self._last_entry = None
        self._gateway_guild = None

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
            pending = last_entry = gateway_guild = None
            for row in rows:
                stage = row['stage']
                if gateway_guild is not None and stage != 'score_ticket':
                    _unknown()
                if stage == 'score_retired':
                    if (not pending or not valid_guild_id(row['guild_id']) or type(row['enter_id']) is not int
                            or pending != (row['guild_id'], row['operation_id'], row['enter_id'], row['reason'])):
                        _unknown()
                    pending = None
                    continue
                if pending:
                    _unknown()
                if stage not in ('score_ticket', 'score_retry', 'score_gateway_retry'):
                    last_entry = None
                    continue
                key, guild = row['operation_id'], row['guild_id']
                if (not valid_guild_id(guild) or type(key) is not str or len(key) != 32
                        or any(c not in '0123456789abcdef' for c in key)):
                    _unknown()
                if stage == 'score_gateway_retry':
                    # This is the only row that references the previous ENTER id.
                    # No retirement or enter_id is implied by an empty readback.
                    if (not self.automatic or last_entry != (guild, key)
                            or 'enter_id' in row or 'reason' in row):
                        _unknown()
                    self.rerolls += 1
                    last_entry, gateway_guild = None, guild
                else:
                    if key in seen:
                        _unknown()
                    seen.add(key)
                    if stage == 'score_ticket':
                        if gateway_guild is not None and gateway_guild != guild:
                            _unknown()
                        self.tickets += 1
                        last_entry, gateway_guild = (guild, key), None
                    else:
                        if row['reason'] not in RETRY_REASONS:
                            _unknown()
                        if self.policy.split_budget and row['reason'] in WHOLE_RUN:
                            self.restarts += 1
                        elif self.automatic and row['reason'] != 'settlement_low':
                            self.rerolls += 1
                        else:
                            _unknown()
                        last_entry = None
                        pending = guild, key, row['enter_id'], row['reason']
                if (type(row['elapsed_ms']) is not int or row['elapsed_ms'] < last_ms
                        or not self._matches(row)):
                    _unknown()
                last_ms = row['elapsed_ms']
            if (pending or gateway_guild is not None or not self._matches(saved) or type(saved['elapsed_ms']) is not int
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
                and (type(row.get('restarts')) is int and row['restarts'] == self.restarts <= self.policy.restart_limit
                     if self.policy.split_budget else 'restarts' not in row)
                and row['tickets'] == self.tickets
                and row['rerolls'] == self.rerolls <= self.policy.score_max_rerolls)

    def counters(self):
        fields = dict(tickets=self.tickets, rerolls=self.rerolls, elapsed_ms=self.elapsed_ms())
        if self.policy.split_budget:
            fields['restarts'] = self.restarts
        return fields

    def snapshot(self):
        if self.pending is not None:
            _unknown()
        return dict(self.counters(), at=datetime.now(timezone.utc).isoformat())

    def check_time(self):
        # Keep rejecting invalid clocks before an action, without a time cap.
        self.elapsed_ms()

    def check_entry(self):
        self.check_time()

    def check_retry(self, reason=None):
        self.check_entry()
        if reason in WHOLE_RUN and self.policy.split_budget:
            if self.restarts >= self.policy.restart_limit:
                raise BatchStopped('score_restart_limit')
            return
        if not self.automatic or self.rerolls >= self.policy.score_max_rerolls:
            raise BatchStopped('score_reroll_limit')

    def reserve(self, guild_id, *, enter_id=None, reason=None):
        """Persist before constructing the corresponding journal intent."""
        if (self.record is None or self.pending is not None or not valid_guild_id(guild_id)
                or self._gateway_guild is not None and (guild_id != self._gateway_guild or enter_id is not None)):
            _unknown()
        self._last_entry = None
        key = uuid4().hex
        fields = {}
        if enter_id is None:
            self.check_entry()
            self.tickets += 1
            stage = 'score_ticket'
        else:
            if reason not in RETRY_REASONS or type(enter_id) is not int or enter_id <= 0:
                _unknown()
            self.check_retry(reason)
            if reason in WHOLE_RUN and self.policy.split_budget:
                self.restarts += 1
            else:
                self.rerolls += 1
            stage = 'score_retry'
            fields = dict(enter_id=enter_id, reason=reason)
            self.pending = guild_id, key, enter_id, reason
        self.record.append(stage, guild_id=guild_id, operation_id=key, **self.counters(), **fields)
        if enter_id is None:
            self._last_entry = guild_id, key
            self._gateway_guild = None
        return key

    def retry_after_gateway(self, guild_id, operation_id):
        """Charge one retry only after the caller verified a fresh, empty account."""
        pair = guild_id, operation_id
        if (not valid_guild_id(guild_id) or type(operation_id) is not str
                or self.record is None or self.pending is not None or self._last_entry != pair
                or self.record.last_score_ticket != pair):
            _unknown()
        self.check_retry()
        self._last_entry = None
        self.rerolls += 1
        self.record.append('score_gateway_retry', guild_id=guild_id, operation_id=operation_id,
                           **self.counters())
        self._gateway_guild = guild_id

    def retired(self, guild_id, enter_id, key, reason):
        if self.pending != (guild_id, key, enter_id, reason):
            _unknown()
        self.record.append('score_retired', guild_id=guild_id, operation_id=key,
                           enter_id=enter_id, reason=reason)
        self.pending = None
