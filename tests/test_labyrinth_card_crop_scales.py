"""Public icon art must retain its identity across observed card border widths."""
import cv2
import numpy as np
import pytest

from pcr_maa.labyrinth import character_recognition as cr


@pytest.fixture(scope='module')
def matcher():
    return cr.IconMatcher()


@pytest.mark.parametrize('page,size', [('battle', 130), ('boss', 130), ('roster', 120)])
@pytest.mark.parametrize('inset,trim', [(6, 14), (3, 6)])
def test_card_border_width_does_not_change_croce_to_christmas_saren(matcher, page, size, inset, trim):
    frame = np.full((720, 1280, 3), 245, np.uint8)
    x, y = 100, 260
    index = next(i for i, e in enumerate(matcher.entries) if e['unit_icon_id'] == '126431')
    width = size - trim
    frame[y+inset:y+inset+width, x+inset:x+inset+width] = cv2.resize(matcher.images[index][..., ::-1], (width, width))
    recognizer = cr.CharacterRecognizer(matcher=matcher)
    box = (x, y, size, size)
    cards = recognizer._scanned_cards(frame, (box,), {box: 'visible'}, {}, {}, page,
        cr.VIEWPORTS[page], ('1145', '1264', '1058', '1122', '1332'), dict(frame=frame))
    assert cards[0]['trusted'] and cards[0]['character_id'] == '1264'
    assert cards[0]['rival_margin'] >= cr.RIVAL_MARGIN


def test_conflicting_trusted_crops_revoke_identity(matcher, monkeypatch):
    def result(role, score):
        candidate = cr.IconCandidate(role, role, '31', score, role, role+'31')
        return cr.IconMatch(role, role, '31', score, 0, score, True, (candidate,), role+'31')

    initial = result('1264', .70)
    monkeypatch.setattr(matcher, 'match', lambda *a, **kw: result('1145', .71))
    frame = np.zeros((720, 1280, 3), np.uint8)
    actual = matcher.refine(frame, (106, 266, 116, 116), initial, fallback=(103, 263, 124, 124))
    assert not actual.trusted and actual.character_id is None
    assert actual.rival_confidence == .70
    assert actual.rival_margin < cr.RIVAL_MARGIN


@pytest.fixture
def grid(matcher, monkeypatch):
    frame = np.full((720, 1280, 3), 245, np.uint8)
    index = next(i for i, e in enumerate(matcher.entries) if e['unit_icon_id'] == '126431')
    frame[266:382, 106:222] = cv2.resize(matcher.images[index][..., ::-1], (116, 116))
    boxes = [(100, 260, 130, 130)]
    control = dict(tab=1, position=0., selected=False)
    monkeypatch.setattr(cr, 'detect_grid', lambda *a, **kw: boxes)
    monkeypatch.setattr(cr, 'card_presence', lambda *a: 1.)
    monkeypatch.setattr(cr, 'member_slots', lambda *a, **kw: [])
    monkeypatch.setattr(cr, 'boss_team_index', lambda frame: control['tab'])
    monkeypatch.setattr(cr, 'scrollbar', lambda *a: dict(position=control['position']))
    monkeypatch.setattr(cr, 'battle_marker', lambda *a: float(control['selected']))
    calls, original = [], matcher.match
    def counted(frame, box, **kwargs):
        calls.append(box)
        return original(frame, box, **kwargs)
    monkeypatch.setattr(matcher, 'match', counted)
    reader = cr.CharacterRecognizer(matcher=matcher)
    def read(page='boss', roster=('1145', '1264', '1058'), current_filter='ALL', **kwargs):
        return reader.recognize(frame.copy(), page, roster=roster, current_filter=current_filter, **kwargs)
    initial = read()
    assert initial['cards'][0]['character_id'] == '1264' and calls
    calls.clear()
    return read, frame, calls, boxes, control, initial


def test_exact_portraits_do_not_reuse_mutable_card_or_selection(grid):
    read, frame, calls, _, control, initial = grid
    initial['cards'][0].update(character_id='9999', selected=False)
    control['selected'] = True
    frame[0, 0] = 0
    seen = read()
    assert not calls and seen['cards'][0]['character_id'] == '1264' and seen['cards'][0]['selected']
    # A pixel on the outside edge is still inside the possible refinement window.
    frame[260, 100, 0] ^= 1
    read()
    assert calls


@pytest.mark.parametrize('change', ['roster', 'page', 'tab', 'filter', 'scroll', 'grid', 'threshold', 'members'])
def test_portrait_cache_is_only_for_one_identical_grid(grid, matcher, monkeypatch, change):
    read, _, calls, boxes, control, _ = grid
    kwargs = {}
    if change == 'roster':
        kwargs.update(roster=['1145', '1264'])
    elif change == 'page':
        kwargs.update(page='battle')
    elif change == 'tab':
        control['tab'] = 2
    elif change == 'filter':
        kwargs.update(current_filter='LIGHT')
    elif change == 'scroll':
        control['position'] += .001
    elif change == 'grid':
        boxes.append((241, 260, 130, 130))
    elif change == 'threshold':
        monkeypatch.setattr(matcher, 'margin', .10)
    elif change == 'members':
        read(members_only=True)
    read(**kwargs)
    assert (106, 266, 116, 116) in calls


def test_duplicate_rechecked_before_using_identical_cards(grid):
    read, frame, calls, boxes, _, _ = grid
    frame[260:390, 241:371] = frame[260:390, 100:230]
    boxes.append((241, 260, 130, 130))
    assert not any(c['trusted'] for c in read()['cards'])
    calls.clear()
    assert not any(c['trusted'] for c in read()['cards']) and not calls
    frame[260:390, 241:371] = 245
    assert read()['cards'][0]['character_id'] == '1264'
    assert (106, 266, 116, 116) not in calls and (247, 266, 116, 116) in calls
