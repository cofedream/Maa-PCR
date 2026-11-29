"""An arena's selected card, actual challenge, win and delayed currency belong to one move."""
from copy import deepcopy

import pytest

from pcr_maa.labyrinth.screen_event_battle import event_bonus_source, matches_bonus, track_event_battle


def advance(state, action, before, after):
    updated = deepcopy(state)
    track_event_battle(state, action, before, after, updated)
    return updated


def starting_move():
    return dict(challenge_kind='normal_challenge', challenge_region=1, battle_started=True,
                move_target=dict(kind='event', target=5, map={'region': 1, 'frame_sha256': '1' * 64},
                                 encounter=dict(kind='event', scene='event', frame='2' * 64)))


def trace():
    state = starting_move()
    action = dict(type='event_select', event_id=1105, choice_id=11051)
    offer = dict(frame='3' * 64, title='发现了魔物们聚集的斗技场！',
                 description='向战斗格子（普通难度）的敌人发起挑战＋阿尔法金币×200')
    state = advance(state, action, dict(scene='event', event_id=1105, frame=offer['frame'],
        candidate_actions=[action], controls=[dict(choice_id=11051, enabled_confidence=1, arena_ocr=offer)]),
        dict(scene='normal_challenge'))
    assert event_bonus_source(state) is None
    team = dict(scene='team', team_mode='battle', frame='4' * 64)
    state = advance(state, dict(type='enter_challenge', challenge_kind='normal_challenge'),
                    dict(scene='normal_challenge', frame='5'*64, can_challenge=True), team)
    state = advance(state, dict(type='start_battle'), team, dict(scene='battle'))
    assert event_bonus_source(state) is None
    return advance(state, dict(type='battle_next', stage='win'),
                   dict(scene='battle_victory', battle_result_stage='win', can_advance=True, frame='6'*64),
                   dict(scene='unit_choice'))


def test_post_battle_bonus_is_checked_against_the_selected_card_and_same_node():
    state = trace()
    assert event_bonus_source(state) == dict(type='event_select', event_id=1105, choice_id=11051)
    reading = dict(items=[dict(name='阿尔法金币', quantity=200)], gold=4580)
    assert matches_bonus(state, reading)
    for mutation in [dict(target=6), dict(kind='normal'), dict(encounter=dict(scene='rest'))]:
        other = deepcopy(state)
        other['move_target'].update(mutation)
        assert not matches_bonus(other, reading)
    state = advance(state, dict(type='select_unit', unit_id=131701), dict(scene='unit_choice'),
                    dict(scene='joined', added_unit_ids=[131701], frame='7'*64, gold=4380))
    assert matches_bonus(state, reading)
    assert not matches_bonus(state, dict(reading, gold=4581))
    assert not matches_bonus(state, dict(items=[dict(name='阿尔法金币', quantity=300)], gold=4580))


def test_hud_and_grant_follow_the_current_displayed_price_when_it_changes():
    state = trace()
    quote = state['move_target']['event_battle']
    quote.update(amount=725, offer_description=quote['offer_description'].replace('200','725'))
    assert matches_bonus(state, dict(items=[dict(name='阿尔法金币', quantity=725)], gold=5105))


@pytest.mark.parametrize('field,value', [('win_frame',None),('amount',300),('choice_id',11052),
                                          ('challenge_kind','ex_challenge'),('event_id',1109)])
def test_wrong_choice_reward_or_battle_cannot_identify_delayed_gold(field,value):
    state = trace()
    state['move_target']['event_battle'][field] = value
    assert event_bonus_source(state) is None


def direct_reward(units):
    from pcr_maa.labyrinth.screen_run import _advance

    state = starting_move()
    state.pop('challenge_kind')
    state.pop('battle_started')
    state['move_target']['map'].update(gold=6180, unit_count=15)
    action = dict(type='event_select', event_id=1101, choice_id=11011)
    quote = dict(frame='8'*64,title='这里是公会管理协会！请问要找什么样的伙伴？',
                 description='想要坦克型成为伙伴！坦克型职能的随机印记×2+阿尔法金币×200')
    control = dict(choice_id=11011, slot=0, enabled_confidence=1, guild_offer_ocr=quote)
    before = dict(scene='event', handler='encounters', frame=quote['frame'], event_id=1101,
                  candidate_actions=[action], controls=[control])
    close = dict(type='close_joined', unit_ids=units)
    after = dict(scene='joined',handler='encounters',frame='9'*64,added_unit_ids=units,candidate_actions=[close])
    return _advance(state,action,before,after),dict(action=close,before=dict(after,frame='a'*64))


def test_direct_recruits_keep_the_two_actual_ids_and_read_gold_without_battle():
    from pcr_maa.labyrinth.screen_event_battle import requires_event_bonus, verified_direct_join

    state, pending = direct_reward([104701,133101])
    original = {'type':'event_select','event_id':1101,'choice_id':11011}
    assert event_bonus_source(state) == original and requires_event_bonus(state,pending)
    assert verified_direct_join(state,pending) == [104701,133101]
    record = state['move_target']['event_battle']
    assert record['imprint_count'] == 2 and record['gold_before_bonus_frame'] == '1'*64
    assert set(record).isdisjoint(('challenge_frame','start_frame','win_frame'))
    coins = [dict(name='阿尔法金币',quantity=200)]
    assert matches_bonus(state,dict(items=coins,gold=6380))
    assert not matches_bonus(state,dict(items=coins,gold=6180))
    state['move_target'].pop('event_battle')
    assert event_bonus_source(state) is None and requires_event_bonus(state,pending)
    assert verified_direct_join(state,pending) is None


def test_direct_card_does_not_invent_partners_from_the_number_of_imprints():
    from pcr_maa.labyrinth.screen_event_battle import verified_direct_join

    state, pending = direct_reward([104701])
    assert state['move_target']['event_battle']['imprint_count'] == 2
    assert verified_direct_join(state,pending) == [104701]
    state['move_target']['event_battle']['unit_ids'] = [133101]
    assert verified_direct_join(state,pending) is None
    state,pending = direct_reward([999999])
    assert not event_bonus_source(state) and verified_direct_join(state,pending) is None


@pytest.mark.private_replay
def test_r190_observed_role_card_and_original_ledger_agree_on_the_two_recruits():
    import json
    from pathlib import Path
    from types import SimpleNamespace
    from pcr_maa.labyrinth.screen_event_battle import verified_direct_join
    from pcr_maa.labyrinth.screen_event_battle_trace import read_event_battle

    case = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-screen-run/direct-event-r190'
    if not (case / 'redacted-checkpoint.json').is_file() or not (case / 'trace-app').is_dir():
        pytest.skip('Private November 28 guild association direct recruitment evidence unavailable')
    original = SimpleNamespace(**json.loads((case / 'redacted-checkpoint.json').read_text(encoding='utf-8')))
    event = read_event_battle(case / 'trace-app', original, original.binding, checkpoint=lambda: None)
    progress = dict(original.state, move_target=dict(original.state['move_target'], event_battle=event))
    assert verified_direct_join(progress,original.pending) == [104701,133101]
    assert matches_bonus(progress,dict(gold=6380,items=[dict(name='阿尔法金币',quantity=200)]))
    assert not matches_bonus(progress,dict(gold=6180,items=[dict(name='阿尔法金币',quantity=200)]))
