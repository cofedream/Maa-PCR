"""Exercise the original edit, equipment and one-shot start paths with an in-memory owner."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth import character_recognition as cr, special_equipment
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_battle_boss import multi
from test_labyrinth_battle_selection import formation


def attach(case, monkeypatch):
    c = case
    c.intents, c.starts, c.equipment = [], [], []
    c.batch.observation = lambda value, **kw: value

    def send(kind, fields, action):
        c.selector.check_current()
        c.intents.append(kind)
        return action('owned')

    c.batch.transaction = send
    toggle = c.chars.run
    read = c.chars.read
    c.chars.read = lambda *a, members_only=False, **kw: read(*a, **kw)

    def dispatch(op, params, *, input):
        if op == 'StartOnce':
            assert input and params['expected_selected'] == c.chars.view()['selected']
            c.starts.append(params)
            return None, dict(native_ok=True)
        return toggle(op, params, input=input)

    c.chars.run = dispatch
    class Navigation:
        def __init__(self, characters, stamp, *, roster):
            assert characters is c.chars and tuple(roster) == c.roster

        def move(self, batch, enter, page, observation, *, tab, **kwargs):
            c.chars.tab = tab
            return c.chars.view()

        def seek(self, batch, enter, page, observation, targets, **kwargs):
            return c.chars.view(), [dict(character_id=targets[0], trusted=True)]

    def equip(batch, stamp, entry, block, kind, desired, *, page, roster, boss_tab):
        assert (entry, block) == c.key and desired == c.chars.view()['selected']
        c.equipment.append((boss_tab, list(desired)))
        return True

    monkeypatch.setattr(cr, 'CharacterNavigation', Navigation)
    monkeypatch.setattr(special_equipment, 'equipment_runtime', lambda tasker: NS(equip=equip))
    c.batch.settings.strategy.special_equipment_mode = 'auto_equip'
    c.batch.settings.strategy.special_equipment_battles = ('EX', 'BOSS')
    return c


def start(c, *, outcome='won'):
    def result(enter, block):
        return dict(outcome=outcome, verified=True, enter_id=enter, block_id=block)
    return c.team.start_once(c.batch, *c.key, result)


@pytest.mark.parametrize('kind', ['EX', 'single', 'multi', 'forced_multi'])
def test_owned_team_edits_all_pages_equips_and_starts_once(monkeypatch, kind):
    boss = kind != 'EX'
    triple = kind in ('multi', 'forced_multi')
    c = attach(multi() if triple else formation(boss=boss, single=boss), monkeypatch)
    c.chars.tabs[1] = list(c.roster[:5])
    if boss:
        c.chars.tabs[2] = list(c.roster[5:10])
        c.chars.tabs[3] = list(c.roster[10:15])
        if kind == 'forced_multi':
            c.batch.settings.strategy.boss_mode = 'single'
            c.live['prior_losses'] = [c.roster[-5:]]
        result = c.team.prepare_boss(c.batch, *c.key, c.combat, force_multi=kind == 'forced_multi')
    else:
        result = c.team.prepare(c.batch, *c.key, c.combat)
    assert c.selector.last['source'] == 'model' and not c.rules.calls
    planned = c.selector.last['teams']
    assert result.get('teams', [result['team']]) == planned and len(planned) == (3 if triple else 1)
    assert c.equipment == [(i if boss else None, team) for i, team in enumerate(planned, 1)]
    assert not c.starts and c.intents.count('battle_start') == 0
    assert start(c, outcome='defeated')['outcome'] == 'defeated'
    assert c.team.failed_signatures(*c.key) == tuple(tuple(t) for t in planned)
    assert len(c.starts) == 1
    if boss:
        assert c.starts[0]['expected_teams'] == planned + [[]] * (3 - len(planned))
        assert c.starts[0]['expected_size'] == (5 if triple else 0)
    with pytest.raises(BatchStopped, match='battle_already_attempted'):
        start(c)
    assert c.intents.count('battle_start') == 1


def test_model_decline_uses_rules_before_any_edit(monkeypatch):
    c = attach(formation(), monkeypatch)
    c.probe.update(level=399)
    receipt = c.team.prepare(c.batch, *c.key, c.combat)
    assert c.selector.last['source'] == 'rules' and c.selector.last['reason'] == 'enemy_stats_mismatch'
    assert not c.calls and len(c.rules.calls) == 1
    assert receipt['team'] == list(c.roster[:5])
    assert start(c)['outcome'] == 'won' and c.intents.count('battle_start') == 1


@pytest.mark.parametrize('boss', [False, True])
def test_no_pool_shrink_or_rule_replan_after_adoption(monkeypatch, boss):
    c = attach(multi() if boss else formation(), monkeypatch)
    def missing(batch, entry, block, page, desired, view):
        raise cr.CharacterNotFound(desired, view, ('ALL',))
    monkeypatch.setattr(c.team, '_edit', missing)
    with pytest.raises(BatchStopped, match='model_selection_stopped'):
        (c.team.prepare_boss if boss else c.team.prepare)(c.batch, *c.key, c.combat)
    assert not c.team.prepared and not c.rules.calls and not c.equipment and not c.starts
    assert c.selector.last['source'] == 'stopped'
    assert c.selector.last['reason'] == 'selected_character_not_visible'


@pytest.mark.parametrize('fault', ['roster', 'context', 'page', 'touch', 'tamper', 'params', 'team_receipt'])
def test_late_change_blocks_one_shot_intent(monkeypatch, fault):
    c = attach(multi(), monkeypatch)
    result = c.team.prepare_boss(c.batch, *c.key, c.combat)
    if fault == 'roster':
        c.team.roster = c.team.roster[:-1]
    elif fault == 'context':
        c.ctx['alpha_rupee'] += 1
    elif fault == 'page':
        c.team.pages[c.key] = 'battle'
    elif fault == 'touch':
        c.chars.tabs[2].pop()
    elif fault == 'tamper':
        c.team.boss_all_teams[c.key][2].reverse()
    elif fault == 'params':
        read = c.team._start_parameters
        def tamper(*a):
            return dict(read(*a), expected_size=3)
        c.team._start_parameters = tamper
    else:
        result['team'].pop()
    with pytest.raises(BatchStopped):
        start(c)
    assert not c.starts and 'battle_start' not in c.intents and not c.rules.calls


def test_trusted_member_ids_must_match_selected_after_equipment(monkeypatch):
    c = attach(formation(), monkeypatch)
    read = c.chars.read
    def mismatch(*args, **kwargs):
        view, receipt = read(*args, **kwargs)
        if c.equipment:
            view['members'][0]['character_id'] = c.roster[0]
        return view, receipt
    c.chars.read = mismatch
    with pytest.raises(BatchStopped, match='model_selection_stopped'):
        c.team.prepare(c.batch, *c.key, c.combat)
    assert not c.team.prepared and not c.starts and not c.rules.calls
    assert c.selector.last['reason'] == 'model_readback_changed'
