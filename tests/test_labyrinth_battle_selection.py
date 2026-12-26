"""Synthetic live evidence for the real selector; no model files, account or device."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.battle_search import Unavailable
from pcr_maa.labyrinth.battle_selection import BattleSelector
from pcr_maa.labyrinth.encounters import BY_ID, boss_quest_encounter
from pcr_maa.labyrinth.roles import Context
from pcr_maa.labyrinth.team_execution import MaaTeam
from test_labyrinth_battle_difficulty import boss_example
from test_labyrinth_team_unfindable113 import Batch, Characters, Optimizer


def formation(*, boss=False, single=False, size=16, area=5, retry=0, difficulty=5):
    roster = tuple(str(i) for i in range(1001, 1001 + size))
    long = [int(uid) * 100 + 1 for uid in roster]
    qid = 770020401 + area * 100000
    quest = boss_example(difficulty, area) if boss else dict(
        quest_type=2, area=area, quest_id=qid, enemy_ids=[qid], is_difficulty5_boss=False, bucket='other_ex')
    qid = quest['quest_id']
    key = 7, area * 10000 + ((801 if area == 5 else 701) if boss else 401)
    enemy = dict(name=('奇美拉' if area == 5 else '冰霜魔狼') if boss else '反物质兽', level=400, hp=36000000)
    rows = dict(quests={qid: quest}, enemies={quest.get('wave_group_id', qid): enemy}, units={u: {} for u in long})
    ctx = dict(owned_unit_ids=long, db_version='test', quest_id=qid, difficulty=difficulty, area=area,
               alpha_rupee=900, relic_ids=[12001], mark_stacks=[1, 1, 2, 3, 4], revive_available=False)
    probe = dict(enemy, enter_id=key[0], block_id=key[1], source_sha256='1' * 64, hp_current=enemy['hp'],
                 server_quest_id=qid if boss else None)
    live = dict(enter_id=key[0], block_id=key[1], verified=True, context=ctx, roster=roster,
                observed_enemy=probe, effective_ids=roster[:1])
    guide = boss_quest_encounter(area, qid) if boss else BY_ID['antimatter_beast']
    combat = Context(boss=boss, encounter=guide, defense=4, targets=getattr(guide, 'targets', 1),
                     effective_ids=roster[:1])
    calls = []

    def search(context, excluded, effective, limit, deadline):
        calls.append((deepcopy(context), excluded, effective, limit))
        return tuple(long[-5:]), dict(candidates=1)

    models = NS(problem='', catalog=NS(version='test', rows=rows), search=search)
    selector = BattleSelector(models, lambda: live)
    chars = Characters(roster, boss=boss)
    rules = Optimizer(roster)
    rules.score = lambda group, c: NS(members=group)
    rules.eligible = lambda group, c: True
    losses = [roster[i:i + 5] for i in range(retry)]
    team = MaaTeam(NS(), lambda **kw: kw, roster, selector=selector, optimizer=rules,
                   combat_kind='BOSS' if boss else 'EX', characters=chars, retry_number=retry,
                   failed_teams=losses, last_failed_team=losses[-1] if losses else None)
    batch = Batch()
    batch.settings = NS(difficulty=difficulty, strategy=NS(boss_mode='single' if single else 'multi'))
    return NS(team=team, live=live, ctx=ctx, probe=probe, rules=rules, roster=roster, key=key, batch=batch,
              chars=chars, combat=combat, models=models, calls=calls, selector=selector, long=long, rows=rows)


def select(case, **kwargs):
    case.team.attempted.add(case.key)
    return case.selector.select(case.team, case.batch, *case.key, case.combat, **kwargs)


def test_retries_exclude_all_prior_teams_without_changing_the_retry_counter():
    case = formation(retry=2)
    case.live.update(retry_number=2, failed_teams=case.team.failed_teams,
                     prior_losses=[case.roster[3:8], case.roster[:5]])
    result = select(case)
    assert result.teams[0].members == case.roster[-5:]
    assert case.calls == [(case.ctx, {tuple(case.long[i:i+5]) for i in (0, 1, 3)}, (case.long[0],), 1024)]
    assert case.selector.last['source'] == 'model' and case.selector.last['identity'] == 'panels_only'
    assert case.selector.last['excluded'] == 3 and case.team.retry_number == 2
    assert 'p_win' not in case.selector.last
    case.selector.check_current()
    with pytest.raises(BatchStopped, match='model_selection_stopped'):
        select(case)
    assert len(case.calls) == 1


@pytest.mark.parametrize('change', [
    lambda c: c.live.update(verified=False), lambda c: c.live.update(verified=1),
    lambda c: c.live.update(conflicts=['missing']), lambda c: c.live.update(expired=True),
    lambda c: c.live.update(enter_id=9), lambda c: c.live.update(block_id=50402),
    lambda c: c.live.update(roster=c.roster[1:]), lambda c: c.live.update(effective_ids=()),
    lambda c: c.live.update(prior_losses=[c.roster[:4]]), lambda c: c.live.update(retry_number=True),
    lambda c: c.ctx.update(db_version='old'), lambda c: c.ctx.update(area=4),
    lambda c: c.ctx.update(difficulty=4), lambda c: c.ctx.update(quest_id=True),
    lambda c: c.ctx.update(mark_stacks=[0] * 5), lambda c: c.ctx.update(alpha_rupee=None),
    lambda c: c.ctx.update(owned_unit_ids=c.long[:-1]), lambda c: c.ctx.update(relic_ids=[1] * 33),
    lambda c: c.ctx.pop('revive_available'), lambda c: c.ctx.update(revive_available=0),
    lambda c: c.probe.update(name='岛鲸'), lambda c: c.probe.update(level=399),
    lambda c: c.probe.update(hp_current=100), lambda c: c.probe.update(source_sha256=''),
    lambda c: c.probe.update(server_quest_id=770420401), lambda c: c.probe.update(block_id=50402),
    lambda c: c.probe.update(hp=48000000, hp_current=48000000),
    lambda c: c.rows['quests'].update({7: c.rows['quests'][c.ctx['quest_id']]}),
    lambda c: c.rows['units'].pop(c.long[0]), lambda c: setattr(c.team, 'retry_number', 1),
    lambda c: setattr(c.models, 'problem', 'model_unavailable'),
    lambda c: setattr(c.team, 'combat_kind', 'NORMAL'), lambda c: setattr(c.batch.settings, 'difficulty', 4),
    lambda c: setattr(c, 'combat', replace(c.combat, encounter=None)),
    lambda c: setattr(c, 'combat', replace(c.combat, targets=2)),
])
def test_incomplete_or_inconsistent_evidence_never_reaches_inference(change):
    case = formation()
    change(case)
    assert select(case) is None
    assert not case.calls and not case.chars.inputs
    assert case.selector.last['source'] == 'rules' and case.selector.last['reason'] != 'not_prepared'


def test_double_check_queen_level_and_hp_even_if_the_name_is_exact():
    c = formation()
    c.combat = replace(c.combat, encounter=BY_ID['queen_bee'], targets=2)
    c.rows['enemies'][c.ctx['quest_id']].update(name='黄蜂女王', level=590, hp=48000000)
    c.probe.update(name='黄蜂女王', level=600, hp=52000000, hp_current=52000000)
    assert select(c) is None and c.selector.last['reason'] == 'enemy_stats_mismatch'
    assert not c.calls


def test_model_timeout_during_owner_change_cannot_authorize_a_fallback():
    c = formation()
    def timeout(*args):
        c.ctx['alpha_rupee'] -= 100
        raise Unavailable('model_timeout')
    c.models.search = timeout
    with pytest.raises(BatchStopped, match='model_selection_stopped'):
        select(c)
    assert c.selector.last['reason'] == 'context_changed'
    assert not c.rules.calls and not c.chars.inputs


@pytest.mark.parametrize('difficulty', range(1, 6))
def test_third_area_boss_must_match_the_leader_and_the_server_id(difficulty):
    for fault in ('none', 'no_id', 'escort'):
        c = formation(boss=True, single=True, area=3, difficulty=difficulty)
        escort = c.rows['quests'][c.ctx['quest_id']]['enemy_ids'][0]
        c.rows['enemies'][escort] = dict(name='山羊', hp=3000000, level=400)
        if fault == 'no_id':
            c.probe['server_quest_id'] = None
        elif fault == 'escort':
            c.probe.update(c.rows['enemies'][escort], hp_current=3000000)
        plan = select(c)
        assert bool(plan) == (fault == 'none')
        assert bool(c.calls) == (fault == 'none')
        if plan:
            assert c.selector.last['identity'] == 'protocol_and_panels'


@pytest.mark.parametrize('difficulty', range(1, 6))
def test_ex_passes_the_real_difficulty_and_rechecks_owner(difficulty):
    c = formation(area=3, difficulty=difficulty)
    assert select(c) is not None
    assert c.calls[0][0]['difficulty'] == difficulty
    c.batch.settings.difficulty = 5 if difficulty < 5 else 4
    with pytest.raises(BatchStopped, match='model_selection_stopped'):
        c.selector.check_current()


def test_no_ex_on_fourth_floor_of_difficulty_one():
    c = formation(area=4, difficulty=1)
    assert select(c) is None and not c.calls
    assert c.selector.last['reason'] == 'invalid_area_or_difficulty'


@pytest.mark.parametrize('kind', ['duplicate', 'missing', 'unknown', 'defeated', 'timeout', 'private_error'])
def test_invalid_winner_cannot_be_applied(kind):
    c = formation(retry=1)

    def score(*a):
        if kind == 'timeout':
            raise Unavailable('model_timeout')
        if kind == 'private_error':
            raise RuntimeError('private observation data')
        members = {'duplicate': [c.long[0]] * 5, 'missing': c.long[:4],
                   'unknown': c.long[:4] + [999901], 'defeated': c.long[:5][::-1]}
        return members[kind], dict(candidates=10)
    c.models.search = score
    assert select(c) is None and c.selector.last['source'] == 'rules'
    assert c.selector.last['reason'] == {'timeout': 'model_timeout', 'private_error': 'model_unavailable'}.get(
        kind, 'invalid_winner')


@pytest.mark.parametrize('phase', ['read', 'during', 'after'])
def test_owner_interrupt_is_not_a_rules_fallback(phase):
    c = formation()
    def stopped():
        raise BatchStopped('owner_changed')
    if phase == 'read':
        c.selector.read_current = stopped
    elif phase == 'during':
        prior = c.models.search
        def change(*a):
            c.selector.read_current = stopped
            return prior(*a)
        c.models.search = change
    with pytest.raises(BatchStopped, match='^owner_changed$'):
        assert select(c)
        c.selector.read_current = stopped
        c.selector.check_current()
    assert not c.rules.calls and not c.chars.inputs


@pytest.mark.parametrize('change', [
    lambda c: c.probe.update(source_sha256='2' * 64), lambda c: c.ctx.update(alpha_rupee=12345),
    lambda c: c.ctx['mark_stacks'].__setitem__(0, 5), lambda c: c.ctx['relic_ids'].append(12002),
    lambda c: setattr(c.team, 'retry_number', 1), lambda c: setattr(c.team, 'optimizer', None),
    lambda c: setattr(c.batch.settings.strategy, 'boss_mode', 'single'),
    lambda c: setattr(c.batch.settings, 'difficulty', 1),
])
def test_late_change_stops_the_plan_instead_of_falling_back(change):
    c = formation()
    assert select(c) is not None
    change(c)
    with pytest.raises(BatchStopped, match='model_selection_stopped'):
        c.selector.check_current()
    assert c.selector.last['source'] == 'stopped'
    with pytest.raises(BatchStopped, match='model_selection_stopped'):
        c.selector.check_current()
    assert not c.rules.calls and not c.chars.inputs
