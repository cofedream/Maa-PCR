"""Register a settled ordinary shop exit whose remaining map shows the shop and the next boss."""

from .config import valid_guild_id
from .screen_area_transfer import visible_terminal_target
from .screen_map_checkpoint import _anchor
from .screen_move_resume import _digest
from .screen_run_store import _valid_id
from .screen_shop_area_transfer import _exit_dialog


def _inventory(ids, *, unique):
    return (isinstance(ids, list) and all(type(uid) is int and uid > 0 for uid in ids)
            and (not unique or len(set(ids)) == len(ids)))


def _landing(state, move, page):
    from .screen_map_registration import landed_at_single_exit

    if not isinstance(page, dict):
        return None
    graph = page.get('map')
    frame = page.get('frame')
    units, relics, gold = state['owned_unit_ids'], state['owned_relic_ids'], state['gold']
    if (page.get('scene') != 'map' or page.get('handler') != 'map' or not isinstance(graph, dict)
            or not _digest(frame) or graph.get('frame_sha256') != frame or not _anchor(graph)
            or page.get('region') != state['region'] or graph.get('region') != state['region']
            or type(page.get('map_read_id')) is not int or page['map_read_id'] <= 0):
        return None
    for field, value in (('gold', gold), ('unit_count', len(units)), ('relic_count', len(relics))):
        if type(page.get(field)) is not int or page[field] != value:
            return None
        if field in graph and (type(graph[field]) is not int or graph[field] != value):
            return None
    for name, expected in (('owned_unit_ids', units), ('owned_relic_ids', relics)):
        if name in page and (not _inventory(page[name], unique=name == 'owned_unit_ids')
                             or sorted(page[name]) != sorted(expected)):
            return None
    landing = landed_at_single_exit(move, graph)
    return landing if landing and landing.get('kind') == 'shop' and landing.get('landmark_kind') == 'boss' else None


def shop_return_receipt(state, previous, seen, *, same_binding=False):
    """Read a settled leave, the initial exit map and two fresh maps on the same account and device."""
    if (same_binding is not True or not isinstance(state, dict) or not _valid_id(state.get('run_id'))
            or state.get('external_run') or not valid_guild_id(state.get('actual_guild_id'))
            or state['actual_guild_id'] != state.get('target_guild_id') or state.get('shop_balance_due') is not None
            or state.get('last_action') != {'type': 'shop_leave_confirm'} or not _exit_dialog(state.get('last_before'))
            or not _inventory(state.get('owned_unit_ids'), unique=True) or not state['owned_unit_ids']
            or not _inventory(state.get('owned_relic_ids'), unique=False)
            or type(state.get('gold')) is not int or state['gold'] < 0):
        return None
    move = state.get('move_target')
    if not isinstance(move, dict) or move.get('kind') != 'shop' or move.get('terminal_shop_exit') or move.get('area_transition'):
        return None
    origin, entry = move.get('map'), move.get('encounter')
    if (not isinstance(origin, dict) or type(state.get('region')) is not int or origin.get('region') != state['region']
            or not _digest(origin.get('frame_sha256')) or not isinstance(entry, dict) or entry.get('kind') != 'shop'
            or entry.get('scene') != 'shop' or not _digest(entry.get('frame'))
            or visible_terminal_target(move, 4, 'shop')):
        return None
    exit_map = state.get('last_after')
    landings = [_landing(state, move, page) for page in (exit_map, previous, seen)]
    if not all(landings) or previous['map_read_id'] == seen['map_read_id']:
        return None
    if any(page['map_read_id'] == exit_map['map_read_id'] and page['frame'] == exit_map['frame']
           for page in (previous, seen)):
        return None
    return dict(registration='ordinary_shop_return', run_id=state['run_id'], guild_id=state['actual_guild_id'],
                region=state['region'], target=move['target'], exit_map_gold=exit_map['gold'], gold=seen['gold'],
                unit_count=seen['unit_count'], relic_count=seen['relic_count'],
                owned_unit_ids=list(state['owned_unit_ids']), owned_relic_ids=list(state['owned_relic_ids']),
                source_frame=origin['frame_sha256'], encounter_frame=entry['frame'],
                confirmed_frame=state['last_before']['frame'], exit_map_frame=exit_map['frame'],
                exit_map_read_id=exit_map['map_read_id'], map_anchor=_anchor(seen['map']),
                map_reads=[previous['map_read_id'], seen['map_read_id']], map_frames=[previous['frame'], seen['frame']],
                landings=landings)
