"""Account-mode owner of the optional battle model.

Never re-log into the account to collect a battle snapshot. The protocol has
already handed the run to the game. Bind map facts, enemy evidence, party and
each subsequent input to that same owner. No screenshots are retained here.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import math
import re
from time import monotonic

from ..database import DATABASE_SNAPSHOT
from .batch import BatchStopped
from .battle_difficulty import valid_area, valid_difficulty
from .score_run import map_assets

_MARKS = ('加速', '弱体', '会心', '强化', '守备')
_REASONS = {
    'disabled': '已关闭模型选队',
    'not_installed': '未安装完整模型包',
    'bundled_model_invalid': '内置战斗模型不完整或无法读取，请重新完整解压 Maa-PCR 程序包',
    'unreadable': '当前 Windows 用户无法读取模型文件，请用运行 Maa-PCR 的用户核验模型',
    'database': '当前游戏资料缺失或未通过模型兼容性校验',
    'runtime': '模型或推理组件未通过校验',
    'inventory': '角色、遗物、印记或金币未能核全',
    'enemy': '未能核实本场敌人的身份、等级和满血状态',
    'effective': '未能核全本场有效角色名单',
    'unsupported': '暂不支持此战斗或编队方式',
    'timeout': '模型计算超时',
    'selection': '未找到通过校验的模型方案',
}


@dataclass(frozen=True)
class Support:
    models: object = None
    fallback: str = ''
    database: object = None
    model_source: str = ''
    revision: str = ''
    recovered: bool = False

    @property
    def history_key(self):
        # Different selection policies must not share empirical clear rates.
        if self.models is None:
            return None
        # The statistics index separately includes guild and difficulty. Do
        # not pool results from different game databases or old selection code.
        digest = getattr(self.database, 'sha256', 'unverified')
        return f'r3-cn-{digest}-v2' + (f'-{self.revision}' if self.revision else '')


def _load():
    from .battle_inference import DEFAULT_ROOT, EstimationError, model_location
    from .battle_search import ModelPair
    from .battle_update import publish, read_index

    try:
        folder, source = model_location()
    except EstimationError:
        return Support(fallback='bundled_model_invalid')
    except OSError:
        return Support(fallback='unreadable')
    pins = read_index(DEFAULT_ROOT)
    if source is None and not pins:
        return Support(fallback='not_installed')
    db = DATABASE_SNAPSHOT.get()
    if not (db and db.facts and getattr(db, 'path', '')
            and isinstance(db.version, str) and re.fullmatch(r'[1-9][0-9]{11}', db.version)
            and isinstance(db.sha256, str) and re.fullmatch(r'[0-9a-f]{64}', db.sha256)):
        return Support(fallback='database')
    def recover(remaining):
        # A concurrent successful update always wins. A read-only installation
        # can still use the verified fallback for the whole batch.
        if pins and pins != remaining:
            try:
                publish(DEFAULT_ROOT, pins, remaining)
            except (OSError, ValueError):
                pass

    for index, pin in enumerate(pins or ()):
        try:
            pair = ModelPair(pin.folder(DEFAULT_ROOT), snapshot=db, pin=pin)
        except (OSError, ValueError):
            continue
        if DATABASE_SNAPSHOT.get() is not db:
            return Support(fallback='database')
        if not pair.problem and pair.catalog.version == db.version:
            recover(pins[index:])
            return Support(models=pair, database=db, model_source='updated',
                           revision=pin.revision, recovered=bool(index))
        if pair.problem == 'model_timeout':
            # The abandoned native worker may still be running.
            return Support(fallback='timeout')
    if source is None:
        return Support(fallback='not_installed')
    models = ModelPair(folder, snapshot=db)
    if models.problem:
        if source == 'bundled' and models.problem in ('model_files_missing', 'model_files_unreadable',
                                                      'model_unverified', 'invalid_bundle_path'):
            return Support(fallback='bundled_model_invalid')
        if models.problem in ('catalog_database_mismatch', 'catalog_incompatible', 'catalog_unavailable',
                              'database_version_mismatch'):
            return Support(fallback='database')
        return Support(fallback={'model_files_missing': 'not_installed',
                                 'model_files_unreadable': 'unreadable',
                                 'model_timeout': 'timeout'}.get(models.problem, 'runtime'))
    if models.catalog.version != db.version or DATABASE_SNAPSHOT.get() is not db:
        return Support(fallback='database')
    recover(())
    return Support(models=models, database=db, model_source=source, recovered=pins != ())


def support(batch):
    """Initialize at most once per batch, even across opening rerolls."""
    if getattr(batch, '_battle_support', None) is None:
        cfg = batch.settings
        if not valid_difficulty(getattr(cfg, 'difficulty', None)) or getattr(batch.port, 'game', None) is None:
            return Support(fallback='unsupported')
        if getattr(getattr(cfg, 'strategy', None), 'use_battle_model', True) is not True:
            batch._battle_support = Support(fallback='disabled')
        else:
            batch.checkpoint()
            try:
                batch._battle_support = _load()
            except (ImportError, OSError, ValueError, RuntimeError):
                batch._battle_support = Support(fallback='runtime')
            batch.checkpoint()
        status = batch._battle_support
        if status.models:
            version = getattr(status.database, 'version', '')
            source = {'bundled': '内置', 'updated': f'更新版 {status.revision[:8]} '}.get(status.model_source, '本地')
            if status.recovered:
                batch.emit_log('更新版战斗模型未通过校验，本批已回退到可用版本。')
            notice = '模型主要按难度 5 训练，当前难度的排序仅供参考。' if cfg.difficulty < 5 else ''
            batch.emit_log(f'已核验{source}战斗模型和国服角色库 {version}。难度 {cfg.difficulty} 的 EX 和 Boss '
                           f'逐场核对后选队。{notice}')
        else:
            batch.emit_log(f'战斗选队 · {_REASONS[status.fallback]}，本批使用原规则。')
    return batch._battle_support


def _controller(tasker):
    # Native taskers may expose a different borrowed wrapper around the same controller.
    controller = tasker.controller
    handle = getattr(controller, '_handle', None)
    if handle is None:
        return 'object', id(controller)
    identity = getattr(handle, 'value', handle)
    if type(identity) is not int or identity <= 0:
        raise BatchStopped('game_session_unknown')
    return 'handle', identity


def _counts(actions, route, node):
    # map_assets falls back to the known roster when the HUD is unreadable.
    # Require both original counters and a verified wallet for inference.
    observed = getattr(actions, 'score_observation', None)
    if (not observed or observed[0] != (route.enter_id, node.block_id)
            or not {'units', 'relics'}.issubset(observed[1])):
        return None
    state = map_assets(actions, route, node)
    high = getattr(getattr(actions.batch, 'score', None), 'high_water', {})
    values = tuple(state.get(k) for k in ('units', 'relics', 'gold'))
    if (state.get('inventory_verified') is True and state.get('gold_verified') is True
            and not state.get('conflict') and all(type(n) is int for n in values)
            and 5 <= values[0] <= 64 and 1 <= values[1] <= 32 and 0 <= values[2] <= 9_999_999
            and values[0] >= high.get('units', 0) and values[1] >= high.get('relics', 0)):
        return values
    return None


def _roles(actions):
    roster = tuple(actions.owned)
    if (actions.role_pending or len(set(roster)) != len(roster)
            or not all(type(uid) is str and re.fullmatch('[1-9][0-9]{3}', uid) for uid in roster)):
        return ()
    return roster


class BattlePlanner:
    """One instance for one accepted opening. No mutable state shared across runs."""
    def __init__(self, actions, status):
        self.actions = actions
        self.status = status
        self.models = status.models
        self.known_relics = frozenset()
        self.losses = {}
        self.used_revive = False
        self.reset()

    def reset(self):
        self.node = self.enemy = self.inventory = self.selector = None
        self.fallback = self.status.fallback or 'unsupported'
        self.summary = {}

    def _check(self, *, at_map=False):
        a = self.actions
        b = a.batch
        runner = self.runner
        game = b.port.game
        position = self.index + (not at_map)
        if (b.game_session(self.route) is not self.handle or self.handle.route is not self.route
                or not valid_area(self.handle.difficulty, self.node.area)
                or type(b.settings.difficulty) is not int or self.handle.difficulty != b.settings.difficulty
                or not b.settings.strategy.use_battle_model or b.settings is not self.settings
                or game.runner is not runner or runner.actions is not a or runner.route is not self.route
                or runner.started is not True or runner.cursor.pending is not None
                or runner.cursor.index != position
                or runner.confirmed_nodes != [n.block_id for n in self.route.nodes[:position + 1]]
                or runner.cursor.clear_observed or runner.cursor.final_boss_won
                or at_map and self.base.block_type != 1 and not runner.cursor.node_finished
                or not at_map and runner.cursor.node_finished
                or a.enter_id != self.route.enter_id or game.tasker is not a.tasker or game.stamp != a.stamp
                or self.controller != _controller(a.tasker) or DATABASE_SNAPSHOT.get() is not self.status.database
                or self.pause != getattr(b.stopped, 'paused_seconds', 0.)):
            raise BatchStopped('battle_model_context_changed')

    def _relics_valid(self, relics):
        a = self.actions
        if (type(relics) not in (list, tuple) or len(relics) != self.counts[1]
                or any(type(i) is not int or i not in self.models.catalog.rows['relics'] for i in relics)
                or len(set(relics)) != len(relics)
                or not set(a.owned_relic_ids).issubset(relics)
                or not self.known_relics.issubset(relics)):
            return False
        marks = self.models.mark_stacks_for_relics(list(relics))
        return marks == [a.stacks.get(k) for k in _MARKS] and not a.stack_conflicts

    def before_move(self, runner, route, current, target):
        """Return True if the viewport might have moved and needs a new location."""
        self.reset()
        if self.models is None or route.source != 'protocol' or target.block_type not in (3, 8):
            return False
        from .battle_enemy import unsupported_reason
        if unsupported_reason(target, self.models, self.actions.batch.settings.difficulty):
            return False
        a = self.actions
        b = a.batch
        self.handle = b.game_session(route)
        self.runner, self.settings = runner, b.settings
        self.route, self.index = route, runner.cursor.index
        self.node, self.base = target, current
        self.pause = getattr(b.stopped, 'paused_seconds', 0.)
        self.controller = _controller(a.tasker)
        self.started = monotonic()

        def check_owner():
            self._check(at_map=True)
            if (self.base is not route.nodes[self.index] or self.node is not route.nodes[self.index + 1]
                    or self.node.area != self.base.area or self.node.block_id not in self.base.next_ids):
                raise BatchStopped('battle_model_context_changed')

        check_owner()
        self.fallback = 'inventory'
        self.counts = _counts(a, route, current)
        self.roster = _roles(a)
        if (not self.counts or self.counts[0] != len(self.roster) or a.stack_conflicts
                or any(int(uid)*100+1 not in self.models.catalog.rows['units'] for uid in self.roster)):
            return False
        if (target.block_type == 8 and self.settings.strategy.boss_mode == 'multi'
                and len(self.roster) < 15):
            self.fallback = 'unsupported'
            return False
        # Only monotone acquisitions can extend the previous fully observed
        # inventory. Absolute HUD counts and the five mark totals must still agree.
        relics = tuple(sorted(self.known_relics.union(a.owned_relic_ids)))
        visited = not self._relics_valid(relics)
        if visited:
            from .battle_relics import can_scan_guild
            if not can_scan_guild(self.models, self.handle.guild_id):
                return False
            from .battle_inventory import read_relics

            def inventory_guard(operation, fields):
                check_owner()
                if (operation not in ('model_relic_open', 'model_relic_scroll', 'model_relic_close')
                        or fields.get('enter_id') != route.enter_id or fields.get('block_id') != current.block_id
                        or fields.get('area') != current.area or fields.get('relic_count') != self.counts[1]):
                    raise BatchStopped('battle_model_context_changed')

            with self._before_intent(inventory_guard):
                relics = read_relics(a, route, current, self.models,
                                     expected_count=self.counts[1], check_owner=check_owner)
            check_owner()
            if not relics or not self._relics_valid(relics):
                return True
        self.known_relics = frozenset(relics)
        self.inventory = tuple(sorted(relics))
        self.fallback = 'enemy'
        return visited

    def observe(self, scene, node, *, detail=None):
        if self.inventory is None or node is not self.node:
            return
        from .battle_enemy import capture_enemy
        self._check()
        self.enemy = None
        if scene.kind != ('ex_challenge' if node.block_type == 3 else 'boss_challenge'):
            return
        a = self.actions
        result = capture_enemy(a.tasker, a.stamp, a.batch, self.route, node, scene, self.models,
                               timings=a.batch.timings, detail=detail)
        self._check()
        if result.get('observed_enemy') and result.get('quest_id'):
            self.enemy = result
            self.retry = a.retry_numbers.get(node.block_id, 0)
            self.observed_at = monotonic()

    def _current(self):
        self._check()
        a, node = self.actions, self.node
        if (self.selector is not getattr(a.team, 'selector', None)
                or getattr(a, 'battle_planner', None) is not self
                or self.retry != a.retry_numbers.get(node.block_id, 0)
                or self.roster != _roles(a) or self.counts != _counts(a, self.route, self.base)
                or not self._relics_valid(self.inventory)
                or not 0 <= monotonic() - self.selection_start <= 300):
            raise BatchStopped('battle_model_context_changed')
        data = dict(db_version=self.models.catalog.version, area=node.area, difficulty=self.handle.difficulty,
                    owned_unit_ids=sorted(int(uid)*100+1 for uid in self.roster),
                    quest_id=self.enemy['quest_id'], alpha_rupee=self.counts[2],
                    relic_ids=list(self.inventory), mark_stacks=[a.stacks[k] for k in _MARKS],
                    revive_available=50002 in self.inventory and not self.used_revive)
        return dict(verified=True, enter_id=self.route.enter_id, block_id=node.block_id, context=data,
                    observed_enemy=self.enemy['observed_enemy'], effective_ids=tuple(a.effective_ids),
                    roster=self.roster, retry_number=self.retry,
                    failed_teams=tuple(a.failed_teams.get(node.block_id, ())),
                    prior_losses=tuple(self.losses.get(node.block_id, ())))

    def bind(self, route, node, kind):
        self.summary = {}
        self.selector = None
        if kind not in ('EX', 'BOSS') or node is not self.node or self.enemy is None:
            return None
        if route is not self.route:
            raise BatchStopped('battle_model_context_changed')
        self._check()
        self.selection_start = monotonic()
        if self.retry != self.actions.retry_numbers.get(node.block_id, 0):
            self.fallback = 'enemy'
            return None
        # The enemy must be freshly confirmed for this attempt. The inventory
        # remains valid across confirmed losses only within the same node.
        if (not 0 <= self.selection_start - self.observed_at <= 120
                or not 0 <= self.selection_start - self.started <= (300 if self.retry else 120)):
            self.fallback = 'timeout'
            return None
        from .battle_selection import BattleSelector
        self.selector = BattleSelector(self.models, self._current)
        return self.selector

    @contextmanager
    def _before_intent(self, guard):
        """A pause inside defer() must not create a journal entry for a stale plan."""
        batch = self.actions.batch
        if getattr(batch, '_battle_guard', None) is not None:
            raise BatchStopped('battle_model_context_changed')
        batch._battle_guard = guard
        try:
            yield
        finally:
            batch._battle_guard = None

    @contextmanager
    def guarded(self):
        """Guard all dependent edits and start, never a pending receipt."""
        selector = self.selector
        if selector is None:
            yield
            return
        def guard(operation, fields):
            if self.selector is not selector:
                raise BatchStopped('battle_model_context_changed')
            selector.check_current()
            if selector.last.get('source') != 'model':
                return
            if (fields.get('enter_id', self.route.enter_id) != self.route.enter_id
                    or fields.get('block_id', self.node.block_id) != self.node.block_id
                    or operation == 'battle_start' and fields.get('team') != selector.last['teams'][0]):
                raise BatchStopped('battle_model_context_changed')

        with self._before_intent(guard):
            yield

    def prepared(self, node, receipt):
        if node.block_type not in (3, 8):
            return
        d = self.selector.last if self.selector is not None else {}
        info = dict(selection=d.get('source', 'rules'))
        elapsed = d.get('decision_ms')
        if type(elapsed) in (float, int) and math.isfinite(elapsed) and 0 <= elapsed <= 120000:
            info['decision_ms'] = round(elapsed)
        if info['selection'] == 'model':
            teams = receipt.get('teams') or [receipt.get('team')]
            if teams != d['teams']:
                raise BatchStopped('battle_model_context_changed')
            info.update(candidates=d['candidates'], identity=d['identity'])
            source = '战前画面匹配，协议无关卡编号' if d['identity'] == 'panels_only' else '协议与画面一致'
            detail = f"战斗模型选队，比较 {d['candidates']} 个候选，计算 {info['decision_ms']} 毫秒，{source}"
        else:
            reason = self.fallback
            if d:
                reason = {'model_timeout': 'timeout', 'model_busy': 'timeout'}.get(d.get('reason'), 'selection')
            # Keep the history category readable by existing clients. The live log
            # below retains the specific repair instructions for the bundled files.
            info['fallback'] = 'runtime' if reason == 'bundled_model_invalid' else reason
            detail = f'{_REASONS[reason]}，按原规则选队'
        self.summary = info
        self.actions.batch.emit_log(f'地块 {node.block_id} · {detail}。已读回编队，尚未开战。')

    def finish(self, node, result):
        if result.get('outcome') == 'revived':
            self.used_revive = True
        if self.node is node:
            self.enemy = self.selector = None
            if self.inventory:
                self.fallback = 'enemy'
