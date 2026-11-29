from copy import deepcopy
import json
from pathlib import Path

import pytest

from pcr_maa.labyrinth.screen_relic_offer_resume import matches_offer, offer_source, read_context


CARDS = ((1, 12004, '破守帽退散', 1, 1), (2, 15002, '丰命指环', 1, 1), (3, 24005, '樱坚牢战衣', 1, 1))
PRIVATE_CHECKPOINT = (Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-onsite'
                      / 'audit/guild5-none-r195-private.json')


def checkpoint():
    picks = [dict(type='select_relic', choice_num=slot, relic_id=relic, name=name, remaining=remaining)
             for slot, relic, name, _, remaining in CARDS]
    choices = [dict(choice_num=slot, relic_id=relic, count=count) for slot, relic, _, count, _ in CARDS]
    offer = dict(scene='relic_choice', handler='encounters', frame='b' * 64, remaining=1,
                 choices=choices, candidate_actions=picks)
    graph = dict(current=2, region=2, frame_sha256='c' * 64, edges=[[2, 5]],
                 nodes=[dict(id=2, kind=None, active=False, box=[200, 250, 130, 160]),
                        dict(id=5, kind='relic', active=True, box=[550, 250, 130, 160])],
                 rails=dict(frame_sha256='c' * 64, pairs=[
                     dict(source=2, target=5, state='connected', evidence='bright_ribbon')]))
    state = dict(run_id='1' * 32, actual_guild_id=5, target_guild_id=5, actual_difficulty=3, entry_tickets=43,
                 region=2, last_action=dict(type='confirm_move', kind='relic'),
                 last_before=dict(scene='move_confirmation', node_kind='relic', move_target_verified=True,
                                  handler='map', frame='a' * 64), last_after=offer,
                 move_target=dict(map=graph, target=5, kind='relic', encounter=dict(
                     kind='relic', scene='relic_choice', frame=offer['frame'])))
    return dict(version=1, run_id=state['run_id'], revision=195, finished=False, completed={'5': 0},
                settings=dict(goals=[dict(guild_id=5, clears=1)]), state=state, pending=None,
                binding=dict(server='test', device='test-device', account_id=123))


def test_reobserve_original_cards_after_a_map_preview(tmp_path):
    row = checkpoint()
    raw = json.dumps(row).encode()
    target = tmp_path / 'current.json'
    target.write_bytes(raw)
    ctx = read_context(tmp_path, 'test', 'test-device')
    assert ctx['revision'] == 195
    assert offer_source(ctx['state'], ctx['pending']) == CARDS
    assert matches_offer(ctx['state'], dict(ctx['state']['last_after'], frame='f' * 64))
    assert read_context(tmp_path, 'test', 'another-device') is None
    assert read_context(tmp_path, 'other-server', 'test-device') is None
    assert target.read_bytes() == raw


@pytest.mark.parametrize('field,value', [('count', 2), ('choice_num', 2), ('relic_id', 15002)])
def test_card_slots_must_match_their_original_observation(field, value):
    state = checkpoint()['state']
    fresh = deepcopy(state['last_after'])
    fresh['choices'][0][field] = value
    assert not matches_offer(state, fresh)


@pytest.mark.parametrize('field,value', [('name', '不同遗物'), ('remaining', 2), ('type', 'close_relic')])
def test_changed_selection_is_not_the_original_offer(field, value):
    state = checkpoint()['state']
    fresh = deepcopy(state['last_after'])
    fresh['candidate_actions'][1][field] = value
    assert not matches_offer(state, fresh)


@pytest.mark.parametrize('fault', ['pending', 'external', 'dispatch', 'confirmation', 'encounter', 'rails', 'region'])
def test_incomplete_or_unrelated_moves_cannot_authorize_navigation(fault):
    row = checkpoint()
    state = row['state']
    if fault == 'pending':
        row['pending'] = dict(action={'type': 'select_relic'})
    elif fault == 'external':
        state['external_run'] = True
    elif fault == 'dispatch':
        state['last_action']['type'] = 'select_relic'
    elif fault == 'confirmation':
        state['last_before']['move_target_verified'] = False
    elif fault == 'encounter':
        state['move_target']['encounter']['frame'] = 'd' * 64
    elif fault == 'rails':
        state['move_target']['map']['rails']['pairs'] = []
    else:
        state['move_target']['map']['region'] = 3
    assert offer_source(state, row['pending']) is None


@pytest.mark.skipif(not PRIVATE_CHECKPOINT.is_file(), reason='local R195 game checkpoint unavailable')
def test_saved_r195_untouched_relic_offer(tmp_path):
    original = PRIVATE_CHECKPOINT.read_bytes()
    (tmp_path / 'current.json').write_bytes(original)
    row = json.loads(original)
    ctx = read_context(tmp_path, row['binding']['server'], row['binding']['device'])
    assert ctx is not None
    assert offer_source(ctx['state'], ctx['pending']) == CARDS
    assert (tmp_path / 'current.json').read_bytes() == original
