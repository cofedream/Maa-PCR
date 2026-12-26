"""Empirical score forecasts from this account's own completed protocol games.

The private rolling index is separate from the transaction journal. A copied or
edited export is not evidence of another game. Its checksums detect accidental
changes, not a malicious writer with access to both the export and the index.
"""
from datetime import datetime
from hashlib import sha256
import json
from math import sqrt
import os
import re
from uuid import uuid4

from .run_statistics import (
    _MAX_EVENTS, _MAX_FILE, _MIN_SAMPLES, _encode, _number, _optional, _partition,
    _strategy, _unlinked,
)


_MAX_GAMES = 512
_MAX_INDEX = 128 * 1024
_NAME = re.compile(r'[0-9]{8}T[0-9]{12}Z-[0-9a-f]{32}\.json')
_Z95 = 1.959963984540054


def _wilson_upper(hits, n):
    """Upper endpoint of the two-sided 95% Wilson score interval, in percent."""
    if hits == n:
        # A rounded 99.99999999999997 would fail the planner's p <= upper guard.
        return 100.0
    p = hits / n
    z2 = _Z95 ** 2
    upper = (p + z2 / (2*n) + _Z95 * sqrt((p*(1-p) + z2/(4*n)) / n)) / (1 + z2/n)
    return min(100.0, upper * 100)


class ScoreHistory:
    """One residual per independent game, completed prefix and full-route EX count."""

    def __init__(self):
        self._residuals = {}
        self._incomplete = set()

    def assess(self, expected_score, ex_battles, offset, target_score):
        result = dict(probability_percent=None, probability_upper_percent=None, samples=0, clear_percent=None)
        if _number(ex_battles, 0, 1000) is None or _number(offset, 0, 1000) is None:
            return result
        group = offset, ex_battles
        rows = self._residuals.get(group, ())
        n = result['samples'] = len(rows)
        if n < _MIN_SAMPLES or group in self._incomplete:
            return result
        # None here means a verified defeat, never an unreadable total.
        result['clear_percent'] = 100 * sum(r is not None for r in rows) / n
        if _number(expected_score, 0) is None or _number(target_score) is None:
            return result
        hits = sum(r is not None and expected_score + r >= target_score for r in rows)
        result.update(probability_percent=100 * hits / n, probability_upper_percent=_wilson_upper(hits, n))
        return result

    def calibration(self, offset, ex_battles):
        """Suggest a score adjustment and extra headroom relative to the raw projection.

        Only readable clears have a score error. Neither count is a probability
        sample size. Keep the raw projection in the journal to avoid feedback,
        and never let these hints lower a retention margin or authorize retreat.
        """
        empty = dict(samples=0, nearby_samples=0, adjustment=0, upside=0)
        if (_number(offset, 0, 1000) is None or _number(ex_battles, 0, 1000) is None
                or (offset, ex_battles) in self._incomplete):
            return empty

        def clears(*counts):
            return sorted(r for ex in counts if (offset, ex) not in self._incomplete
                          for r in self._residuals.get((offset, ex), ()) if r is not None)

        def center(rows):
            if not rows:
                return 0
            # Clip before averaging the two middle observations. A single
            # extreme reading must not dominate a small, divided group.
            middle = rows[(len(rows) - 1) // 2], rows[len(rows) // 2]
            return sum(max(-2000, min(2000, value)) for value in middle) / 2

        exact = clears(ex_battles)
        nearby = clears(ex_battles - 1, ex_battles + 1)
        n = len(exact)
        # Shrink towards no adjustment with the weight of four exact games.
        # Neighbours together carry at most one game, and only a quarter
        # game when the exact group is empty or has a single readable clear.
        weight = 4 * n
        auxiliary = min(len(nearby), 4, max(1, n))
        adjustment = round((weight * center(exact) + auxiliary * center(nearby))
                           / (16 + weight + auxiliary))
        # The lower order statistic at the upper quartile excludes a lone
        # maximum. Only repeated, same-EX underestimates can extend the margin.
        upper = exact[3 * (n - 1) // 4] if n >= 3 else 0
        return dict(samples=n, nearby_samples=len(nearby), adjustment=adjustment,
                    upside=max(0, adjustment, min(6000, upper)))

    def _add(self, record, strategy_key):
        from .route_planning import RATES

        opening = record['smart_score']
        latest = record['last_smart_score']
        if (record['mode'] != 'smart_score' or record['events_truncated'] is not False
                or opening['strategy_key'] != strategy_key or latest['strategy_key'] != strategy_key
                or opening['offset'] != 0 or opening['expected_score'] != record['estimated_score']
                or type(record['events']) is not list or not 1 <= len(record['events']) <= _MAX_EVENTS):
            raise ValueError('invalid_forecast_history')
        failed = record['outcome'] == 'failed'
        total = record['settled_score']
        if (not failed and record['outcome'] != 'cleared' or failed and total is not None
                or total is not None and (not _number(total, 1000) or total % RATES[record['difficulty']-1])):
            raise ValueError('invalid_forecast_result')
        last = None
        revived = False
        types = {node['block_id']: node['block_type'] for node in record['route']}
        for point in record['events']:
            if (point['kind'] == 'battle' and point.get('outcome') == 'revived'
                    and types[point['block_id']] in (2, 3)):
                revived = True
            if point['kind'] != 'forecast':
                continue
            offset = _number(point['offset'], 0, 1000)
            ex = _number(point['ex_battles'], 0, 1000)
            estimate = point.get('expected_score')
            if (_number(point['forecast_version'], 1, 1) is None or offset is None or ex is None
                    or estimate is not None and _number(estimate, 0) is None
                    or last is not None and offset <= last[0]
                    or last is None and (offset, ex, estimate) != (0, opening['ex_battles'], opening['expected_score'])):
                raise ValueError('invalid_forecast_stage')
            last = offset, ex, estimate
            if revived:
                # Earlier forecasts still have a real outcome. Later ones
                # include an unresolved map battle and are not comparable.
                continue
            group = offset, ex
            if estimate is None or not failed and total is None:
                # Removing only hard-to-read clears can bias an automatic retirement.
                self._incomplete.add(group)
            else:
                self._residuals.setdefault(group, []).append(None if failed else total - estimate)
        if last != (latest['offset'], latest['ex_battles'], latest['expected_score']):
            raise ValueError('missing_forecast_stage')


def _scope(folder, guild_id, difficulty, strategy_key):
    if not _number(guild_id, 1, 10) or not _number(difficulty, 1, 5) or not _strategy(strategy_key):
        raise ValueError('invalid_forecast_scope')
    ledger = folder.parent.parent
    channel = ledger.parent.name if ledger.parent.parent.name == 'servers' else 'cn-bilibili'
    scope = sha256(_encode([folder.name, channel, guild_id, difficulty, strategy_key])).hexdigest()
    return folder / '.history' / (scope + '.idx')


def _read(path, limit):
    if not path.is_file() or path.is_symlink() or path.is_junction() or path.stat().st_nlink != 1:
        raise ValueError('invalid_history_path')
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('oversized_history')
    return raw


def _index_bytes(index, entries):
    digest = sha256(_encode([index.stem, entries])).hexdigest()
    return _encode(dict(version=1, entries=entries, sha256=digest))


def _entries(index):
    if not _unlinked(index):
        raise ValueError('linked_history_index')
    if not index.exists():
        return []
    raw = _read(index, _MAX_INDEX)
    rows = json.loads(raw)['entries']
    if type(rows) is not list or len(rows) > _MAX_GAMES or raw != _index_bytes(index, rows):
        raise ValueError('invalid_history_index')
    names, games = set(), set()
    for name, checksum, game in rows:
        if (not _NAME.fullmatch(name) or not _strategy(checksum) or not _strategy(game)
                or game in games or name in names):
            raise ValueError('invalid_history_entry')
        names.add(name)
        games.add(game)
    return rows


@_optional
def _remember(path, enter_id, record):
    """Called under the normal batch lock, only after publishing a verified terminal result."""
    strategy = record.get('smart_score', {}).get('strategy_key')
    if not strategy:
        return
    index = _scope(path.parent, record['guild_id'], record['difficulty'], strategy)
    # A previously interrupted index commit must not lose a defeat and leave a
    # valid-looking, selectively smaller sample. The batch lock serializes writers.
    pending = index.with_suffix('.pending')
    if not _unlinked(pending):
        return
    rows = _entries(pending if pending.exists() else index)
    game = sha256(_encode([index.stem, enter_id])).hexdigest()
    if any(previous == game for _, _, previous in rows):
        return
    digest = sha256(_encode(record) + b'\n').hexdigest()
    rows.append([path.name, digest, game])
    data = _index_bytes(index, rows[-_MAX_GAMES:])
    if len(data) > _MAX_INDEX:
        return
    index.parent.mkdir(exist_ok=True)
    temp = index.with_suffix(f'.{uuid4().hex}.tmp')
    stream = temp.open('xb')
    try:
        with stream:
            stream.write(data)
        os.replace(temp, pending)
        os.replace(pending, index)
    except OSError:
        temp.unlink(missing_ok=True)
        raise


def load_history(directory, account_id, guild_id, difficulty, *, strategy_key):
    """Only the local index is authoritative. Never scan the folder for plausible successes."""
    history = ScoreHistory()
    try:
        folder = _partition(directory, account_id)
        strategy = _strategy(strategy_key)
        index = _scope(folder, guild_id, difficulty, strategy)
        if index.with_suffix('.pending').exists():
            return ScoreHistory()
        for name, checksum, _ in _entries(index):
            raw = _read(folder / name, _MAX_FILE)
            if sha256(raw).hexdigest() != checksum:
                return ScoreHistory()
            record = json.loads(raw)
            ended = datetime.strptime(record['ended_at'], '%Y-%m-%dT%H:%M:%S.%fZ')
            if (not name.startswith(ended.strftime('%Y%m%dT%H%M%S%fZ-'))
                    or _number(record['version'], 1, 1) != 1
                    or _number(record['guild_id'], 1, 10) != guild_id
                    or _number(record['difficulty'], 1, 5) != difficulty):
                return ScoreHistory()
            history._add(record, strategy)
    except Exception:
        # Never select only the readable subset after an I/O or integrity failure.
        return ScoreHistory()
    return history
