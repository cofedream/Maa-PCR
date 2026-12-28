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
from .score_screening import opening_floor, opening_reason, qualifying_score


_LEGACY_ESTIMATE_MARGIN = 4200

# Enable by (channel, difficulty) after a real final-boss refund and a
# consecutive restart have both been checked. Opening refunds are independent.
VERIFIED_FINAL_REFUNDS = frozenset({('cn-bilibili', 5)})


def clear_if_won(route, difficulty, report, won):
    """The sole remaining action must be the last boss. Count only map victories."""
    from .route_planning import AREA_POINTS, MOVE_POINTS, ROLE_POINTS, RELIC_POINTS, RATES, START, BOSS, WIN_POINTS
    nodes = route.nodes
    if (report.get('offset') != len(nodes) - 1 or nodes[-1].block_type != BOSS
            or report.get('complete') is not True or report.get('inventory_verified') is not True
            or report.get('upper_certified') is not True or report.get('map_upper_certified') is not True
            or report.get('revived_battles') or report.get('remaining_events') or report.get('remaining_shops')
            or any(type(report.get(k)) is not int for k in ('units', 'relics'))):
        return None
    victories = {n.block_id for n in nodes[:-1] if n.block_type in WIN_POINTS}
    if victories != won:
        return None
    points = sum(AREA_POINTS if n.block_type == START else MOVE_POINTS for n in nodes)
    points += sum(WIN_POINTS.get(n.block_type, 0) for n in nodes)
    points += ROLE_POINTS * report['units'] + RELIC_POINTS * report['relics']
    total = points * RATES[difficulty - 1] // 100
    if total == report.get('expected_score') == report.get('upper_score') == report.get('map_upper_score'):
        return total
    return None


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
    if policy.split_budget and report.get('offset'):
        score = report.get('clear_if_won')
        if type(score) is int and score < policy.settlement_min_score:
            return 'settlement_low'
        return 'possible'
    if earned >= target:
        return 'target_met'
    if report.get('revived_battles'):
        return 'probability_unknown'
    if policy.score_screening == 'smart' and report.get('offset') == 0:
        return opening_reason(report, target, manual=policy.opening_min_score, adaptive=policy.split_budget)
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
                'refresh_from_area', 'area3_shop_min_relic_rarity'):
        strategy.pop(key, None)
    # A residual from greedy shopping or the old recruitment pool cannot
    # calibrate the new cross-shop estimates.
    row = dict(version=4, strategy=strategy, enhancements=enhancements,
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
    if 'pace_shop_gold' in report:
        samples = '、'.join(f"{report[key]} 场{label}" for key, label in (
            ('normal_samples', '普通战'), ('ex_samples', '极难战')) if report.get(key))
        pace = (f"按本局 {samples}实收推算，下家商店前约 {report['pace_shop_gold']:,} 金币"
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
        floor = policy.opening_min_score or report.get('opening_threshold', opening_floor(policy.target_score))
        peers = report.get('opening_comparisons', 0)
        context = f'参考已核对的 {peers} 张同条件地图，' if peers >= 4 else ''
        check = (f"智能筛图 · {context}选中路线预计 {_points(report['expected_score'])} 分，"
                 f"开打门槛 {floor:,} 分")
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
        from .goal_statistics import GoalStatistics
        self.goal = GoalStatistics(batch)
        self.enhancements = None
        self.strategy_key = strategy_key(batch.settings)
        self.history = self.opening = self.report = None
        self._history_scope = self._projections = None
        self.request = self.grant = None
        self.adopted = False
        self.last_offset = 0
        self.changes = 0
        self.high_water = {}
        self.revived_blocks = set()
        self.won_blocks = set()
        self.final_score = None
        self.returns = None

    def start_acquisition(self):
        self.budget.check_time()
        self._history_scope = self.history = self._projections = None

    def options(self, guild_id, enter_id):
        self.budget.check_time()
        read = getattr(self.batch.port, 'score_enhancements', None)
        self.enhancements = read(enter_id) if callable(read) else None
        self.goal.upgrades(self.enhancements)
        from .battle_runtime import support
        self.strategy_key = strategy_key(self.settings, self.enhancements,
                                         battle_profile=support(self.batch).history_key)
        # Retirements are not a history sample. Reuse this verified snapshot
        # within one acquisition; never across played runs or account scopes.
        scope = (self.batch.binding.account_id, guild_id, self.settings.difficulty, self.strategy_key)
        if self._history_scope != scope:
            self.history = load_history(self.batch.journal.directory, *scope[:3], strategy_key=self.strategy_key)
            self._history_scope = scope
            self._projections = self.opening_economy(guild_id)
        return dict(score_state=self._projections, history=self.history)

    def opening_economy(self, guild_id):
        from .score_economy import OpeningProjections
        state = self._state(guild_id)
        if (self.policy.split_budget and self.settings.difficulty == 5 and self.enhancements is not None
                and not self.policy.opening_min_score and self.budget.automatic
                and self.policy.score_max_rerolls - self.budget.rerolls >= 8):
            state['opening_peers'] = []
            state['selective_opening'] = (self.policy.settlement_min_score >= 50_000
                                          and self.policy.score_max_rerolls - self.budget.rerolls >= 32)
        return OpeningProjections(dict(state, smart_scenarios=self.policy.score_screening == 'smart'))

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
        if (opening and (self.policy.opening_min_score or self.budget.automatic and self.policy.score_max_rerolls > 0)
                and self.policy.score_screening == 'smart' and self.policy.target_score):
            # Fail closed before handoff even for the last allowed attempt. A
            # missing forecast must not grant either play or withdrawal.
            floor = self.policy.opening_min_score or report.get('opening_threshold', opening_floor(self.policy.target_score))
            estimate = report.get('expected_score')
            if (type(estimate) is not int or estimate <= 0 or report.get('complete') is not True
                    or report.get('target_score') != self.policy.target_score
                    or type(report.get('offset')) is not int or report['offset'] != 0
                    or reason not in ('smart_low', 'within_margin', 'possible', 'target_met', 'history_support')
                    or estimate < floor and reason not in ('smart_low', 'history_support')):
                self.batch.emit_log(f'无法确认选中路线预计达到 {floor:,} 分，已保留本图并停止。')
                raise BatchStopped('score_opening_unverified')
            if reason == 'history_support':
                adjusted = qualifying_score(report, adaptive=True)
                self.batch.emit_log(f'原始预计 {estimate:,}，同条件 {report["calibration_samples"]} 局校正后 '
                                    f'{adjusted:,}，达到自动开局线 {floor:,}。')
            if reason == 'smart_low' and (self.adopted or not self.budget.automatic
                                          or self.budget.rerolls >= self.policy.score_max_rerolls):
                self.batch.emit_log(f'{detail}。已保留本图并停止，未自动开打。')
                raise BatchStopped('score_opening_below_floor')
        if not opening and reason == 'settlement_low':
            self.batch.statistics.forecast(self.batch._game_session.route, report)
            gap = self.policy.settlement_min_score - self.final_score
            self.batch.emit_log(f'距最低结算分还差 {gap:,} 分。整局重打已用 '
                                f'{self.budget.restarts}/{self.policy.restart_limit} 次。')
            self.budget.check_retry(reason)
            server = getattr(getattr(self.batch.port, 'client', None), 'server', None)
            if (getattr(server, 'server_id', None), self.settings.difficulty) not in VERIFIED_FINAL_REFUNDS:
                raise BatchStopped('score_final_refund_unverified')
            return reason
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
        self.won_blocks.clear()
        self.final_score = None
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
            missing = '、'.join(name for n, name in labels.items() if n not in self.enhancements)
            suffix = f'缺少 {missing}，已按实际收益估算，最低结算分不变。' if missing else '四项齐全。'
            self.batch.emit_log(f'开局已核对收益强化 · {known or "未解锁"}。{suffix}')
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
            self.batch.emit_log(f"按本局战斗实收复核，改线预计得分变化 {report['pace_gain']:+,} 分，保留当前路线。")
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
        if self.policy.split_budget and offset == len(selected.nodes) - 1:
            self.final_score = clear_if_won(selected, self.settings.difficulty, report, self.won_blocks)
            report['clear_if_won'] = self.final_score
            if self.final_score is not None:
                self.batch.emit_log(f'末战前核分 · {report["units"]} 人、{report["relics"]} 件遗物，'
                                    f'最终首领获胜可得 {self.final_score:,} 分，实际结算待确认。')
        retry = self._advice(report, f'第 {node.area} 区第 {node.column} 列', opening=False)
        self.batch.statistics.forecast(selected, report)
        return selected, retry

    def before_final_boss(self, route):
        """This check also covers a missing calibration frame before a direct move."""
        if self.policy.settlement_min_score:
            if self.last_offset != len(route.nodes) - 1 or self.final_score is None:
                raise BatchStopped('score_final_unverified')
            if self.final_score < self.policy.settlement_min_score:
                raise BatchStopped('score_final_below_minimum')

    def settled(self, actual):
        """Record a real clear even when its score cannot qualify another entry."""
        stop = None
        floor = self.policy.settlement_min_score
        if floor:
            if actual is None:
                stop = 'score_settlement_unverified'
            elif actual < floor or actual != self.final_score:
                stop = 'score_settlement_mismatch'
            self.batch.emit_log(f'结算核对 · 末战前 {_points(self.final_score)} 分，'
                                f'实际 {_points(actual)} 分，最低 {floor:,} 分。')
        self.goal.finish('cleared', actual, stop=stop)
        return stop

    def request_retire(self, route, result, reason):
        handle = self.batch.game_session(route)
        block = route.nodes[self.last_offset - 1].block_id
        if (self.request or self.grant or self.adopted or self.policy.score_action != 'continuous'
                or reason not in REJECTIONS or score_reason(self.policy, self.report) != reason
                or self.report['offset'] != self.last_offset or result['current_block_id'] != block
                or result['outcome'] != 'score_retire_requested'):
            raise BatchStopped('score_retire_unverified')
        self.budget.check_retry(reason)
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
        self.budget.check_retry(reason)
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
        self.budget.check_retry(reason)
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
        self.goal.retired(reason)
        if reason == 'smart_low' and self._projections is not None and 'opening_peers' in self._projections:
            peers = self._projections['opening_peers']
            peers.append(self.report['map_expected_score'])
            window = 16 if self._projections.get('selective_opening') else 8
            del peers[:-window]
        if self.policy.split_budget:
            batch.emit_log(f'已确认撤退 · 开局换图 {self.budget.rerolls}/{self.policy.score_max_rerolls} 次，'
                           f'整局重打 {self.budget.restarts}/{self.policy.restart_limit} 次。')
        else:
            batch.emit_log(f'已确认撤退 · 重刷 {self.budget.rerolls}/{self.policy.score_max_rerolls} 次。')
        if reason in OPENING_REJECTIONS or reason == 'settlement_low':
            route = batch._game_session.route if result is not None else self.opening
            self.report.update(rerolls=self.budget.rerolls)
            batch.statistics.forecast(route, self.report)
            batch.statistics.finish('score_retired')
        batch.invalidate_game_session()
