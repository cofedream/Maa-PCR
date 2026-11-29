"""Representative arrivals for R230. Only the departure graph is a recorded game observation."""
from copy import deepcopy
from hashlib import sha256


def make_arrivals(row, *, tile=None):
    """Model the actor at the selected platform, or its adjacent EVENT for a negative case."""
    move = row['state']['move_target']
    origin = move['map']
    current = move['target'] if tile is None else tile
    assert (origin['region'], origin['unit_count'], origin['gold'], origin['relic_count']) == (3, 18, 7160, 4)
    assert [origin['current'], current] in origin['edges']
    assert next(node['kind'] for node in origin['nodes'] if node['id'] == move['target']) == 'relic'

    # Both possible destinations already have observable grey rails in the source.
    # The fixture lights those connections after arrival and supplies the expected +1 HUD.
    arrivals = []
    for read_id, shift in [(701, -2), (702, 1), (703, 0), (704, -1), (705, 0), (706, 1)]:
        graph = deepcopy(origin)
        frame = sha256(f'representative-r230/{current}/{read_id}'.encode()).hexdigest()
        graph.update(current=current, frame_sha256=frame, relic_count=5)
        graph.pop('relic_mark_counts', None)
        graph['survey']['frame_sha256'] = graph['rails']['frame_sha256'] = frame
        choices = []
        for rail in graph['rails']['pairs']:
            if rail['state'] != 'connected':
                continue
            if rail['source'] == current:
                rail['evidence'] = 'bright_ribbon'
                choices.append(rail['target'])
            else:
                rail['evidence'] = 'grey_ribbon'
        assert choices
        graph['edges'] = [[current, target] for target in choices]
        for node in graph['nodes']:
            node['box'][0] += shift
            node['active'] = node['id'] in choices
            if node['id'] == current:
                node['kind'] = None  # The actor covers the occupied glyph.
        position = {k: graph[k] for k in ('region', 'current', 'edges', 'nodes')}
        hud = {k: graph[k] for k in ('region', 'total_areas', 'unit_count', 'gold', 'relic_count')}
        arrivals.append(dict(scene='map', handler='map', frame=frame, map_read_id=read_id,
                             map=graph, choices=choices, position=position, **hud))
    return arrivals
