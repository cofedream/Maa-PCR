from copy import deepcopy

import pytest

from pcr_maa.labyrinth.screen_link_recovery import joined_roster_fields, link_map_receipt


NEW = [181001, 101701, 109401]


@pytest.fixture
def award():
    origin = dict(region=1, current=0, gold=2760, unit_count=5, relic_count=1, frame_sha256='0' * 64,
                  nodes=[dict(id=i, kind=kind, box=[x, y, 100, 120]) for i, kind, x, y in (
                      (0, None, 100, 300), (1, 'link', 420, 140), (2, 'normal', 420, 400), (3, 'shop', 770, 200))])
    move = dict(kind='link', map=origin, target=1, encounter=dict(kind='link', scene='ticket_choice', frame='1' * 64))
    state = dict(known_unit_ids=[101101, 130101], move_target=move, last_after=dict(scene='link_obtained'))
    grant = dict(unit_ids=list(NEW), count=3, ticket_id=31100000, element='火', remaining=1, source_frame='2' * 64)

    def page(task, char):
        graph = deepcopy(origin)
        graph.update(current=1, frame_sha256=char * 64, unit_count=8)
        graph['nodes'][0]['kind'], graph['nodes'][1]['kind'] = 'normal', None
        return dict(scene='map', handler='map', region=1, gold=2760, unit_count=8, relic_count=1,
                    frame=graph['frame_sha256'], map=graph, map_read_id=task)

    return state, grant, page(41, '3'), page(42, '4')


@pytest.mark.parametrize('warm', [False, True])
def test_link_counts_confirm_three_new_people_without_requiring_five_old_names(award, warm):
    state, grant, first, second = award
    expected = [*state['known_unit_ids'], *NEW]
    if warm:
        state.update(last_after=dict(scene='joined', link_grant=grant, added_unit_ids=NEW), known_unit_ids=expected)
    prior = deepcopy(state)
    receipt = link_map_receipt(state, grant, first, second)
    assert receipt['known_unit_ids'] == expected and 'owned_unit_ids' not in receipt
    assert receipt['unit_count_before'] == 5 and receipt['unit_count'] == 8 and receipt['unit_ids'] == NEW
    assert receipt['map_reads'] == [41, 42] and receipt['gold_after'] == 2760 and receipt['relic_count'] == 1
    assert state == prior


@pytest.mark.parametrize('fault', ('overlap', 'wrong_count', 'unknown_count', 'old_member', 'duplicate_id', 'different_tile',
                                  'same_read', 'missing_portrait', 'changed_roster', 'debit', 'coins', 'relics'))
def test_ambiguous_or_contradictory_link_reward_keeps_its_original_intent(award, fault):
    state, grant, first, second = award
    if fault == 'overlap':
        first['unit_count'] = second['unit_count'] = 7
    elif fault == 'wrong_count':
        first['unit_count'] = 9
    elif fault == 'unknown_count':
        del state['move_target']['map']['unit_count']
    elif fault == 'old_member':
        state['known_unit_ids'].append(NEW[1])
    elif fault == 'duplicate_id':
        grant['unit_ids'][1] = NEW[0]
    elif fault == 'different_tile':
        second['map']['current'] = 2
    elif fault == 'same_read':
        second['map_read_id'] = first['map_read_id']
    elif fault == 'missing_portrait':
        first['owned_unit_ids'] = [*state['known_unit_ids'], *NEW[:2], 100001, 100201, 100301, 100401]
    elif fault == 'changed_roster':
        first['owned_unit_ids'] = [*state['known_unit_ids'], *NEW, 100001, 100201, 100301]
        second['owned_unit_ids'] = [*state['known_unit_ids'], *NEW, 100001, 100201, 100401]
    elif fault == 'debit':
        state['shop_balance_due'] = dict(price=300)
    elif fault == 'coins':
        second['gold'] = 2759
    elif fault == 'relics':
        first['relic_count'] = 2
    assert link_map_receipt(state, grant, first, second) is None


def test_known_ids_covering_every_observed_player_can_form_a_complete_roster(award):
    state, grant, first, second = award
    state['known_unit_ids'].extend([100001, 100201, 100301])
    receipt = link_map_receipt(state, grant, first, second)
    assert receipt['owned_unit_ids'] == receipt['known_unit_ids'] == [*state['known_unit_ids'], *NEW]


def test_complete_original_roster_can_account_for_one_duplicate_from_a_link(award):
    state, grant, first, second = award
    state['owned_unit_ids'] = [*state['known_unit_ids'], NEW[0], 111001, 112001]
    first['unit_count'] = second['unit_count'] = 7
    receipt = link_map_receipt(state, grant, first, second)
    assert receipt['unit_count'] == 7
    assert receipt['owned_unit_ids'] == [*state['owned_unit_ids'], *NEW[1:]]


@pytest.mark.parametrize('warm', [False, True])
def test_legacy_complete_roster_is_still_usable_if_the_origin_hud_count_was_not_recorded(award, warm):
    state, grant, first, second = award
    del state['move_target']['map']['unit_count']
    old = [*state['known_unit_ids'], 100001, 100201, 100301]
    state['owned_unit_ids'] = old
    if warm:
        state.update(last_after=dict(scene='joined', link_grant=grant), owned_unit_ids=[*old, *NEW])
    receipt = link_map_receipt(state, grant, first, second)
    assert receipt['owned_unit_ids'] == [*old, *NEW] and receipt['unit_count'] == 8
    if warm:
        assert 'unit_count_before' not in receipt
    else:
        assert receipt['unit_count_before_source'] == 'confirmed_roster' and receipt['unit_count_before'] == 5


def test_already_applied_award_accepts_original_roster_but_refuses_wrong_post_award_roster():
    older = [101101, 130101]
    assert joined_roster_fields(dict(owned_unit_ids=older), 2, NEW, 5, already_applied=True)['owned_unit_ids'] == [*older, *NEW]
    wrong = [*older, *NEW[:-1], 100101]
    assert joined_roster_fields(dict(owned_unit_ids=wrong), 2, NEW, 5, already_applied=True) is None
