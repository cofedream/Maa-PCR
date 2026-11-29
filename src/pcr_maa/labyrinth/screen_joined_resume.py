"""Tie a battle recruitment's close button to its observed roster and destination."""
from .screen_map_checkpoint import _anchor, confirmed_encounter_landing
from .screen_map_registration import landed
from .screen_move_resume import _digest


def battle_join(progress, pending):
    return (isinstance(pending, dict) and (pending.get('action') or {}).get('type') == 'close_joined'
            and isinstance(progress.get('move_target'), dict) and progress.get('battle_started') is True
            and progress.get('challenge_kind') in ('normal_challenge', 'ex_challenge', 'boss_challenge'))


def _complete_roster(roster, count, recruits):
    return (isinstance(roster, list) and len(roster) == count
            and all(type(unit) is int and unit > 0 for unit in roster)
            and len(set(roster)) == count and all(unit in roster for unit in recruits))


def recruit_count_change(progress, units, after_count):
    """Bind the roster increase to this winning node and its named recruits."""
    move = progress.get('move_target') or {}
    origin = move.get('map') or {}
    frame, target = origin.get('frame_sha256'), move.get('target')
    before_count = origin.get('unit_count')
    before_known = move.get('source_known_unit_ids', [])
    if (not _digest(frame) or type(target) is not int or target == origin.get('current')
            or not any(tuple(edge) == (origin.get('current'), target)
                       for edge in origin.get('edges', ()) if isinstance(edge, (tuple, list)))
            or type(before_count) is not int or before_count < 1 or type(after_count) is not int
            or not isinstance(units, list) or not units or not _complete_roster(units, len(units), [])
            or not isinstance(before_known, list) or len(before_known) > before_count
            or not _complete_roster(before_known, len(before_known), [])):
        return None
    opening = progress.get('opening_grant_receipt') or {}
    start = (origin.get('survey') or {}).get('start')
    if (opening and origin.get('region') == 1 and type(start) is int and start == origin.get('current')
            and opening.get('guild_id') == progress.get('actual_guild_id')
            and opening.get('difficulty') == progress.get('actual_difficulty')):
        initial = opening.get('unit_ids')
        if not _complete_roster(initial, before_count, before_known):
            return None
        before_known = initial
    if move.get('kind') == 'boss':
        awards = move.get('boss_awards') or {}
        source = awards.get('source') or {}
        if (progress.get('last_boss_victory') is not True or source.get('target') != target
                or source.get('original_frame') != frame):
            return None
        win_frame = awards.get('win')
    elif (move.get('kind') in ('normal', 'ex')
          and progress.get('challenge_kind') == move['kind'] + '_challenge'):
        win = move.get('recruit_win') or {}
        if win.get('target') != target or win.get('origin_frame') != frame:
            return None
        win_frame = win.get('frame')
    else:
        return None
    if not _digest(win_frame):
        return None
    # Before the choice, each already-owned recruit must have an independent
    # membership record. The HUD increase then accounts for every other pick.
    returning = [unit for unit in units if unit in before_known]
    new = [unit for unit in units if unit not in before_known]
    if after_count != before_count + len(new):
        return None
    return dict(before=before_count, after=after_count, new_unit_ids=new, returning_unit_ids=returning,
                prior_known_unit_ids=list(before_known), win_frame=win_frame, source_frame=frame)


def validate_join_home(progress, pending, home):
    if not battle_join(progress, pending) or not isinstance(home, dict) or progress.get('shop_balance_due'):
        return False
    departure = progress.get('departure_receipt') or {}
    remaining = departure.get('home_tickets')
    # Some uninterrupted entries have no recovery receipt. Their original
    # quote and independently recorded new-game admission still prove one entry.
    if remaining is None:
        remaining = progress.get('entry_tickets')
        if type(remaining) is not int or remaining < 1 or not progress.get('actual_guild_id'):
            return False
        remaining -= 1
    elif (departure.get('guild_id') != progress.get('actual_guild_id')
          or departure.get('entry_tickets') != progress.get('entry_tickets')
          or type(remaining) is not int or departure.get('entry_tickets') != remaining + 1):
        return False
    return (home.get('handler') == 'entry' and home.get('scene') == 'labyrinth_home'
            and home.get('run_active') is True and type(home.get('ticket_count')) is int
            and home['ticket_count'] == remaining and _digest(home.get('frame')))


def _observed_acquisition(progress, pending):
    action, before = pending['action'], pending['before']
    units = action.get('unit_ids')
    if isinstance(units, list) and len(units) == 2:
        from .screen_boss_area_transfer import boss_joined_units
        return boss_joined_units(progress, pending)
    selected = progress.get('last_action') or {}
    choices = progress.get('last_before') or {}
    admitted = progress.get('last_after') or {}
    if (not isinstance(units, list) or len(units) != 1 or type(units[0]) is not int or units[0] <= 0
            or selected.get('type') != 'select_unit' or selected.get('unit_id') != units[0]
            or choices.get('scene') != 'unit_choice' or selected not in choices.get('candidate_actions', ())
            or not _digest(choices.get('frame')) or not _digest(admitted.get('frame'))
            or not _digest(before.get('frame')) or before.get('handler') != 'encounters'
            or before.get('scene') != 'joined' or admitted.get('scene') != 'joined'
            or before.get('added_unit_ids') != units or admitted.get('added_unit_ids') != units
            or admitted.get('awaiting_join_ids')):
        return None
    return units


def _joined_evidence(progress, pending, seen, store, current_binding, home, previous_map, *, allow_missing_roster):
    if not battle_join(progress, pending) or current_binding != store.binding:
        return None
    if home is not None and not validate_join_home(progress, pending, home):
        return None
    units = _observed_acquisition(progress, pending)
    graph = seen.get('map') or {}
    move = progress['move_target']
    if (not units or seen.get('handler') != 'map' or seen.get('scene') != 'map'
            or not _digest(seen.get('frame')) or graph.get('frame_sha256') != seen['frame']
            or type(seen.get('map_read_id')) is not int or seen['map_read_id'] <= 0
            or seen.get('region') != graph.get('region') or not _anchor(graph)
            or progress.get('shop_balance_due') is not None):
        return None
    area_landing = None
    if len(units) == 2:
        # The third-area Boss grants two cards together before returning the
        # player to the next area's start. Its brief old map is not the destination.
        from .screen_boss_area_transfer import boss_area_landing
        area_landing = boss_area_landing(progress, pending, previous_map, seen)
        if not area_landing:
            return None
    elif graph.get('region') != progress.get('challenge_region'):
        return None
    cash, old_cash = seen.get('gold'), progress.get('gold')
    count, relic_count = seen.get('unit_count'), seen.get('relic_count')
    if (type(cash) is not int or cash < 0 or type(old_cash) is int and cash < old_cash
            or type(count) is not int or count < 1 or type(relic_count) is not int or relic_count < 0):
        return None
    roster = progress.get('owned_unit_ids')
    if roster is not None and not _complete_roster(roster, count, units):
        return None
    live_roster = seen.get('owned_unit_ids')
    roster_change = None
    if roster is None and live_roster is None:
        roster_change = recruit_count_change(progress, units, count)
    if roster is None and live_roster is None and not roster_change and not allow_missing_roster:
        return None
    if live_roster is not None and (not _complete_roster(live_roster, count, units)
            or roster is not None and set(roster) != set(live_roster)):
        return None
    origin = move.get('map') or {}
    start = (origin.get('survey') or {}).get('start')
    opening = progress.get('opening_grant_receipt')
    if opening and type(start) is int and start == origin.get('current') and origin.get('region') == 1:
        previous_roster = opening.get('unit_ids')
        if (opening.get('guild_id') != progress.get('actual_guild_id')
                or opening.get('difficulty') != progress.get('actual_difficulty')
                or not _complete_roster(previous_roster, origin.get('unit_count'), [])):
            return None
        checked = live_roster if live_roster is not None else roster
        if checked is not None and set(checked) != set(previous_roster).union(units):
            return None
    landing = area_landing or {'method': 'map_registration'}
    if not area_landing and not landed(move.get('map'), graph, move.get('target')):
        from .screen_map_registration import landed_via_source_recovery
        source = progress.get('move_source_receipt') or {}
        recovery = store.move_source_recovery(source.get('operation_id'))
        departure = progress.get('departure_receipt') or {}
        if (source and source.get('departure_operation_id') == departure.get('operation_id')
                and source.get('guild_id') == progress.get('actual_guild_id')
                and landed_via_source_recovery(move, graph, recovery, source)):
            landing = {'method': 'original_viewport', 'source_operation_id': source['operation_id']}
        else:
            challenge = {'normal': 'normal_challenge', 'ex': 'ex_challenge', 'boss': 'boss_challenge'}
            if challenge.get(move.get('kind')) != progress.get('challenge_kind'):
                return None
            evidence = confirmed_encounter_landing(move, previous_map, seen)
            if not evidence:
                return None
            landing = dict(method='encounter_column', **evidence)
    receipt = dict(operation_id=pending['id'], run_id=store.run_id, unit_ids=units,
                owned_unit_ids=live_roster if live_roster is not None else roster,
                gold_before=old_cash, gold_after=cash, unit_count=count, relic_count=relic_count,
                joined_frame=pending['before']['frame'], map_frame=seen['frame'],
                map_read_id=seen['map_read_id'], region=graph['region'], map_anchor=_anchor(graph),
                landing=landing, original_target=move['target'], origin_frame=move['map'].get('frame_sha256'),
                observed_current=graph['current'],
                home_frame=home.get('frame') if home else None)
    if roster_change:
        known = progress.get('known_unit_ids', [])
        if not isinstance(known, list) or not _complete_roster(known, len(known), []):
            return None
        known = list(dict.fromkeys([*roster_change['prior_known_unit_ids'], *known, *units]))
        if len(known) > count:
            return None
        receipt.update(roster_change=roster_change, known_unit_ids=known)
    return receipt


def joined_map_receipt(progress, pending, seen, store, current_binding, home=None, *, previous_map=None):
    return _joined_evidence(progress, pending, seen, store, current_binding, home, previous_map, allow_missing_roster=False)


def joined_destination_verified(progress, pending, seen, store, current_binding, home=None, *, previous_map=None):
    """Permit a role-panel read at the verified destination when the complete roster is missing."""
    if progress.get('owned_unit_ids') is not None or seen.get('owned_unit_ids') is not None:
        return False
    proof = _joined_evidence(progress, pending, seen, store, current_binding, home, previous_map,
                             allow_missing_roster=True)
    return proof is not None and 'roster_change' not in proof
