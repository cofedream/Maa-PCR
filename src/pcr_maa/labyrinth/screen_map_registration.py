"""Register two local 1280x720 map observations. Node IDs belong to one frame only."""


_MAP_BOUNDS = (0, 80, 1280, 610)
# Actor and node artwork use different lower crops (131/166/172 pixels on
# the saved region-2 map). Their upper edges stay aligned within a row.
_X_TOLERANCE = 16
_Y_TOLERANCE = 26


def _nodes(observation):
    if not isinstance(observation, dict) or type(observation.get('current')) is not int:
        return {}
    result = {}
    rows = observation.get('nodes')
    if not isinstance(rows, (tuple, list)):
        return {}
    for row in rows:
        if not isinstance(row, dict):
            return {}
        index, box, kind = row.get('id'), row.get('box'), row.get('kind')
        if (type(index) is not int or index in result or not isinstance(box, (tuple, list))
                or len(box) != 4 or any(type(v) is not int for v in box)
                or kind is not None and type(kind) not in (str, int)):
            return {}
        x, y, w, h = box
        # Four-platform columns can extend behind the upper/lower HUD. A
        # positive detector hit remains usable there; its absence does not.
        if w <= 0 or h <= 0 or x < 0 or x + w > 1280 or y < 0 or y + h > 720:
            return {}
        if isinstance(kind, str):
            kind = kind.strip().lower()
        if kind in (0, '', 'unknown'):
            kind = None
        result[index] = (x + w / 2, y, kind, box)
    return result if observation['current'] in result else {}


def _fully_visible(box, dx, dy):
    x, y, w, h = box
    left, top, right, bottom = _MAP_BOUNDS
    return (left + _X_TOLERANCE <= x + dx and x + dx + w <= right - _X_TOLERANCE
            and top + _Y_TOLERANCE <= y + dy and y + dy + h <= bottom - _Y_TOLERANCE)


def _overlap(old, new, dx, dy, previous_actor):
    mapping, used = {}, set()
    for index, (x, y, kind, box) in old.items():
        hits = [key for key, (nx, ny, _, _) in new.items()
                if abs(x + dx - nx) <= _X_TOLERANCE and abs(y + dy - ny) <= _Y_TOLERANCE]
        if not hits:
            # An occupied tile can be observed exclusively from the actor and
            # front face. Once vacated it may have no recognisable glyph.
            if (index != previous_actor or kind is not None) and _fully_visible(box, dx, dy):
                return None
            continue
        if len(hits) != 1 or hits[0] in used:
            return None
        key = hits[0]
        new_kind = new[key][2]
        if kind is not None and new_kind is not None:
            if kind != new_kind:
                return None
        mapping[index] = key
        used.add(key)
    if any(_fully_visible(box, -dx, -dy) for key, (_, _, _, box) in new.items() if key not in used):
        return None
    return mapping


def _align(old, new, dx, dy, previous_actor):
    mapping = _overlap(old, new, dx, dy, previous_actor)
    if not mapping or len(mapping) < 3:
        return None
    labels = {old[i][2] for i, j in mapping.items() if old[i][2] is not None and old[i][2] == new[j][2]}
    matched_x = [old[i][0] for i in mapping]
    matched_y = [old[i][1] for i in mapping]
    # A single row of identical platforms can recur after a one-column pan.
    # Require a shared label and independently recognisable local geometry or
    # a second label. Both comparisons need landmarks beyond the player icon.
    if (not labels or max(matched_x) - min(matched_x) <= 90
            or (len(labels) < 2 and max(matched_y) - min(matched_y) <= 90)):
        return None
    return mapping


def _registrations(before, after):
    old, new = _nodes(before), _nodes(after)
    if (not old or not new
            or type(before.get('region')) is not int or type(after.get('region')) is not int
            or not 1 <= before['region'] <= 5 or before['region'] != after['region']):
        return
    # The region camera scrolls horizontally. Different artwork can shift a
    # platform's detected top within its row; that tolerance already belongs
    # to _overlap. Translating all rows makes a repeated fork look ambiguous.
    shifts = {nx - x for x, y, kind, _ in old.values() if kind is not None
              for nx, ny, new_kind, _ in new.values()
              if new_kind == kind and abs(ny - y) <= _Y_TOLERANCE}
    for dx in shifts:
        mapping = _align(old, new, dx, 0, before['current'])
        if mapping is not None:
            yield mapping


def correspondence(before, after):
    """Return one unambiguous platform correspondence across two viewports."""
    found = None
    for mapping in _registrations(before, after):
        if found is not None and found != mapping:
            return None
        found = mapping
    return found


def _position_matches(before, after, target):
    if type(target) is not int:
        return False
    matched = False
    for mapping in _registrations(before, after):
        if mapping.get(target) != after['current']:
            return False
        matched = True
    return matched


def landed(before_map, after_map, target_index):
    """Confirm the new visible player anchor sits on the originally selected platform."""
    return (isinstance(before_map, dict) and before_map.get('current') != target_index
            and _position_matches(before_map, after_map, target_index))


def same_position(before_map, after_map):
    """Re-locate the saved player anchor within the same independently bound run."""
    return isinstance(before_map, dict) and _position_matches(before_map, after_map, before_map.get('current'))


def _bright_neighbours(graph, rows):
    actor = graph['current']
    edges, rails = graph.get('edges'), graph.get('rails')
    if (not isinstance(edges, list) or not isinstance(rails, dict)
            or rails.get('frame_sha256') != graph['frame_sha256'] or not isinstance(rails.get('pairs'), list)):
        return set()
    choices = set()
    for edge in edges:
        if not isinstance(edge, list) or len(edge) != 2:
            return set()
        source, dest = edge
        if (type(source) is not int or type(dest) is not int or source != actor or dest == actor
                or dest not in rows or rows[dest].get('active') is not True or dest in choices):
            return set()
        witnesses = [p for p in rails['pairs'] if isinstance(p, dict) and p.get('source') == source
                     and p.get('target') == dest]
        if (len(witnesses) != 1 or witnesses[0].get('evidence') != 'bright_ribbon'
                or witnesses[0].get('state') != 'connected'):
            return set()
        choices.add(dest)
    if any(isinstance(p, dict) and p.get('source') == actor and p.get('evidence') == 'bright_ribbon'
           and p.get('target') not in choices for p in rails['pairs']):
        return set()
    return choices


def _column_observation(graph, points, anchor):
    survey = graph.get('survey')
    if (not isinstance(survey, dict) or survey.get('frame_sha256') != graph['frame_sha256']
            or not isinstance(survey.get('columns'), list)):
        return None
    visible = {i for i, p in points.items() if abs(p[0]-points[anchor][0]) <= 90}
    complete = False
    for col in survey['columns']:
        if not isinstance(col, list) or not all(type(i) is int for i in col):
            return None
        if visible.intersection(col):
            if set(col) != visible or len(col) != len(visible):
                return None
            complete = True
    return visible, complete


def _independent_fork_landmark(old, new, mapping, column, source, possible, after_map, dx):
    if any(i not in column and old[i][2] is not None and old[i][2] == new[j][2]
           and abs(new[j][0]-old[i][0]-dx)<=8 and abs(new[j][1]-old[i][1])<=12
           for i, j in mapping.items()):
        return True
    # A freshly seen incoming lit rail can identify the just-vacated source
    # when its glyph was hidden by the character in the original view.
    old_source_now = mapping.get(source)
    return old_source_now is not None and any(
        isinstance(p, dict) and p.get('source') == old_source_now and p.get('target') == possible
        and p.get('state') == 'connected' and p.get('evidence') == 'bright_ribbon'
        for p in after_map['rails']['pairs'])


def landed_at_single_exit(move_target, after_map):
    """One observation of a completed encounter, with a newly lit landmark one column ahead.

    The transaction owner must verify the encounter and match two independent
    return reads. This evidence locates the player; only the map reader decides
    whether a new edge to the landmark is clickable.
    """
    from .screen_move_resume import _digest

    if not isinstance(move_target, dict):
        return None
    before = move_target.get('map')
    old, new = _nodes(before), _nodes(after_map)
    target = move_target.get('target')
    if not old or not new or type(target) is not int or target not in old:
        return None
    source, actor = before['current'], after_map['current']
    encounter = move_target.get('encounter')
    if not isinstance(encounter, dict):
        return None
    kind = old[target][2]
    known = {'normal', 'ex', 'link', 'event', 'relic', 'shop', 'boss'}
    frames = (before.get('frame_sha256'), encounter.get('frame'), after_map.get('frame_sha256'))
    if (type(before.get('region')) is not int or not 1 <= before['region'] <= 5
            or type(after_map.get('region')) is not int or before['region'] != after_map['region']
            or not all(map(_digest, frames)) or len(set(frames)) != 3
            or not isinstance(before.get('actor_template'), str) or not before['actor_template']
            or before['actor_template'] != after_map.get('actor_template')
            or kind not in known or move_target.get('kind') != kind or encounter.get('kind') != kind
            or not isinstance(encounter.get('scene'), str) or not encounter['scene']
            or new[actor][2] not in (None, kind)):
        return None
    old_rows = {row['id']: row for row in before['nodes']}
    new_rows = {row['id']: row for row in after_map['nodes']}
    if (_bright_neighbours(before, old_rows) != {target}
            or not 260 <= old[target][0] - old[source][0] <= 450
            or abs(new[actor][1] - old[target][1]) > _Y_TOLERANCE):
        return None

    # These are adjacent columns, measured from the selected old platform
    # and from the new actor, respectively. Nothing in between can be skipped.
    def next_platform(points, current):
        ahead = [i for i,p in points.items() if 90 < p[0] - points[current][0] <= 450]
        if len(ahead) == 1 and points[ahead[0]][0] - points[current][0] >= 260:
            return ahead[0]
        return None

    landmark = next_platform(old, target)
    visible = next_platform(new, actor)
    if landmark is None or visible is None:
        return None
    label = old[landmark][2]
    if (label not in known or label == kind or new[visible][2] != label
            or sum(point[2] == label for point in old.values()) != 1
            or sum(point[2] == label for point in new.values()) != 1
            or old_rows[landmark].get('active') is not False or new_rows[visible].get('active') is not True):
        return None
    dx = new[actor][0] - old[target][0]
    if (abs(new[visible][0] - old[landmark][0] - dx) > _X_TOLERANCE
            or abs(new[visible][1] - old[landmark][1]) > _Y_TOLERANCE):
        return None
    mapping = _overlap(old, new, dx, 0, source)
    if not mapping or mapping.get(target) != actor or mapping.get(landmark) != visible:
        return None
    return dict(registration='single_exit_landmark_activated', kind=kind, landmark_kind=label,
                source_frame=frames[0], arrival_frame=frames[2], source=source, target=target,
                current=actor, landmark_before=landmark, landmark_after=visible, dx=dx)


def landed_after_encounter(move_target, after_map):
    """Correlate a full fork with the occupied platform after ONE independently verified encounter.

    This is supplementary evidence for the encounter receipt owner. It cannot
    reconcile an unconfirmed tap, a free camera pan or a run resumed by itself.
    """
    from .screen_move_resume import _digest

    if not isinstance(move_target, dict):
        return None
    before = move_target.get('map')
    old, new = _nodes(before), _nodes(after_map)
    target = move_target.get('target')
    if (not old or not new or type(target) is not int or target not in old
            or type(before.get('region')) is not int or type(after_map.get('region')) is not int
            or not 1 <= before['region'] <= 5 or before['region'] != after_map['region']
            or not _digest(before.get('frame_sha256')) or not _digest(after_map.get('frame_sha256'))
            or before['frame_sha256'] == after_map['frame_sha256']
            or not isinstance(before.get('actor_template'),str) or not before['actor_template']
            or before['actor_template'] != after_map.get('actor_template')
            or not move_target.get('kind') or move_target['kind'] != old[target][2]):
        return None
    source, actor = before['current'], after_map['current']
    old_rows = {n['id']: n for n in before['nodes']}
    new_rows = {n['id']: n for n in after_map['nodes']}
    branches = _bright_neighbours(before, old_rows)
    observation = _column_observation(before, old, target)
    if not observation or target not in branches or not _bright_neighbours(after_map, new_rows):
        return None
    column, old_complete = observation
    kinds = {'normal', 'ex', 'link', 'event', 'relic', 'shop', 'boss', 2, 3, 4, 5, 6, 7, 8}
    if (len(column) < 2 or not branches.issubset(column)
            or any(old[i][2] not in kinds or old_rows[i].get('active') is not (i in branches)
                   or not 260 <= old[i][0]-old[source][0] <= 450 for i in column)):
        return None
    if old_complete and before['survey'].get('start') == source:
        row_centres = [old[i][1] for i in column]
        if abs(old[source][1] - (min(row_centres)+max(row_centres))/2) > 20:
            return None

    # Camera motion is horizontal. The icon-to-occupied art changes its top
    # by a few pixels, whereas a different physical row moves much farther.
    found = None
    for possible, (cx, cy, kind, _) in new.items():
        if (abs(cy-old[target][1])>12 or kind not in (None, old[target][2])
                or new_rows[possible].get('active') is not False):
            continue
        dx = cx-old[target][0]
        mapping = _overlap(old, new, dx, 0, source)
        observed = _column_observation(after_map, new, possible)
        if not mapping or mapping.get(target) != possible or not observed:
            continue
        new_column, new_complete = observed
        overlap = column.intersection(mapping)
        matched = {mapping[i] for i in overlap}
        if (not matched.issubset(new_column) or len(overlap)<2 or (old_complete and matched!=new_column)
                or (new_complete and overlap!=column) or any(new_rows[i].get('active') is not False
                    or (i != possible and new[i][2] not in kinds) for i in new_column)):
            continue
        if (not old_complete or not new_complete) and (
                not (branches-{target}).intersection(overlap)
                or not _independent_fork_landmark(old, new, mapping, column, source, possible, after_map, dx)):
            continue
        siblings = []
        for i in sorted(overlap-{target}):
            j = mapping[i]
            if (new[j][2] != old[i][2] or new_rows[j].get('active') is not False
                    or abs(new[j][0]-old[i][0]-dx)>8 or abs(new[j][1]-old[i][1])>12):
                break
            siblings.append(dict(before=i, after=j, kind=old[i][2]))
        else:
            if found is not None:
                return None
            found = dict(registration='one_encounter_horizontal_fork', source_frame=before['frame_sha256'],
                         arrival_frame=after_map['frame_sha256'], source=source, target=target,
                         current=possible, siblings=siblings, dx=dx, reachable=sorted(branches),
                         previously_inactive=sorted(overlap-branches))
    return found if found is not None and found['current'] == actor else None


def landed_via_source_recovery(move_target, after_map, recovery, receipt):
    """Use the wider original viewport of this exact, previously audited START fork.

    The caller supplies the audit entry by operation ID from the bound run
    store. The new purchase, battle and reward receipts belong to the caller.
    """
    from .screen_move_resume import _digest, _fork, _lit_fork, _observed_start

    if not all(isinstance(x, dict) for x in (move_target, after_map, recovery, receipt)):
        return False
    original = recovery.get('original')
    if (not isinstance(original, dict) or recovery.get('evidence') != receipt
            or receipt.get('resolution') != 'move_source_reobserved'
            or not original.get('id') or original['id'] != receipt.get('operation_id')):
        return False
    before, action, origin = original.get('before'), original.get('action'), move_target.get('map')
    if not all(isinstance(x, dict) for x in (before, action, origin)):
        return False
    branches = _fork(before)
    rich = before.get('map')
    selected, target = action.get('target'), move_target.get('target')
    if (not branches or len(branches) != 2 or action.get('type') != 'move'
            or type(selected) is not int or selected not in branches or type(target) is not int
            or not _nodes(rich) or not _nodes(origin) or not _nodes(after_map)
            or receipt.get('source_frame') != before['frame'] or receipt.get('original_target') != selected
            or receipt.get('original_source') != rich['current'] or receipt.get('original_branches') != sorted(branches)
            or not _digest(after_map.get('frame_sha256')) or not _digest(origin.get('frame_sha256'))
            or receipt.get('region') != rich['region'] or rich['region'] != after_map.get('region')
            or rich['region'] != origin.get('region') or not isinstance(origin.get('survey'), dict)
            or not _observed_start(origin)):
        return False
    edges = origin.get('edges')
    if not isinstance(edges, list) or not all(isinstance(e, list) and len(e) == 2 for e in edges):
        return False
    source = origin['current']
    origin_fork = _fork(dict(handler='map', scene='map', region=origin['region'], map=origin,
                             frame=origin['frame_sha256'], choices=[e[1] for e in edges]))
    for graph in (rich, origin):
        rails = graph.get('rails')
        if (not isinstance(rails, dict) or not isinstance(rails.get('pairs'), list)
                or any(not isinstance(pair, dict) for pair in rails['pairs'])):
            return False
    if (not origin_fork or target not in origin_fork or not _lit_fork(rich, branches)
            or not _lit_fork(origin, origin_fork)):
        return False
    mapping = correspondence(rich, origin)
    if (not mapping or mapping.get(rich['current']) != source or mapping.get(selected) != target
            or {mapping.get(branch) for branch in branches} != origin_fork):
        return False
    old = {n['id']: n for n in rich['nodes']}
    now = {n['id']: n for n in origin['nodes']}
    if (not action.get('kind') or action['kind'] != move_target.get('kind')
            or action['kind'] != old[selected].get('kind')
            or any(not old[i].get('kind') or old[i]['kind'] != now[mapping[i]].get('kind') for i in branches)):
        return False
    reads = receipt.get('readings')
    if not isinstance(reads, list) or len(reads) != 2 or not all(isinstance(r, dict) for r in reads):
        return False
    for reading in reads:
        # The recovered camera can differ from the original. Bind each audited
        # choice to the new source and target boxes, without carrying frame IDs
        # or a target index across viewports.
        read_branches = reading.get('branches')
        if (reading.get('registration') != 'start_pillars_actor_fork'
                or not _digest(reading.get('frame')) or type(reading.get('map_read_id')) is not int
                or reading['map_read_id'] <= 0 or reading.get('start') != source or reading.get('current') != source
                or not isinstance(read_branches, list) or len(read_branches) != 2
                or not all(type(i) is int for i in read_branches) or set(read_branches) != origin_fork
                or reading.get('target') != target
                or not origin.get('actor_template') or reading.get('actor_template') != origin['actor_template']):
            return False
        for name, uid in (('source', source), ('target', target)):
            box = reading.get(name+'_box')
            block = now[uid].get('block_id')
            if (type(block) is not int or block <= 0 or reading.get(name+'_block_id') != block
                    or not isinstance(box, list) or len(box) != 4 or any(type(n) is not int for n in box)
                    or any(abs(a-b)>6 for a, b in zip(box, now[uid]['box']))):
                return False
    return (reads[0]['map_read_id'] != reads[1]['map_read_id']
            and len({before['frame'], reads[0]['frame'], reads[1]['frame'], after_map['frame_sha256']}) == 4
            and landed(rich, after_map, selected))
