"""R448's same-camera fork has two lit EVENTs separated by 175 pixels."""
from copy import deepcopy
import json
import os
from pathlib import Path

import pytest

from pcr_maa.labyrinth.screen_map import _corresponding_target


def planned_map():
    # Measured boxes from the original final successful map read, SDK task 200001056.
    boxes = (
        ('ex', [69,67,150,171]), (None, [215,87,149,166]),
        ('normal', [215,261,144,168]), ('normal', [215,436,144,168]),
        ('event', [565,88,149,165]), ('event', [565,263,149,165]),
        ('event', [564,438,149,126]), ('normal', [915,86,144,168]),
        ('normal', [915,261,144,168]), ('normal', [915,436,144,168]),
    )
    nodes = [dict(id=i, kind=kind, box=box, active=i in (4,5)) for i,(kind,box) in enumerate(boxes)]
    return dict(region=4, actor_template='labyrista', current=1, edges=[[1,4],[1,5]], nodes=nodes)


@pytest.mark.parametrize('target,expected_row',[(4,88),(5,263)])
def test_separate_lit_events_stay_on_the_selected_row(target,expected_row):
    before = planned_map()
    result = _corresponding_target(before,target,deepcopy(before))
    assert result == before['nodes'][target] and result['box'][1] == expected_row


def test_unrelated_landmark_can_disappear_and_frame_local_ids_can_change():
    before = planned_map()
    fresh = deepcopy(before)
    fresh['nodes'].pop(0)
    for row in fresh['nodes']:
        row['id'] -= 1
    fresh['current'] -= 1
    fresh['edges'] = [[0,3],[0,4]]
    result = _corresponding_target(before,4,fresh)
    assert result and result['id'] == 3 and result['box'] == before['nodes'][4]['box']


@pytest.mark.parametrize('change', [
    'only_middle_lit', 'upper_went_dark', 'different_kind', 'wrong_row',
    'duplicate_endpoint', 'different_actor', 'source_moved', 'different_region', 'different_source_edge',
    'planned_lower_dark',
])
def test_other_event_cannot_replace_the_planned_upper_event(change):
    before = planned_map()
    fresh = deepcopy(before)
    target = 4
    if change == 'only_middle_lit':
        fresh['edges'] = [[1,5]]
    elif change == 'upper_went_dark':
        fresh['nodes'][4]['active'] = False
    elif change == 'different_kind':
        fresh['nodes'][4]['kind'] = 'link'
    elif change == 'wrong_row':
        fresh['nodes'][4]['box'][1] += 175
    elif change == 'duplicate_endpoint':
        fresh['nodes'].append(dict(fresh['nodes'][4],id=10))
        fresh['edges'].append([1,10])
    elif change == 'different_actor':
        fresh['actor_template'] = 'saren'
    elif change == 'source_moved':
        fresh['nodes'][fresh['current']]['box'][1] += 175
    elif change == 'different_region':
        fresh['region'] = 5
    elif change == 'different_source_edge':
        fresh['edges'] = [[2,4],[1,5]]
    elif change == 'planned_lower_dark':
        target = 6
        fresh['nodes'][6]['active'] = True
        fresh['edges'].append([1,6])
    assert _corresponding_target(before,target,fresh) is None


def test_recheck_four_archived_r448_plans_without_whole_map_alignment():
    folder = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    root = Path(folder).parents[2] if folder else Path(__file__).resolve().parents[1]/'.runtime/clan-nov28'
    archive = root/'lab-onsite/audit/guild5-none-r448-private.json'
    if not archive.is_file():
        pytest.skip('original R448 checkpoint with four map reads is not installed')
    ledger = json.loads(archive.read_text(encoding='utf-8-sig'))
    assert ledger['revision'] == 448
    expected = {200000903,200000954,200001005,200001056}
    maps = {}
    for refused in ledger['guard_miss_receipts'].values():
        before = refused['original']['before']
        tid = before['map_read_id']
        if tid in expected:
            assert refused['original']['action'] == dict(type='move',target=4,kind='event')
            assert refused['evidence']['native']['input_execution'] == 'not_sent'
            maps[tid] = before['map']
    assert set(maps) == expected and len({g['frame_sha256'] for g in maps.values()}) == 4
    for original in maps.values():
        for fresh in maps.values():
            result = _corresponding_target(original,4,fresh)
            assert result and result['kind'] == 'event' and result['box'] == [565,88,149,165]
