"""A selected imprint is a proposal. Counts and roster change only after a real readback."""
from dataclasses import replace
import sqlite3
from types import SimpleNamespace as NS

import pytest

from pcr_maa.database import DATABASE_SNAPSHOT, DatabaseSnapshot
from pcr_maa.labyrinth.decision import Decision, DecisionPolicy
from pcr_maa.labyrinth.event_forecast import EventForecast
from pcr_maa.labyrinth.event_outcomes import ROLE_CLASSES
from pcr_maa.labyrinth.events import Planner
from pcr_maa.labyrinth.links import link_offers, plan_link
from pcr_maa.labyrinth.recruitment import Roster
from test_labyrinth_links import receipt
from test_labyrinth_revealed_events import select
from test_labyrinth_role_planning import OWNED, Pair, scenario


def profiles():
    return {str(1001 + i): NS(data=dict(roleClass=ROLE_CLASSES[i % 2],
                                       attribute=('FIRE', 'WATER', 'LIGHT')[i // 4]), rating=80.)
            for i in range(12)}


def test_decision_interface_shares_budget_and_preserves_route_priorities():
    proposals = [Decision('fast', 100, .75, 1), Decision('steady', 150, .95, 6),
                 Decision('points', 200, .85, 3), Decision('too_expensive', 5000, 1, 0, cost=1001)]
    for mode, action in [('stable','steady'), ('fast','fast'), ('smart_score','points')]:
        assert DecisionPolicy.decide(mode, proposals, 'event', 1000).action == action
        assert DecisionPolicy.decide(mode, proposals, 'win', 1001).action == 'too_expensive'
        assert DecisionPolicy.decide(mode, proposals[-1:], 'shop', 1000) is None


def test_link_avoids_duplicate_pool_despite_fixed_priority():
    cards = link_offers(receipt())
    owned = ['1001', '1005', '1007']
    selected, explanation = plan_link(cards, profiles(), owned, EventForecast())
    assert selected == cards[2] and '新增 3.00' in explanation and '允许重复' in explanation
    assert owned == ['1001', '1005', '1007']
    assert plan_link(cards, {}, owned, EventForecast())[0] == cards[0]
    assert plan_link(cards, profiles(), ['1001','1005','1009'], EventForecast())[0] == cards[0]


def test_real_quantity_and_missing_function_break_ties():
    cards = link_offers(receipt())
    facts = profiles()
    for i, p in enumerate(facts.values()):
        p.data['roleClass'] = '治疗者' if 4 <= i < 8 else '攻击者'
    assert plan_link(cards, facts, ['1009'], EventForecast())[0] == cards[1]
    mixed = list(cards)
    mixed[1] = link_offers(receipt(quantity='1'))[1]
    assert plan_link(mixed, facts, ['1009'], EventForecast())[0] == cards[0]


def test_pool_uses_only_current_cn_summon_ids_and_prefers_cn_roles(tmp_path):
    db = tmp_path / 'cn.db'
    with sqlite3.connect(db) as conn:
        for name, column in [('labyrinth_npc_unit_data','enhance_id'), ('unit_role_data','unit_role_id'),
                             ('unit_talent','talent_id')]:
            conn.execute(f'create table {name} (unit_id integer, {column} integer)')
            conn.execute(f'insert into {name} values(100101, 3)')
            conn.execute(f'insert into {name} values(100201, 4)')
    conn.close()
    token = DATABASE_SNAPSHOT.set(DatabaseSnapshot(version='one', sha256='hash', path=str(db)))
    try:
        pool = Roster(profiles(), [])
        assert pool.everyone == {'1001','1002'}
        assert pool.elements == {'风': {'1001'}, '光': {'1002'}}
        assert pool.groups == {'增益者': {'1001'}, '减益者': {'1002'}}
    finally:
        DATABASE_SNAPSHOT.reset(token)


def comparisons():
    models = Pair()
    facts = profiles()
    rows = models.catalog.rows['units']
    for uid, row in rows.items():
        role = 7 if uid == 100601 else 6 if uid == 100701 else 1
        row.update(role_id=role, talent_id={100601:1,100701:2,100801:4}.get(uid, 5))
    return models, facts, scenario(models)


def test_shared_r3_counterfactual_changes_guild_and_link_winner_without_adding_a_member():
    models, facts, forecast = comparisons()
    owned = list(OWNED)
    result = select(1101, forecast, planner=Planner(NS(profiles=facts)), owned=owned)
    assert result.choice.choice_id == 11012 and models.calls
    choice, note = plan_link(link_offers(receipt(quantity='1')), facts, owned, forecast)
    assert choice.element == '水' and 'R3' in note
    assert tuple(owned) == OWNED and tuple(forecast.battle['owned']) == OWNED
    assert all(len(team)==5 and set(team).issubset(set(roster))
               for roster, teams, gold in models.calls for team in teams)
    models.calls.clear()
    fixed = Planner(NS(profiles=facts), event_choice_overrides={1101:11011})
    assert select(1101, forecast, planner=fixed, owned=owned).choice.choice_id == 11011
    assert not models.calls


@pytest.mark.parametrize('case', ['timeout', 'conflict', 'identity'])
def test_unconfirmed_or_expired_model_uses_whole_pool_comparison(case):
    from pcr_maa.labyrinth.battle_search import Unavailable
    models, facts, forecast = comparisons()
    if case == 'timeout':
        def unavailable(*args):
            raise Unavailable('model_timeout')
        models.run_bounded = unavailable
    elif case == 'conflict':
        forecast = replace(forecast, state=dict(forecast.state, conflict=True))
    else:
        forecast = replace(forecast, battle=dict(forecast.battle, enter_id=77))
    choice, note = plan_link(link_offers(receipt(quantity='1')), facts, OWNED, forecast)
    assert choice.element == '火' and 'R3' not in note and not models.calls


@pytest.mark.parametrize("link", [True, False])
def test_moving_warms_representatives_and_rechecks_current_quantity(link):
    from pcr_maa.labyrinth.battle_work import BattleWork

    models, facts, forecast = comparisons()
    work = BattleWork()
    try:
        work.prepare_recruits(facts, forecast, link)
        work.recruits[1].result(timeout=2)
        assert models.calls
        models.calls.clear()
        gains = work.recruit_gains(forecast)
        assert gains and not work.recruit_gains(replace(forecast, state=dict(forecast.state, gold=77)))
        warmed = replace(forecast, recruit_gains=gains)
        if link:
            chosen, text = plan_link(link_offers(receipt(quantity='1')), facts, OWNED, warmed)
            assert chosen.element == '水' and 'R3' in text
        else:
            action = select(1101, warmed, planner=Planner(NS(profiles=facts)), owned=list(OWNED))
            assert action.choice.choice_id == 11012
        assert not models.calls
    finally:
        work.close()
