from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth.screen_map_progress import column_for, terminal_relic


RUN = '1234567890abcdef' * 2


def _graph(label, current, *, start=False):
    digest = sha256(label.encode()).hexdigest()
    layout = [(215, 262, None), (565, 88, 'event'), (565, 263, 'normal'),
              (565, 429, 'link'), (915, 248, 'relic')]
    choices = [1, 2, 3] if current == 0 else [4]
    nodes = [dict(id=i, kind=None if i == current else kind, box=[x, y, 149, 166], active=i in choices)
             for i, (x, y, kind) in enumerate(layout)]
    return dict(region=2, current=current, frame_sha256=digest, actor_template='labyrista', nodes=nodes,
                edges=[[current, uid] for uid in choices],
                rails=dict(frame_sha256=digest, pairs=[dict(source=current, target=uid, state='connected',
                                                            evidence='bright_ribbon') for uid in choices]),
                survey=dict(frame_sha256=digest, start=current if start else None, expected_columns=7,
                            map_layout_version='202611131613'))


def test_screen_position_survives_repeated_observations_of_one_selected_encounter():
    source = _graph('actual-start', 0, start=True)
    source['route_column'] = column_for(source, {'run_id': RUN})
    assert source['route_column']['column'] == 1
    move = dict(map=source, target=1, kind='event', encounter=dict(kind='event', scene='event', frame='3' * 64))
    progress = dict(run_id=RUN, move_target=move)
    observed = _graph('arrived', 1)
    previous = column_for(observed, progress)
    assert previous == dict(run_id=RUN, region=2, start_frame=source['frame_sha256'], column=2, frame=observed['frame_sha256'])
    resumed = dict(observed, route_column=previous)
    again = _graph('re-entered', 1)
    assert column_for(again, dict(progress, position=resumed)) == dict(previous, frame=again['frame_sha256'])
    assert column_for(again, dict(run_id=RUN, position=resumed)) == dict(previous, frame=again['frame_sha256'])
    assert column_for(again, dict(run_id='f'*32, position=resumed)) is None
    assert column_for(observed, dict(progress, move_target=dict(move, target=2, kind='normal'))) is None


def test_only_the_exact_archived_move_can_supply_a_missing_old_column():
    original = _graph('old-source', 0)
    history = dict(original, route_column=dict(run_id=RUN, region=2, start_frame='1'*64,
                                               frame=original['frame_sha256'], column=5))
    move = dict(map=original, target=1, kind='event',
                encounter=dict(kind='event', scene='event', frame='4'*64))
    observed = _graph('after-event', 1)
    progress = dict(run_id=RUN, move_target=move)
    proof = column_for(observed, progress, history)
    assert proof is not None and proof['column'] == 6 and proof['frame'] == observed['frame_sha256']
    assert column_for(observed, progress, dict(history, frame_sha256='2'*64)) is None
    assert column_for(observed, dict(progress, run_id='d'*32), history) is None
    assert terminal_relic(dict(observed, route_column=proof), 4)


@pytest.mark.parametrize('invalid', ['old-frame', 'short-route', 'false-branch', 'side-tile', 'stale-rails', 'wrong-region'])
def test_last_relic_needs_the_current_penultimate_column_and_unique_central_bright_edge(invalid):
    graph = _graph('permitted', 1)
    graph['route_column'] = dict(run_id=RUN, region=2, start_frame='1'*64, frame=graph['frame_sha256'], column=6)
    assert terminal_relic(graph, 4)
    changed = deepcopy(graph)
    if invalid == 'old-frame':
        changed['route_column']['frame'] = '0'*64
    elif invalid == 'short-route':
        changed['route_column']['column'] = 5
    elif invalid == 'false-branch':
        changed['nodes'][4]['active'] = False
    elif invalid == 'side-tile':
        changed['nodes'][4]['box'][1] = 425
    elif invalid == 'stale-rails':
        changed['rails']['frame_sha256'] = '1'*64
    else:
        changed['region'] = 1
    assert not terminal_relic(changed, 4)


def test_r190_archived_gui_moves_and_independent_event_arrival():
    folder = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not folder:
        pytest.skip('requires the original two GUI runs and the frozen R190 checkpoint')
    from pcr_maa.labyrinth.screen_map_history import read_area_map_history

    archive = Path(folder).parents[2]
    directory = archive / 'lab-screen-run/direct-event-r190'
    original = archive / 'lab-onsite/audit/guild5-close_joined-r190-private.json'
    checkpoint = json.loads(original.read_text(encoding='utf-8'))
    attempt = json.loads((directory / 'attempt-1-7m.json').read_text(encoding='utf-8'))
    store = SimpleNamespace(**{key: checkpoint[key] for key in ('run_id', 'state', 'revision', 'binding', 'pending')})
    assert checkpoint['revision'] == 190 and attempt['source_revision'] == 190
    route = read_area_map_history(archive / 'integration/lab/app', store)
    assert route and [step['kind'] for step in route['steps']] == ['link', 'normal', 'relic', 'normal']
    recovered = route['graph']
    assert recovered['route_column']['column'] == 5
    native = next(row for row in attempt['maps'] if row['task_id'] == 200000248)
    graph = native['graph']
    assert graph['frame_sha256'] == attempt['map_after_notice_frame'] == attempt['sidecar']['after']['frame']
    assert (graph['region'], graph['unit_count'], graph['relic_count'], graph['gold']) == (2, 17, 3, 6380)
    progress = column_for(graph, store.state, recovered)
    assert progress and progress['column'] == 6 and progress['start_frame'] == recovered['route_column']['start_frame']
    enriched = dict(graph, route_column=progress)
    assert graph['edges'] == [[0, 3]] and terminal_relic(enriched, 3)
    assert column_for(graph, dict(store.state, position=enriched), recovered) == progress
    wrong = deepcopy(store.state)
    wrong['move_target']['target'] = 4  # The lower EVENT shares the selected upper tile's type.
    assert column_for(graph, wrong, recovered) is None
