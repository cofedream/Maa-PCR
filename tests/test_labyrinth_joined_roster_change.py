from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth.screen_joined_resume import joined_destination_verified, joined_map_receipt, recruit_count_change
from test_labyrinth_joined_resume import ADDED, STARTERS, arrival, checkpoint
from test_labyrinth_screen_boss_area_transfer import replay


def partial_battle():
    row = checkpoint()
    state = row['state']
    state.pop('owned_unit_ids')
    state['known_unit_ids'] = [STARTERS[0], ADDED]
    move = state['move_target']
    move.update(source_known_unit_ids=STARTERS[:1],
                recruit_win=dict(target=move['target'], origin_frame=move['map']['frame_sha256'], frame='e' * 64))
    store = SimpleNamespace(binding=row['binding'], run_id=row['run_id'], move_source_recovery=lambda _: None)
    return state, row['pending'], arrival(), store


@pytest.mark.parametrize('repeat', [False, True])
def test_proven_battle_recruit_uses_only_node_hud_and_named_cards(repeat):
    state, pending, seen, store = partial_battle()
    if repeat:
        state['move_target']['source_known_unit_ids'].append(ADDED)
        seen['map']['unit_count'] = seen['unit_count'] = 3
    assert not joined_destination_verified(state, pending, seen, store, store.binding)
    receipt = joined_map_receipt(state, pending, seen, store, store.binding)
    assert receipt['owned_unit_ids'] is None
    assert receipt['known_unit_ids'] == [STARTERS[0], ADDED]
    assert receipt['roster_change']['before'] == 3
    assert receipt['roster_change']['new_unit_ids'] == ([] if repeat else [ADDED])
    assert receipt['roster_change']['returning_unit_ids'] == ([ADDED] if repeat else [])


@pytest.mark.parametrize('reason', ['missing_old_count', 'no_win', 'another_win', 'wrong_target', 'unproven_repeat'])
def test_inconclusive_count_or_victory_keeps_verified_panel_reader_available(reason):
    state, pending, seen, store = partial_battle()
    move = state['move_target']
    if reason == 'missing_old_count':
        move['map'].pop('unit_count')
    elif reason == 'no_win':
        move.pop('recruit_win')
    elif reason == 'another_win':
        move['recruit_win']['origin_frame'] = '8' * 64
    elif reason == 'wrong_target':
        move['recruit_win']['target'] = 2
    else:
        seen['map']['unit_count'] = seen['unit_count'] = 3
        # The joined popup has now added ADDED to known_unit_ids. This is
        # evidence of recruitment, never evidence that ADDED was owned before.
    assert joined_map_receipt(state, pending, seen, store, store.binding) is None
    assert joined_destination_verified(state, pending, seen, store, store.binding)


def test_two_named_boss_awards_use_exact_two_member_increase_without_full_role_inventory():
    units = [117501, 131801]
    state, pending, first, second = replay(units, 33001)
    state['known_unit_ids'] = [*units]
    store = SimpleNamespace(binding={'server': 'cn', 'device': 'bound-device', 'account_id': 32}, run_id=state['run_id'])
    assert not joined_destination_verified(state, pending, second, store, store.binding, previous_map=first)
    receipt = joined_map_receipt(state, pending, second, store, store.binding, previous_map=first)
    assert receipt['landing']['win_frame'] == receipt['roster_change']['win_frame']
    assert receipt['roster_change']['new_unit_ids'] == units and receipt['owned_unit_ids'] is None
    assert receipt['known_unit_ids'] == units


@pytest.mark.parametrize('known,after,new,repeat', [
    ([], 11, None, None),
    ([117501], 11, [131801], [117501]),
    ([117501, 131801], 10, [], [117501, 131801]),
    ([117501], 12, None, None),
])
def test_partial_pre_boss_membership_distinguishes_each_returning_recruit(known, after, new, repeat):
    units = [117501, 131801]
    state, _, _, _ = replay(units, 33001)
    state['move_target']['source_known_unit_ids'] = known
    change = recruit_count_change(state, units, after)
    if new is None:
        assert change is None
    else:
        assert (change['new_unit_ids'], change['returning_unit_ids']) == (new, repeat)
