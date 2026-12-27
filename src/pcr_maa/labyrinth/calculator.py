"""Run one account's optional labyrinth estimator. No controller or game login."""
from contextlib import ExitStack
from dataclasses import dataclass
import json
import statistics
from threading import Event
import time

from .. import clan_calculator_runtime as runtime
from .calculator_inputs import Inputs
from .calculator_setup import cache_dir
from .score_economy import battle_payout

# Explicit, separate requests avoid depending on repeat aggregation. Every
# candidate gets the same trials and the engine echoes each seed.
SEEDS = (661, 947, 1277)


@dataclass(frozen=True)
class Trial:
    team: tuple
    wins: int
    samples: int
    remaining: float
    deviation: float
    coins: float
    gear: int = 0


def summarize(quest, requests, replies, guild):
    if not requests:
        raise ValueError('calculator_invalid_result')
    results, gear = {}, {}
    for request, reply in zip(requests, replies, strict=True):
        team = tuple(unit['unitId'] for unit in request['PlayerList'])
        frames, outcome = reply.get('BattleFrames'), reply.get('Result')
        limit = request['BattleTime']
        # The engine appends the difficulty effect from labyrinth_difficulty_enemy_data.
        enemies = [*request['GuildEnemyList'], 770900001 + 100 * request['LabyrinthDifficulty']]
        # CN labyrinth_enemy_parameter 299900 is an optional relic-effect
        # carrier. It is separate from the required difficulty actor 299800.
        observed = [e['enemyid'] for e in reply.get('EnemyList') or ()]
        if 770999901 in observed:
            observed.remove(770999901)
        if (reply.get('Success') is not True or reply.get('CurrentSeed') != request['Settings']['RandomSeed']
                or type(outcome) is not int or outcome not in (0, 1, 2)
                or type(frames) is not int or not 0 < frames <= limit * 60
                or sorted(u['unitId'] for u in reply.get('PlayerList') or ()) != sorted(team)
                or sorted(observed) != sorted(enemies)):
            raise ValueError('calculator_invalid_result')
        gear[team] = sum(bool(e) for player in request['PlayerList'] for e in player.get('exEquip', ()))
        results.setdefault(team, []).append((outcome, max(0, limit - frames / 60)))
    reference = requests[0]
    final = quest['quest_type'] == 3 and quest['area'] == (3 if reference['LabyrinthDifficulty'] == 1 else 5)
    bonus = {1: 0, 2: 300, 3: 2300}[quest['quest_type']]
    rows = []
    for team, samples in results.items():
        times = [t for outcome, t in samples if outcome == 0]
        coins = 0 if final else sum(battle_payout(int(t), guild, reference['LabyrinthEnhancedNodeIds'],
                                                  fixed=bonus) for t in times)
        rows.append(Trial(team, len(times), len(samples), statistics.mean(times) if times else 0.,
                          statistics.pstdev(times) if times else 0., coins/len(samples), gear[team]))
    return rows


class Calculator:
    """The worker owns server state. The owner thread may only request cancellation."""
    def __init__(self, root, executable, database, training):
        self.cache = cache_dir(root)
        self.executable = executable
        self.database = database
        self.training = training
        self.stack = ExitStack()
        self.stopped = Event()
        self.process = self.port = self.inputs = None

    def open(self):
        try:
            self._open()
        except Exception:
            self.close()
            raise

    def _open(self):
        self.cache.mkdir(parents=True, exist_ok=True)
        try:
            self.stack.enter_context(runtime._quota_lock(self.cache / '.maa-simulation.lock'))
        except (PermissionError, BlockingIOError) as exc:
            raise runtime.CacheBusy('计算器缓存正在使用。') from exc
        self.inputs = Inputs(self.database, self.training)
        settings = runtime._version_settings(self.database.version)
        deadline = time.monotonic() + 420
        self.process, ready = self.stack.enter_context(runtime.server_process(
            self.cache, self.executable, settings, deadline))
        if self.stopped.is_set():
            raise runtime.CalculatorError('已停止精算。')
        self.port = runtime._await_port(self.process, ready, deadline)

    def probe(self, quest, *, timeout=15, seeds=SEEDS[:1]):
        # Fixed setup sample. No result is associated with a played match.
        team = (109101, 117101, 101101, 106801, 100201)
        ctx = dict(db_version=self.database.version, area=1, difficulty=5, owned_unit_ids=list(team),
                   quest_id=quest['quest_id'], alpha_rupee=5000, relic_ids=[40005, 11001, 21001])
        return self.compare(quest, ctx, [team], (11, 21, 31, 41), 5, timeout=timeout, seeds=seeds)

    def compare(self, quest, context, teams, enhancements, guild, *, timeout=15, seeds=SEEDS, equip=False):
        if not self.port or self.stopped.is_set() or self.process.poll() is not None:
            raise runtime.CalculatorError('计算器尚未启动。')
        waves = quest if isinstance(quest, tuple) else (quest,)
        if (not waves or not teams or not seeds or len(set(seeds)) != len(seeds)
                or len(waves) * len(teams) * len(seeds) > runtime.MAX_BATCH):
            raise ValueError('invalid_batch_size')
        training = self.training
        if training is None:
            raise ValueError('training_unavailable')
        if self.inputs.training is not training:
            self.inputs = Inputs(self.database, training)
        # The official server schedules a mixed batch across its own workers.
        # Pooling is only for unknown normal enemies in the current area.
        if len(waves) > 1 and (any(w['quest_type'] != 1 for w in waves)
                               or context['quest_id'] not in {w['quest_id'] for w in waves}):
            raise ValueError('quest_context_mismatch')
        requests = []
        for wave in waves:
            ctx = dict(context, quest_id=wave['quest_id']) if len(waves) > 1 else context
            requests.extend(self.inputs.battle(wave, ctx, team, enhancements, seed, equip=equip)
                            for team in teams for seed in seeds)
        payload = json.dumps(requests, separators=(',', ':'), allow_nan=False).encode()
        if len(payload) > runtime._REQUEST_LIMIT:
            raise ValueError('simulation_too_large')
        replies = runtime._post(self.port, payload, len(requests), timeout)
        return summarize(waves[0], requests, replies, guild)

    def cancel(self):
        self.stopped.set()
        if self.process is not None and self.process.poll() is None:
            self.process.kill()

    def close(self):
        self.cancel()
        self.stack.close()
        self.inputs = self.training = self.port = None
