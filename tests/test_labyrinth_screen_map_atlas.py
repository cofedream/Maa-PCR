import pytest

from pcr_maa.labyrinth.decision_payload import build_request, verify_response
from pcr_maa.labyrinth.screen_map_atlas import ScreenMapAtlas


PLATFORMS = ((130, 230, None), (480, 130, 'event'), (480, 355, 'shop'),
             (830, 160, 'relic'), (830, 390, 'normal'), (1180, 240, 'boss'))
COLUMNS = ((0,), (1, 2), (3, 4), (5,))
EDGES = {(0, 1), (0, 2), (1, 3), (2, 4), (3, 5), (4, 5)}


def frame(visible, current, shift=0, serial=0, region=3):
    digest = str((serial, shift, current, region))
    ids = {i: (i + serial) * 2 for i in visible}
    def row(i):
        x, y, kind = PLATFORMS[i]
        return dict(id=ids[i], kind=kind, box=[x + shift, y, 90, 80])
    complete_columns = [[ids[i] for i in col] for col in COLUMNS if set(col) <= ids.keys()]
    pairs = [dict(source=ids[left], target=ids[right],
                  state='connected' if (left, right) in EDGES else 'disconnected')
             for lefts, rights in zip(COLUMNS, COLUMNS[1:]) for left in lefts for right in rights
             if left in ids and right in ids]
    return dict(region=region, current=ids[current], nodes=[row(i) for i in visible],
                edges=[[ids[a], ids[b]] for a, b in sorted(EDGES) if a == current and b in ids],
                frame_sha256=digest,
                rails=dict(frame_sha256=digest, pairs=pairs),
                survey=dict(frame_sha256=digest, start=ids.get(0),
                            end=ids.get(5), columns=complete_columns))


def test_repeated_platforms_one_row_apart_cannot_be_registered_as_the_same_start():
    atlas = ScreenMapAtlas('restarted-region-two')
    first = atlas.observe(frame(range(5), 0, region=2))
    assert first['block_id'] == 20001
    another = frame(range(5), 0, serial=1, region=2)
    another['survey']['start'] = None
    for row in another['nodes']:
        row['box'][1] += 175
    observed = atlas.observe(another)
    assert 'block_id' not in observed and not observed['complete'] and 'service_map' not in observed


def test_merge_overlapping_frames_and_update_local_service_ids_without_panning_again():
    atlas = ScreenMapAtlas('same-run')
    first = atlas.observe(frame(range(5), 0))
    assert not first['complete']
    old_ids = [row['block_id'] for row in first['nodes']]
    # The actor has advanced, the camera moved, and every local node was renumbered.
    second = atlas.observe(frame(range(1, 6), 1, -300, 10))
    assert second['complete']
    assert [r['block_id'] for r in second['nodes'][:4]] == old_ids[1:]
    current = second['block_id']
    assert current == old_ids[1]
    rows = {r['block_id']: r for r in second['service_map']}
    assert [r['column'] for r in rows.values()] == [1, 2, 2, 3, 3, 4]
    assert [uid for uid, row in rows.items() if row['cleared']] == [old_ids[0], current]
    assert rows[current]['next_block_ids'] == [old_ids[3]]
    common = dict(enter_id=99, region=3, difficulty=2, gold=280, block_id=current,
                  owned_unit_ids=[100101], owned_relic_ids=[801])
    request = build_request('path', common, dict(map_complete=True, map=second['service_map']), 'route')
    reply = dict(request_id='route', action='move', next_block_id=old_ids[3])
    assert verify_response(request, reply) == reply
    again = atlas.observe(frame(range(1, 6), 3, -300, 12))
    assert again['complete'] and again['block_id'] == old_ids[3]


@pytest.mark.parametrize('fault', ['start', 'end', 'column', 'missing_edge', 'unknown_edge',
                                   'unknown_type', 'wrong_digest', 'isolated', 'late_resume'])
def test_incomplete_observation_uses_local_path(fault):
    graph = frame(range(6), 5 if fault == 'late_resume' else 0)
    if fault in ('start', 'end'):
        graph['survey'][fault] = None
    elif fault == 'column':
        graph['survey']['columns'][1].pop()
    elif fault == 'missing_edge':
        graph['rails']['pairs'] = [r for r in graph['rails']['pairs'] if r['state'] != 'disconnected']
    elif fault == 'unknown_edge':
        next(r for r in graph['rails']['pairs'] if r['state'] == 'disconnected')['state'] = 'unknown'
    elif fault == 'unknown_type':
        graph['nodes'][2]['kind'] = None
    elif fault == 'wrong_digest':
        graph['survey']['frame_sha256'] += 'old'
    elif fault == 'isolated':
        for r in graph['rails']['pairs']:
            if r['target'] == graph['nodes'][3]['id']:
                r['state'] = 'disconnected'
    result = ScreenMapAtlas('test').observe(graph)
    assert not result['complete'] and 'service_map' not in result
    assert all(r['block_id'] > 0 for r in result['nodes'])


def test_mid_run_resume_can_recover_a_unique_history_from_verified_edges():
    result = ScreenMapAtlas('resume').observe(frame(range(6), 3))
    assert result['complete']
    assert [row['block_type'] for row in result['service_map'] if row['cleared']] == [1, 5, 6]


def test_area_length_confirms_end_only_with_start_and_exhaustive_contiguous_columns():
    observed = frame(range(6), 0)
    observed['survey'].update(end=None, expected_columns=4, map_layout_version='test-master')
    assert ScreenMapAtlas(1).observe(observed)['complete']
    observed['survey']['expected_columns'] = 5
    assert not ScreenMapAtlas(2).observe(observed)['complete']
    observed['survey'].update(expected_columns=4, start=None)
    assert not ScreenMapAtlas(3).observe(observed)['complete']


def test_an_unregistered_scene_cannot_inherit_ready_map_or_spoof_saved_id():
    atlas = ScreenMapAtlas(21)
    assert atlas.observe(frame(range(6), 0))['complete']
    lone = frame((2,), 2)
    lone.update(complete=True, service_map=[{}], block_id=17)
    lone['nodes'][0]['block_id'] = 17
    result = atlas.observe(lone)
    assert not result['complete'] and 'service_map' not in result and 'block_id' not in result
    assert 'block_id' not in result['nodes'][0]


def test_conflicting_bridge_invalidates_complete_map_and_region_evidence_is_separate():
    atlas = ScreenMapAtlas(22)
    assert atlas.observe(frame(range(6), 0))['complete']
    another = frame(range(6), 0, serial=4)
    next(r for r in another['rails']['pairs'] if r['state'] == 'disconnected')['state'] = 'connected'
    assert not atlas.observe(another)['complete']
    assert not atlas.observe(frame(range(5), 0, region=4))['complete']
