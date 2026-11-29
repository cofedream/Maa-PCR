"""Resume a partial role inventory after the signed-in player returns to the same tile."""
from .config import valid_guild_id
from .screen_inventory import _roles_action
from .screen_map_registration import same_position
from .screen_move_resume import _digest


def _map_page(view):
    if not isinstance(view, dict) or view.get('scene') != 'map' or view.get('handler') != 'map':
        return False
    graph = view.get('map')
    return (isinstance(graph, dict) and _digest(view.get('frame')) and view['frame'] == graph.get('frame_sha256')
            and type(view.get('map_read_id')) is int and view['map_read_id'] > 0
            and type(view.get('region')) is int and 1 <= view['region'] <= 5 and view['region'] == graph.get('region')
            and all(type(view.get(k)) is int and view[k] >= 0 and view[k] == graph.get(k)
                    for k in ('gold', 'unit_count', 'relic_count')))


def interrupted_role_scan(state, pending):
    if not isinstance(state, dict) or not isinstance(pending, dict) or not pending.get('id'):
        return None
    action, panel = pending.get('action'), pending.get('before')
    opened, arrival, origin = (state.get(key) for key in ('last_action', 'last_after', 'last_before'))
    if (not all(isinstance(v, dict) for v in (action, panel, opened, arrival))
            or action.get('type') != 'inventory_roles_scroll' or opened.get('type') != 'inventory_roles_open'
            or state.get('resume_map_inventory') is not True or state.get('move_target') is not None
            or state.get('shop_balance_due') is not None or state.get('external_run') or not _map_page(origin)
            or not state.get('run_id') or origin['region'] != state.get('region') or origin['gold'] != state.get('gold')
            or not same_position(state.get('map_anchor'), origin['map'])
            or not all(v.get('unit_count') == origin['unit_count'] and v.get('region') == origin['region']
                       for v in (opened, panel, arrival))
            or any(v.get('scene') != 'inventory_roles' or v.get('handler') != 'inventory' or not _digest(v.get('frame'))
                   for v in (panel, arrival))):
        return None
    ids = panel.get('seen_ids')
    position = panel.get('position_in_list')
    if (not isinstance(ids, list) or not 0 < len(ids) < origin['unit_count']
            or any(type(i) is not int or i <= 0 for i in ids) or ids != sorted(set(ids))
            or not _digest(panel.get('signature')) or type(position) not in (int,float) or not 0 <= position <= 1
            or type(panel.get('steps')) is not int or panel['steps'] != 0
            or 'direction' not in panel or panel['direction'] not in (None, 'up', 'down')
            or _roles_action(panel) != action):
        return None
    return dict(origin=origin, seen_ids=ids)


def validate_inventory_home(state, pending, home):
    if not interrupted_role_scan(state, pending) or not isinstance(home, dict):
        return False
    grant = state.get('opening_grant_receipt')
    return (isinstance(grant, dict) and grant.get('run_active') is True and bool(grant.get('operation_id'))
            and _digest(grant.get('home_frame')) and _digest(grant.get('map_frame'))
            and valid_guild_id(state.get('actual_guild_id'))
            and state['actual_guild_id'] == grant.get('guild_id') == state.get('target_guild_id')
            and type(state.get('actual_difficulty')) is int and state['actual_difficulty'] == grant.get('difficulty')
            and type(state.get('entry_tickets')) is int and type(grant.get('home_tickets')) is int
            and grant['home_tickets'] == state['entry_tickets'] - 1 and grant['home_tickets'] >= 0
            and home.get('handler') == 'entry' and home.get('scene') == 'labyrinth_home'
            and _digest(home.get('frame')) and home.get('run_active') is True
            and type(home.get('ticket_count')) is int and home['ticket_count'] == grant['home_tickets']
            and home.get('tickets', home['ticket_count']) == home['ticket_count'])


def inventory_scan_receipt(state, pending, home, previous, seen, *, saved_binding, current_binding):
    """Retire a pure scroll interrupted by closing the panel to check the profile."""
    if (not validate_inventory_home(state, pending, home) or not isinstance(saved_binding, dict)
            or not isinstance(current_binding, dict) or saved_binding != current_binding
            or any(type(b.get('account_id')) is not int or b['account_id'] <= 0
                   or not all(isinstance(b.get(k), str) and b[k] for k in ('server','device'))
                   for b in (saved_binding,current_binding))):
        return None
    origin = state['last_before']
    actor = origin['map'].get('actor_template')
    if not actor:
        return None
    for view in (previous, seen):
        if (not _map_page(view) or view['map'].get('actor_template') != actor
                or any(view[k] != origin[k] for k in ('region','gold','unit_count','relic_count'))
                or not same_position(origin['map'], view['map']) or not same_position(state['map_anchor'], view['map'])):
            return None
    if previous['map_read_id'] == seen['map_read_id'] or not same_position(previous['map'], seen['map']):
        return None
    panel = pending['before']
    seed = dict(run_id=state['run_id'], source_operation_id=pending['id'], region=origin['region'],
                unit_count=origin['unit_count'], seen_ids=list(panel['seen_ids']),
                source_signature=panel['signature'], source_frame=panel['frame'])
    return dict(operation_id=pending['id'], run_id=state['run_id'], resolution='role_inventory_reopened_on_map',
                binding=dict(current_binding), seed=seed, home=home, maps=[previous,seen])
