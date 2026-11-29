"""Account for event recruits and their separately displayed coin reward."""
from copy import deepcopy

from .batch import BatchStopped
from .screen_joined_resume import _complete_roster, _observed_acquisition, battle_join, validate_join_home
from .screen_link_recovery import joined_roster_fields
from .screen_map_checkpoint import _anchor, confirmed_encounter_landing
from .screen_map_registration import landed
from .screen_move_resume import _digest


def _event_move(state):
    move = state.get('move_target') or {}
    encounter = move.get('encounter') or {}
    if (move.get('kind') == encounter.get('kind') == 'event' and encounter.get('scene') == 'event'
            and _digest(encounter.get('frame')) and _digest((move.get('map') or {}).get('frame_sha256'))
            and state.get('shop_balance_due') is None):
        return move
    return None


def direct_event_join(state, pending):
    """Identify the same event choice and two observations of its admitted party."""
    if not _event_move(state) or not isinstance(pending, dict) or state.get('battle_started') is True:
        return None
    selected = state.get('last_action') or {}
    offer = state.get('last_before') or {}
    admitted = state.get('last_after') or {}
    before = pending.get('before') or {}
    close = pending.get('action') or {}
    units = close.get('unit_ids')
    if (selected.get('type') != 'event_select' or offer.get('scene') != 'event'
            or offer.get('handler') != 'encounters' or not _digest(offer.get('frame'))
            or type(selected.get('event_id')) is not int or type(selected.get('choice_id')) is not int
            or offer.get('event_id') != selected['event_id'] or selected['choice_id'] // 10 != selected['event_id']
            or selected not in offer.get('candidate_actions', ()) or close.get('type') != 'close_joined'
            or not isinstance(units, list) or not units or any(type(u) is not int or u <= 0 for u in units)
            or len(set(units)) != len(units)):
        return None
    for page in (admitted, before):
        if (page.get('scene') != 'joined' or page.get('handler') != 'encounters'
                or not _digest(page.get('frame')) or page.get('added_unit_ids') != units
                or page.get('candidate_actions') != [close] or page.get('awaiting_join_ids')):
            return None
    return list(units)


def capture_event_join(state, pending):
    """Save the admitted roster before advancing from the joined dialog to the coin dialog."""
    move = _event_move(state)
    if not move:
        return None
    if battle_join(state, pending):
        units = _observed_acquisition(state, pending)
        source = {}
    else:
        units = direct_event_join(state, pending)
        choice = state.get('last_action') or {}
        source = dict(event_kind='direct_recruit', event_id=choice.get('event_id'), choice_id=choice.get('choice_id'))
    roster = state.get('owned_unit_ids')
    origin = move['map']
    count = origin.get('unit_count')
    if not units or type(count) is not int or count <= 0:
        return None
    if roster is not None:
        if not isinstance(roster, list) or not _complete_roster(roster, len(roster), units):
            return None
        if not count <= len(roster) <= count + len(units):
            return None
        source['owned_unit_ids'] = list(roster)
    return dict(operation_id=pending['id'], action=deepcopy(pending['action']), unit_ids=units,
                joined_frame=pending['before']['frame'],
                run_id=state.get('run_id'), origin_frame=origin['frame_sha256'], target=move['target'], **source)


def _join_record(state, pending):
    if not isinstance(pending, dict):
        return None
    kind = (pending.get('action') or {}).get('type')
    if kind == 'close_joined':
        return capture_event_join(state, pending)
    move = _event_move(state)
    if kind != 'close_event_gold' or not move:
        return None
    record = move.get('event_join') or {}
    if (record.get('run_id') != state.get('run_id') or not _digest(record.get('joined_frame'))
            or record.get('target') != move['target'] or record.get('origin_frame') != move['map']['frame_sha256']
            or (record.get('action') or {}).get('type') != 'close_joined' or not record.get('unit_ids')
            or record['unit_ids'] != record['action'].get('unit_ids')
            or record.get('owned_unit_ids') != state.get('owned_unit_ids')):
        return None
    return record


def validate_event_home(state, pending, home):
    join = _join_record(state, pending)
    if not join:
        return False
    if join.get('event_kind') != 'direct_recruit':
        return validate_join_home(state, {'action': join['action']}, home)
    tickets = state.get('entry_tickets')
    return (isinstance(home, dict) and home.get('scene') == 'labyrinth_home' and home.get('handler') == 'entry'
            and _digest(home.get('frame')) and home.get('run_active') is True and type(home.get('ticket_count')) is int
            and bool(state.get('actual_guild_id')) and state['actual_guild_id'] == state.get('target_guild_id')
            and type(tickets) is int and tickets > 0 and home['ticket_count'] == tickets - 1)


def event_map_receipt(state, pending, award, event_battle, previous, seen, *, store, current_binding, home=None):
    from .screen_event_battle import event_bonus_source, matches_bonus
    from .screen_event_choice import verified_gold_page

    move = _event_move(state)
    join = _join_record(state, pending)
    if (not move or not join or not isinstance(event_battle, dict) or current_binding != store.binding
            or move.get('event_battle') is not None and move['event_battle'] != event_battle
            or not isinstance(previous, dict) or home is not None and not validate_event_home(state, pending, home)):
        return None
    with_battle = dict(state, move_target=dict(move, event_battle=event_battle))
    if join.get('event_kind') == 'direct_recruit' or event_battle.get('event_kind') == 'direct_recruit':
        from .screen_event_battle import verified_direct_join
        if (any(join.get(k) != event_battle.get(k) for k in ('event_kind', 'event_id', 'choice_id'))
                or join['unit_ids'] != event_battle.get('unit_ids')
                or pending['action']['type'] == 'close_joined' and verified_direct_join(with_battle, pending) != join['unit_ids']):
            return None
    if (award.get('handler') != 'encounters' or not _digest(award.get('frame')) or not verified_gold_page(award)
            or award.get('event_source') != event_bonus_source(with_battle) or not matches_bonus(with_battle, award)):
        return None
    amount, cash = award.get('amount'), award.get('gold')
    if amount != event_battle.get('amount'):
        return None
    if pending['action']['type'] == 'close_event_gold' and (
            pending['action'] != award['candidate_actions'][0] or pending['before'] != award):
        return None
    prior_cash = event_battle.get('gold_before_bonus')
    if prior_cash is not None and (type(prior_cash) is not int or prior_cash < 0
            or not _digest(event_battle.get('gold_before_bonus_frame')) or prior_cash + amount != cash):
        return None
    source = move['map']
    if join.get('event_kind') == 'direct_recruit' and type(source.get('gold')) is int:
        if source['gold'] < 0 or source['gold'] + amount != cash:
            return None
        if prior_cash is None:
            prior_cash = source['gold']
    if not isinstance(seen, dict):
        return None
    membership = joined_roster_fields(state, source.get('unit_count'), join['unit_ids'],
                                      seen.get('unit_count'), already_applied=True)
    if membership is None:
        return None
    full = membership.get('owned_unit_ids')
    live_roster = None
    for page in (previous, seen):
        graph = page.get('map') or {}
        count = page.get('unit_count')
        if (page.get('scene') != 'map' or page.get('handler') != 'map' or not _digest(page.get('frame'))
                or type(page.get('map_read_id')) is not int or page['map_read_id'] <= 0
                or graph.get('frame_sha256') != page['frame'] or not _anchor(graph)
                or page.get('region') != graph['region'] or graph['region'] != source.get('region')
                or type(count) is not int or count != seen['unit_count']
                or type(page.get('gold')) is not int or page['gold'] != cash
                or type(page.get('relic_count')) is not int or page['relic_count'] != source.get('relic_count')):
            return None
        ids = page.get('owned_unit_ids')
        if ids is not None:
            if (not _complete_roster(ids, count, membership['known_unit_ids'])
                    or full is not None and set(ids) != set(full)
                    or live_roster is not None and set(ids) != set(live_roster)):
                return None
            live_roster = ids
    if previous['map_read_id'] == seen['map_read_id']:
        return None
    if all(landed(source, page['map'], move['target']) for page in (previous, seen)):
        landing = dict(method='map_registration')
    else:
        evidence = confirmed_encounter_landing(move, previous, seen)
        if not evidence:
            return None
        landing = dict(method='encounter_column', **evidence)
    return dict(operation_id=join['operation_id'], run_id=store.run_id, guild_id=state['actual_guild_id'],
                difficulty=state['actual_difficulty'], unit_ids=join['unit_ids'], **membership,
                joined_frame=join['joined_frame'], popup_frame=award['frame'], amount=amount,
                gold_before=prior_cash, gold_after=cash, unit_count_before=source['unit_count'],
                unit_count=seen['unit_count'], relic_count=seen['relic_count'],
                home_tickets=home['ticket_count'] if home else None, home_frame=home['frame'] if home else None,
                map_frame=seen['frame'], map_read_id=seen['map_read_id'],
                map_reads=[previous['map_read_id'], seen['map_read_id']], region=seen['region'],
                map_anchor=_anchor(seen['map']), landing=landing, event_battle=event_battle)


def recover_event_on_map(port, store, sidecar, home, current_binding, previous, seen):
    from .screen_event_navigation_store import event_context, mark_event_closed
    from .screen_run import _advance

    state, pending = store.state, store.pending
    if (current_binding != store.binding or not validate_event_home(state, pending, home)
            or sidecar.get('run_id') != store.run_id or sidecar.get('revision') != store.revision
            or sidecar.get('operation_id') != pending['id'] or pending['action']['type'] != 'close_joined'):
        raise BatchStopped('screen_old_run_resume_unknown')
    if not previous or seen.get('scene') != 'map':
        return False
    award = sidecar['award']
    receipt = event_map_receipt(state, pending, award, sidecar['event_battle'], previous, seen,
                                store=store, current_binding=current_binding, home=home)
    if not receipt or not port.reconcile(sidecar['action'], award, seen):
        return False
    if sidecar['status'] == 'prepared':
        context = event_context(store.directory, current_binding['server'], current_binding['device'])
        sidecar = mark_event_closed(store.directory, context, seen)
    popup = dict(sidecar, verified_home_frame=home['frame'], verified_map_frame=seen['frame'])
    state['move_target'] = dict(state['move_target'], event_battle=sidecar['event_battle'])
    updated = _advance(state, pending['action'], pending['before'], award)
    updated = _advance(updated, sidecar['action'], award, seen)
    updated.pop('move_target')
    updated.update(map_anchor=receipt['map_anchor'], event_reward_receipt=receipt)
    store.settle_event_reward(updated, receipt, popup)
    return True
