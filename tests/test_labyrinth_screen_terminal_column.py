from hashlib import sha256

import pytest

from pcr_maa.labyrinth.screen_map_atlas import ScreenMapAtlas
from pcr_maa.labyrinth.screen_map_survey import LAYOUT_VERSION


KINDS = ('start', 'normal', 'event', 'ex', 'link', 'shop', 'relic')


def view(region, current, fault=None):
    count = 6 if region == 1 else 7
    first = min(max(0, current - 1), count - 4)
    local = {i: current * 10 + i - first for i in range(first, first + 4)}
    digest = sha256(f'{region}/{current}'.encode()).hexdigest()
    rows = []
    for col, index in local.items():
        kind = 'relic' if col == count - 1 else KINDS[col]
        x = 45 + (col - first) * 350
        if fault == 'wide_step' and col >= 2:
            x += 26
        rows.append(dict(id=index, kind=None if col == current else kind,
                         box=[x, 235 if col % 2 else 355, 90, 100],
                         active=col == current + 1))
    edges = [[local[current], local[current + 1]]]
    survey = dict(frame_sha256=digest, map_layout_version=LAYOUT_VERSION,
                  expected_columns=count, start=local.get(0), columns=[])
    if fault == 'no_start':
        survey['start'] = None
    elif fault == 'broken_chain' and current == 2:
        edges.clear()
    elif fault == 'unbound_current_digest' and current == count - 2:
        survey['frame_sha256'] = 'f' * 64
    elif fault == 'layout_conflict' and current == count - 2:
        survey['expected_columns'] += 1
    elif fault == 'relic_not_lit' and current == count - 2:
        rows[-1]['active'] = False
    elif fault == 'no_current_edge' and current == count - 2:
        edges.clear()
    elif fault == 'extra_last_platform' and count - 1 in local:
        rows.append(dict(rows[-1], id=1000 + current, box=[rows[-1]['box'][0], 510, 90, 100]))
    return dict(region=region, current=local[current], nodes=rows, edges=edges,
                frame_sha256=digest, survey=survey)


def path(region, fault=None):
    atlas = ScreenMapAtlas('one-run')
    count = 6 if region == 1 else 7
    for current in range(count - 1):
        graph = view(region, current, fault)
        graph['terminal_column'] = {'target': -100}
        result = atlas.observe(graph)
        if current != count - 2:
            assert 'terminal_column' not in result
    return result


@pytest.mark.parametrize(('region', 'column'), [(1, 6), (2, 7)])
def test_relic_at_final_column_with_a_witnessed_path_and_partial_topology(region, column):
    result = path(region)
    target = next(row for row in result['nodes'] if row['kind'] == 'relic')
    assert result['terminal_column'] == dict(
        target=target['id'], start_block_id=region * 10000 + 1, block_id=target['block_id'],
        column=column, layout_version=LAYOUT_VERSION, frame_sha256=result['frame_sha256'])
    assert not result['complete']


@pytest.mark.parametrize('fault', ['no_start', 'broken_chain', 'wide_step', 'unbound_current_digest',
                                   'layout_conflict', 'relic_not_lit', 'no_current_edge', 'extra_last_platform'])
def test_unverified_last_column_is_not_returned(fault):
    assert 'terminal_column' not in path(2, fault)


def test_midrun_restart_cannot_inherit_column_from_previous_atlas():
    proven = path(2)
    assert 'terminal_column' in proven
    assert 'terminal_column' not in ScreenMapAtlas('restarted').observe(proven)
