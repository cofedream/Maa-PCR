from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_event_navigation_store import (
    event_context, mark_event_closed, prepare_event_close, read_event_close,
)
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore


BINDING = dict(server='cn-bilibili', device='isolated:5555', account_id=123)
SETTINGS = dict(goals=[dict(guild_id=5, clears=1)], difficulty=3)
OFFER = dict(type='event_select', event_id=1105, choice_id=11051)
BATTLE = dict(event_id=1105, choice_id=11051, amount=200, region=1, target=5,
              challenge_kind='normal_challenge', origin_frame='a'*64, encounter_frame='b'*64,
              offer_description='向战斗格子（普通难度）的敌人发起挑战＋阿尔法金币×200',
              offer_frame='c'*64, challenge_frame='d'*64, start_frame='e'*64, win_frame='f'*64,
              gold_before_bonus=4380, gold_before_bonus_frame='2'*64)
MAP = dict(scene='map', handler='map', region=1, frame='7'*64, map_read_id=105, unit_count=10,
           gold=4580, relic_count=1, map=dict(frame_sha256='7'*64, region=1, current=0,
                                               nodes=[dict(id=0)], edges=[]))


def make_store(directory):
    store = ScreenRunStore(directory, BINDING, SETTINGS)
    close = dict(type='close_joined', unit_ids=[131701])
    select = dict(type='select_unit', choice_num=3, unit_id=131701)
    choice = dict(scene='unit_choice', handler='encounters', candidate_actions=[select], frame='1'*64)
    joined = dict(scene='joined', handler='encounters', candidate_actions=[close], added_unit_ids=[131701],
                  frame='2'*64, awaiting_join_ids=[])
    move = dict(kind='event', target=5, map=dict(region=1, frame_sha256='a'*64),
                encounter=dict(kind='event', scene='event', frame='b'*64))
    store.update(dict(run_id=store.run_id, actual_guild_id=5, target_guild_id=5, actual_difficulty=3,
                      entry_tickets=43, region=1, move_target=move, battle_started=True,
                      challenge_kind='normal_challenge', challenge_region=1,
                      last_action=select, last_before=choice, last_after=joined))
    store.begin(close, dict(joined, frame='3'*64))
    return store


def read_context(directory):
    return event_context(directory, BINDING['server'], BINDING['device'])


def bonus():
    page = dict(scene='event_gold_obtained', handler='encounters', frame='4'*64, result_frame='4'*64, result_read_id=10,
                amount=200, gold=4580, event_source=OFFER, signature=['阿尔法金币×200'],
                items=[dict(name='阿尔法金币', quantity=200)], candidate_actions=[dict(type='close_event_gold', amount=200)])
    return dict(deepcopy(page), frame='5'*64, result_frame='5'*64, result_read_id=11, first_read=deepcopy(page),
                event_battle=deepcopy(BATTLE))


def test_original_joins_and_one_time_coin_notice_have_separate_journals(tmp_path):
    assert read_context(tmp_path) is None and list(tmp_path.iterdir()) == []
    store = make_store(tmp_path)
    main_bytes = store.path.read_bytes()
    context = read_context(tmp_path)
    assert context['pending'] == store.pending and read_event_close(tmp_path, context) is None
    award = bonus()
    expected_award = deepcopy(award)
    row = prepare_event_close(tmp_path, context, award)
    assert award == expected_award
    assert row['status'] == 'prepared' and row['operation_id'] == row['source_join_id'] == store.pending['id']
    assert row['first_read']['result_read_id'] == 10 and row['award']['result_read_id'] == 11
    assert row['event_battle'] == BATTLE and row['action'] == award['candidate_actions'][0]
    assert read_event_close(tmp_path, read_context(tmp_path)) == row
    with pytest.raises(BatchStopped):
        prepare_event_close(tmp_path, context, award)
    with pytest.raises(BatchStopped):
        mark_event_closed(tmp_path, context, dict(MAP, frame='8'*64))
    assert read_event_close(tmp_path, context) == row
    closed = mark_event_closed(tmp_path, context, MAP)
    assert closed == dict(row, status='closed', after=MAP)
    assert mark_event_closed(tmp_path, context, dict(MAP, map_read_id=107)) == closed
    assert main_bytes == store.path.read_bytes()
    store.settle(dict(scene='finished_by_owner'))
    assert read_context(tmp_path) is None
    with pytest.raises(BatchStopped):
        read_event_close(tmp_path, context)


@pytest.mark.parametrize('defect', ['repeated_read', 'cross_frame', 'changed_notice', 'wrong_coin',
                                    'wrong_amount', 'balance', 'wrong_choice', 'wrong_node',
                                    'victory_unknown', 'duplicate_item', 'other_control'])
def test_uncertain_bonus_never_prepares_an_input(tmp_path, defect):
    store = make_store(tmp_path)
    context = read_context(tmp_path)
    award = bonus()
    if defect == 'repeated_read':
        award['result_read_id'] = award['first_read']['result_read_id']
    elif defect == 'cross_frame':
        award['result_frame'] = '9'*64
    elif defect == 'changed_notice':
        award['first_read']['signature'] = ['另一张通知']
    elif defect == 'wrong_coin':
        award['items'][0]['name'] = '随机印记'
    elif defect == 'wrong_amount':
        award['first_read']['amount'] = 300
    elif defect == 'balance':
        award['gold'] = award['first_read']['gold'] = 4579
    elif defect == 'wrong_choice':
        award['first_read']['event_source']['choice_id'] = 11052
    elif defect == 'wrong_node':
        award['event_battle']['origin_frame'] = '0'*64
    elif defect == 'victory_unknown':
        del award['event_battle']['win_frame']
    elif defect == 'duplicate_item':
        award['items'].append(dict(name='其他', quantity=2))
    else:
        award['candidate_actions'] = [dict(type='close_joined', unit_ids=[131701])]
    original = store.path.read_bytes()
    with pytest.raises(BatchStopped):
        prepare_event_close(tmp_path, context, award)
    assert store.path.read_bytes() == original and read_event_close(tmp_path, context) is None


@pytest.mark.parametrize('defect', ['shop', 'external', 'other_node', 'main_close_already_issued', 'wrong_role'])
def test_only_the_original_event_battle_join_may_prepare_a_navigation(tmp_path, defect):
    store = make_store(tmp_path)
    row = json.loads(store.path.read_text('utf-8'))
    if defect == 'shop':
        row['state']['shop_balance_due'] = dict(price=200, before=800)
    elif defect == 'external':
        row['state']['external_run'] = True
    elif defect == 'other_node':
        row['state']['move_target']['kind'] = 'normal'
    elif defect == 'main_close_already_issued':
        row['pending']['action'] = dict(type='close_event_gold', amount=200)
    else:
        row['pending']['action']['unit_ids'] = [100101]
    store.path.write_text(json.dumps(row), encoding='utf-8')
    assert read_context(tmp_path) is None


@pytest.mark.parametrize('defect', [None, 'different_join_list', 'battle_already_started', 'different_offer'])
def test_direct_event_names_must_come_from_the_selected_event_and_both_join_reads(tmp_path, defect):
    from test_labyrinth_screen_direct_event_navigation import DEVICE, SERVER, direct_case, store_case

    state, pending = direct_case()
    if defect == 'different_join_list':
        state['last_after']['added_unit_ids'] = [104701, 100101]
    elif defect == 'battle_already_started':
        state['battle_started'] = True
    elif defect == 'different_offer':
        state['last_before']['candidate_actions'] = []
    store = store_case(tmp_path, state, pending)
    original = store.path.read_bytes()
    context = event_context(tmp_path, SERVER, DEVICE)
    if defect:
        assert context is None
    else:
        assert context['pending']['action'] == pending['action']
        assert not context['state'].get('battle_started')
        assert read_event_close(tmp_path, context) is None
        # The arena proof belongs to another offer and cannot authorize this notice.
        with pytest.raises(BatchStopped):
            prepare_event_close(tmp_path, context, bonus())
    assert store.path.read_bytes() == original
