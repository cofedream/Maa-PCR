"""One pending formation per run. Workers only receive detached combat inputs."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event
from time import monotonic

from ..clan_calculator_runtime import CacheBusy
from .battle_boss import fill_reserves, search_trio
from .battle_search import Unavailable, extra_tanks
from .decision import Decision, DecisionPolicy


@dataclass(frozen=True)
class Match:
    scope: tuple
    context: dict
    kind: str
    guild: int
    enhancements: tuple | None
    mode: str
    requested: int
    rejected: frozenset
    effective: tuple = ()
    current: tuple = ()
    pool: tuple = ()
    shops: tuple = ()
    swap_seconds: float = 0.
    equip: bool = False
    retry: int = 0
    estimate: str = ''


def _rank(models, match):
    ctx = match.context
    if match.requested == 3 and len(ctx['owned_unit_ids']) >= 15:
        groups, details = search_trio(models, ctx, match.rejected, monotonic()+12)
        return tuple(details.get('alternatives', (tuple(groups),))), details
    winner, details = models.search(ctx, match.rejected, match.effective,
                                    256 if match.kind == 'NORMAL' else 1024, monotonic()+3)
    options = list(details.get('finalists') or [winner])
    if match.requested == 3:
        groups, tested = fill_reserves(models, ctx, options[:3], match.rejected, monotonic()+2)
        return groups, dict(details, portfolio_comparisons=tested)
    if match.current and match.current not in options and match.current not in match.rejected:
        # Three waves by three seeds fit three candidates in one server batch.
        options = options[:2] + [match.current]
    if match.estimate and len(match.pool) > 1 and len(options) > 1:
        # Only compare finalists across waves. The initial R3 search already
        # covered the full roster on the median wave.
        def compare():
            scores = {team: [] for team in options}
            for qid in match.pool:
                views = models.evaluate_batch(dict(ctx, quest_id=qid), options)
                for team, a, b in zip(options, *views, strict=True):
                    scores[team].append((min(a['p_win'], b['p_win']),
                                         min(a['win_remaining_seconds'], b['win_remaining_seconds'])))
            floor = max(min(p for p, _ in rows) for rows in scores.values()) - .02
            return max(options, key=lambda t: (
                min(p for p, _ in scores[t]) >= floor,
                -extra_tanks(t, models.catalog.rows['units']),
                min(p for p, _ in scores[t]), sum(s for _, s in scores[t])))
        try:
            best = models.run_bounded(compare, monotonic() + .3)
        except Unavailable:
            pass  # Keep the median-wave R3 result.
        else:
            options.remove(best)
            options.insert(0, best)
    return tuple((group,) for group in options), details


def _purchases(match, coins):
    """Only the change in the projected basket matters, never unspent coins."""
    from .shop_budget import plan
    stops, percent, minimum = match.shops
    first = stops[0]
    income = first.income + match.context['alpha_rupee'] + int(coins)
    return plan((first._replace(income=income),) + stops[1:], percent, minimum=minimum)[0]


def ordinary_pool(models, area):
    """Hidden normal enemy. Sample the middle of each HP tercile in this area."""
    rows = sorted((q['wave_total_hp'], qid) for qid, q in models.catalog.rows['quests'].items()
                  if q['area'] == area and q['quest_type'] == 1 and q.get('wave_total_hp'))
    if len(rows) < 3:
        return ()
    return tuple(rows[len(rows)*i//6][1] for i in (1, 3, 5))


def _normal_baseline(models, match, groups):
    from .score_economy import battle_payout
    if groups[0] == match.current or match.current in match.rejected:
        return groups

    def evaluate():
        estimates = [[], []]
        for qid in match.pool or (match.context['quest_id'],):
            pair = models.evaluate_batch(dict(match.context, quest_id=qid), (groups[0], match.current))
            for bucket, a, b in zip(estimates, *pair, strict=True):
                bucket.append((min(a['p_win'], b['p_win']), min(a['win_remaining_seconds'], b['win_remaining_seconds'])))
        return [(min(p for p, _ in values), sum(s for _, s in values)/len(values)) for values in estimates]

    (win, seconds), (old_win, old_seconds) = models.run_bounded(evaluate, monotonic()+.2)
    keep = (match.current,)
    units = models.catalog.rows['units']
    if extra_tanks(match.current, units) > extra_tanks(groups[0], units) and win >= old_win - .02:
        return groups
    if win < old_win:
        return keep
    if win - old_win >= .05:
        return groups
    if match.mode == 'fast':
        return groups if match.swap_seconds and seconds > old_seconds + match.swap_seconds else keep
    if match.mode == 'stable':
        return groups if win > old_win and seconds >= old_seconds else keep
    if not match.shops or match.enhancements is None:
        return keep
    def value(remaining):
        return _purchases(match, battle_payout(int(remaining), match.guild, match.enhancements))
    return groups if value(seconds) > value(old_seconds) else keep


def prefer(match, trials, units=None):
    best = max(row.wins for row in trials)
    if not best:
        return None
    legal = [row for row in trials if row.wins == best]
    if units:
        legal = [row for row in legal if not extra_tanks(row.team, units)] or legal
    rows = []
    for row in legal:
        value = _purchases(match, row.coins) if match.shops else row.coins
        # Real editing time never changes the in-game reward timer.
        delay = match.swap_seconds if match.current and row.team != match.current else 0
        seconds = 90 - row.remaining + (delay if match.mode == 'fast' else 0)
        rows.append(Decision(row, points=value, success=row.wins/row.samples, seconds=seconds,
                             fit=-row.deviation))
    chosen = DecisionPolicy.decide(match.mode, rows, 'win', 0)
    if match.kind == 'NORMAL' and (match.mode == 'smart_score' or
                                   match.mode == 'fast' and not match.swap_seconds):
        keep = next((r for r in rows if r.action.team == match.current), None)
        if keep and (not match.shops or match.mode == 'fast' or keep.points >= chosen.points):
            return keep.action
    return chosen.action


@dataclass
class _Task:
    match: Match
    ranking: object
    simulation: object
    cancelled: Event
    training: object

    def cancel(self):
        self.cancelled.set()
        self.ranking.cancel()
        if self.simulation:
            self.simulation.cancel()


class BattleWork:
    """One R3 worker and one optional server. A new request replaces a queued guess."""
    def __init__(self, calculator=None):
        self.cpu = ThreadPoolExecutor(max_workers=1, thread_name_prefix='labyrinth-r3')
        self.calculator = calculator
        self.current = self.server = self.warming = self.recruits = self.draining = None
        if calculator:
            self.server = ThreadPoolExecutor(max_workers=1, thread_name_prefix='labyrinth-calc')
            self.warming = self.server.submit(calculator.open)

    def prime(self, models):
        # Called once when the verified catalog is loaded. The single server
        # executor orders this after startup and before any real comparison.
        if self.server and (quest := models.catalog.rows['quests'].get(770110101)):
            self.draining = self.server.submit(self.calculator.probe, quest)

    def _compare(self, rank, quest, match, cancelled):
        self.warming.result()
        options, _ = rank.result()
        if cancelled.is_set():
            raise CancelledError
        teams = [row[0] for row in options]
        return self.calculator.compare(quest, match.context, teams, match.enhancements, match.guild, equip=match.equip)

    def discard(self):
        if self.current:
            self.current.cancel()
            if self.current.simulation and self.current.simulation.running():
                # A sent local request can still be loading assets. Do not let
                # a later encounter spend its entire deadline in that queue.
                self.draining = self.current.simulation
            self.current = None
        if self.recruits:
            self.recruits[1].cancel()
            self.recruits = None

    def prepare_recruits(self, profiles, forecast, link):
        from .recruitment import prepare_recruits
        self.discard()
        self.recruits = forecast, self.cpu.submit(prepare_recruits, profiles, forecast, link)

    def recruit_gains(self, forecast):
        if self.recruits and self.recruits[0] == forecast:
            job = self.recruits[1]
            if job.done() and not job.cancelled() and job.exception() is None:
                return job.result()
        return {}

    def prepare(self, models, match):
        training = getattr(self.calculator, 'training', None)
        if self.current and self.current.match == match and self.current.training is training:
            return self.current
        self.discard()
        cancelled = Event()
        rank = self.cpu.submit(_rank, models, match)
        simulation = None
        if self.calculator and match.enhancements is not None and not match.estimate:
            quests = models.catalog.rows['quests']
            quest = tuple(quests[q] for q in match.pool) if match.pool else quests[match.context['quest_id']]
            simulation = self.server.submit(self._compare, rank, quest, match, cancelled)
        self.current = _Task(match, rank, simulation, cancelled, training)
        return self.current

    def decide(self, models, match):
        start = monotonic()
        previous = self.current
        task = self.prepare(models, match)
        ready = previous is task and task.ranking.done()
        deadline = start + {'NORMAL': 1, 'EX': 3, 'BOSS': 8}[match.kind] - .05
        try:
            options, details = task.ranking.result(timeout=max(0., deadline-monotonic()))
        except (TimeoutError, CancelledError):
            self.discard()
            raise Unavailable('model_timeout') from None
        groups = options[0]
        report = dict(details, precomputed=ready, simulation='unavailable')
        if match.estimate:
            report['simulation'] = 'partial'
        elif self.calculator and match.enhancements is None:
            report['simulation'] = 'enhancements'
        elif task.simulation is not None:
            report['precomputed'] = ready and task.simulation.done()
            report['simulated'] = len(options)
            try:
                if not self.warming.done():
                    report['simulation'] = 'warming'
                elif self.draining and not self.draining.done():
                    report['simulation'] = 'busy'
                else:
                    # Leave time for the direct R3 comparison against the
                    # current normal team when the simulator misses the cut.
                    reserve = .2 if match.kind == 'NORMAL' and match.current else 0.
                    trials = task.simulation.result(timeout=max(0., deadline-reserve-monotonic()))
                    choice = prefer(match, trials, models.catalog.rows['units'])
                    report['trials'] = sum(t.samples for t in trials)
                    if choice is None:
                        report['simulation'] = 'no_win'
                    else:
                        groups = next(row for row in options if row[0] == choice.team)
                        report.update(simulation='adopted', wins=choice.wins, samples=choice.samples,
                                      remaining=round(choice.remaining, 2), deviation=round(choice.deviation, 2),
                                      coins=round(choice.coins), gear=choice.gear)
            except CacheBusy:
                report['simulation'] = 'busy'
            except TimeoutError:
                report['simulation'] = 'timeout'
            except Exception:
                # R3 remains valid independently of the optional local process.
                report['simulation'] = 'failed'
        if (task is not self.current or task.cancelled.is_set()
                or task.training is not getattr(self.calculator, 'training', None)):
            raise Unavailable('context_changed')
        self.discard()
        if match.kind == 'NORMAL' and match.current and report.get('simulation') not in ('adopted', 'partial'):
            # Penalize an unnecessary edit. A change must improve either the
            # weaker prediction or the attainable basket at the next shop.
            try:
                groups = _normal_baseline(models, match, groups)
            except Unavailable:
                pass  # A comparison timeout does not invalidate the first ranking.
        return groups, report

    def close(self):
        self.discard()
        if self.calculator:
            self.calculator.cancel()
        self.cpu.shutdown(wait=True, cancel_futures=True)
        if self.server:
            self.server.shutdown(wait=True, cancel_futures=True)
            self.calculator.close()
