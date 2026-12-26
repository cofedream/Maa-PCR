"""The EX track has padding. Only a real contact with its rail proves an edge."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa.labyrinth import character_recognition as cr, encounters as enc


def rail(first, last, defect=None):
    frame = np.full((720, 1280, 3), 250, dtype=np.uint8)
    track = frame[157:490, 1220:1228]
    track[8:326] = [181, 162, 156]
    track[first:last] = [247, 178, 115]
    if defect == 'split':
        track[118:120] = [181, 162, 156]
    if defect == 'gap':
        track[301:305] = 250
    if defect == 'no_rail':
        track[last:] = 250
    if defect == 'offscreen':
        track[:first] = [181, 162, 156]
    return frame


def reading(first, last, defect=None):
    return cr.scrollbar(rail(first, last, defect), 'battle', effective=True)


def view(bar, y=238, size=4, *, page='battle', kind='EFFECTIVE_EFFECT'):
    return dict(page=page, filter=kind, stable=True, scrollbar=bar, cards=[
        dict(character_id=str(1001+i), trusted=True, box=[82+141*(i%8), y+146*(i//8), 130, 130])
        for i in range(size)])


@pytest.mark.parametrize('first,last,which', [
    (8, 261, 'top'), (9, 262, 'top'), (73, 326, 'bottom'), (75, 326, 'bottom'),
    (73, 325, 'bottom'), (63, 316, None), (10, 263, None), (71, 324, None),
])
def test_rail_contact_preserves_raw_position(first, last, which):
    frame = rail(first, last)
    original = cr.scrollbar(frame, 'battle')
    assert original == dict(visible=True, can_scroll=True, position=first/(333-last+first))
    assert cr.scrollbar(frame, 'battle', include_geometry=True) == dict(original, absolute_top=157+first)
    bar = reading(first, last)
    assert bar['position'] == original['position']
    for top in (True, False):
        assert enc._effective_edge(view(bar), top=top) is (which == ('top' if top else 'bottom'))


@pytest.mark.parametrize('defect', ['no_rail', 'gap', 'split', 'offscreen'])
def test_corrupt_rail_cannot_prove_endpoint(defect):
    bar = reading(8, 261, defect)
    assert not enc._effective_edge(view(bar), top=True)
    assert not enc._effective_edge(view(bar), top=False)


@pytest.mark.parametrize('change', [dict(stable=False), dict(page='boss'), dict(filter='ALL')])
def test_formation_proof_is_bound_to_the_correct_settled_filter(change):
    current = view(reading(8, 261))
    current.update(change)
    assert not enc._effective_edge(current, top=True)


@pytest.mark.parametrize('first,last,complete', [(8, 326, True), (8, 320, False), (0, 333, False)])
def test_non_scrolling_effective_bar_must_fill_the_actual_track(first, last, complete):
    bar = reading(first, last)
    assert bar['can_scroll'] is False
    for top in (True, False):
        assert enc._effective_edge(view(bar), top=top) is complete


def test_invisible_track_and_competing_blue_region_are_not_evidence():
    blank = np.zeros((720, 1280, 3), dtype=np.uint8)
    for frame in (blank, rail(0, 253)):
        bar = cr.scrollbar(frame, 'battle', effective=True)
        assert not enc._effective_edge(view(bar), top=True)
        assert not enc._effective_edge(view(bar), top=False)


@pytest.mark.parametrize('size', [4, 7, 11, 15, 16])
@pytest.mark.parametrize('defect', [None, 'hole', 'unknown', 'short', 'lost', 'duplicate', 'mid', 'missing_end'])
def test_complete_scan_requires_both_edges_and_identified_grid(monkeypatch, size, defect):
    start = view(reading(63, 316), 162, size)
    head = view(reading(8, 261) if defect != 'mid' else reading(63, 316), 239, size)
    tail = view(reading(73, 326) if defect != 'short' else reading(69, 322), 149, size)
    if defect == 'missing_end':
        head['cards'].pop()
        tail['cards'].pop()
    if defect == 'hole':
        head['cards'].pop(1)
    if defect == 'unknown':
        tail['cards'][-1]['trusted'] = False
    if defect == 'lost':
        tail['cards'][-1]['box'][1] += 210
    if defect == 'duplicate':
        tail['cards'][-1]['character_id'] = tail['cards'][0]['character_id']
    moves = []
    def move(self, batch, enter, page, observation, *, block_id, direction=None, filter=None):
        moves.append(direction or filter)
        if filter == 'ALL':
            return dict(filter='ALL')
        return head if direction == 'up' else tail
    monkeypatch.setattr(cr.CharacterNavigation, 'move', move)
    roster = tuple(str(1001+i) for i in range(size))
    ids, valid = enc.scan_effective(NS(read=lambda *a, **kw: (start, {})),
        NS(observation=lambda *a, **kw: None), lambda **kw: kw, 1, 40501,
        page='battle', roster=roster, with_status=True)
    assert moves == ['up']*(2 if defect == 'mid' else 3)+['down']*3+['ALL']
    assert valid is (defect is None)
    if valid:
        assert ids == roster
