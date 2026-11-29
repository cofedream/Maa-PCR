"""Keep map mark evidence scoped to the unclaimed relic offer."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth.screen_relic_preview import bind_preview, observed_stacks


def current_offer():
    choices = [dict(choice_num=i, relic_id=uid, count=1)
               for i, uid in enumerate((12004, 15002, 24005), 1)]
    offer = dict(scene='relic_choice', choices=choices, remaining=1, frame='a' * 64)
    graph = dict(region=2, gold=6380, unit_count=17, relic_count=3, frame_sha256='b' * 64)
    move = dict(kind='relic', map=graph, encounter=dict(kind='relic', scene='relic_choice', frame=offer['frame']))
    state = dict(run_id='current-run', region=2, gold=6380, owned_relic_ids=[40005, 21001, 21004],
                 last_action={'type': 'confirm_move'}, move_target=move, last_after=offer)
    map_frame = 'c' * 64
    marks = dict(frame_sha256=map_frame, values={'加速': 4, '弱体': 1})
    preview = dict(region=2, relic_count=3, unit_count=17)
    reading = dict(**preview, scene='map', frame=map_frame, offer_gold=6380,
                   map=dict(**preview, frame_sha256=map_frame, relic_mark_counts=marks))
    return state, dict(deepcopy(offer), frame='d' * 64, gold=6380), reading


def test_original_map_and_preview_report_only_observed_marks():
    port = SimpleNamespace()
    state, offer, reading = current_offer()
    assert observed_stacks(port, offer, state) == {}
    graph = state['move_target']['map']
    graph['relic_mark_counts'] = dict(frame_sha256=graph['frame_sha256'],
                                     values={'加速': 4, '守备': 0, '强化': None})
    assert observed_stacks(port, offer, state) == {'加速': 4, '守备': 0}
    assert bind_preview(port, reading, offer, state)
    assert observed_stacks(port, offer, state) == {'加速': 4, '弱体': 1, '守备': 0}
    graph['relic_mark_counts']['values']['加速'] = 3
    assert observed_stacks(port, offer, state) == {'弱体': 1, '守备': 0}
    graph['relic_mark_counts']['frame_sha256'] = 'f' * 64
    assert observed_stacks(port, offer, state) == {'加速': 4, '弱体': 1}


@pytest.mark.parametrize('change', [
    lambda state, offer, reading: offer['choices'].reverse(),
    lambda state, offer, reading: offer.update(remaining=2),
    lambda state, offer, reading: offer.update(gold=6100),
    lambda state, offer, reading: reading.update(offer_gold=None),
    lambda state, offer, reading: reading['map'].update(region=3),
    lambda state, offer, reading: reading['map'].update(gold=6400),
    lambda state, offer, reading: reading['map'].update(unit_count=16),
    lambda state, offer, reading: reading['map'].update(relic_count=2),
    lambda state, offer, reading: reading['map']['relic_mark_counts'].update(frame_sha256='e' * 64),
    lambda state, offer, reading: state.update(last_action=dict(type='close_relic')),
    lambda state, offer, reading: state.update(pending={'action': {'type': 'select_relic'}}),
])
def test_rejected_read_cannot_replace_or_reuse_the_preview(change):
    port = SimpleNamespace()
    state, offer, reading = current_offer()
    assert bind_preview(port, reading, offer, state)
    change(state, offer, reading)
    assert not bind_preview(port, reading, offer, state)
    assert observed_stacks(port, offer, state) == {}


def test_prior_run_preview_does_not_apply_to_the_same_three_cards():
    port = SimpleNamespace()
    state, offer, reading = current_offer()
    assert bind_preview(port, reading, offer, state)
    state['run_id'] = 'another-run'
    assert observed_stacks(port, offer, state) == {}
    state['run_id'] = 'current-run'
    offer['choices'][1]['relic_id'] += 1
    state['last_after']['choices'][1]['relic_id'] += 1
    assert observed_stacks(port, offer, state) == {}
    offer['choices'][1]['relic_id'] -= 1
    state['last_after']['choices'][1]['relic_id'] -= 1
    state['move_target']['map']['frame_sha256'] = 'f' * 64
    assert observed_stacks(port, offer, state) == {}
