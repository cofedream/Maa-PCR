"""Public scan entry with synthetic, settled 257px Boss viewports."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.character_recognition import CharacterNavigation
from pcr_maa.labyrinth.encounters import scan_effective


ROSTER = tuple(str(i) for i in range(1001, 1033))
A, B = ROSTER[8:16], ROSTER[:8]
SELECTED = ROSTER[::7]


def view(position, *rows):
    cards = []
    for row, (top, members) in enumerate(rows, 1):
        for col, uid in enumerate(members):
            cards.append(dict(slot_id=f'available_row_{row}_{col+1}', box=[82 + 141*col, top, 130, 130],
                              trusted=uid is not None, character_id=uid, selected=uid in SELECTED))
    return dict(page='boss', filter='EFFECTIVE_EFFECT', boss_tab=1, count=len(SELECTED),
                selected=list(SELECTED), stable=True, cards=cards,
                scrollbar=dict(visible=True, can_scroll=True, position=position))


def case(size=2, anchors=(2, 3, 6, 7)):
    tail = ROSTER[20:20+size]
    clipped = tuple(uid if i in anchors else None for i, uid in enumerate(B))
    return NS(initial=view(.292, (249, A), (396, B)), head=view(.009, (325, A)),
              middle=view(.761, (271, B)), joint=view(.991, (205, clipped), (351, tail)),
              bottom=view(.992, (336, tail)), final=view(.992, (339, tail)),
              expected=tuple(sorted(A+B+tail)), restore='ALL')


def scan(monkeypatch, sample, *, sequence=None):
    if sequence is None:
        sequence = (sample.head, sample.middle, sample.joint, sample.bottom, sample.final)
    reports = []
    monkeypatch.setattr(CharacterNavigation, 'edge', lambda *a, **kw: sample.head)
    monkeypatch.setattr(CharacterNavigation, 'scroll_views', lambda *a, **kw: iter(sequence))
    monkeypatch.setattr(CharacterNavigation, 'move', lambda *a, **kw: dict(sample.final, filter=sample.restore))
    characters = NS(read=lambda *a, **kw: (sample.initial, {}))
    batch = NS(observation=lambda record, **kw: reports.append(record))
    result = scan_effective(characters, batch, lambda **kw: kw, 7, 50801,
                            page='boss', roster=ROSTER, with_status=True)
    if result[1]:
        assert reports[-1]['filter_restored'] is True
        assert reports[-1]['effective_scan_skipped_unsafe'] is False
    return result


@pytest.mark.parametrize('size', range(1, 9))
def test_boss_three_verified_rows_return_only_observed_ids(monkeypatch, size):
    sample = case(size)
    assert scan(monkeypatch, sample) == (sample.expected, True)


def test_two_independent_whole_tail_observations_suffice(monkeypatch):
    sample = case(2, anchors=(2, 3, 5, 6, 7))
    sequence = (sample.head, sample.middle, sample.joint, sample.final)
    assert scan(monkeypatch, sample, sequence=sequence) == (sample.expected, True)


@pytest.mark.parametrize('anchors', [
    (), (2, 3, 7), (0, 1, 2, 3), (4, 5, 6, 7),
])
def test_clipped_middle_needs_four_trusted_columns_across_both_halves(monkeypatch, anchors):
    assert scan(monkeypatch, case(anchors=anchors))[1] is False


def test_untrusted_cards_with_known_ids_cannot_supply_missing_anchors(monkeypatch):
    sample = case()
    sample.joint['cards'][7]['trusted'] = False
    assert scan(monkeypatch, sample)[1] is False


def test_full_a_and_b_on_separate_screens_do_not_prove_adjacency(monkeypatch):
    sample = case()
    sample.initial = view(.292, (249, A))
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('where,y', [('initial', 198), ('joint', 162), ('joint', 237)])
def test_same_members_cannot_bridge_rows_with_impossible_spacing(monkeypatch, where, y):
    sample = case()
    for card in getattr(sample, where)['cards'][:8]:
        card['box'][1] = y
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('where,i,j', [
    ('initial', 0, 1), ('initial', 9, 12), ('head', 1, 5), ('middle', 0, 1),
    ('joint', 2, 7), ('joint', 8, 9), ('bottom', 0, 1), ('final', 0, 1),
])
def test_same_set_in_different_columns_cannot_prove_same_row(monkeypatch, where, i, j):
    sample = case()
    left, right = (getattr(sample, where)['cards'][n] for n in (i, j))
    left['character_id'], right['character_id'] = right['character_id'], left['character_id']
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('where,index,uid', [
    ('joint', 2, B[4]), ('joint', 3, A[3]), ('joint', 7, ROSTER[29]),
    ('bottom', 1, ROSTER[29]), ('final', 1, A[1]), ('middle', 3, None),
])
def test_any_trusted_contradiction_invalidates_the_scan(monkeypatch, where, index, uid):
    sample = case()
    getattr(sample, where)['cards'][index]['character_id'] = uid
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('uid', [A[0], B[1], '9999'])
def test_repeated_tail_cannot_reuse_an_earlier_member_or_add_an_outsider(monkeypatch, uid):
    sample = case()
    for observation in (sample.joint, sample.bottom, sample.final):
        observation['cards'][-1]['character_id'] = uid
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('where,index', [
    ('initial', 11), ('head', 4), ('middle', 4), ('joint', 1),
    ('joint', 8), ('bottom', 0), ('final', 0),
])
def test_missing_grid_cell_cannot_be_inferred_from_another_view(monkeypatch, where, index):
    sample = case()
    getattr(sample, where)['cards'].pop(index)
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('where,index', [
    ('initial', 11), ('head', 4), ('middle', 0), ('joint', 9), ('bottom', 1), ('final', 1),
])
def test_unknown_identity_in_a_required_complete_row_is_not_filled_in(monkeypatch, where, index):
    sample = case()
    getattr(sample, where)['cards'][index].update(trusted=False, character_id=None)
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('names', [
    ('head', 'joint', 'bottom', 'final'),                  # no independent middle
    ('head', 'middle', 'bottom', 'final'),                 # no adjacent B+C
    ('head', 'middle', 'joint'),                           # only one sighting of C
    ('head', 'joint', 'middle', 'bottom', 'final'),        # reversed sweep
    ('head', 'middle', 'head', 'joint', 'bottom', 'final'),
])
def test_gaps_jumpbacks_and_one_off_tail_are_not_a_complete_sweep(monkeypatch, names):
    sample = case()
    assert scan(monkeypatch, sample, sequence=[getattr(sample, name) for name in names])[1] is False


@pytest.mark.parametrize('where,y', [('head', 230), ('middle', 210), ('middle', 386)])
def test_joint_sightings_cannot_replace_an_unclipped_row(monkeypatch, where, y):
    sample = case()
    for c in getattr(sample, where)['cards']:
        c['box'][1] = y
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('where', ['initial', 'head', 'middle', 'joint', 'bottom', 'final'])
def test_no_unstable_frame_is_a_row_witness(monkeypatch, where):
    sample = case()
    getattr(sample, where)['stable'] = False
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('where,change', [
    ('initial', dict(boss_tab=2)), ('middle', dict(boss_tab=2)), ('final', dict(boss_tab=3)),
    ('initial', dict(selected=list(ROSTER[2:7]))), ('joint', dict(selected=list(ROSTER[2:7]))),
    ('bottom', dict(count=4)), ('initial', dict(page='battle')), ('middle', dict(page='battle')),
    ('joint', dict(filter='ALL')),
])
def test_cross_page_team_or_filter_evidence_is_never_used(monkeypatch, where, change):
    sample = case()
    getattr(sample, where).update(change)
    try:
        assert scan(monkeypatch, sample)[1] is False
    except BatchStopped as exc:
        assert str(exc) in ('effective_filter_changed', 'character_feedback_unknown')


@pytest.mark.parametrize('where,change', [
    ('head', dict(position=.11)), ('final', dict(position=.88)),
    ('head', dict(visible=False)), ('final', dict(can_scroll=False)),
])
def test_measured_endpoints_are_required(monkeypatch, where, change):
    sample = case()
    getattr(sample, where)['scrollbar'].update(change)
    assert scan(monkeypatch, sample)[1] is False


def test_restoring_all_remains_mandatory(monkeypatch):
    sample = case()
    sample.restore = 'EFFECTIVE_EFFECT'
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('size', [1, 8])
@pytest.mark.parametrize('tab', [1, 2, 3])
def test_one_row_has_two_bottom_reads_even_with_no_selected_members(monkeypatch, size, tab):
    sample = case()
    row = A[:size]
    sample.initial = view(.29, (249, row))
    sample.head = view(.009, (325, row))
    sample.final = view(.992, (336, row))
    sequence = (sample.head, view(.991, (339, row)), sample.final)
    for observation in (sample.initial, *sequence):
        observation.update(selected=[], count=0, boss_tab=tab)
        for card in observation['cards']:
            card['selected'] = False
    assert scan(monkeypatch, sample, sequence=sequence) == (tuple(sorted(row)), True)


def test_a_one_row_sweep_cannot_drop_the_other_opening_row(monkeypatch):
    sample = case()
    sequence = (sample.head, view(.991, (339, A)), view(.992, (336, A)))
    assert scan(monkeypatch, sample, sequence=sequence)[1] is False


@pytest.mark.parametrize('bad', [
    dict(boss_tab=None), dict(boss_tab=True), dict(boss_tab=4), dict(count=None),
    dict(count=2, selected=[A[0], A[0]]), dict(count=1, selected=[None]),
])
def test_persistently_unknown_team_is_not_accepted_as_stable(monkeypatch, bad):
    sample = case()
    for value in (sample.initial, sample.head, sample.middle, sample.joint, sample.bottom, sample.final):
        value.update(bad)
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('size', [1, 8])
def test_two_rows_still_need_a_complete_second_row_at_the_bottom(monkeypatch, size):
    sample = case()
    sample.initial = view(.25, (249, A), (396, B[:size]))
    sequence = (sample.head, view(.991, (331, B[:size])), view(.992, (333, B[:size])))
    assert scan(monkeypatch, sample, sequence=sequence) == (tuple(sorted(A+B[:size])), True)


@pytest.mark.parametrize('adjacent', [True, False])
def test_four_rows_require_a_witness_for_each_transition(monkeypatch, adjacent):
    sample = case(8)
    sample.middle['scrollbar']['position'] = .45
    sample.joint['scrollbar']['position'] = .74
    third = ROSTER[20:28]
    last = ROSTER[16:19]
    cropped = tuple(uid if i in (0, 1, 5, 7) else None for i, uid in enumerate(third))
    penultimate = view(.99, (209, cropped), (355, last)) if adjacent else view(.99, (355, last))
    sequence = (sample.head, sample.middle, sample.joint, penultimate, view(.992, (339, last)))
    ids, verified = scan(monkeypatch, sample, sequence=sequence)
    assert verified is adjacent
    if verified:
        assert ids == tuple(sorted(A+B+third+last))


@pytest.mark.parametrize('where', ['initial', 'joint'])
def test_an_entirely_offscreen_row_cannot_prove_adjacency(monkeypatch, where):
    sample = case()
    # Valid grid spacing, but the upper row ends at y=229, above the viewport.
    for i, card in enumerate(getattr(sample, where)['cards']):
        card['box'][1] = 99 if i < 8 else 245
    assert scan(monkeypatch, sample)[1] is False


@pytest.mark.parametrize('visible,eligible', [(88, False), (89, True)])
def test_bridge_meets_the_same_visible_height_as_detected_cards(monkeypatch, visible, eligible):
    sample = case()
    # The portrait detector requires at least 68% of a 130-pixel card.
    top = 240 - (130 - visible)
    for i, card in enumerate(sample.joint['cards']):
        card['box'][1] = top if i < 8 else top + 146
    assert scan(monkeypatch, sample)[1] is eligible


def test_reusing_the_same_bottom_observation_cannot_confirm_the_tail(monkeypatch):
    sample = case()
    sequence = (sample.head, sample.middle, sample.joint, sample.joint)
    assert scan(monkeypatch, sample, sequence=sequence)[1] is False


@pytest.mark.parametrize('change', [
    dict(stable=False), dict(boss_tab=2), dict(selected=list(ROSTER[2:7])), dict(count=4),
])
def test_even_complete_overlap_cannot_override_a_changed_owner(monkeypatch, change):
    sample = case()
    sample.head = view(.009, (249, A), (396, B))
    middle = view(.62, (249, B), (396, ROSTER[20:22]))
    middle.update(change)
    sequence = (sample.head, middle, sample.bottom, sample.final)
    assert scan(monkeypatch, sample, sequence=sequence)[1] is False


def test_a_clipped_tail_and_one_full_sighting_are_not_two_complete_sightings(monkeypatch):
    sample = case()
    sample.head = view(.009, (249, A), (396, B))
    middle = view(.62, (249, B), (396, ROSTER[20:22]))
    assert scan(monkeypatch, sample, sequence=(sample.head, middle, sample.final))[1] is False


def short_row(size=3):
    # A short Boss list stretches vertically. The downward swipes settle
    # with the same row clipped by 4-5px and the thumb 2px shy of its end.
    row = B[:size]
    sample = NS(initial=view(49/59, (249, row)), head=view(0., (325, row)),
                final=view(58/60, (236, row)), restore='ALL')
    sample.sweep = [sample.head, view(58/60, (236, row)), view(58/60, (235, row)), sample.final]
    return sample


@pytest.mark.parametrize('size', range(1, 8))
def test_boss_short_row_is_read_whole_before_elastic_clipping(monkeypatch, size):
    sample = short_row(size)
    # A role can already be selected by a different Boss team.
    for v in [sample.initial, *sample.sweep]:
        v['cards'][-1]['selected'] = True
    assert scan(monkeypatch, sample, sequence=sample.sweep) == (B[:size], True)


@pytest.mark.parametrize('index', range(5))
@pytest.mark.parametrize('change', ['unknown', 'missing', 'duplicate', 'swapped', 'selection', 'team', 'unstable'])
def test_boss_short_row_cannot_repair_conflicting_evidence(monkeypatch, index, change):
    sample = short_row()
    frame = [sample.initial, *sample.sweep][index]
    cards = frame['cards']
    if change == 'unknown':
        cards[1]['trusted'] = False
    elif change == 'missing':
        cards.pop()
    elif change == 'duplicate':
        cards[2]['character_id'] = B[1]
    elif change == 'swapped':
        cards[1]['character_id'], cards[2]['character_id'] = B[2], B[1]
    elif change == 'selection':
        cards[1]['selected'] = not cards[1]['selected']
    elif change == 'team':
        frame['boss_tab'] = 2
    else:
        frame['stable'] = False
    assert scan(monkeypatch, sample, sequence=sample.sweep)[1] is False


@pytest.mark.parametrize('change', [
    'full_width', 'two_reads', 'reused', 'not_anchored', 'head_clipped', 'not_near_bottom',
    'thumb_moving', 'too_clipped', 'second_row', 'no_selection', 'duplicate_everywhere', 'not_restored',
    'ambiguous_selection', 'members_only', 'invalid_tab', 'other_scrollbar',
])
def test_boss_short_row_does_not_weaken_normal_endpoint_checks(monkeypatch, change):
    sample = short_row(8 if change == 'full_width' else 3)
    if change == 'two_reads':
        sample.sweep.pop(1)
    elif change == 'reused':
        sample.sweep[1] = sample.final
    elif change == 'not_anchored':
        sample.initial = view(.83, (289, B[:3]))
    elif change == 'head_clipped':
        sample.sweep[0] = view(0., (239, B[:3]))
    elif change == 'not_near_bottom':
        for v in sample.sweep[1:]:
            v['scrollbar']['position'] = .85
    elif change == 'thumb_moving':
        sample.final['scrollbar']['position'] = 1.
    elif change == 'too_clipped':
        sample.sweep[1] = view(58/60, (233, B[:3]))
    elif change == 'second_row':
        sample.sweep[1] = view(58/60, (236, B), (382, A[:2]))
    elif change == 'ambiguous_selection':
        sample.sweep[1]['cards'][1]['selected'] = 0
    elif change == 'members_only':
        sample.head['members_only'] = True
    elif change == 'invalid_tab':
        sample.final['boss_tab'] = True
    elif change == 'other_scrollbar':
        sample.final['scrollbar']['formation_edge'] = 'bottom'
    elif change == 'no_selection':
        for v in [sample.initial, *sample.sweep]:
            v['cards'][0].pop('selected')
    elif change == 'duplicate_everywhere':
        for v in [sample.initial, *sample.sweep]:
            v['cards'][1]['character_id'] = B[0]
    elif change == 'not_restored':
        sample.restore = 'EFFECTIVE_EFFECT'
    assert scan(monkeypatch, sample, sequence=sample.sweep)[1] is False
