"""Optional local summaries for protocol games. Never consulted to resume or settle a run.

The ledger is private. Only typed game facts cross this boundary, never a copy of a
receipt, config, account identifier, diagnostic text or screenshot. The account key
is a local partition, not part of the shareable record.
"""
from datetime import datetime, timezone
from functools import wraps
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from time import monotonic
from uuid import uuid4


_MODES = frozenset(('value', 'template', 'stable', 'fast', 'score', 'smart_score'))
_SCORING = ('score', 'smart_score')
_REASONS = frozenset((
    'maximize', 'target_met', 'possible', 'upper_unknown', 'probability_unknown',
    'upper_below', 'probability_low', 'estimate_low', 'smart_low', 'within_margin', 'history_support',
    'incomplete', 'retained', 'reroll_limit', 'settlement_low',
    'ticket_limit', 'goals_reserved', 'time_limit', 'kept_old', 'route_changed', 'hard_filter',
    'already_playing', 'selected', 'unchanged', 'same_next', 'insufficient_gain',
    'target_recovered', 'budget_exhausted', 'projection_unavailable', 'lower_probability', 'pace_hold',
))
_MIN_SAMPLES = 30
_MAX_EVENTS = 512
_MAX_FILE = 256 * 1024
_MAX_REPLAY = 96 * 1024
_MAX_DURATION = 7 * 24 * 3600 * 1000
_INPUTS = frozenset((
    'battle_start', 'retry_battle', 'event_choose', 'role_reward_select', 'event_free_role_select',
    'relic_reward_select', 'link_reward_select', 'purchase', 'shop_refresh_purchase', 'shop_leave',
    'special_equipment_equip_confirm', 'special_equipment_cancel',
))


def _optional(action):
    """A malformed optional fact or an unwritable statistics directory must not interrupt play."""
    @wraps(action)
    def safe(*args, **kwargs):
        try:
            return action(*args, **kwargs)
        except Exception:
            return None
    return safe


def _number(value, low=1, high=999999):
    return value if type(value) is int and low <= value <= high else None


def _choice(value, allowed):
    return value if type(value) is str and value in allowed else None


def _strategy(value):
    if type(value) is str and re.fullmatch('[0-9a-fA-F]{64}', value):
        return value.lower()
    return None


def _partition(directory, account_id):
    if type(account_id) is not int or account_id <= 0:
        raise ValueError('invalid_statistics_account')
    return Path(directory) / 'statistics' / sha256(f'laby-stats-v1:{account_id}'.encode()).hexdigest()


def _unlinked(path):
    return not any(part.is_symlink() or part.is_junction() for part in (*reversed(path.parents), path))


def _role(value):
    return value if type(value) is str and re.fullmatch('[1-9][0-9]{3}', value) else None


def _roles(values, limit=5):
    if (type(values) in (tuple, list) and 1 <= len(values) <= limit
            and all(_role(item) for item in values) and len(set(values)) == len(values)):
        return list(values)
    return None


def _reward(fields):
    return dict(slot=_number(fields.get('slot'), 0, 9), role_id=_role(fields.get('role_id')),
                mark=_choice(fields.get('mark'), ('加速', '会心', '守备', '强化', '弱体')),
                bonus=_number(fields.get('bonus'), 1, 30), relic_id=_number(fields.get('relic_id')),
                element=_choice(fields.get('element'), ('火', '暗', '光', '风', '水')),
                quantity=_number(fields.get('quantity'), 1, 99))


def _route_node(node):
    fields = dict(block_id=_number(node.block_id), area=_number(node.area, 1, 5),
                  block_type=_number(node.block_type, 1, 8))
    if None in fields.values():
        raise ValueError('invalid_route_node')
    quest = _number(getattr(node, 'quest_id', None), 1, 999999999)
    if quest is not None:
        fields['quest_id'] = quest
    return fields


def _encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


@_optional
def _replay(route, policy):
    """Keep the chosen path and the graph distinguishable. Never serialize a raw opening."""
    from .routes import Policy
    if type(policy) is not Policy or not 1 <= len(route.full_map) <= 256:
        return None
    by_id = {node.block_id: node for node in route.full_map}
    if len(by_id) != len(route.full_map) or any(by_id.get(n.block_id) != n for n in route.nodes):
        return None
    graph = []
    for node in route.full_map:
        if (not _number(node.column, 1, 99) or not _number(node.row, 1, 99)
                or node.quest_id is not None and not _number(node.quest_id, 1, 999999999)
                or type(node.next_ids) is not tuple or len(node.next_ids) > 16
                or len(set(node.next_ids)) != len(node.next_ids)
                or any(not _number(uid) or uid not in by_id for uid in node.next_ids)):
            return None
        row = _route_node(node)
        row.update(column=node.column, row=node.row, quest_id=node.quest_id,
                   next_block_id_list=list(node.next_ids))
        graph.append(row)
    params = dict(mode=policy.mode, perfect_start=policy.perfect_start, allowance=policy.allowance,
                  third_choice=policy.third_choice, area3_bosses=list(policy.area3_bosses),
                  area5_bosses=list(policy.area5_bosses),
                  min_ex_battles=policy.min_ex_battles if policy.mode in _SCORING else 0,
                  target_score=policy.target_score if policy.mode in _SCORING else 0)
    if policy.mode == 'smart_score':
        params.update(score_action=policy.score_action, score_screening=policy.score_screening,
                      score_max_rerolls=policy.score_max_rerolls)
        if policy.split_budget:
            params.update(opening_min_score=policy.opening_min_score, settlement_min_score=policy.settlement_min_score,
                          score_max_restarts=policy.restart_limit)
        if policy.score_screening != 'smart':
            params.update(score_estimate_filter=policy.score_estimate_filter,
                          score_min_probability=policy.score_min_probability)
    replay = dict(map_list=graph, route_policy=params)
    return replay if len(_encode(replay)) <= _MAX_REPLAY else None


def _publish(folder, ended, record, *, key=None):
    data = _encode(record) + b'\n'
    if len(data) > _MAX_FILE and 'map_list' in record:
        del record['map_list'], record['route_policy']
        data = _encode(record) + b'\n'
    while len(data) > _MAX_FILE and record['events']:
        record['events_truncated'] = True
        del record['events'][len(record['events']) // 2:]
        data = _encode(record) + b'\n'
    if len(data) > _MAX_FILE:
        return None
    # Reject links before creating a child in the account partition. Atomic rename
    # lets a concurrent reader ignore interrupted writes and incomplete summaries.
    if not _unlinked(folder):
        return None
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ((key or ended.strftime('%Y%m%dT%H%M%S%fZ-') + uuid4().hex) + '.json')
    tmp = target.with_suffix('.' + uuid4().hex + '.tmp' if key else '.tmp')
    stream = tmp.open('xb')
    try:
        with stream:
            stream.write(data)
        os.replace(tmp, target)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return target


def _legal_path(route):
    """Require the actual edges, including the protocol's implicit transfer between areas."""
    nodes = {n.block_id: n for n in route.full_map}
    if (not route.nodes or len(nodes) != len(route.full_map)
            or any(nodes.get(n.block_id) != n for n in route.nodes)
            or len({n.block_id for n in route.nodes}) != len(route.nodes)):
        return False
    explicit = {n.area for n in nodes.values() if any(nodes[uid].area != n.area for uid in n.next_ids)}
    for previous, current in zip(route.nodes, route.nodes[1:]):
        if current.block_id in previous.next_ids:
            continue
        if (previous.area in explicit or current.area != previous.area + 1
                or current.column != 1 or current.block_type != 1
                or any(n.area == previous.area and n.column > previous.column for n in nodes.values())
                or sum(n.area == current.area and n.column == 1 for n in nodes.values()) != 1):
            return False
    last = route.nodes[-1]
    return last.block_type == 8 and (last.area, last.column) == max((n.area, n.column) for n in nodes.values())


def _forecast_fields(report):
    """Copy only bounded planner outputs. A small or unknown sample never supplies odds."""
    if type(report) is not dict or _number(report.get('forecast_version'), 1, 1) != 1:
        return None
    result = dict(forecast_version=1, upper_certified=report.get('upper_certified') is True,
                  reason=_choice(report.get('reason'), _REASONS) or 'incomplete')
    for key in ('expected_score', 'conservative_score', 'upper_score', 'theoretical_score', 'confirmed_score'):
        result[key] = _number(report.get(key), 0)
    if result['upper_score'] is None:
        result['upper_certified'] = False
    for key, maximum in (('offset', 1000), ('ex_battles', 1000), ('target_score', 999999),
                         # Ten guilds × 999 goals, plus 9,999 rerolls and 9,999 full restarts.
                         ('samples', 999999), ('rerolls', 9999), ('tickets', 29_988)):
        result[key] = _number(report.get(key), 0, maximum)
        if result[key] is None:
            return None
    p, upper = (report.get(k) for k in ('probability_percent', 'probability_upper_percent'))
    supported = (result['samples'] >= _MIN_SAMPLES and result['expected_score'] is not None
                 and result['target_score'] > 0 and type(p) in (int, float)
                 and type(upper) in (int, float) and 0 <= p <= upper <= 100)
    result.update(probability_percent=float(p) if supported else None,
                  probability_upper_percent=float(upper) if supported else None)
    # Save the raw forecast for future residuals. The optional personal
    # reference and independent scenarios are not additional observations.
    for key in ('calibrated_score', 'combat_score', 'event_score', 'no_event_score'):
        value = _number(report.get(key), 0)
        if (value is not None and result['conservative_score'] is not None
                and result['upper_score'] is not None
                and result['conservative_score'] <= value <= result['upper_score']):
            result[key] = value
    if 'calibrated_score' in result:
        for key in ('calibration_samples', 'calibration_nearby'):
            result[key] = _number(report.get(key), 0, 512) or 0
    if result['offset'] == 0:
        for key in ('map_opening_margin', 'map_expected_score', 'map_upper_score', 'opening_threshold', 'opening_comparisons'):
            value = _number(report.get(key), 0)
            if value is not None:
                result[key] = value
    units, relics = (_number(report.get(k), 0, 999) for k in ('units', 'relics'))
    gold = _number(report.get('gold'), 0, 9_999_999)
    result['inventory_verified'] = report.get('inventory_verified') is True and None not in (units, relics)
    result['gold_verified'] = report.get('gold_verified') is True and gold is not None
    if result['inventory_verified']:
        result.update(units=units, relics=relics)
    if result['gold_verified']:
        result.update(gold=gold)
    if result['offset'] and result['inventory_verified'] and result['gold_verified']:
        pace = {k: _number(report.get(k), lo, hi) for k, lo, hi in (
            ('next_shop_block_id', 1, 99999), ('next_shop_gold', 0, 9_999_999),
            ('pace_shop_gold', 0, 9_999_999), ('pace_score', 0, 999999))}
        for kind in ('normal', 'ex'):
            samples, seconds = kind + '_samples', kind + '_remaining_seconds'
            if samples in report or seconds in report:
                pace[samples] = _number(report.get(samples), 2, result['offset'])
                pace[seconds] = _number(report.get(seconds), 15, 75)
        if None not in pace.values() and ('normal_samples' in pace or 'ex_samples' in pace):
            result.update(pace)
            gain = _number(report.get('pace_gain'), -999999, 200)
            if report.get('route_reason') == 'pace_hold' and gain is not None:
                result.update(route_reason='pace_hold', pace_gain=gain)
    return result


class RunStatistics:
    """One accepted game at a time, independent from batch counting and checkpoint recovery."""

    def __init__(self, *, clock=monotonic):
        self.clock = clock
        self._record = None

    @_optional
    def begin(self, directory, account_id, guild_id, difficulty, route, policy, *, summary=None, goal=None):
        self._record = None
        if (type(account_id) is not int or account_id <= 0 or not _number(guild_id, 1, 10)
                or not _number(difficulty, 1, 5) or not _choice(policy.mode, _MODES)
                or route.source != 'protocol' or type(route.enter_id) is not int or route.enter_id <= 0
                or not 1 <= len(route.nodes) <= 1000):
            return
        nodes = [_route_node(node) for node in route.nodes]
        self._types = {node['block_id']: node['block_type'] for node in nodes}
        if len(self._types) != len(nodes):
            return
        self._account = account_id
        self._enter = route.enter_id
        self._folder = _partition(directory, account_id)
        self._start = self.clock()
        self._scores = set()
        self._last_frame = -1
        self._current = nodes[0]['block_id']
        target = getattr(policy, 'target_score', 0) if policy.mode in _SCORING else 0
        self._record = dict(version=1, guild_id=guild_id, difficulty=difficulty, mode=policy.mode,
                            target_score=_number(target) or 0,
                            estimated_score=_number(summary.get('estimated_score')) if type(summary) is dict else None,
                            battles=0, ex_wins=0, retries=0, route=nodes, events=[], events_truncated=False)
        if goal:
            self._record.update(goal_id=goal['goal_id'], attempt=goal['played'],
                                settlement_min_score=policy.settlement_min_score,
                                opening_min_score=policy.opening_min_score)
        if policy.mode == 'smart_score':
            self._route = route
            self._visited = 0
            self._record.update(opening_route=nodes, estimated_score=None)
        self._record.update(_replay(route, policy) or {})
        estimates = summary.get('route_estimates') if type(summary) is dict else None
        if type(estimates) is dict:
            values = {mode: estimates[mode] for mode in ('stable', 'fast', 'score') if _number(estimates.get(mode))}
            if values:
                self._record['route_estimates'] = values

    @_optional
    def forecast(self, route, report):
        """Record one decision per completed prefix, never an unselected candidate."""
        record = self._record
        if record is None or record['mode'] != 'smart_score':
            return
        fields = _forecast_fields(report)
        previous = record.get('last_smart_score')
        if (not fields or type(route.enter_id) is not int or route.enter_id != self._enter
                or route.source != 'protocol' or route.full_map != self._route.full_map
                or fields['target_score'] != record['target_score']
                or fields['ex_battles'] != sum(n.block_type == 3 for n in route.nodes)):
            return
        offset = fields['offset']
        changed = self._route.nodes != route.nodes
        strategy = _strategy(report.get('strategy_key'))
        if (not 0 <= offset <= len(route.nodes) or offset < self._visited
                or (previous is None and (offset != 0 or changed))
                or (previous is not None and (offset < previous['offset']
                                               or strategy != previous.get('strategy_key')))):
            return
        if previous and offset == previous['offset']:
            # A subsequent budget reservation may change the reason for the
            # same decision. Never give it a second vote in the history.
            if (not changed and fields['rerolls'] >= previous['rerolls'] and fields['tickets'] >= previous['tickets']
                    and all(fields[k] == previous[k] for k in fields if k not in ('reason', 'tickets', 'rerolls'))):
                record['last_smart_score'] = dict(previous, reason=fields['reason'],
                                                  tickets=fields['tickets'], rerolls=fields['rerolls'])
            return
        count = previous['route_changes'] if previous else 0
        if changed:
            prior = self._route.nodes
            if (offset >= min(len(route.nodes), len(prior)) or prior[:offset] != route.nodes[:offset]
                    or not _legal_path(route)):
                return
            nodes = [_route_node(node) for node in route.nodes]
            split = next(i for i, pair in enumerate(zip(prior, route.nodes)) if pair[0] != pair[1])
            self._route = route
            self._types = {node['block_id']: node['block_type'] for node in nodes}
            record['route'] = nodes
            count += 1
            self._append('route_change', block_id=prior[offset-1].block_id, offset=offset,
                         from_block_id=prior[split].block_id, to_block_id=route.nodes[split].block_id,
                         remaining=[n.block_id for n in route.nodes[offset:]])
        fields['route_changes'] = count
        self._append('forecast', block_id=route.nodes[max(0, offset-1)].block_id, **fields)
        if strategy is not None:
            fields['strategy_key'] = strategy
        if previous is None:
            record.update(smart_score=fields, estimated_score=fields['expected_score'])
        record['last_smart_score'] = fields

    def _matches(self, value):
        return (self._record is not None and type(value) is dict and value.get('verified') is True
                and type(value.get('enter_id')) is int and value['enter_id'] == self._enter
                and type(value.get('binding')) is dict and type(value['binding'].get('account_id')) is int
                and value['binding']['account_id'] == self._account)

    def _append(self, kind, *, block_id=None, **fields):
        events = self._record['events']
        if len(events) >= _MAX_EVENTS:
            self._record['events_truncated'] = True
            return
        block_id = _number(block_id) or self._current
        if block_id not in self._types:
            return
        events.append(dict(kind=kind, block_id=block_id, elapsed_ms=max(0, round((self.clock()-self._start)*1000)),
                           **{key: value for key, value in fields.items() if value is not None}))

    @_optional
    def event(self, kind, **fields):
        """Only trusted decision points call this, with domain-specific enumerations."""
        if self._record is None:
            return
        block = _number(fields.get('block_id'))
        if kind == 'roster':
            roles = _roles(fields.get('roles'), 100)
            if roles:
                self._append('roster', roles=roles)
        elif block in self._types:
            if kind == 'node':
                self._current = block
                if self._record['mode'] == 'smart_score':
                    self._visited = max(self._visited, list(self._types).index(block) + 1)
                self._append('node', block_id=block)
            elif kind == 'formation':
                teams = fields.get('teams')
                if type(teams) in (tuple, list) and 1 <= len(teams) <= 3 and all(_roles(team) for team in teams):
                    details = {}
                    selection = _choice(fields.get('selection'), ('model', 'rules'))
                    if selection:
                        details.update(selection=selection,
                                       candidates=_number(fields.get('candidates'), 0, 100000),
                                       decision_ms=_number(fields.get('decision_ms'), 0, 120000))
                        if selection == 'model':
                            details['identity'] = _choice(fields.get('identity'), (
                                'panels_only', 'protocol_and_panels', 'normal_pool', 'ex_pool', 'protocol_wave', 'protocol_retry'))
                            simulation = _choice(fields.get('simulation'), (
                                'adopted', 'no_win', 'warming', 'busy', 'timeout', 'failed', 'frontline', 'enhancements', 'unavailable', 'partial'))
                            if simulation:
                                details.update(simulation=simulation, precomputed=fields.get('precomputed') is True)
                                for name in ('simulated', 'trials', 'wins', 'samples', 'coins', 'gear'):
                                    if name in fields:
                                        details[name] = _number(fields[name], 0)
                                for name in ('remaining', 'deviation'):
                                    value = fields.get(name)
                                    if type(value) in (float, int) and 0 <= value <= 300:
                                        details[name] = round(value, 2)
                        else:
                            details['fallback'] = _choice(fields.get('fallback'), (
                                'disabled', 'not_installed', 'unreadable', 'database', 'runtime', 'inventory',
                                'enemy', 'effective', 'unsupported', 'timeout', 'selection'))
                    self._append('formation', block_id=block, teams=[list(team) for team in teams], **details)
            elif kind == 'battle_income':
                income = _number(fields.get('income'))
                if not income or self._types[block] not in (2, 3, 8):
                    return
                seconds = _number(fields.get('inferred_seconds'), 0, 90)
                team = _number(fields.get('inferred_team'), 1, 3)
                prediction = next((row for row in reversed(self._record['events'])
                                   if row['block_id'] == block and row['kind'] == 'formation'), {})
                errors = {}
                if prediction.get('simulation') == 'adopted':
                    if 'coins' in prediction:
                        errors['gold_error'] = income - prediction['coins']
                    if ('remaining' in prediction and seconds is not None
                            and (self._types[block] != 8 or team == 1)):
                        errors['time_error'] = round(seconds - prediction['remaining'], 2)
                self._append(kind, block_id=block, income=income, inferred_seconds=seconds,
                             inferred_team=team, **errors)
            elif kind == 'equipment':
                result = _choice(fields.get('result'), ('confirmed', 'unchanged', 'skipped', 'reused'))
                if result:
                    self._append('equipment', block_id=block, result=result,
                                 boss_tab=_number(fields.get('boss_tab'), 1, 3), team=_roles(fields.get('team')))
            elif kind == 'shop':
                action = _choice(fields.get('action'), ('buy', 'refresh', 'leave', 'save'))
                if action:
                    self._append('shop', block_id=block, action=action,
                                 balance=_number(fields.get('balance'), 0), price=_number(fields.get('price'), 0),
                                 estimated_base_points=_number(fields.get('estimated_base_points'), 0),
                                 reserved=_number(fields.get('reserved'), 0), slot=_number(fields.get('slot'), 0, 9))

    @_optional
    def transaction(self, operation, expected, result):
        """An accepted input is a choice, not proof that it succeeded in the game."""
        if (not self._matches(result) or not _choice(operation, _INPUTS) or type(expected) is not dict
                or expected.get('enter_id') != self._enter or result.get('input_action_verified') is not True):
            return
        block = _number(expected.get('block_id')) or self._current
        if block not in self._types:
            return
        if operation == 'retry_battle':
            self._record['retries'] += 1
        self._append('input', operation=operation, block_id=block, team=_roles(expected.get('team')),
                     event_id=_number(expected.get('event_id')), choice_id=_number(expected.get('choice_id')),
                     retry=_number(expected.get('retry'), 0, 100), price=_number(expected.get('price'), 0),
                     boss_tab=_number(expected.get('boss_tab'), 1, 3), **_reward(expected))

    @_optional
    def observation(self, value):
        """Receive verified, monotonically ordered readbacks after Batch.observation validates them."""
        if not self._matches(value) or type(value.get('frame')) is not int or value['frame'] <= self._last_frame:
            return
        self._last_frame = value['frame']
        block = _number(value.get('block_id'))
        if value.get('battle_finished') is True:
            outcome = _choice(value.get('outcome'), ('won', 'defeated', 'revived'))
            if outcome and block in self._types:
                self._record['battles'] += 1
                if outcome == 'won' and self._types[block] == 3:
                    self._record['ex_wins'] += 1
                self._append('battle', block_id=block, outcome=outcome, team=_roles(value.get('team')))
        elif value.get('refresh_verified') is True and value.get('currency') == 'run_coins':
            self._append('refresh', block_id=block, price=_number(value.get('price'), 0))
        elif value.get('inventory_added') is True or value.get('imprints_obtained') is True:
            purchase = value.get('currency') == 'run_coins' and value.get('inventory_added') is True
            self._append('purchase' if purchase else 'reward', block_id=block, **_reward(value),
                         price=_number(value.get('price'), 0) if purchase else None,
                         roles=_roles(value.get('roles_joined'), 100))

    @_optional
    def score(self, value):
        if self._record is not None and _number(value, 1000):
            from .route_planning import RATES
            # Every currently supported base award is a multiple of 100.
            # Reject a partial OCR read even when its two crops happen to agree.
            if value % RATES[self._record['difficulty'] - 1] == 0:
                self._scores.add(value)

    def settled_score(self):
        return next(iter(self._scores)) if self._record and len(self._scores) == 1 else None

    @_optional
    def finish(self, outcome):
        score = self.settled_score() if outcome == 'cleared' else None
        record, self._record = self._record, None
        if record is None:
            return None
        if record['mode'] != 'smart_score' or outcome != 'score_retired':
            outcome = _choice(outcome, ('cleared', 'failed', 'unknown')) or 'unknown'
        ended = datetime.now(timezone.utc)
        duration = _number(round((self.clock() - self._start) * 1000), 0, _MAX_DURATION)
        if duration is None:
            return None
        record.update(outcome=outcome, settled_score=score, duration_ms=duration,
                      ended_at=ended.strftime('%Y-%m-%dT%H:%M:%S.%fZ'))
        path = _publish(self._folder, ended, record)
        if path and record['mode'] == 'smart_score' and outcome in ('cleared', 'failed'):
            from .score_history import _remember
            _remember(path, self._enter, record)
        return path
