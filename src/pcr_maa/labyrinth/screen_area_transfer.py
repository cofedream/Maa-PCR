"""Identify an area's last platform, its successor's start, and an accounted relic."""

from .screen_map_registration import _bright_neighbours, _nodes
from .screen_move_resume import _digest, _observed_start


_END_KINDS = {1: 'relic', 2: 'relic', 3: 'boss', 4: 'shop'}


def _clipped_terminal_column(graph, nodes, target, branches):
    # A single centred glyph fits both the one-slot and the three-slot layout.
    # survey() certifies that singleton using specific area-end scenery at all
    # required alternate positions (below the sprite for a boss). The beyond-end
    # background observations are unavailable when the next column is clipped.
    survey = graph['survey']
    physical_columns = {1: 6, 3: 7, 4: 8}
    region = graph['region']
    if (region not in physical_columns or survey.get('map_layout_version') != '202611131613'
            or survey.get('expected_columns') != physical_columns[region] or branches != {target}
            or [target] not in (survey.get('columns') or ())):
        return False
    sx = nodes[graph['current']][0]
    x, y, _, _ = nodes[target]
    pitch = x - sx
    deck_offset = 29 if region == 3 else 134
    return (abs(y + deck_offset - 395) <= 17 and 344 <= pitch <= 356 and x + pitch + 48 > 1280
            and all(i == target or cx < x - 50 for i, (cx, _, _, _) in nodes.items()))


def _terminal_witness(move, region, kind):
    """Return a boundary witness from the original frame used for this move."""
    if (not isinstance(move, dict) or type(region) is not int or region not in _END_KINDS
            or kind != _END_KINDS[region] or move.get('kind') != kind):
        return None
    graph = move.get('map')
    nodes = _nodes(graph)
    target = move.get('target')
    if not nodes or type(target) is not int or target not in nodes:
        return None
    frame = graph.get('frame_sha256')
    survey = graph.get('survey')
    if (type(graph.get('region')) is not int or graph['region'] != region or not _digest(frame)
            or not isinstance(survey, dict) or survey.get('frame_sha256') != frame
            or not isinstance(graph.get('actor_template'), str) or not graph['actor_template']):
        return None
    rows = {row['id']: row for row in graph['nodes']}
    branches = _bright_neighbours(graph, rows)
    if nodes[target][2] != kind or target not in branches:
        return None
    end = survey.get('end')
    if type(end) is int and end == target:
        return 'visible_end'
    if end is not None:
        return None
    if _clipped_terminal_column(graph, nodes, target, branches):
        return 'clipped_end_scenery'
    witness = graph.get('terminal_column')
    if witness is None and kind == 'relic' and isinstance(graph.get('route_column'), dict):
        from .screen_map_progress import terminal_relic
        if terminal_relic(graph, target):
            return 'verified_route_column'
    if region not in (1, 2) or not isinstance(witness, dict):
        return None
    start_block = witness.get('start_block_id')
    block = witness.get('block_id')
    expected = survey.get('expected_columns')
    if (type(witness.get('target')) is int and witness['target'] == target
            and witness.get('frame_sha256') == frame and type(expected) is int
            and expected == witness.get('column') and expected == (6 if region == 1 else 7)
            and survey.get('map_layout_version') and witness.get('layout_version') == survey['map_layout_version']
            and type(start_block) is int and type(block) is int and start_block != block
            and min(start_block, block) > 0 and block == rows[target].get('block_id')):
        return 'registered_terminal_column'
    return None


def visible_terminal_target(move, region, kind):
    """Verify the selected reachable target against the national map's terminal scenery."""
    return _terminal_witness(move, region, kind) in ('visible_end', 'clipped_end_scenery')


def terminal_move(move):
    """Recognize an early area's selected terminal relic, also using its registered column."""
    graph = move.get('map') if isinstance(move, dict) else None
    return _terminal_witness(move, graph.get('region'), 'relic') if isinstance(graph, dict) else None


def _obtained_relic_close(move, action, before):
    if not isinstance(move, dict) or move.get('kind') != 'relic':
        return None
    graph = move.get('map') or {}
    nodes = _nodes(graph)
    encounter = move.get('encounter') or {}
    target = move.get('target')
    if (type(target) is not int or target not in nodes or nodes[target][2] != 'relic'
            or not _digest(graph.get('frame_sha256')) or [graph['current'], target] not in (graph.get('edges') or ())
            or not isinstance(encounter, dict) or encounter.get('kind') != 'relic'
            or encounter.get('scene') != 'relic_choice' or not _digest(encounter.get('frame'))
            or not isinstance(action, dict) or not isinstance(before, dict)
            or action.get('type') != 'close_relic' or before.get('scene') != 'relic_obtained'
            or before.get('handler') != 'encounters' or not _digest(before.get('frame'))
            or action not in (before.get('candidate_actions') or ())
            or type(action.get('remaining')) is not int or action['remaining'] != 1
            or type(action.get('relic_id')) is not int or action['relic_id'] <= 0
            or action['relic_id'] != before.get('relic_id') or before.get('quantity') != 1
            or before.get('added_relic_ids') != [action['relic_id']]):
        return None
    return dict(source_frame=move['map']['frame_sha256'], encounter_frame=move['encounter']['frame'],
                target=move['target'], relic_id=action['relic_id'], obtained_frame=before['frame'])


def terminal_relic_close(move, action, before):
    """Call only after the reconciler settles the close of the area's last relic."""
    if terminal_move(move):
        return _obtained_relic_close(move, action, before)
    return None


def selected_relic_close(state, pending):
    """Bind the pending close to the original selection, its result and the dispatch frame."""
    if not isinstance(state, dict) or not isinstance(pending, dict):
        return None
    ident = pending.get('id')
    action = pending.get('action')
    move = state.get('move_target')
    close = _obtained_relic_close(move, action, pending.get('before'))
    if (not close or not isinstance(ident, str) or len(ident) != 32
            or any(char not in '0123456789abcdef' for char in ident)):
        return None
    selected = state.get('last_action')
    choices = state.get('last_before') or {}
    obtained = state.get('last_after') or {}
    if (selected != dict(action, type='select_relic') or not isinstance(action.get('name'), str)
            or not action['name'].strip() or type(action.get('choice_num')) is not int
            or not 1 <= action['choice_num'] <= 3 or choices.get('scene') != 'relic_choice'
            or choices.get('handler') != 'encounters' or not _digest(choices.get('frame'))
            or selected not in (choices.get('candidate_actions') or ())
            or not _obtained_relic_close(move, action, obtained)):
        return None
    return dict(close, operation_id=ident, selected_frame=choices['frame'], acquired_frame=obtained['frame'])


def validate_area_home(state, home):
    """Check an active, already-paid game against the account's saved admission."""
    if not isinstance(state, dict) or not isinstance(home, dict):
        return False
    guild = state.get('actual_guild_id')
    tickets = state.get('entry_tickets')
    if (type(guild) is not int or guild <= 0 or guild != state.get('target_guild_id')
            or type(tickets) is not int or tickets <= 0 or state.get('external_run') or state.get('shop_balance_due')
            or home.get('scene') != 'labyrinth_home' or home.get('handler') != 'entry'
            or home.get('run_active') is not True or type(home.get('ticket_count')) is not int
            or home['ticket_count'] != tickets - 1 or home.get('tickets', home['ticket_count']) != home['ticket_count']
            or not _digest(home.get('frame'))):
        return False
    for key in ('opening_grant_receipt', 'departure_receipt'):
        proof = state.get(key)
        if proof is not None and (not isinstance(proof, dict) or proof.get('guild_id') != guild
                or proof.get('home_tickets') != home['ticket_count']):
            return False
    return True


def validate_relic_home(state, pending, home):
    return bool(selected_relic_close(state, pending) and validate_area_home(state, home))


def _close_proof(state, move):
    current = terminal_relic_close(move, state.get('last_action'), state.get('last_before'))
    saved = move.get('terminal_relic_close')
    if saved is None:
        return current
    if (not isinstance(saved, dict) or current is not None and saved != current
            or saved.get('source_frame') != move['map']['frame_sha256']
            or saved.get('encounter_frame') != move['encounter']['frame']
            or saved.get('target') != move['target'] or not _digest(saved.get('obtained_frame'))
            or type(saved.get('relic_id')) is not int or saved['relic_id'] <= 0):
        return None
    return saved


def _pending_relic_gate(graph, branches):
    gate = graph.get('entry_gate')
    return (graph['region'] in (2, 3) and graph['survey'].get('start', -1) is None
            and graph['survey'].get('frame_sha256') == graph['frame_sha256']
            and (graph.get('rails') or {}).get('frame_sha256') == graph['frame_sha256']
            and len(branches) >= 2 and isinstance(gate, dict)
            and type(gate.get('current')) is int and type(gate.get('region')) is int
            and isinstance(gate.get('targets'), list) and all(type(n) is int for n in gate['targets'])
            and gate.get('kind') == 'occluded_entry_pillars' and gate['region'] == graph['region']
            and gate['current'] == graph['current'] and gate.get('actor_template') == graph['actor_template']
            and gate.get('frame_sha256') == graph['frame_sha256'] and gate['targets'] == sorted(branches))


def _start_read(view, origin, *, pending_relic=False, require_inventory=True):
    if not isinstance(view, dict) or view.get('scene') != 'map' or view.get('handler') != 'map':
        return None
    graph = view.get('map')
    nodes = _nodes(graph)
    read = view.get('map_read_id')
    if (not nodes or type(read) is not int or read <= 0 or not _digest(view.get('frame'))
            or view['frame'] != graph.get('frame_sha256') or view['frame'] == origin['frame_sha256']
            or type(view.get('region')) is not int or view['region'] != graph.get('region')
            or graph['region'] != origin['region'] + 1 or graph.get('actor_template') != origin['actor_template']
            or type(origin.get('total_areas')) is not int or origin['total_areas'] not in (3, 5)
            or graph.get('total_areas') != origin['total_areas'] or view.get('total_areas') != origin['total_areas']
            or not isinstance(graph.get('survey'), dict)):
        return None
    for field in ('gold', 'unit_count', 'relic_count'):
        value = view.get(field)
        if not require_inventory and field != 'gold' and value is None and graph.get(field) is None:
            continue
        if type(value) is not int or value < (0 if field == 'gold' else 1) or graph.get(field) != value:
            return None
    rows = {row['id']: row for row in graph['nodes']}
    actor = graph['current']
    branches = _bright_neighbours(graph, rows)
    # The final Boss reward or shop exit is reconciled by its caller. On
    # the next region's map the identified actor and walkable branches are
    # sufficient, even when the actor's sprite hides a pillar.
    terminal_arrival = (not pending_relic and origin['region'] in (3, 4)
                        and graph['survey'].get('start') is None
                        and graph['survey'].get('frame_sha256') == graph['frame_sha256'])
    if not (_observed_start(graph) or terminal_arrival or pending_relic and _pending_relic_gate(graph, branches)):
        return None
    choices = view.get('choices')
    if (rows[actor].get('active') is not False or rows[actor].get('kind') not in (None, 'start')
            or not branches or not isinstance(choices, list)
            or any(type(i) is not int for i in choices) or sorted(branches) != sorted(choices)):
        return None
    # The camera may recenter between frames. Compare the reachable glyphs
    # relative to the verified gate, never a frame-local node ID.
    ax, ay = nodes[actor][:2]
    signature = []
    for dest in branches:
        x, y, kind, _ = nodes[dest]
        if kind not in ('normal', 'ex', 'link', 'event', 'relic', 'shop', 'boss') or not 260 <= x - ax <= 450:
            return None
        signature.append((y - ay, x - ax, kind))
    return sorted(signature)


def next_start_receipt(origin, previous, seen, *, require_inventory=True):
    """Locate the player on the next playable map after a settled terminal encounter."""
    return _start_pair(origin, previous, seen, pending_relic=False, require_inventory=require_inventory)


def _start_pair(origin, previous, seen, *, pending_relic, require_inventory=True):
    from .screen_map_checkpoint import _anchor

    if (not isinstance(origin, dict) or type(origin.get('region')) is not int
            or type(origin.get('total_areas')) is not int or not 1 <= origin['region'] < origin['total_areas']
            or not _digest(origin.get('frame_sha256')) or not isinstance(origin.get('actor_template'), str)
            or not origin['actor_template']):
        return None
    first = _start_read(previous, origin, pending_relic=pending_relic, require_inventory=require_inventory)
    second = _start_read(seen, origin, pending_relic=pending_relic, require_inventory=require_inventory)
    if (not first or not second or len(first) != len(second) or previous['map_read_id'] == seen['map_read_id']
            or any(ka != kb or abs(ya - yb) > 12 or abs(xa - xb) > 12
                   for (ya, xa, ka), (yb, xb, kb) in zip(first, second))):
        return None
    hud = {}
    for key in ('gold', 'unit_count', 'relic_count'):
        if previous.get(key) is not None and seen.get(key) is not None:
            if previous[key] != seen[key]:
                return None
            hud[key] = seen[key]
    receipt = dict(from_region=origin['region'], to_region=seen['region'], map_anchor=_anchor(seen['map']),
                   frames=[previous['frame'], seen['frame']], map_reads=[previous['map_read_id'], seen['map_read_id']],
                   **hud)
    if pending_relic and not all(_observed_start(v['map']) for v in (previous, seen)):
        if previous['frame'] == seen['frame']:
            return None
        receipt['start_evidence'] = ['visible_start' if _observed_start(v['map']) else 'occluded_entry_pillars'
                                     for v in (previous, seen)]
    return receipt


def _reward_counts_match(state, origin, observed, closed):
    initial = origin.get('unit_count')
    if (type(initial) is not int or initial < 1 or type(origin.get('relic_count')) is not int
            or origin['relic_count'] < 0 or observed['relic_count'] != origin['relic_count'] + 1
            or type(origin.get('gold')) is not int or observed['gold'] != origin['gold']):
        return False
    action = state.get('last_action') or {}
    if action.get('type') == 'close_relic':
        return observed['unit_count'] == initial
    # The CN client can put a recruitment result between the relic and the
    # next start. Account for each visible portrait using the settled close.
    before = state.get('last_before') or {}
    added = action.get('unit_ids')
    roster = state.get('owned_unit_ids')
    return (action.get('type') == 'close_joined' and before.get('handler') == 'encounters'
            and before.get('scene') == 'joined' and _digest(before.get('frame'))
            and before['frame'] != closed['obtained_frame'] and action in (before.get('candidate_actions') or ())
            and isinstance(added, list) and 1 <= len(added) <= 3 and added == before.get('added_unit_ids')
            and all(type(unit) is int and unit > 0 for unit in added) and len(set(added)) == len(added)
            and isinstance(roster, list) and all(type(unit) is int and unit > 0 for unit in roster)
            and len(set(roster)) == len(roster) == observed['unit_count'] == initial + len(added)
            and set(added).issubset(roster))


def automatic_area_receipt(state, previous_map, observed, *, same_binding=False):
    """Correlate the original verified encounter and two independent successor reads.

    The caller compares the run store's account, server and device to the
    active GUI owner before setting same_binding. This operation sends no input.
    """
    return _automatic_area_receipt(state, previous_map, observed, same_binding=same_binding, pending_relic=False)


def _automatic_area_receipt(state, previous_map, observed, *, same_binding, pending_relic):
    if same_binding is not True or not isinstance(state, dict) or state.get('external_run'):
        return None
    guild = state.get('actual_guild_id')
    if (type(guild) is not int or guild <= 0 or state.get('target_guild_id') != guild
            or not isinstance(state.get('run_id'), str) or not state['run_id'] or state.get('shop_balance_due')):
        return None
    move = state.get('move_target')
    boundary = terminal_move(move)
    if (not boundary or boundary == 'verified_route_column'
            and move['map']['route_column']['run_id'] != state['run_id']):
        return None
    encounter = move.get('encounter') or {}
    if (not isinstance(encounter, dict) or encounter.get('kind') != 'relic'
            or encounter.get('scene') != 'relic_choice' or not _digest(encounter.get('frame'))):
        return None
    closed = _close_proof(state, move)
    if not closed:
        return None
    origin = move['map']
    start = _start_pair(origin, previous_map, observed, pending_relic=pending_relic)
    if not start or not _reward_counts_match(state, origin, observed, closed):
        return None
    return dict(start, registration='automatic_area_start', run_id=state['run_id'], guild_id=guild,
                boundary=boundary, relic=closed)


def relic_area_receipt(state, pending, previous, seen, *, same_binding=False, home=None):
    """Reconcile a pending original relic close directly on the next area's map."""
    proof = selected_relic_close(state, pending)
    if not proof or home is not None and not validate_relic_home(state, pending, home):
        return None
    tracked = dict(state, last_action=pending['action'], last_before=pending['before'])
    receipt = _automatic_area_receipt(tracked, previous, seen, same_binding=same_binding, pending_relic=True)
    if not receipt:
        return None
    if 'owned_relic_ids' in state:
        owned = state['owned_relic_ids']
        if (not isinstance(owned, list) or any(type(uid) is not int or uid <= 0 for uid in owned)
                or proof['relic_id'] not in owned or len(owned) != seen['relic_count']):
            return None
    return dict(receipt, relic=proof, operation_id=proof['operation_id'],
                home_frame=home['frame'] if home else None, home_tickets=home['ticket_count'] if home else None)
