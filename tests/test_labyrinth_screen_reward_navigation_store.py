from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_reward_navigation_store import (
    mark_reward_closed, pending_ticket_context, prepare_reward_close, read_reward_close,
)
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore


BINDING = dict(account_id=123, server='cn-bilibili', device='isolated:5555')
SETTINGS = dict(goals=[dict(guild_id=5, clears=1)], difficulty=3)
MEMBERS = [100101, 100201, 100301]
JOINED = dict(scene='joined', handler='encounters', frame='b'*64, added_unit_ids=MEMBERS,
              candidate_actions=[dict(type='close_joined', unit_ids=MEMBERS)],
              link_grant=dict(ticket_id=31100000, element='火', count=3, remaining=1, source_frame='d'*64,
                              unit_ids=MEMBERS))
MAP = dict(scene='map', handler='map', frame='c'*64, map_read_id=27, region=1,
           map=dict(frame_sha256='c'*64, region=1, current=4, nodes=[dict(id=4)], edges=[]))


def start(directory, count=3):
    store = ScreenRunStore(directory, BINDING, SETTINGS)
    action = dict(type='close_ticket', count=count, element='火', choice_num=3, remaining=1, ticket_id=31100000)
    select = dict(action, type='select_ticket')
    before = dict(scene='link_obtained', handler='encounters', element='火', quantity=count, ticket_id=31100000,
                  candidate_actions=[action], frame='d'*64)
    store.update(dict(run_id=store.run_id, actual_guild_id=5, target_guild_id=5, actual_difficulty=3,
                      entry_tickets=43, region=1, owned_unit_ids=[120101],
                      last_action=select, last_after=before, last_before=dict(scene='ticket_choice', candidate_actions=[select])))
    store.begin(action, before)
    return store


def context(directory):
    return pending_ticket_context(directory, BINDING['server'], BINDING['device'])


def test_one_dispatch_even_after_crash_before_any_readback(tmp_path):
    assert context(tmp_path) is None and list(tmp_path.iterdir()) == []
    store = start(tmp_path)
    original = store.path.read_bytes()
    expected = context(tmp_path)
    assert pending_ticket_context(tmp_path, 'wrong', BINDING['device']) is None
    assert pending_ticket_context(tmp_path, BINDING['server'], 'another-device') is None
    assert read_reward_close(tmp_path, expected) is None
    with pytest.raises(BatchStopped):
        prepare_reward_close(tmp_path, expected, dict(JOINED, added_unit_ids=MEMBERS[:2]))
    with pytest.raises(BatchStopped):
        prepare_reward_close(tmp_path, expected, dict(JOINED, link_grant=dict(JOINED['link_grant'], source_frame='0'*64)))
    prepared = prepare_reward_close(tmp_path, expected, JOINED)
    assert prepared['status'] == 'prepared' and prepared['operation_id'] == prepared['source_ticket_id'] == store.pending['id']
    assert prepared['action'] == JOINED['candidate_actions'][0]
    assert read_reward_close(tmp_path, context(tmp_path)) == prepared
    with pytest.raises(BatchStopped, match='already_prepared'):
        prepare_reward_close(tmp_path, expected, JOINED)
    with pytest.raises(BatchStopped):
        mark_reward_closed(tmp_path, expected, dict(MAP, frame='a'*64))
    assert read_reward_close(tmp_path, expected) == prepared
    closed = mark_reward_closed(tmp_path, expected, MAP)
    assert closed == dict(prepared, status='closed', after=MAP)
    assert mark_reward_closed(tmp_path, expected, dict(MAP, map_read_id=29)) == closed
    with pytest.raises(BatchStopped):
        prepare_reward_close(tmp_path, expected, JOINED)
    assert store.path.read_bytes() == original


def test_main_intent_revision_and_content_bound_at_every_sidecar_write(tmp_path):
    store = start(tmp_path)
    original = context(tmp_path)
    wrong = deepcopy(original)
    wrong['binding']['account_id'] = 456
    with pytest.raises(BatchStopped):
        prepare_reward_close(tmp_path, wrong, JOINED)
    prepare_reward_close(tmp_path, original, JOINED)
    store.settle(dict(scene='settled_by_owner'))
    assert context(tmp_path) is None
    with pytest.raises(BatchStopped):
        mark_reward_closed(tmp_path, original, MAP)


@pytest.mark.parametrize('count', [1, 2])
def test_a_complete_single_page_uses_its_own_ticket_quantity(tmp_path, count):
    start(tmp_path, count=count)
    scoped = context(tmp_path)
    with pytest.raises(BatchStopped):
        prepare_reward_close(tmp_path, scoped, JOINED)
    members = MEMBERS[:count]
    joined = dict(JOINED, added_unit_ids=members, candidate_actions=[dict(type='close_joined', unit_ids=members)],
                  link_grant=dict(JOINED['link_grant'], count=count, unit_ids=members))
    assert prepare_reward_close(tmp_path, scoped, joined)['joined'] == joined


@pytest.mark.parametrize('defect', ['shop', 'wrong_item', 'quantity', 'selection', 'last_result', 'unfinished_choice'])
def test_only_a_matching_last_obtained_ticket_may_authorize_popup_navigation(tmp_path, defect):
    store = start(tmp_path)
    row = json.loads(store.path.read_text('utf-8'))
    if defect == 'shop':
        row['state']['shop_balance_due'] = dict(before=800, price=600)
    elif defect == 'wrong_item':
        row['pending']['before']['ticket_id'] = 1
    elif defect == 'quantity':
        row['pending']['before']['quantity'] = 2
    elif defect == 'selection':
        row['state']['last_action']['choice_num'] = 2
    elif defect == 'last_result':
        row['state']['last_after']['scene'] = 'unit_choice'
    elif defect == 'unfinished_choice':
        row['pending']['action']['remaining'] = 2
    store.path.write_text(json.dumps(row), 'utf-8')
    assert context(tmp_path) is None


def test_verified_uid_side_settlement_is_atomic_with_both_original_receipts(tmp_path):
    store = start(tmp_path)
    ctx = context(tmp_path)
    original = store.pending
    prepared = prepare_reward_close(tmp_path, ctx, JOINED)
    ticket = dict(operation_id=original['id'], run_id=store.run_id, guild_id=5, difficulty=3, ticket_id=31100000,
                  unit_ids=MEMBERS, owned_unit_ids=[120101, *MEMBERS], home_tickets=42, home_frame='e'*64,
                  joined_frame=JOINED['frame'], map_frame='f'*64, map_reads=[44, 47], gold_after=1500, relic_count=2)
    state = dict(store.state, owned_unit_ids=ticket['owned_unit_ids'], gold=1500)
    observed = dict(verified_home_frame=ticket['home_frame'], verified_map_frame=ticket['map_frame'])
    old_bytes = store.path.read_bytes()
    with pytest.raises(BatchStopped):
        store.settle_link_reward(state, ticket, dict(prepared, **observed))
    closed = mark_reward_closed(tmp_path, ctx, MAP)
    popup = dict(closed, **observed)
    for bad_ticket, bad_popup in [(dict(ticket, map_reads=[44, 44]), popup), (dict(ticket, unit_ids=MEMBERS[:2]), popup),
                                 (ticket, dict(popup, navigation_id='0'*32)), (ticket, dict(popup, verified_map_frame='a'*64))]:
        with pytest.raises(BatchStopped):
            store.settle_link_reward(state, bad_ticket, bad_popup)
    assert store.path.read_bytes() == old_bytes
    store.settle_link_reward(state, ticket, popup)
    saved = json.loads(store.path.read_text('utf-8'))
    assert saved['link_reward_receipts'][original['id']] == dict(original=original, ticket=ticket, popup=popup)
    assert saved['state'] == state and saved['pending'] is None and saved['completed'] == {'5': 0}
    with pytest.raises(BatchStopped):
        store.settle_link_reward(state, ticket, popup)
