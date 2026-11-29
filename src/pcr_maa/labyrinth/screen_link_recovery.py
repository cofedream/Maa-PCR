"""Reconcile a LINK imprint, its recruitment notice and the subsequent map."""
from copy import deepcopy

from .batch import BatchStopped
from .screen_map_checkpoint import _anchor, confirmed_encounter_landing
from .screen_map_registration import landed
from .screen_move_resume import _digest


def validate_link_home(state, pending, home):
    if not isinstance(pending, dict) or not isinstance(home, dict):
        return False
    action, before = pending.get('action') or {}, pending.get('before') or {}
    selected = dict(action, type='select_ticket')
    move = state.get('move_target') or {}
    encounter = move.get('encounter') or {}
    entry = state.get('entry_tickets')
    return (action.get('type') == 'close_ticket' and before.get('scene') == 'link_obtained'
            and action in before.get('candidate_actions', ()) and _digest(before.get('frame'))
            and state.get('last_action') == selected
            and selected in (state.get('last_before') or {}).get('candidate_actions', ())
            and action.get('ticket_id') == before.get('ticket_id')
            and action.get('element') == before.get('element') and action.get('count') == before.get('quantity')
            and move.get('kind') == encounter.get('kind') == 'link' and encounter.get('scene') == 'ticket_choice'
            and _digest(encounter.get('frame')) and state.get('actual_guild_id') == state.get('target_guild_id')
            and bool(state.get('actual_guild_id')) and type(state.get('actual_difficulty')) is int
            and state.get('shop_balance_due') is None and type(entry) is int and entry > 0
            and home.get('scene') == 'labyrinth_home' and home.get('handler') == 'entry'
            and home.get('run_active') is True and type(home.get('ticket_count')) is int
            and home['ticket_count'] == entry - 1 and _digest(home.get('frame')))


def _unit_list(ids):
    return (isinstance(ids, list) and all(type(unit) is int and unit > 0 for unit in ids)
            and len(ids) == len(set(ids)))


def joined_roster_fields(state, original_count, added_ids, observed_count, *, already_applied=False):
    """Confirm the recruited IDs and retain only the roster the observations can account for."""
    if (type(original_count) is not int or original_count < 0 or type(observed_count) is not int
            or not _unit_list(added_ids) or not added_ids
            or not original_count <= observed_count <= original_count + len(added_ids)):
        return None
    known = state.get('known_unit_ids', [])
    if not _unit_list(known):
        return None
    roster = state.get('owned_unit_ids')
    if roster is not None:
        if not _unit_list(roster) or not already_applied and not set(known).issubset(roster):
            return None
        if already_applied and len(roster) == observed_count:
            members = list(roster)
        else:
            if len(roster) != original_count:
                return None
            members = list(dict.fromkeys([*roster, *added_ids]))
        if len(members) != observed_count or not set(known).issubset(members) or not set(added_ids).issubset(members):
            return None
        return dict(known_unit_ids=members, owned_unit_ids=members)
    if observed_count != original_count + len(added_ids):
        return None
    if not already_applied and (len(known) > original_count or not set(known).isdisjoint(added_ids)):
        return None
    confirmed = list(dict.fromkeys([*known, *added_ids]))
    if len(confirmed) > observed_count:
        return None
    fields = dict(known_unit_ids=confirmed)
    if len(confirmed) == observed_count:
        fields['owned_unit_ids'] = confirmed
    return fields


def link_map_receipt(state, grant, previous, seen):
    move = state.get('move_target') or {}
    origin = move.get('map') or {}
    encounter = move.get('encounter') or {}
    if (move.get('kind') != 'link' or encounter.get('kind') != 'link'
            or encounter.get('scene') != 'ticket_choice' or not _digest(encounter.get('frame'))
            or state.get('shop_balance_due') is not None or not isinstance(previous, dict) or not isinstance(seen, dict)):
        return None
    added = grant.get('unit_ids')
    if not isinstance(added, list) or type(grant.get('count')) is not int or len(added) != grant['count']:
        return None
    admitted = state.get('last_after') or {}
    already_applied = admitted.get('scene') == 'joined' and admitted.get('link_grant') == grant
    count = seen.get('unit_count')
    original_count = origin.get('unit_count')
    count_fields = dict(unit_count_before=original_count)
    if original_count is None and _unit_list(state.get('owned_unit_ids')):
        # Older map captures omitted this counter. A complete pre-award roster
        # still supplies it; a post-award roster verifies only the final count.
        original_count = len(state['owned_unit_ids'])
        count_fields = {} if already_applied else dict(unit_count_before=original_count,
                                                      unit_count_before_source='confirmed_roster')
    fields = joined_roster_fields(state, original_count, added, count, already_applied=already_applied)
    if not fields:
        return None
    full = fields.get('owned_unit_ids')
    for page in (previous, seen):
        graph = page.get('map') or {}
        if (page.get('scene') != 'map' or page.get('handler') != 'map'
                or not _digest(page.get('frame')) or graph.get('frame_sha256') != page['frame']
                or type(page.get('map_read_id')) is not int or page['map_read_id'] <= 0
                or not _anchor(graph) or graph.get('region') != origin.get('region')
                or page.get('region') != graph['region']
                or type(page.get('unit_count')) is not int or page['unit_count'] != count
                or type(page.get('gold')) is not int or page['gold'] != origin.get('gold')
                or type(page.get('relic_count')) is not int or page['relic_count'] != origin.get('relic_count')):
            return None
        live = page.get('owned_unit_ids')
        if live is not None:
            if (not _unit_list(live) or len(live) != count or not set(fields['known_unit_ids']).issubset(live)
                    or full is not None and set(live) != set(full)):
                return None
            full = live
    if previous['map_read_id'] == seen['map_read_id']:
        return None
    if all(landed(origin, page['map'], move.get('target')) for page in (previous, seen)):
        landing = {'method': 'map_registration'}
    else:
        registration = confirmed_encounter_landing(move, previous, seen)
        if not registration:
            return None
        landing = dict(method='encounter_column', **registration)
    return dict(ticket_id=grant['ticket_id'], unit_ids=list(added), **count_fields, **fields,
                map_frame=seen['frame'], map_reads=[previous['map_read_id'], seen['map_read_id']],
                map_anchor=_anchor(seen['map']), region=seen['region'], gold_after=seen['gold'],
                unit_count=seen['unit_count'], relic_count=seen['relic_count'], landing=landing)


def recover_link_on_map(port, store, sidecar, home, current_binding, previous, seen):
    from .screen_reward_navigation_store import mark_reward_closed, pending_ticket_context
    from .screen_run import _advance

    pending, state = store.pending, store.state
    if (current_binding != store.binding or not validate_link_home(state, pending, home)
            or sidecar.get('run_id') != store.run_id or sidecar.get('revision') != store.revision
            or sidecar.get('operation_id') != pending['id']):
        raise BatchStopped('screen_old_run_resume_unknown')
    if seen.get('scene') != 'map' or not previous:
        return False
    joined = deepcopy(sidecar['joined'])
    if not port.reconcile(pending['action'], pending['before'], joined):
        return False
    grant = joined.get('link_grant') or {}
    if (grant.get('source_frame') != pending['before']['frame'] or grant.get('remaining') != 1
            or not port.reconcile(sidecar['action'], joined, seen)):
        return False
    receipt = link_map_receipt(state, grant, previous, seen)
    if not receipt:
        return False
    if sidecar['status'] == 'prepared':
        context = pending_ticket_context(store.directory, current_binding['server'], current_binding['device'])
        sidecar = mark_reward_closed(store.directory, context, seen)
    receipt.update(operation_id=pending['id'], run_id=store.run_id, guild_id=state['actual_guild_id'],
                   difficulty=state['actual_difficulty'], home_tickets=home['ticket_count'],
                   home_frame=home['frame'], joined_frame=joined['frame'])
    popup = dict(sidecar, verified_home_frame=home['frame'], verified_map_frame=seen['frame'])
    admitted = _advance(state, pending['action'], pending['before'], joined)
    updated = _advance(admitted, sidecar['action'], joined, seen)
    updated.pop('move_target')
    updated.update(map_anchor=receipt['map_anchor'], link_reward_receipt=receipt)
    store.settle_link_reward(updated, receipt, popup)
    return True
