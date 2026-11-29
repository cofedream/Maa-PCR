"""Same-frame entrance evidence for a pending transfer with a partly hidden pillar."""
from hashlib import sha256

import numpy as np

from .screen_map_survey import _art, _columns, _has_deck, _match


def read_entry_gate(image, graph):
    """Read the occupied entrance only after the caller observes the expected next area."""
    if (not isinstance(graph, dict) or type(graph.get('region')) is not int
            or graph['region'] not in (2, 3) or not isinstance(image, np.ndarray)
            or image.shape != (720, 1280, 3) or image.dtype != np.uint8):
        return None
    area = graph['region']
    actor = graph.get('actor_template')
    survey, rails = graph.get('survey'), graph.get('rails')
    if (not isinstance(actor, str) or not actor or not isinstance(survey, dict)
            or survey.get('start', -1) is not None or not isinstance(rails, dict)):
        return None
    digest = sha256(image.tobytes()).hexdigest()
    if not all(record.get('frame_sha256') == digest for record in (graph, survey, rails)):
        return None

    columns = _columns(graph)
    if len(columns) < 2 or len(columns[0]) != 1:
        return None
    row = columns[0][0]
    current = graph['current']
    if row['id'] != current or row.get('kind') is not None or row['active']:
        return None
    x, y, width, _ = row['box']
    if abs(y-262) > 3 or not _has_deck(image, row, current):
        return None

    edges, pairs = graph.get('edges'), rails.get('pairs')
    if not isinstance(edges, list) or not isinstance(pairs, list):
        return None
    targets = set()
    adjacent = {node['id'] for node in columns[1] if node['active']
                and 344 <= node['box'][0]-x <= 356}
    for edge in edges:
        if (not isinstance(edge, (list, tuple)) or len(edge) != 2
                or any(type(v) is not int for v in edge) or edge[0] != current
                or edge[1] not in adjacent or edge[1] in targets):
            return None
        targets.add(edge[1])
    bright = {p['target'] for p in pairs if isinstance(p, dict) and p.get('source') == current
              and type(p.get('target')) is int and p.get('evidence') == 'bright_ribbon'
              and p.get('state') == 'connected'}
    if len(targets) < 2 or targets != bright:
        return None

    far = _match(image, _art('map_survey/area1_start_pillar_right.png'), x+108, y+22, 3,
                 minimum=.98, max_error=4)
    near = _art('map_survey/area1_start_pillar_left.png')
    # The near pillar's outer vertical face stays visible when the actor hides its cap.
    if far is None or near is None or _match(image, near[6:30, 1:5], far[0]-107, far[1]+62,
                                            1, minimum=.995, max_error=2) is None:
        return None
    folder = 'map_survey' if area == 2 else 'map_entry_gate'
    center = round(x+width/2)
    for side, top in (('upper', 205), ('lower', 555)):
        texture = _art(f'{folder}/area{area}_start_{side}.png')
        if _match(image, texture, center-48, top, 4, minimum=.98, max_error=3) is None:
            return None
    return dict(kind='occluded_entry_pillars', region=area, current=current, actor_template=actor,
                frame_sha256=digest, targets=sorted(targets))
