"""Settle one selected relic after its acquired-item dialog was closed to verify the account."""

from collections import Counter

from .batch import BatchStopped
from .screen_area_transfer import relic_area_receipt, terminal_move, validate_area_home
from .screen_map_checkpoint import _anchor, confirmed_encounter_landing
from .screen_map_registration import landed
from .screen_move_resume import _digest
from .screen_relic_offer_resume import _cards, offer_source


_STOCKS = (('unit_count', 'owned_unit_ids', 'known_unit_ids'), ('relic_count', 'owned_relic_ids', 'known_relic_ids'))


def _inventory(ids, count, *, unique, complete):
    return (type(count) is int and count >= 0 and isinstance(ids, list) and len(ids) <= count
            and (not complete or len(ids) == count) and all(type(uid) is int and uid > 0 for uid in ids)
            and (not unique or len(set(ids)) == len(ids)))


def _inventory_after(state, action, pages=()):
    """Derive known contents, preserving which lists were actually read in full."""
    origin = state['move_target']['map']
    result = {}
    for count_key, owned_key, known_key in _STOCKS:
        old_count = origin.get(count_key)
        unique = count_key == 'unit_count'
        partial = state.get(known_key, [])
        if not _inventory(partial, old_count, unique=unique, complete=False):
            return None
        full = owned_key in state
        ids = state.get(owned_key, partial)
        if full and (not _inventory(ids, old_count, unique=unique, complete=True)
                     or not Counter(partial) <= Counter(ids)):
            return None
        expected = list(ids) if unique else [*ids, action['relic_id']]
        count = old_count if unique else old_count + 1
        for view in pages:
            if owned_key not in view:
                continue
            observed = view[owned_key]
            if (not _inventory(observed, count, unique=unique, complete=True)
                    or not Counter(expected) <= Counter(observed)):
                return None
            if not full:
                expected, full = list(observed), True
        result[owned_key if full else known_key] = expected
    return result


def selected_relic(state, pending):
    if not isinstance(pending, dict):
        return None
    original = offer_source(state, None)
    before, action = pending.get('before'), pending.get('action')
    if (not original or _cards(before) != original or not isinstance(action, dict)
            or action not in before['candidate_actions'] or action.get('type') != 'select_relic'):
        return None
    origin = state['move_target']['map']
    if (type(origin.get('gold')) is not int or origin['gold'] < 0
            or state.get('gold') != origin['gold'] or _inventory_after(state, action) is None):
        return None
    return action


def validate_relic_reward_home(state, pending, home):
    return bool(selected_relic(state, pending) and validate_area_home(state, home))


def map_matches_inventory(state, pending, seen):
    action = selected_relic(state, pending)
    if not action or not isinstance(seen, dict):
        return False
    move = state['move_target']
    origin, graph = move['map'], seen.get('map') or {}
    if (seen.get('scene') != 'map' or seen.get('handler') != 'map' or not _digest(seen.get('frame'))
            or type(seen.get('map_read_id')) is not int or seen['map_read_id'] <= 0 or not _anchor(graph)
            or graph.get('frame_sha256') != seen['frame'] or seen.get('region') != graph['region']
            or any(type(seen.get(k)) is not int for k in ('gold', 'unit_count', 'relic_count'))
            or any(k in graph and (type(graph[k]) is not int or graph[k] != seen[k])
                   for k in ('gold', 'unit_count', 'relic_count'))
            or seen['gold'] != origin['gold'] or seen['unit_count'] != origin['unit_count']
            or seen['relic_count'] != origin['relic_count'] + 1):
        return False
    if seen['region'] != origin['region'] and not (seen['region'] == origin['region'] + 1 and terminal_move(move)):
        return False
    return _inventory_after(state, action, (seen,)) is not None


def build_relic_reward(state, pending, sidecar, home, previous, seen, *, same_binding):
    from .screen_relic_navigation_store import verified_relic_close
    from .screen_run import _advance

    if (same_binding is not True or not validate_relic_reward_home(state, pending, home)
            or not isinstance(sidecar, dict) or sidecar.get('status') not in ('prepared', 'closed')
            or sidecar.get('run_id') != state.get('run_id') or sidecar.get('operation_id') != pending.get('id')
            or sidecar.get('source_relic_id') != pending['action']['relic_id']):
        return None
    first, award = sidecar.get('first_read'), sidecar.get('award')
    close = verified_relic_close(state, pending, first, award)
    if (not close or close != sidecar.get('action') or not all(map_matches_inventory(state, pending, page)
            for page in (previous, seen)) or previous['map_read_id'] == seen['map_read_id']
            or previous['region'] != seen['region']):
        return None
    source = state['move_target']
    origin = source['map']
    selected = pending['action']
    acquired = _advance(state, selected, pending['before'], award)
    expected = _inventory_after(state, selected)
    resolved = _inventory_after(state, selected, (previous, seen))
    if resolved is None or any(acquired.get(field, []) != ids for field, ids in expected.items()):
        return None
    for _, owned, known in _STOCKS:
        if known in expected:
            acquired.pop(owned, None)
    acquired.update(expected)
    closing = dict(id=sidecar['navigation_id'], action=close, before=award)
    transfer = None
    if seen['region'] != origin['region']:
        transfer = relic_area_receipt(acquired, closing, previous, seen, same_binding=True, home=home)
        if not transfer:
            return None
        registration = dict(method='automatic_area_start', transfer=transfer)
    elif terminal_move(source):
        # A terminal tile can flash before the game actually enters its next area.
        return None
    elif all(landed(origin, page['map'], source['target']) for page in (previous, seen)):
        registration = dict(method='map_registration')
    else:
        registered = confirmed_encounter_landing(source, previous, seen)
        if not registered:
            return None
        registration = dict(method='encounter_column', **registered)
    updated = _advance(acquired, close, award, seen)
    # A matching HUD count alone does not turn a partial ID list into a verified panel read.
    for _, owned, known in _STOCKS:
        if known in resolved:
            updated.pop(owned, None)
    updated.update(resolved)
    updated.pop('move_target')
    updated['map_anchor'] = _anchor(seen['map'])
    if transfer:
        updated.update(last_area_transfer=transfer, area_transfer_receipt=transfer)
    receipt = dict(operation_id=pending['id'], run_id=state['run_id'], guild_id=state['actual_guild_id'],
                   difficulty=state['actual_difficulty'], relic_id=selected['relic_id'], name=selected['name'],
                   choice_num=selected['choice_num'], quantity=1, unit_count_before=origin['unit_count'],
                   relic_count_before=origin['relic_count'],
                   gold=seen['gold'], unit_count=seen['unit_count'], relic_count=seen['relic_count'],
                   home_frame=home['frame'], home_tickets=home['ticket_count'], source_frame=origin['frame_sha256'],
                   target=source['target'], selected_frame=pending['before']['frame'], acquired_frame=award['frame'],
                   result_reads=[first['result_read_id'], award['result_read_id']], region=seen['region'],
                   map_frames=[previous['frame'], seen['frame']], map_reads=[previous['map_read_id'], seen['map_read_id']],
                   map_anchor=updated['map_anchor'], landing=registration)
    if 'owned_relic_ids' in state:
        receipt['old_relic_ids'] = list(state['owned_relic_ids'])
    for _, owned, known in _STOCKS:
        receipt[known] = list(resolved[owned] if owned in resolved else resolved[known])
        if owned in resolved:
            receipt[owned] = list(resolved[owned])
    updated['relic_reward_receipt'] = receipt
    return updated, receipt


def recover_relic_on_map(port, store, sidecar, home, current_binding, previous, seen):
    from .screen_relic_navigation_store import mark_relic_closed, relic_context

    state, pending = store.state, store.pending
    if (current_binding != store.binding or not validate_relic_reward_home(state, pending, home)
            or sidecar.get('run_id') != store.run_id or sidecar.get('revision') != store.revision
            or sidecar.get('operation_id') != pending['id']):
        raise BatchStopped('screen_old_run_resume_unknown')
    if not build_relic_reward(state, pending, sidecar, home, previous, seen, same_binding=True):
        return False
    if not port.reconcile(sidecar['action'], sidecar['award'], seen):
        return False
    if sidecar['status'] == 'prepared':
        context = relic_context(store.directory, current_binding['server'], current_binding['device'])
        sidecar = mark_relic_closed(store.directory, context, seen)
    store.settle_relic_reward(sidecar, home, previous, seen, current_binding)
    return True
