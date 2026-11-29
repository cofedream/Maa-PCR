"""Track the actor's physical column from a visible START and verified one-column moves."""
from .screen_map_registration import _bright_neighbours, _nodes, landed, landed_after_encounter, same_position
from .screen_move_resume import _digest


# National master labyrinth_map_bg_data and the area survey must agree.
_RELIC_AREAS = {1: 6, 2: 7}
_LAYOUT = '202611131613'


def _reading(graph, run_id):
    return (isinstance(graph, dict) and isinstance(run_id, str) and len(run_id) == 32
            and all(c in '0123456789abcdef' for c in run_id)
            and type(graph.get('region')) is int and graph['region'] in _RELIC_AREAS
            and _digest(graph.get('frame_sha256')) and bool(_nodes(graph)))


def _bound(graph, run_id):
    if not _reading(graph, run_id):
        return None
    receipt = graph.get('route_column')
    if (isinstance(receipt, dict) and receipt.get('run_id') == run_id
            and receipt.get('region') == graph['region']
            and type(receipt.get('column')) is int and 1 <= receipt['column'] <= _RELIC_AREAS[graph['region']]
            and _digest(receipt.get('start_frame')) and receipt.get('frame') == graph['frame_sha256']):
        return receipt
    return None


def _on_same_platform(source, observed):
    old, new = _nodes(source), _nodes(observed)
    if not old or not new or abs(old[source['current']][1] - new[observed['current']][1]) > 26:
        return False
    return (source.get('frame_sha256') == observed.get('frame_sha256') and source.get('current') == observed.get('current')
            or same_position(source, observed))


def _one_step(source, target):
    nodes = _nodes(source)
    rows = {row['id']: row for row in source['nodes']} if nodes else {}
    if type(target) is not int or target not in _bright_neighbours(source, rows):
        return False
    return 344 <= nodes[target][0] - nodes[source['current']][0] <= 356


def column_for(graph, progress, historical=None):
    """Anchor the observed tile without advancing on repeated reads of a pending landing."""
    run_id = progress.get('run_id')
    if not _reading(graph, run_id):
        return None
    frame, region = graph['frame_sha256'], graph['region']
    survey = graph.get('survey') or {}
    if (survey.get('frame_sha256') == frame and survey.get('map_layout_version') == _LAYOUT
            and survey.get('expected_columns') == _RELIC_AREAS[region] and type(survey.get('start')) is int
            and survey['start'] == graph['current'] and graph.get('actor_template')):
        return dict(run_id=run_id, region=region, start_frame=frame, column=1, frame=frame)

    move = progress.get('move_target') or {}
    origin = move.get('map') or {}
    position = progress.get('position') or {}
    # An old checkpoint can supply a source graph reconstructed from the original SDK receipts.
    # Its column belongs only to this saved source frame, never to an arbitrary recent log entry.
    if historical and origin.get('frame_sha256') == historical.get('frame_sha256') and _bound(historical, run_id):
        origin = dict(origin, route_column=historical['route_column'])
    prior = _bound(origin, run_id)
    if (not prior and _reading(origin, run_id) and _bound(position, run_id) and origin['region'] == position['region']
            and _on_same_platform(position, origin)):
        prior = position['route_column']
    if prior and prior['region'] == region:
        target = move.get('target')
        if _one_step(origin, target) and _nodes(origin)[target][2] == move.get('kind'):
            same = _on_same_platform(origin, graph)
            encounter = move.get('encounter') or {}
            entered = (encounter.get('kind') == move.get('kind') and bool(encounter.get('scene'))
                       and _digest(encounter.get('frame')))
            matching_row = abs(_nodes(origin)[target][1] - _nodes(graph)[graph['current']][1]) <= 26
            if (matching_row and prior['column'] < _RELIC_AREAS[region]
                    and (landed(origin, graph, target) or entered and landed_after_encounter(move, graph))):
                return None if same else dict(prior, column=prior['column'] + 1, frame=frame)
            if same:
                return dict(prior, frame=frame)
    if _bound(position, run_id) and position['region'] == region and _on_same_platform(position, graph):
        return dict(position['route_column'], frame=frame)
    return None


def terminal_relic(graph, target):
    """Identify the sole reachable centre relic one measured step after the penultimate column."""
    receipt = graph.get('route_column') or {}
    bound = _bound(graph, receipt.get('run_id'))
    if not bound or bound['column'] + 1 != _RELIC_AREAS[graph['region']]:
        return False
    survey = graph.get('survey') or {}
    nodes = _nodes(graph)
    rows = {row['id']: row for row in graph['nodes']}
    if (survey.get('frame_sha256') != graph['frame_sha256'] or survey.get('map_layout_version') != _LAYOUT
            or survey.get('expected_columns') != _RELIC_AREAS[graph['region']] or not _one_step(graph, target)
            or _bright_neighbours(graph, rows) != {target} or nodes[target][2] != 'relic'):
        return False
    x, y, _, _ = nodes[target]
    return (abs(y + 134 - 395) <= 17 and all(i == target or cx < x - 50
                                             for i, (cx, _, _, _) in nodes.items()))
