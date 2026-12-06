"""Read back an interrupted map preview from the source platform after re-entry."""
from re import fullmatch

from .config import valid_guild_id
from .screen_map_registration import _bright_neighbours, correspondence, same_position


def _digest(value):
    return isinstance(value, str) and fullmatch('[0-9a-f]{64}', value) is not None


def validate_move_home(progress, pending, home):
    """Require the original paid entry and a fresh active card with its remaining tickets."""
    if not all(isinstance(row, dict) for row in (progress, pending, home)):
        return False
    action = pending.get('action') or {}
    departure = progress.get('departure_receipt') or {}
    if not isinstance(action, dict) or not isinstance(departure, dict):
        return False
    tickets = departure.get('entry_tickets')
    remaining = departure.get('home_tickets')
    price = departure.get('ticket_price')
    guild = departure.get('guild_id')
    return (action.get('type') == 'move' and bool(pending.get('id'))
            and bool(departure.get('operation_id')) and departure['operation_id'] != pending['id']
            and all(_digest(departure.get(k)) for k in ('quote_frame', 'opening_frame', 'home_frame'))
            and valid_guild_id(guild) and guild == progress.get('actual_guild_id') == progress.get('target_guild_id')
            and not progress.get('external_run') and progress.get('move_target') is None
            and progress.get('shop_balance_due') is None
            and type(price) is int and price == 1 and type(tickets) is int and tickets >= price
            and tickets == progress.get('entry_tickets') and type(remaining) is int and remaining == tickets - price
            and home.get('handler') == 'entry' and home.get('scene') == 'labyrinth_home'
            and home.get('run_active') is True and type(home.get('ticket_count')) is int
            and remaining == home['ticket_count'] == home.get('tickets', remaining)
            and _digest(home.get('frame')))


def _fork(view):
    """Return the actual bright destinations on this captured map, or None on partial reads."""
    if not isinstance(view, dict) or view.get('handler') != 'map' or view.get('scene') != 'map':
        return None
    graph = view.get('map')
    if (not isinstance(graph, dict) or not _digest(view.get('frame')) or view['frame'] != graph.get('frame_sha256')
            or type(view.get('region')) is not int or view['region'] != graph.get('region')
            or not isinstance(graph.get('nodes'), list) or not isinstance(graph.get('edges'), list)):
        return None
    nodes = graph['nodes']
    if any(not isinstance(node, dict) or type(node.get('id')) is not int for node in nodes):
        return None
    active = {node['id'] for node in nodes if node.get('active') is True}
    current = graph.get('current')
    choices = set()
    for edge in graph['edges']:
        if (not isinstance(edge, (tuple, list)) or len(edge) != 2 or any(type(i) is not int for i in edge)
                or edge[0] != current or edge[1] == current or edge[1] not in active):
            return None
        choices.add(edge[1])
    seen = view.get('choices')
    if (not isinstance(seen, list) or any(type(i) is not int for i in seen) or set(seen) != choices
            or len(choices) < 2 or len(choices) != len(seen) or len(choices) != len(graph['edges'])):
        return None
    return choices


def _observed_start(graph):
    survey = graph.get('survey') or {}
    return (survey.get('frame_sha256') == graph['frame_sha256']
            and type(survey.get('start')) is int and survey['start'] == graph['current'])


def _start_actor(progress, original, branches):
    graph = original['map']
    if _observed_start(graph) and graph.get('actor_template'):
        return graph['actor_template']
    # Earlier receipts did not record the covered START sign or the actor
    # template. Reconstruct the FIRST platform from the accounted opening,
    # immediately followed by a map observation of this exact source fork.
    action = progress.get('last_action') or {}
    before = progress.get('last_before') or {}
    after = progress.get('last_after') or {}
    joined = action.get('joined_ids')
    if (graph['region'] != 1 or action.get('type') != 'opening_joined_close'
            or action.get('guild_id') != progress['actual_guild_id']
            or before.get('scene') != 'opening' or before.get('handler') != 'entry'
            or before.get('opening_step') != 'joined' or before.get('guild_id') != action['guild_id']
            or not _digest(before.get('frame')) or not isinstance(joined, list) or len(joined) != 3
            or any(type(uid) is not int or uid <= 0 for uid in joined) or len(set(joined)) != 3
            or joined != before.get('joined_ids') or original.get('unit_count') != len(joined)
            or after.get('unit_count') != len(joined)):
        return None
    first_fork = _fork(after)
    if not first_fork or not same_position(after['map'], graph):
        return None
    mapping = correspondence(after['map'], graph)
    if not mapping or {mapping.get(i) for i in first_fork} != branches:
        return None
    # The guild 3 opening artwork is documented with the actor template.
    return graph.get('actor_template') or after['map'].get('actor_template') or (
        'saren' if action['guild_id'] == 3 else None)


def _lit_fork(graph, branches):
    rails = graph.get('rails') or {}
    if rails.get('frame_sha256') != graph['frame_sha256']:
        return False
    pairs = [p for p in rails.get('pairs', ()) if p.get('source') == graph['current'] and p.get('target') in branches]
    return (len(pairs) == len(branches) and {p['target'] for p in pairs} == branches
            and all(p.get('state') == 'connected' and p.get('evidence') == 'bright_ribbon' for p in pairs))


def _start_fork_matches(progress, original, fresh, branches, mapping, old_nodes, nodes):
    old, new = original['map'], fresh['map']
    if (len(branches) != 2 or not _observed_start(new) or not _lit_fork(old, branches)
            or not _lit_fork(new, {mapping[i] for i in branches})):
        return False
    actor = _start_actor(progress, original, branches)
    if not actor or actor != new.get('actor_template'):
        return False
    # Both destination platforms must be entirely visible and displaced
    # exactly like the actor. The correspondence retains their individual
    # identities, including which of two same-kind choices was selected.
    old_actor = old_nodes[old['current']]['box']
    new_actor = nodes[new['current']]['box']
    dx, dy = new_actor[0] - old_actor[0], new_actor[1] - old_actor[1]
    for i in branches:
        x, y, w, h = old_nodes[i]['box']
        nx, ny, nw, nh = nodes[mapping[i]]['box']
        if (not (0 < x < x+w < 1280 and 80 < y < y+h < 610
                 and 0 < nx < nx+nw < 1280 and 80 < ny < ny+nh < 610)
                or max(abs(nx-x-dx), abs(ny-y-dy), abs(w-nw), abs(h-nh)) > 6):
            return False
    return True


def _source_match(progress, original, fresh, branches, target):
    new_branches = _fork(fresh)
    if not new_branches:
        return None
    old, new = original['map'], fresh['map']
    if not same_position(old, new):
        return None
    mapping = correspondence(old, new)
    if not mapping or {mapping.get(i) for i in branches} != new_branches:
        return None
    nodes = {node['id']: node for node in new['nodes']}
    old_nodes = {node['id']: node for node in old['nodes']}
    if any(not old_nodes[i].get('kind') or old_nodes[i]['kind'] != nodes[mapping[i]].get('kind') for i in branches):
        return None
    landmark = any(i != old['current'] and i not in branches and old_nodes[i].get('kind')
                   and old_nodes[i]['kind'] == nodes[j].get('kind') for i, j in mapping.items())
    if not landmark and not _start_fork_matches(progress, original, fresh, branches, mapping, old_nodes, nodes):
        return None
    # Use the available HUD figures on the original click frame. Older frames
    # need not contain gold or relic counts when those readings were unavailable.
    for field in ('unit_count', 'total_areas', 'relic_count', 'gold'):
        if original.get(field) is not None and (
                type(original[field]) is not int or type(fresh.get(field)) is not int
                or fresh[field] != original[field]):
            return None
    reading = dict(frame=fresh['frame'], map_read_id=fresh['map_read_id'], current=new['current'],
                   target=mapping[target], branches=sorted(new_branches),
                   registration='additional_landmark' if landmark else 'start_pillars_actor_fork',
                   source_block_id=nodes[new['current']].get('block_id'),
                   target_block_id=nodes[mapping[target]].get('block_id'))
    if not landmark:
        reading.update(start=new['survey']['start'], actor_template=new['actor_template'],
                       source_box=nodes[new['current']]['box'], target_box=nodes[mapping[target]]['box'])
    return reading


def _source_reread(progress, pending, first, second):
    original = pending.get('before')
    branches = _fork(original)
    target = pending['action'].get('target')
    if not branches or type(target) is not int or target not in branches:
        return None
    graph = original['map']
    planned_kind = pending['action'].get('kind')
    if not planned_kind or not any(n['id'] == target and n.get('kind') == planned_kind for n in graph['nodes']):
        return None
    if not same_position(progress.get('map_anchor'), graph):
        return None
    samples = (first, second)
    if any(not isinstance(view, dict) or type(view.get('map_read_id')) is not int
           or view['map_read_id'] <= 0 for view in samples):
        return None
    if (first['map_read_id'] == second['map_read_id']
            or any(not _digest(v.get('frame')) for v in samples)
            or len({original['frame'], first['frame'], second['frame']}) != 3):
        return None
    readings = [_source_match(progress, original, view, branches, target) for view in samples]
    if None in readings or not same_position(first['map'], second['map']):
        return None
    alignment = correspondence(first['map'], second['map'])
    if (not alignment or alignment.get(readings[0]['target']) != readings[1]['target']
            or {alignment.get(i) for i in readings[0]['branches']} != set(readings[1]['branches'])):
        return None
    return graph, branches, target, readings


def _same_binding(saved, current):
    return (isinstance(current, dict) and isinstance(saved, dict) and current == saved
            and type(current.get('account_id')) is int and type(saved.get('account_id')) is int
            and current['account_id'] > 0
            and all(isinstance(current.get(k), str) and current[k] for k in ('server', 'device')))


def move_source_receipt(progress, pending, home, first, second, *, saved_binding, current_binding):
    """Return evidence that the original move is still available; never dispatch or mutate."""
    if (not validate_move_home(progress, pending, home)
            or not _same_binding(saved_binding, current_binding)):
        return None
    reread = _source_reread(progress, pending, first, second)
    if reread is None:
        return None
    graph, branches, target, readings = reread
    return dict(resolution='move_source_reobserved', operation_id=pending['id'],
                departure_operation_id=progress['departure_receipt']['operation_id'],
                guild_id=progress['actual_guild_id'], home_frame=home['frame'], home_tickets=home['ticket_count'],
                region=graph['region'], source_frame=pending['before']['frame'], original_source=graph['current'],
                original_target=target, original_branches=sorted(branches), readings=readings)


def _boss_joined_admission(progress, pending, region):
    joined = progress.get('joined_receipt')
    landing = joined.get('landing') if isinstance(joined, dict) else None
    if not isinstance(landing, dict) or landing.get('method') != 'boss_awards_next_area':
        return None
    before = pending['before']
    operation_id, units = joined.get('operation_id'), joined.get('unit_ids')
    joined_before = progress.get('last_before')
    reads, frames = landing.get('map_reads'), landing.get('frames')
    anchor = progress.get('map_anchor')
    if (not isinstance(operation_id, str) or not fullmatch('[0-9a-f]{32}', operation_id)
            or operation_id == pending['id'] or joined.get('run_id') != progress['run_id']
            or not isinstance(units, list) or len(units) != 2
            or any(type(unit) is not int or unit <= 0 for unit in units) or units[0] == units[1]
            or progress.get('last_action') != dict(type='close_joined', unit_ids=units)
            or landing.get('unit_ids') != units
            or not isinstance(joined_before, dict) or joined_before.get('scene') != 'joined'
            or not _digest(joined_before.get('frame')) or joined.get('joined_frame') != joined_before['frame']
            or joined.get('region') != region or landing.get('to_region') != region
            or type(landing.get('from_region')) is not int or landing['from_region'] != region - 1
            or not isinstance(anchor, dict) or anchor.get('region') != region
            or anchor != joined.get('map_anchor') or anchor != landing.get('map_anchor')
            or not isinstance(reads, list) or len(reads) != 2
            or any(type(read) is not int or read <= 0 for read in reads) or not reads[0] < reads[1]
            or reads[-1] != before.get('map_read_id') or reads[-1] != joined.get('map_read_id')
            or not isinstance(frames, list) or len(frames) != 2
            or not all(_digest(frame) for frame in frames) or frames[0] == frames[1]
            or frames[-1] != before.get('frame') or frames[-1] != joined.get('map_frame')):
        return None
    for field, joined_field in (('gold', 'gold_after'), ('unit_count', 'unit_count'), ('relic_count', 'relic_count')):
        value = before.get(field)
        if type(value) is not int or value < 0 or value != joined.get(joined_field) or value != landing.get(field):
            return None
    return landing, operation_id


def stopped_move_admission(progress, pending):
    """Return the settled area evidence and any original boss join it depends on."""
    if not isinstance(progress, dict) or not isinstance(pending, dict):
        return None
    action, before = pending.get('action'), pending.get('before')
    if not isinstance(action, dict) or not isinstance(before, dict):
        return None
    region, guild = before.get('region'), progress.get('actual_guild_id')
    if (action.get('type') != 'move' or not pending.get('id')
            or before != progress.get('last_after') or progress.get('move_target') is not None
            or not valid_guild_id(guild) or not progress.get('run_id')
            or type(region) is not int or not 2 <= region <= 5 or region != progress.get('region')):
        return None
    transfer = progress.get('area_transfer_receipt')
    if (isinstance(transfer, dict) and transfer.get('guild_id') == guild
            and transfer.get('run_id') == progress['run_id']
            and bool(transfer.get('operation_id')) and transfer['operation_id'] != pending['id']
            and transfer.get('to_region') == region
            and type(transfer.get('from_region')) is int and transfer['from_region'] == region - 1):
        return transfer, None
    return _boss_joined_admission(progress, pending, region)


def stopped_move_checkpoint(progress, pending):
    return stopped_move_admission(progress, pending) is not None


def validate_stopped_move_home(progress, pending, home):
    """Match the active card to the already-settled area and its paid ticket."""
    from .screen_area_transfer import validate_area_home

    admission = stopped_move_admission(progress, pending)
    if admission is None or not validate_area_home(progress, home):
        return False
    transferred_tickets = admission[0].get('home_tickets')
    return (transferred_tickets is None
            or type(transferred_tickets) is int and transferred_tickets == home['ticket_count'])


def _archived_stopped_move(trace, progress, pending, binding):
    proof = trace.get('native_evidence')
    if not isinstance(proof, dict):
        return False
    before, action = pending['before'], pending['action']
    entry = 'LabyScreenMapMoveOnce'
    task, stop, read = trace.get('task_id'), trace.get('stop_task_id'), before.get('map_read_id')
    return (trace.get('entry') == proof.get('entry') == entry
            and trace.get('run_id') == progress['run_id'] and trace.get('operation_id') == pending['id']
            and trace.get('binding') == binding and _digest(trace.get('sdk_sha256'))
            and isinstance(trace.get('owner_run'), str) and bool(trace['owner_run'])
            and trace.get('region') == before['region'] and trace.get('source_frame') == before['frame']
            and trace.get('target') == action['target'] and trace.get('target_kind') == action['kind']
            and all(type(value) is int for value in (task, stop, read)) and 0 < read < task < stop
            and trace.get('map_read_id') == read and type(proof.get('task_id')) is int and proof['task_id'] == task
            and proof.get('source') == 'native_task_events'
            and all(proof.get(key) is True for key in ('complete', 'started', 'finished'))
            and all(proof.get(key) is False for key in ('failed', 'recognition_failed', 'action_started'))
            and proof.get('non_input_actions') == [])


def _stopped_move_receipt(progress, pending, home, first, second, *, saved_binding, current_binding, native_trace):
    if (not validate_stopped_move_home(progress, pending, home)
            or not _same_binding(saved_binding, current_binding)):
        return None
    reread = _source_reread(progress, pending, first, second)
    if reread is None or not _archived_stopped_move(native_trace, progress, pending, current_binding):
        return None
    before = pending['before']
    for field in ('gold', 'unit_count', 'relic_count', 'total_areas'):
        if type(before.get(field)) is not int or before[field] < 0:
            return None
    if (before['gold'] != progress.get('gold') or before['total_areas'] != progress.get('total_areas')
            or any(not isinstance(progress.get(ids), list) or len(progress[ids]) != before[count]
                   for ids, count in (('owned_unit_ids', 'unit_count'), ('owned_relic_ids', 'relic_count')))):
        return None
    _, _, _, readings = reread
    result = dict(resolution='operator_stop_before_input_source_reobserved', operation_id=pending['id'],
                  run_id=progress['run_id'], home=home, native_trace=native_trace,
                  maps=[first, second], readings=readings)
    _, joined_operation = stopped_move_admission(progress, pending)
    if joined_operation is not None:
        result['joined_operation_id'] = joined_operation
    return result


def validate_unissued_move_home(progress, pending, home):
    """Verify the active card of a paid run and its last completed area transfer."""
    if not all(isinstance(v, dict) for v in (progress, pending, home)):
        return False
    grant = progress.get('opening_grant_receipt') or {}
    transfer = progress.get('area_transfer_receipt') or {}
    action = pending.get('action') or {}
    before = pending.get('before')
    if not all(isinstance(v, dict) for v in (grant, transfer, action, before)):
        return False
    remaining, guild = grant.get('home_tickets'), progress.get('actual_guild_id')
    previous_area, current_area = transfer.get('from_region'), transfer.get('to_region')
    if (type(previous_area) is not int or type(current_area) is not int
            or not 1 <= previous_area < current_area <= 5 or previous_area + 1 != current_area
            or before.get('region') != current_area or progress.get('region') != current_area
            or not isinstance(before.get('map'), dict) or before['map'].get('region') != current_area):
        return False
    return (action.get('type') == 'move' and progress.get('move_target') is None
            and progress.get('shop_balance_due') is None and not progress.get('external_run')
            and valid_guild_id(guild) and guild == grant.get('guild_id') == transfer.get('guild_id') == progress.get('target_guild_id')
            and type(progress.get('actual_difficulty')) is int and progress['actual_difficulty'] == grant.get('difficulty')
            and bool(grant.get('operation_id')) and grant.get('run_active') is True
            and _digest(grant.get('home_frame')) and _digest(grant.get('map_frame'))
            and bool(progress.get('run_id')) and progress['run_id'] == transfer.get('run_id')
            and type(remaining) is int and remaining >= 0 and type(progress.get('entry_tickets')) is int
            and progress['entry_tickets'] == remaining + 1 and transfer.get('home_tickets') == remaining
            and home.get('scene') == 'labyrinth_home' and home.get('handler') == 'entry'
            and home.get('run_active') is True and type(home.get('ticket_count')) is int
            and remaining == home['ticket_count'] == home.get('tickets', remaining) and _digest(home.get('frame')))


def _archived_guard_miss(trace, progress, pending, binding):
    if not isinstance(trace, dict) or not isinstance(trace.get('native_evidence'), dict):
        return False
    proof, before, action = trace['native_evidence'], pending['before'], pending['action']
    graph = before['map']
    target = next((n for n in graph['nodes'] if n['id'] == action.get('target')), {})
    return (trace.get('reason') == 'native_input_not_sent' and trace.get('entry') == 'LabyScreenMapMoveOnce'
            and trace.get('run_id') == progress['run_id'] and trace.get('operation_id') == pending['id']
            and trace.get('binding') == binding and _digest(trace.get('sdk_sha256'))
            and all(isinstance(trace.get(k), str) and trace[k] for k in ('gui_run', 'owner_run'))
            and trace.get('region') == graph['region'] and trace.get('source_frame') == before['frame']
            and type(before.get('map_read_id')) is int and trace.get('map_read_id') == before['map_read_id']
            and type(graph.get('block_id')) is int and trace.get('source_block_id') == graph['block_id']
            and type(target.get('block_id')) is int and trace.get('target_block_id') == target['block_id']
            and trace.get('target') == target.get('id') and trace.get('target_kind') == target.get('kind') == action.get('kind')
            and all(type(trace.get(k)) is int and trace[k] > 0 and trace[k] == proof.get(k)
                    for k in ('task_id', 'node_id', 'recognition_id'))
            and trace['task_id'] > before['map_read_id'] > 0 and proof.get('entry') == trace['entry']
            and proof.get('source') == 'native_task_events' and proof.get('complete') is True
            and proof.get('started') is True and proof.get('finished') is True and proof.get('failed') is True
            and proof.get('recognition_failed') is True and proof.get('action_started') is False
            and proof.get('non_input_actions') == [])


def _transfer_start_reading(old, fresh, branches, target):
    fresh_branches = _fork(fresh)
    if not fresh_branches:
        return None
    graph = fresh['map']
    survey = graph.get('survey')
    if (not isinstance(survey, dict) or survey.get('frame_sha256') != graph['frame_sha256']
            or 'start' not in survey or survey.get('end') == graph['current']
            or survey['start'] is not None and not _observed_start(graph)):
        return None
    actor = old.get('actor_template')
    if not actor or graph.get('actor_template') != actor or not same_position(old, graph):
        return None
    mapping = correspondence(old, graph)
    if not mapping or {mapping.get(i) for i in branches} != fresh_branches:
        return None
    old_nodes = {n['id']: n for n in old['nodes']}
    new_nodes = {n['id']: n for n in graph['nodes']}
    if (_bright_neighbours(graph, new_nodes) != fresh_branches
            or {n['id'] for n in graph['nodes'] if n.get('active') is True} != fresh_branches):
        return None
    sx, sy = old_nodes[old['current']]['box'][:2]
    nx, ny = new_nodes[graph['current']]['box'][:2]
    for i in branches:
        previous, current = old_nodes[i], new_nodes[mapping[i]]
        x, y, w, h = previous['box']
        xx, yy, ww, hh = current['box']
        # Older observations contain boxes but no template filename. Only the
        # exact full/cropped pair of the shipped active normal tile is known.
        normal_crop = (previous.get('kind') == current.get('kind') == 'normal'
                       and previous.get('active') is True and current.get('active') is True
                       and w == ww == 150 and {h, hh} == {146, 187})
        if (not previous.get('kind') or previous['kind'] != current.get('kind')
                or max(abs((xx-nx)-(x-sx)), abs((yy-ny)-(y-sy)), abs(ww-w)) > 6
                or abs(hh-h) > 6 and not normal_crop):
            return None
    return dict(current=graph['current'], target=mapping[target], branches=sorted(fresh_branches),
                actor=actor, frame=fresh['frame'], map_read_id=fresh['map_read_id'],
                start_observed=_observed_start(graph))


def _confirmed_third_area_start(progress, before, branches, target):
    transfer = progress['area_transfer_receipt']
    last = progress.get('last_after') or {}
    frames, reads = transfer.get('frames'), transfer.get('map_reads')
    if (before['region'] != 3 or transfer.get('registration') != 'automatic_area_start'
            or not _fork(last) or not isinstance(frames, list) or not isinstance(reads, list)
            or len(frames) != len(reads) or len(reads) != 2 or len(set(reads)) != 2
            or any(type(i) is not int or i <= 0 for i in reads) or any(not _digest(frame) for frame in frames)
            or last['frame'] != frames[-1] or last.get('map_read_id') != reads[-1]
            or last['frame'] == before['frame'] or last['map_read_id'] == before['map_read_id']
            or any(last.get(key) != before[key] for key in ('gold','unit_count','relic_count'))
            or any(n.get('kind') != 'normal' for n in before['map']['nodes'] if n['id'] in branches)):
        return False
    previous = _transfer_start_reading(before['map'], last, branches, target)
    return bool(previous and previous['start_observed'])


def unissued_move_receipt(progress, pending, home, first, second, *, saved_binding, current_binding, native_trace):
    """Cold recovery needs archived no-input evidence and independent reads of the original fork."""
    if isinstance(native_trace, dict) and native_trace.get('reason') == 'operator_stop_before_input':
        return _stopped_move_receipt(progress, pending, home, first, second, saved_binding=saved_binding,
                                     current_binding=current_binding, native_trace=native_trace)
    if (not validate_unissued_move_home(progress, pending, home) or not isinstance(saved_binding, dict)
            or not isinstance(current_binding, dict) or saved_binding != current_binding
            or type(saved_binding.get('account_id')) is not int or type(current_binding.get('account_id')) is not int
            or current_binding['account_id'] <= 0 or not all(current_binding.get(k) for k in ('server', 'device'))):
        return None
    before = pending.get('before')
    branches = _fork(before)
    target = pending['action'].get('target')
    if not branches or len(branches) != 3 or type(target) is not int or target not in branches:
        return None
    graph, transfer = before['map'], progress['area_transfer_receipt']
    if (not _observed_start(graph) or not _lit_fork(graph, branches)
            or not _archived_guard_miss(native_trace, progress, pending, current_binding)
            or type(transfer.get('from_region')) is not int or transfer['from_region'] + 1 != graph['region']
            or graph['region'] != transfer.get('to_region') or graph['region'] != progress.get('region')
            or not all(same_position(anchor, graph) for anchor in (progress.get('map_anchor'), transfer.get('map_anchor')))):
        return None
    samples = (first, second)
    if any(not isinstance(v, dict) or type(v.get('map_read_id')) is not int or v['map_read_id'] <= 0 for v in samples):
        return None
    if first['map_read_id'] == second['map_read_id']:
        return None
    for key in ('gold', 'unit_count', 'relic_count'):
        value = before.get(key)
        if (type(value) is not int or value < 0 or transfer.get(key) != value
                or any(type(v.get(key)) is not int or v[key] != value for v in samples)):
            return None
    if before['gold'] != progress.get('gold') or any(
            not isinstance(progress.get(key), list) or len(progress[key]) != before[count]
            for key, count in (('owned_unit_ids', 'unit_count'), ('owned_relic_ids', 'relic_count'))):
        return None
    reads = [_transfer_start_reading(graph, view, branches, target) for view in samples]
    if None in reads:
        return None
    strong = sum(reading['start_observed'] for reading in reads)
    if strong == 0 or strong == 1 and not _confirmed_third_area_start(progress, before, branches, target):
        return None
    between = correspondence(first['map'], second['map'])
    if (not between or between.get(reads[0]['current']) != reads[1]['current']
            or between.get(reads[0]['target']) != reads[1]['target']
            or {between.get(i) for i in reads[0]['branches']} != set(reads[1]['branches'])):
        return None
    return dict(resolution='native_guard_not_sent_source_reobserved', operation_id=pending['id'],
                run_id=progress['run_id'], home=home, native_trace=native_trace, maps=[first, second], readings=reads)
