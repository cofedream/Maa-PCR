"""Smart-score decisions at complete opening or settled map boundaries.

The planner supplies forecasts. The batch owns identity, budgets, the
transaction journal and the single-use permission to resume the protocol.
"""
from dataclasses import replace
from hashlib import sha256
import json

from ..character.catalog import BatchStopped
from .route_geometry import edge_declared
from .routes import Route
from .score_budget import OPENING_REJECTIONS, REJECTIONS, ScoreBudget
from .score_history import load_history
from .score_planning import plan_score
from .score_screening import opening_floor, opening_reason


_LEGACY_ESTIMATE_MARGIN = 4200


def score_reason(policy, report):
    """Never infer impossibility from a low estimate or an optimistic scenario."""
    target = policy.target_score
    if not target:
        return 'maximize'
    if report.get('complete') is not True or report.get('target_score') != target:
        return 'incomplete'
    earned = report.get('confirmed_score')
    if type(earned) is not int or earned < 0:
        return 'incomplete'
    if earned >= target:
        return 'target_met'
    if report.get('revived_battles'):
        return 'probability_unknown'
    if policy.score_screening == 'smart' and report.get('offset') == 0:
        return opening_reason(report, target)
    bound = report.get('map_upper_score')
    if (report.get('map_upper_certified') is True and type(bound) is int
            and type(report.get('upper_score')) is int
            and earned <= report['upper_score'] <= bound < target):
        return 'upper_below'
    if policy.score_screening == 'smart':
        # Only a certified all-path shortfall above can stop a live game.
        return 'upper_unknown' if type(bound) is int and bound < target else 'possible'
    if policy.score_screening == 'strict':
        minimum = report.get('map_conservative_score', report.get('conservative_score'))
        if (report.get('map_clear_reaches_target') is True or
                (type(minimum) is int and minimum >= target) or
                (report.get('upper_certified') is True and type(report.get('upper_score')) is int
                 and report['upper_score'] >= target)):
            return 'possible'
        upper = report.get('map_probability_upper_percent')
        chosen = report.get('probability_upper_percent')
        p = report.get('probability_percent')
        if (type(report.get('samples')) is not int or report['samples'] < 30
                or any(type(item) not in (int, float) for item in (p, chosen, upper))
                or not 0 <= p <= chosen <= upper <= 100):
            return 'probability_unknown'
        if upper < policy.score_min_probability:
            return 'probability_low'
    expected = report.get('map_expected_score')
    if (policy.score_screening == 'normal' and policy.score_estimate_filter
            and report.get('offset') == 0 and type(expected) is int and type(bound) is int
            and type(report.get('expected_score')) is int
            and 0 < report['expected_score'] <= expected <= bound < target
            and expected + _LEGACY_ESTIMATE_MARGIN < target):
        return 'estimate_low'
    if type(bound) is int and bound < target:
        return 'upper_unknown'
    return 'possible'


def strategy_key(settings, enhancements=None, *, battle_profile=None):
    """Hash only gameplay inputs. No credentials, device, clock or budget."""
    policy = settings.policy
    strategy = settings.strategy.payload()
    for key in ('auto_database_update', 'response_interval_ms', 'use_battle_model',
                'shop_planning', 'refresh_from_area', 'area3_shop_min_relic_rarity'):
        strategy.pop(key, None)
    # Older forecasts omitted unrevealed event income. Never apply the
    # resulting residual a second time to an event-aware projection.
    row = dict(version=3, strategy=strategy, enhancements=enhancements,
               buy=settings.buy_relics, refresh=settings.refresh_shop,
               third=policy.third_choice, area3=policy.area3_bosses, area5=policy.area5_bosses,
               min_ex=policy.min_ex_battles)
    if battle_profile:
        row['battle_profile'] = battle_profile
    return sha256(json.dumps(row, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def map_assets(actions, route, node):
    """Use absolute totals for this exact node. Never sum map mark stacks."""
    key = route.enter_id, node.block_id
    observed = getattr(actions, 'score_observation', None)
    state = dict(observed[1]) if observed and observed[0] == key else {}
    owned = getattr(actions, 'owned', ())
    known = len(owned)
    state['jun_owned'] = any(str(role) == '1047' for role in owned)
    if known and 'units' not in state:
        state['units'] = known
    balance = getattr(actions, 'shop_balance', None)
    if balance and balance[0] == key:
        if state.get('gold_verified') and state.get('gold') != balance[1]:
            state.pop('gold', None)
            state.update(gold_verified=False, conflict=True)
        else:
            state.update(gold=balance[1], gold_verified=True)
    return state


def _points(value):
    return f'{value:,}' if type(value) is int else '未知'


def describe(report, stage):
    target = report['target_score']
    estimate = report.get('expected_score')
    p = report.get('probability_percent')
    total = report.get('samples', 0)
    if not target:
        goal = '不设目标，继续争取高分'
    elif type(estimate) is not int:
        goal = f'目标 {target:,}，差距未知'
    else:
        delta = estimate - target
        gap = f'预计还差 {-delta:,}' if delta < 0 else f'预计超过 {delta:,}' if delta else '预计刚好达标'
        goal = f'目标 {target:,}，{gap}'
    if target:
        evidence = {'inventory': '当前收集数量待核实', 'gold': '当前金币待核实'}.get(
            report.get('missing_assets'), f'可比 {total} 局')
        goal += (f'，达标率约 {p:.1f}%（{total} 局）' if p is not None
                 else f'，达标率未知（{evidence}）')
    control = report.get('no_event_score')
    if report.get('offset') == 0 and type(control) is int and control != estimate:
        goal += f'，不计后续事件时预计 {control:,} 分'
    reference = report.get('calibrated_score')
    if type(reference) is int and reference != estimate:
        direct, nearby = report['calibration_samples'], report['calibration_nearby']
        goal += f'，个人参考 {reference:,}（同档 {direct} 局，相邻 EX {nearby} 局）'
    upper = '已核上限' if report.get('upper_certified') else '乐观情景'
    model = report.get('theoretical_score')
    theoretical = f"，模型理论上限 {model:,}" if type(model) is int and not report.get('upper_certified') else ''
    pace = ''
    if report.get('normal_samples'):
        pace = (f"按本局 {report['normal_samples']} 场普通战实收推算，下家商店前约 {report['pace_shop_gold']:,} 金币"
                f"（原估 {report['next_shop_gold']:,}），通关参考 {report['pace_score']:,} 分。")
    return (f"智能冲分 · {stage} · EX {report['ex_battles']} 场，"
            f"保守 {_points(report.get('conservative_score'))}，预计通关 {_points(estimate)}，"
            f"{upper} {_points(report.get('upper_score'))}{theoretical}。{goal}。"
            f"{pace}已重刷 {report['rerolls']} 次。")


def _why(policy, report):
    reason = report['reason']
    if reason == 'probability_unknown' and report.get('revived_battles'):
        return '复活过格的战斗分尚未确认，保留本局'
    if reason in ('smart_low', 'within_margin'):
        check = (f"智能筛图 · 选中路线预计 {_points(report['expected_score'])} 分，"
                 f"开打门槛 {opening_floor(policy.target_score):,} 分")
        if reason == 'within_margin':
            return check + '，达到门槛，保留本图'
        return check + '，未达到门槛'
    if reason == 'estimate_low':
        return (f"已启用开局估算筛图，最乐观 {_points(report['map_upper_score'])}，"
                f"最高预计 {_points(report['map_expected_score'])} 加 {_LEGACY_ESTIMATE_MARGIN:,} 分仍低于目标，实际可能更高")
    if reason == 'upper_below':
        return f"所有可行路线的已核上限最高 {_points(report['map_upper_score'])}，低于目标 {policy.target_score:,}"
    if reason == 'probability_low':
        return (f"各条可行路线的达标率置信上界最高 {report['map_probability_upper_percent']:.2f}%，"
                f"低于设定的 {policy.score_min_probability}%")
    return {
        'incomplete': '路线或收益信息不完整，保留当前路线',
        'history_support': '按可比通关记录的估分偏差，仍有路线可能达标，保留本图',
        'hard_filter': '没有同时满足首领、第三格和最低 EX 要求的路线',
        'probability_unknown': '可比记录不足或覆盖不全，不能据此判退',
        'upper_unknown': '乐观情景仍有未计入的奖励，不能据此判退',
        'target_met': '已确认积分达到目标，继续争取更高分',
        'defeated': '已确认战败，通关目标尚未完成',
    }.get(reason, '')


class ScoreRun:
    """One account-mode batch. No persistent permission to operate a game."""
    def __init__(self, batch):
        self.batch = batch
        self.settings = batch.settings
        self.policy = batch.settings.policy
        self.budget = ScoreBudget(batch.settings, batch.clock, getattr(batch.port, 'score_started_at', None),
                                  getattr(batch.port, 'score_started_utc', None))
        self.enhancements = None
        self.strategy_key = strategy_key(batch.settings)
        self.history = self.opening = self.report = None
        self._history_scope = None
        self.request = self.grant = None
        self.adopted = False
        self.last_offset = 0
        self.changes = 0
        self.high_water = {}
        self.revived_blocks = set()
        self.returns = None

    def start_acquisition(self):
        self.budget.check_time()
        self._history_scope = self.history = None

    def options(self, guild_id, enter_id):
        self.budget.check_time()
        read = getattr(self.batch.port, 'score_enhancements', None)
        self.enhancements = read(enter_id) if callable(read) else None
        from .battle_runtime import support
        self.strategy_key = strategy_key(self.settings, self.enhancements,
                                         battle_profile=support(self.batch).history_key)
        # Retirements are not a history sample. Reuse this verified snapshot
        # within one acquisition; never across played runs or account scopes.
        scope = (self.batch.binding.account_id, guild_id, self.settings.difficulty, self.strategy_key)
        if self._history_scope != scope:
            self.history = load_history(self.batch.journal.directory, *scope[:3], strategy_key=self.strategy_key)
            self._history_scope = scope
        return dict(score_state=self._state(guild_id), history=self.history)

    def _state(self, guild_id):
        return dict(guild_id=guild_id, enhance_node_ids=self.enhancements, buy_relics=self.settings.buy_relics,
                    allow_opening_reroll=self.budget.automatic, route_mode=self.policy.mode,
                    refresh_shop=self.settings.refresh_shop, shop_strategy=self.settings.strategy)

    def _advice(self, report, stage, *, opening):
        previous = (self.report or {}).get('reason')
        report.update(strategy_key=self.strategy_key, tickets=self.budget.tickets,
                      rerolls=self.budget.rerolls, route_changes=self.changes)
        reason = report['reason'] = score_reason(self.policy, report)
        self.report = report
        self.batch.emit_log(describe(report, stage))
        detail = _why(self.policy, report)
        if (opening and self.budget.automatic and self.policy.score_max_rerolls > 0
                and self.policy.score_screening == 'smart' and self.policy.target_score):
            # Fail closed before handoff even for the last allowed attempt. A
            # missing forecast must not grant either play or withdrawal.
            floor = opening_floor(self.policy.target_score)
            estimate = report.get('expected_score')
            if (type(estimate) is not int or estimate <= 0 or report.get('complete') is not True
                    or report.get('target_score') != self.policy.target_score
                    or type(report.get('offset')) is not int or report['offset'] != 0
                    or reason not in ('smart_low', 'within_margin', 'possible', 'target_met')
                    or estimate < floor and reason != 'smart_low'):
                self.batch.emit_log(f'无法确认选中路线预计达到 {floor:,} 分，已保留本图并停止。')
                raise BatchStopped('score_opening_unverified')
            if estimate < floor and (self.adopted or self.budget.rerolls >= self.policy.score_max_rerolls):
                self.batch.emit_log(f'{detail}。已保留本图并停止，未自动开打。')
                raise BatchStopped('score_opening_below_floor')
        if reason not in (OPENING_REJECTIONS if opening else REJECTIONS):
            if detail and previous != reason:
                self.batch.emit_log(detail + '。')
            return None
        if self.adopted:
            report['reason'] = 'kept_old'
            protect = '保留接管的旧局'
        elif not self.budget.automatic or (not opening and self.policy.score_action != 'continuous'):
            protect = '本阶段仅提示，继续当前路线'
        else:
            try:
                self.budget.check_retry()
            except BatchStopped as error:
                if str(error) != 'score_reroll_limit':
                    raise
                report['reason'] = str(error).removeprefix('score_')
                protect = '已达重刷次数上限，继续打完本局'
            else:
                self.batch.emit_log(f'{detail}，准备核对本局并重刷。')
                return reason
        if opening or previous != report['reason']:
            self.batch.emit_log(f'{detail}。{protect}。')
        return None

    def select(self, route, diagnostic, *, adopted):
        from .score_returns import NormalReturns
        self.returns = NormalReturns(self.batch) if self.settings.difficulty == 5 else None
        self.opening = route
        self.adopted = adopted
        self.request = self.grant = self.report = None
        self.last_offset = self.changes = 0
        self.high_water = {}
        self.revived_blocks.clear()
        self.budget.check_time()
        if route is None:
            if adopted:
                raise BatchStopped('kept_existing_run')
            reason = 'opening_not_matching'
            if self.budget.automatic:
                try:
                    self.budget.check_retry()
                except BatchStopped as error:
                    if str(error) != 'score_reroll_limit':
                        raise
                    reason = str(error)
                    if self.policy.score_screening == 'smart':
                        reason = reason.replace('score_', 'score_filter_', 1)
                else:
                    return 'hard_filter'
            self.batch.emit_log(f'末图不符合路线条件，本次停止。已重刷 {self.budget.rerolls}/{self.policy.score_max_rerolls} 次。'
                                '可放宽 Boss、遗物／事件或最低 EX 条件。再次开始将放弃旧局，返券以游戏结算为准。')
            raise BatchStopped(reason)
        if self.enhancements is not None:
            labels = {11: '初始金币', 21: '商店折扣', 31: '初始遗物', 41: '胜利金币'}
            known = '、'.join(labels[n] for n in self.enhancements)
            self.batch.emit_log(f'开局已核对收益强化 · {known or "未解锁"}。')
        return self._advice(diagnostic['smart_score'], '开局', opening=True)

    def replan(self, handle, route, confirmed, actions):
        """Called only after the node and its rewards have settled on the map."""
        self.budget.check_time()
        self.batch.require_game_session(handle, route)
        offset = len(confirmed)
        if (not 0 < offset < len(route.nodes) or offset < self.last_offset
                or list(confirmed) != [n.block_id for n in route.nodes[:offset]]):
            raise BatchStopped('game_session_unknown')
        if offset == self.last_offset:
            return route, None
        node = route.nodes[offset - 1]
        state = self._state(handle.guild_id)
        state.update(map_assets(actions, route, node))
        state['revived_blocks'] = frozenset(self.revived_blocks)
        if state.get('inventory_verified'):
            for key in ('units', 'relics'):
                if state[key] < self.high_water.get(key, 0):
                    # A repeated OCR result can still be stale or truncated.
                    state.update(inventory_verified=False, conflict=True)
                    state.pop(key, None)
                else:
                    self.high_water[key] = state[key]
        if self.returns is not None:
            state.update(self.returns.observe(route, offset, state))
        from .route_battle import battle_inputs, verified_switch
        state['owned_relic_ids'] = tuple(sorted(getattr(actions, 'owned_relic_ids', ())))
        with self.batch.timings.measure('strategy'):
            if len(node.next_ids) > 1 and not state.get('conflict'):
                snapshot = state['route_battle'] = battle_inputs(actions, route, node)
                relics = snapshot.get('relic_ids')
                if ('unavailable_reason' not in snapshot and state.get('inventory_verified')
                        and isinstance(relics, tuple) and len(relics) == state.get('relics')
                        and set(state['owned_relic_ids']).issubset(relics)):
                    state['owned_relic_ids'] = relics
            selected, report = plan_score(route, self.settings.difficulty, self.policy,
                                          offset=offset, state=state, history=self.history)
        self.batch.checkpoint()
        self.budget.check_time()
        for key in ('units', 'relics', 'gold'):
            if key in state:
                report[key] = state[key]
        # Missing asset observations are fine for navigation. They are not
        # sufficient evidence for abandoning a running game, even in strict mode.
        uncertain = not state.get('inventory_verified') or state.get('conflict')
        if uncertain:
            report.update(map_upper_certified=False, upper_certified=False)
        if uncertain or (self.settings.buy_relics and not state.get('gold_verified')
                         and not report.get('map_upper_certified')):
            # A future shop might still bridge a deficit. A reconstructed
            # wallet may guide navigation, but should not yield a percentage.
            report.update(map_probability_upper_percent=None, probability_percent=None,
                          probability_upper_percent=None, probability_basis=None,
                          missing_assets='inventory' if uncertain else 'gold')
        if report.get('reason') == 'pace_hold':
            report['route_reason'] = 'pace_hold'
            self.batch.emit_log(f"按本局普通战实收复核，改线预计得分变化 {report['pace_gain']:+,} 分，保留当前路线。")
        if selected != route:
            if (type(selected) is not Route or selected.enter_id != route.enter_id
                    or selected.source != 'protocol' or selected.full_map != route.full_map
                    or selected.nodes[:offset] != route.nodes[:offset] or offset >= len(selected.nodes)
                    or not edge_declared(node, selected.nodes[offset]) or selected.nodes[offset].area != node.area
                    or selected.nodes[offset] == route.nodes[offset] or report.get('complete') is not True
                    or report.get('changed') is not True or not (
                        report.get('reason') == 'target_recovered' or report.get('gain', 0) > 200
                        or verified_switch(report))):
                raise BatchStopped('game_session_unknown')
            self.changes += 1
            self.batch.emit_log(f"第 {node.area} 区改线 · 下一格 {route.nodes[offset].block_id} → "
                                f"{selected.nodes[offset].block_id}，预计通关分变化 {report['gain']:+,}。")
            if verified_switch(report):
                self.batch.emit_log(
                    f"两条路线预计同分，近期单队预测胜率变化 {100 * report['battle_win_delta']:+.1f} 个百分点，"
                    f"胜利耗时变化 {-report['battle_seconds_saved']:+.1f} 秒。")
            # Replace just the validated suffix on the retained handle. Original
            # ownership, launch, map fingerprint and accepted frame are unchanged.
            self.batch.require_game_session(handle, route)
            self.batch._game_session = replace(handle, route=selected)
        else:
            selected = route
        self.last_offset = offset
        retry = self._advice(report, f'第 {node.area} 区第 {node.column} 列', opening=False)
        self.batch.statistics.forecast(selected, report)
        return selected, retry

    def request_retire(self, route, result, reason):
        handle = self.batch.game_session(route)
        block = route.nodes[self.last_offset - 1].block_id
        if (self.request or self.grant or self.adopted or self.policy.score_action != 'continuous'
                or reason not in REJECTIONS or score_reason(self.policy, self.report) != reason
                or self.report['offset'] != self.last_offset or result['current_block_id'] != block
                or result['outcome'] != 'score_retire_requested'):
            raise BatchStopped('score_retire_unverified')
        self.budget.check_retry()
        self.request = handle, result['frame'], block, reason
        return dict(result, score_retire_block_id=block, score_retire_reason=reason)

    def validate(self, original_route, result):
        """Port.play calls once, after verifying and restamping the game result."""
        request, self.request = self.request, None
        if (request is None or self.grant is not None or type(result) is not dict
                or original_route is not self.opening or self.adopted):
            return False
        handle, frame, block, reason = request
        self.batch.require_game_session(handle, handle.route)
        self.budget.check_retry()
        expected = dict(verified=True, source='maa', outcome='score_retire_requested',
                        enter_id=original_route.enter_id, guild_id=handle.guild_id,
                        difficulty=handle.difficulty, game_frame=frame, current_block_id=block,
                        score_retire_block_id=block, score_retire_reason=reason,
                        clear_verified=False, failure_verified=False, binding=handle.binding.payload())
        if (any(type(result.get(k)) is not type(v) or result[k] != v for k, v in expected.items())
                or frame <= self.batch.last_frame or score_reason(self.policy, self.report) != reason):
            return False
        self.grant = result
        return True

    def retire(self, enter_id, guild_id, reason, *, result=None, window=None):
        """Only a verified fresh empty TOP permits the next reservation."""
        batch = self.batch
        batch.checkpoint()
        self.budget.check_retry()
        if self.adopted:
            raise BatchStopped('kept_existing_run')
        if result is not None:
            grant, self.grant = self.grant, None
            if (result is not grant or reason not in REJECTIONS
                    or result['score_retire_reason'] != reason or result['frame'] != batch.last_frame
                    or batch.port.resume_score_run(enter_id, result['score_retire_block_id']) is not True):
                raise BatchStopped('score_retire_unverified')
        else:
            if reason == 'defeated':
                batch.port.resume_failed_run(enter_id)
            elif reason == 'hard_filter':
                if self.opening is not None:
                    raise BatchStopped('score_retire_unverified')
                batch.emit_log(_why(self.policy, dict(reason=reason)) + '，准备重刷。')
            elif (reason not in OPENING_REJECTIONS or self.report.get('offset') != 0
                    or self.opening.enter_id != enter_id or score_reason(self.policy, self.report) != reason):
                raise BatchStopped('score_retire_unverified')
            if window is None:
                batch.observation(batch.port.top(), enter_id=enter_id, guild_id=guild_id,
                                  difficulty=self.settings.difficulty, fresh_start=False)
        batch.checkpoint()
        key = self.budget.reserve(guild_id, enter_id=enter_id, reason=reason)
        batch.retire_opening(enter_id,window,operation_id=key)
        self.budget.retired(guild_id, enter_id, key, reason)
        batch.emit_log(f'已确认撤退 · 重刷 {self.budget.rerolls}/{self.policy.score_max_rerolls} 次。')
        if reason in OPENING_REJECTIONS:
            route = batch._game_session.route if result is not None else self.opening
            self.report.update(rerolls=self.budget.rerolls)
            batch.statistics.forecast(route, self.report)
            batch.statistics.finish('score_retired')
        batch.invalidate_game_session()
