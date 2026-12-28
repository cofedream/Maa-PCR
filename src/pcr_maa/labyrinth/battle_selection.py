"""One verified decision per formation. No model worker owns an input action."""
from __future__ import annotations

from copy import deepcopy
import re
import time

from .batch import BatchStopped
from .battle_boss import search_trio
from .battle_difficulty import boss_matches, valid_area
from .battle_enemy import canonical_name as _name
from .battle_inference import CONTEXT_FIELDS
from .battle_search import _check_time, _require, _safe_error
from .encounters import EX, boss_quest_encounter
from .roles import strategy_value
from .teams import Plan


def _long(uid):
    _require(type(uid) is str and re.fullmatch('[1-9][0-9]{3}', uid), 'unknown_role')
    return int(uid) * 100 + 1


def _losses(teams, owned):
    _require(isinstance(teams, (tuple, list, set, frozenset)) and len(teams) <= 64, 'bad_defeat_history')
    excluded = set()
    for team in teams:
        _require(isinstance(team, (tuple, list)) and len(team) == 5, 'bad_defeat_history')
        ids = tuple(sorted(_long(x) for x in team))
        _require(len(set(ids)) == 5 and set(ids) <= owned, 'bad_defeat_history')
        excluded.add(ids)
    _require(len(excluded) == len(teams), 'bad_defeat_history')
    return frozenset(excluded)


def _enemy(catalog, ctx, probe, key, combat):
    _require(type(probe) is dict and probe.get('verified', True) is True
             and not probe.get('conflicts') and not probe.get('expired')
             and all(type(probe.get(k)) is int and probe[k] > 0
                     for k in ('enter_id', 'block_id', 'level', 'hp', 'hp_current'))
             and type(probe.get('name')) is str and bool(_name(probe['name']))
             and type(probe.get('source_sha256')) is str
             and re.fullmatch('[a-fA-F0-9]{64}', probe['source_sha256']), 'missing_enemy_evidence')
    _require((probe['enter_id'], probe['block_id']) == key, 'enemy_identity_mismatch')
    _require(probe['hp_current'] == probe['hp'], 'not_full_hp')
    area, qid = ctx['area'], ctx['quest_id']
    server = probe.get('server_quest_id')
    _require((server is None and not combat.boss) or type(server) is int and server == qid,
             'server_quest_mismatch')
    quest = catalog.rows['quests'].get(qid)
    _require(quest and quest['area'] == area, 'quest_context_mismatch')
    enemies = catalog.rows['enemies']
    guide = combat.encounter
    name = _name(probe['name'])
    if combat.boss:
        _require(boss_matches(quest, ctx['difficulty']) and quest['quest_id'] == qid
                 and guide == boss_quest_encounter(area, qid), 'boss_difficulty_mismatch')
        # A Boss wave may include additional targets. Only its designated leader can attest it.
        # D2 floor 3 uses D1 waves: its quest ID can even refer to an escort.
        target = enemies[quest['wave_group_id']]
    else:
        _require(guide in EX and name in {_name(n) for n in (guide.name, *guide.aliases)},
                 'enemy_mismatch')
        matches = [(ident, enemies[uid]) for ident, q in catalog.rows['quests'].items()
                   if q['quest_type'] == 2 and q['area'] == area for uid in q['enemy_ids']
                   if _name(enemies[uid]['name']) == name]
        _require(len(matches) == 1 and matches[0][0] == qid, 'ambiguous_or_different_quest')
        target = matches[0][1]
    _require(combat.targets == getattr(guide, 'targets', 1)
             and (_name(target['name']), target['level'], target['hp'])
             == (name, probe['level'], probe['hp']), 'enemy_stats_mismatch')
    return 'panels_only' if server is None else 'protocol_and_panels'


def _challenge(catalog, ctx, probe, key, combat, kind, estimate=''):
    """Validate a protocol wave or a hidden ordinary pool, never infer panel stats."""
    qid = ctx['quest_id']
    quest = catalog.rows['quests'].get(qid)
    _require(quest and quest['area'] == ctx['area'] and quest['quest_id'] == qid
             and (probe.get('enter_id'), probe.get('block_id')) == key, 'quest_context_mismatch')
    identity = probe.get('identity')
    server = probe.get('server_quest_id')
    if combat.boss:
        _require((identity, probe.get('challenge')) in (('protocol_wave', 'boss_challenge'),
                                                       ('protocol_retry', 'team'))
                 and server == qid and boss_matches(quest, ctx['difficulty'])
                 and combat.encounter == boss_quest_encounter(ctx['area'], qid), 'boss_difficulty_mismatch')
    elif identity == 'ex_pool':
        from .battle_enemy import ex_pool
        _require(estimate and kind == 'EX' and probe.get('challenge') == 'ex_challenge'
                 and qid in ex_pool(catalog.rows, ctx['area'], combat.encounter, combat.targets, server),
                 'enemy_mismatch')
    else:
        _require(kind == 'NORMAL' and probe.get('challenge') == 'normal_challenge'
                 and quest['quest_type'] == 1
                 and ((identity == 'normal_pool' and server is None)
                      or (identity == 'protocol_wave' and server == qid)), 'server_quest_mismatch')
    return identity


class BattleSelector:
    """The owner supplies a fresh snapshot reader, never a cached recommendation.

    Incomplete evidence or unavailable inference can decline before any edit.
    Once accepted, a formation remains bound through its final pre-intent check.
    """
    def __init__(self, models, read_current):
        self.work = self.match = None
        self.models = models
        self.read_current = read_current
        self.last = dict(source='rules', reason='not_prepared')
        self._attempted = False
        self._snapshot_at_selection = None
        self._chosen = ()
        self._prepared = False
        self._stopped = False

    def stop(self, reason):
        if not self._stopped:
            self.last.update(source='stopped', reason=reason)
            self._stopped = True
        raise BatchStopped('model_selection_stopped')

    def _snapshot(self):
        team, batch, key, combat = self._owner
        _require(team.selector is self and team.optimizer is self._optimizer and key in team.attempted,
                 'team_binding_changed')
        normal = self.work is not None and team.combat_kind == 'NORMAL'
        _require(team.combat_kind == ('BOSS' if combat.boss else 'NORMAL' if normal else 'EX'),
                 'unsupported_combat')
        settings = batch.settings
        _require(valid_area(settings.difficulty, key[1] // 10000), 'invalid_area_or_difficulty')
        mode = strategy_value(getattr(settings, 'strategy', None), 'boss_mode', 'multi')
        _require(not self.models.problem, self.models.problem)
        live = self.read_current()
        _require(type(live) is dict and live.get('verified') is True
                 and not live.get('conflicts') and not live.get('expired'), 'unverified_observation')
        _require(type(live.get('enter_id')) is int and type(live.get('block_id')) is int
                 and (live['enter_id'], live['block_id']) == key, 'encounter_changed')
        ctx = live.get('context')
        _require(type(ctx) is dict and ctx.keys() == CONTEXT_FIELDS, 'incomplete_context')
        _require(ctx['db_version'] == self.models.catalog.version, 'database_version_mismatch')
        _require(type(ctx['difficulty']) is int and ctx['difficulty'] == settings.difficulty
                 and type(ctx['area']) is int and ctx['area'] == key[1] // 10000
                 and type(ctx['quest_id']) is int, 'quest_context_mismatch')
        _require(type(ctx['alpha_rupee']) is int and 0 <= ctx['alpha_rupee'] < 2**31
                 and type(ctx['revive_available']) is bool, 'incomplete_inventory')
        for field, minimum, maximum in (('owned_unit_ids', 5, 64), ('relic_ids', 0, 32), ('mark_stacks', 5, 5)):
            values = ctx[field]
            _require(type(values) is list and minimum <= len(values) <= maximum
                     and all(type(x) is int for x in values), 'invalid:' + field)
        defense = ctx['mark_stacks'][4]
        if self.work and live.get('estimate') and type(live.get('partial_defense')) is int:
            defense = live['partial_defense']
        _require(combat.defense == defense, 'defense_conflict')
        roster = team.roster
        owned = set(ctx['owned_unit_ids'])
        _require(len(owned) == len(ctx['owned_unit_ids']) == len(roster)
                 and {_long(u) for u in roster} == owned and owned <= self.models.catalog.rows['units'].keys()
                 and all(u in self._optimizer.profiles and self._optimizer.profiles[u].position is not None
                         for u in roster) and tuple(live.get('roster', roster)) == roster, 'roster_changed')
        effective = combat.effective_ids
        _require(len(set(effective)) == len(effective) and set(effective) <= set(roster)
                 and tuple(live.get('effective_ids', effective)) == effective, 'effective_scan_conflict')
        probe = live.get('observed_enemy')
        if self.work and type(probe) is dict and probe.get('identity'):
            identity = _challenge(self.models.catalog, ctx, probe, key, combat, team.combat_kind, live.get('estimate'))
        else:
            _require(not normal, 'missing_enemy_evidence')
            identity = _enemy(self.models.catalog, ctx, probe, key, combat)
        failed = _losses(team.failed_teams, owned)
        prior = _losses(live.get('prior_losses', ()), owned)
        if identity == 'protocol_retry':
            _require(prior and combat.boss, 'missing_defeat')
        retry, last = team.retry_number, team.last_failed_team
        _require(type(retry) is int and 0 <= retry <= 10 and retry <= len(failed) <= retry * self._requested
                 and (not retry and not last or retry and _losses([last], owned) <= failed),
                 'bad_defeat_history')
        if 'failed_teams' in live:
            _require(_losses(live['failed_teams'], owned) == failed, 'bad_defeat_history')
        _require(type(live.get('retry_number', retry)) is int and live.get('retry_number', retry) == retry,
                 'bad_retry_count')
        # Copy actual values before inference. A later update to the same mutable dict must be visible.
        binding = (identity, deepcopy(probe), roster, mode, retry, failed, prior,
                   tuple(last or ()), live.get('enhancements'), live.get('estimate'), live.get('partial_defense'))
        return deepcopy(ctx), failed | prior, binding

    def select(self, team, batch, enter_id, block_id, combat, *, requested=1, hold_current=False):
        if self._attempted:
            self.stop('replan_after_selection')
        self._attempted = True
        self._owner = team, batch, (enter_id, block_id), combat
        self._optimizer = team.optimizer
        self._requested = requested
        start = time.monotonic()
        try:
            _require((hold_current is False or self.work and team.combat_kind == 'NORMAL')
                     and type(requested) is int
                     and requested in ((1, 3) if combat.boss else (1,)), 'unsupported_combat')
            self._snapshot_at_selection = self._snapshot()
            ctx, excluded, binding = self._snapshot_at_selection
            deadline = start + (12 if requested == 3 or self.work and combat.boss else 4 if self.work else 3)
            if self.work:
                effective = tuple(_long(u) for u in combat.effective_ids)
                held = (tuple(sorted(_long(u) for u in team.observed_start))
                        if hold_current and not team.retry_number else ())
                match = self.match(ctx, requested, excluded, effective, held)
                self.active_match = match
                groups, details = self.work.decide(self.models, match)
            elif requested == 3:
                groups, details = search_trio(self.models, ctx, excluded, deadline)
            else:
                effective = tuple(_long(u) for u in combat.effective_ids)
                winner, details = self.models.search(ctx, excluded, effective, 1024, deadline)
                groups = [winner]
            members = [u for group in groups for u in group]
            size = min(5 * requested, len(ctx['owned_unit_ids'])) if self.work else 5 * requested
            sizes = [min(5, size-i) for i in range(0, size, 5)]
            _require([len(group) for group in groups] == sizes
                     and all(type(u) is int for u in members)
                     and len(set(members)) == size and set(members) <= set(ctx['owned_unit_ids'])
                     and all(tuple(sorted(group)) not in excluded for group in groups), 'invalid_winner')
            chosen = tuple(tuple(sorted(str(u // 100) for u in group)) for group in groups)
            if combat.boss and not self.work:
                # The legacy adapter lacks the run's R3/fine comparison. Its
                # vanguard heuristic must not veto or reorder a ranked lead.
                eligible = [group for group in chosen if self._optimizer.eligible(
                    [self._optimizer.profiles[u] for u in group], combat)]
                _require(eligible, 'first_frontline_unqualified')
                chosen = (eligible[0], *(group for group in chosen if group != eligible[0]))
            evaluations = tuple(self._optimizer.score(group, combat) for group in chosen)
            _require(all(tuple(sorted(e.members)) == group for e, group in zip(evaluations, chosen)),
                     'invalid_rule_evaluation')
            plan = Plan(evaluations, 1, 'model_with_supplements' if requested == 3 else 'model')
            decision = dict(source='model', reason='dual_catalog_ranking', identity=binding[0],
                            quest_id=ctx['quest_id'], retry_number=team.retry_number, estimated_only=True,
                            teams=[list(t) for t in chosen], candidates=details['candidates'], excluded=len(excluded))
            if self.work:
                for field in ('simulation', 'precomputed', 'simulated', 'trials', 'wins', 'samples',
                              'remaining', 'deviation', 'coins', 'gear'):
                    if field in details:
                        decision[field] = details[field]
            if requested == 3:
                decision['portfolio_comparisons'] = details['portfolio_comparisons']
            _check_time(deadline)
        except BatchStopped:
            self._stopped = True
            self.last.update(source='stopped', reason='owner_stopped')
            raise
        except Exception as exc:
            # A worker timeout can overlap a pause, owner handoff or loss update.
            # Do not start a rules edit using the old roster in that case.
            if self._snapshot_at_selection is not None:
                self._check_snapshot()
            self.last = dict(source='rules', reason=_safe_error(exc))
            return None
        finally:
            self.last['decision_ms'] = round((time.monotonic() - start) * 1000, 2)
        self._chosen = chosen
        self.last.update(decision)
        self.check_current()
        return plan

    def _check_snapshot(self):
        try:
            _require(self._snapshot() == self._snapshot_at_selection, 'context_changed')
            if self._prepared:
                team, _, key, combat = self._owner
                expected = [list(t) for t in self._chosen]
                _require(team.prepared.get(key) == expected[0]
                         and team.pages.get(key) == ('boss' if combat.boss else 'battle'),
                         'prepared_team_changed')
                if combat.boss:
                    _require(team.boss_teams.get(key) == expected
                             and team.boss_all_teams.get(key) == expected + [[]] * (3 - len(expected)),
                             'prepared_teams_changed')
        except BatchStopped:
            self._stopped = True
            self.last.update(source='stopped', reason='owner_stopped')
            raise
        except Exception as exc:
            self.stop(_safe_error(exc))

    def check_current(self):
        """Revalidate on the controller owner thread, including immediately before a new intent."""
        if self._stopped:
            raise BatchStopped('model_selection_stopped')
        if self._chosen:
            self._check_snapshot()

    def check_target(self, batch, enter_id, block_id, desired, *, tab=None, release=None, observed=None):
        if not self._chosen:
            return
        self.check_current()
        _, owner, key, combat = self._owner
        if batch is not owner or key != (enter_id, block_id):
            self.stop('team_binding_changed')
        if combat.boss:
            if type(tab) is not int or tab not in (1, 2, 3):
                self.stop('unexpected_tab')
            target = self._chosen[tab - 1] if tab <= len(self._chosen) else ()
        else:
            if tab is not None:
                self.stop('unexpected_tab')
            target = self._chosen[0]
        if release is not None:
            target = tuple(sorted(set(target).intersection(release)))
        if tuple(desired) != target:
            self.stop('edit_target_changed')
        if observed is not None:
            members = observed.get('members', ())
            if (observed.get('boss_tab') != tab or observed.get('selected') != list(target)
                    or len(members) != len(target) or any(c.get('trusted') is not True for c in members)
                    or {c.get('character_id') for c in members} != set(target)):
                self.stop('model_readback_changed')

    def confirm(self):
        self._prepared = True
        self.check_current()

    def check_tab(self, observation, index, desired):
        if self._chosen:
            _, batch, key, _ = self._owner
            self.check_target(batch, *key, desired, tab=index, observed=observation)

    def check_start(self, batch, enter_id, block_id, desired, params=None):
        if not self._chosen:
            return
        if not self._prepared:
            self.stop('team_not_prepared')
        team, _, _, combat = self._owner
        self.check_target(batch, enter_id, block_id, desired, tab=1 if combat.boss else None)
        if params is not None:
            slots = [list(t) for t in self._chosen]
            if combat.boss:
                slots += [[]] * (3 - len(slots))
            if (params.get('mode') != 'start' or params.get('roster') != list(team.roster)
                    or params.get('page') != ('boss' if combat.boss else 'battle')
                    or params.get('expected_teams') != (slots if combat.boss else None)
                    or params.get('expected_selected') != slots[-1]
                    or params.get('expected_size') != len(slots[-1])):
                self.stop('model_start_changed')
