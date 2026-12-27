"""Keep the last verified, screen-visible player position across worker restarts."""

from .screen_map_registration import _bright_neighbours, _nodes, landed, same_position
from .screen_move_resume import _digest


def _anchor(graph):
    nodes = _nodes(graph)
    if not nodes or type(graph.get('region')) is not int or not 1 <= graph['region'] <= 5:
        return None
    return {
        'region': graph['region'],
        'current': graph['current'],
        'nodes': [{'id': index, 'kind': kind, 'box': list(box)}
                  for index, (_, _, kind, box) in sorted(nodes.items())],
    }


def confirmed_encounter_landing(move, previous, observed):
    """Register both independent post-encounter map reads against the selected source platform."""
    from .screen_map_registration import landed_after_encounter
    if (not previous or previous.get('scene') != 'map' or observed.get('scene') != 'map'
            or any(type(page.get('map_read_id')) is not int or page['map_read_id'] <= 0
                   or page.get('frame') != (page.get('map') or {}).get('frame_sha256')
                   for page in (previous, observed))
            or previous['map_read_id'] == observed['map_read_id']
            or any(previous.get(field) != observed.get(field) for field in ('region', 'gold', 'unit_count', 'relic_count'))):
        return None
    first = landed_after_encounter(move, previous['map'])
    second = landed_after_encounter(move, observed['map'])
    if first and second:
        return dict(second, first_arrival_frame=previous['frame'],
                    arrival_reads=[previous['map_read_id'], observed['map_read_id']])
    return None


def _completed_action(state, move, action, before, returned):
    """Recheck the recorded action against its own encounter, before using the map it returned."""
    kind, op = move.get('kind'), action.get('type')
    entry = move.get('encounter') or {}
    if (not _digest(entry.get('frame')) or not _digest(before.get('frame'))
            or entry.get('kind') != kind or before.get('awaiting_join_ids')):
        return None
    if op == 'close_event_result' and kind == 'event':
        source = action.get('event_source') or {}
        if (entry.get('scene') not in ('event', 'rest') or before.get('handler') != 'encounters'
                or not before.get('event_source') or not before.get('signature') or not before.get('candidate_actions')):
            return None
        if (before['event_source'] != source or before['signature'] != action.get('signature')
                or action not in before['candidate_actions']):
            return False
        from .screen_event_choice import _alpha_coin_amount, reconcile
        if source.get('type') == 'event_select':
            if (type(source.get('event_id')) is not int or type(source.get('choice_id')) is not int
                    or source['choice_id'] // 10 != source['event_id'] or before.get('scene') != 'event_obtained'):
                return False
            amount = _alpha_coin_amount(before.get('items'))
            if amount is not None:
                gold = move['map'].get('gold')
                if type(gold) is not int or type(returned.get('gold')) is not int:
                    return None
                from .event_outcomes import PRINCIPAL
                uid = source['choice_id']
                if uid in (23161, 33161) or (uid == 13161 and 'slot_receipts' in move):
                    from .screen_replay_state import slot_return_matches
                    if not slot_return_matches(state, uid, amount, returned['gold']):
                        return False
                elif returned['gold'] != gold + amount - PRINCIPAL.get(uid, 0):
                    return False
        elif source.get('type') != 'rest':
            return None
        return True if reconcile(action, before, returned) else None
    if op == 'shop_leave_confirm' and kind == 'shop':
        from .screen_shop_area_transfer import _exit_dialog
        return True if entry.get('scene') == 'shop' and _exit_dialog(before) else None
    if op == 'close_relic' and kind == 'relic':
        from .screen_area_transfer import _obtained_relic_close
        if before.get('relic_id') is not None and action.get('relic_id') != before['relic_id']:
            return False
        return True if _obtained_relic_close(move, action, before) else None
    if op == 'battle_next' and kind in ('normal', 'ex'):
        from .screen_battle import reconcile
        challenge = f'{kind}_challenge'
        if (entry.get('scene') in (challenge, 'team') and state.get('battle_started') is True
                and state.get('challenge_kind') == challenge and state.get('challenge_region') == returned.get('region')
                and before.get('handler') == 'battle' and before.get('scene') == 'battle_victory'
                and reconcile(action, before, returned)):
            return True
    return None


def _return_geometry(move, page):
    graph = page.get('map') or {}
    points = _nodes(graph)
    if (not points or page.get('scene') != 'map' or page.get('handler') != 'map'
            or not _digest(page.get('frame')) or page['frame'] != graph.get('frame_sha256')
            or type(page.get('map_read_id')) is not int or page['map_read_id'] <= 0
            or page.get('region') != graph.get('region') or graph.get('region') != move['map']['region']):
        return None
    actor = graph.get('actor_template')
    if not isinstance(actor, str) or not actor:
        return None
    return points[graph['current']], actor


def _changed_exit(saved, observed):
    """Match only a visible neighbour of the occupied platform across a possible camera pan."""
    def neighbours(graph):
        rows = _nodes(graph)
        x, y, _, _ = rows[graph['current']]
        return [(nx-x, ny-y, kind) for nx, ny, kind, _ in rows.values() if kind and 250 < nx-x < 470]
    return any(abs(x-u) < 35 and abs(y-v) < 25 and kind != other
               for x, y, kind in neighbours(saved) for u, v, other in neighbours(observed))


def completed_encounter_return(state, observation, *, same_binding, resuming=False):
    """Return (local proof, contradiction). Missing local evidence can use the historical map fallback."""
    move = state['move_target']
    before, action, returned = (state.get(k) or {} for k in ('last_before', 'last_action', 'last_after'))
    if action.get('type') not in ('close_event_result', 'close_relic', 'shop_leave_confirm', 'battle_next'):
        return None, False
    if returned.get('scene') != 'map':
        return None, False
    if not same_binding:
        return None, False
    complete = _completed_action(state, move, action, before, returned)
    if complete is not True:
        return None, complete is False
    origin = move['map']
    target = move['target']
    old = _nodes(origin)
    options = [dest for source, dest in origin.get('edges', ()) if source == origin['current']]
    if target not in options:
        return None, bool(options)
    if old[target][2] != move['kind']:
        return None, old[target][2] is not None
    after = _return_geometry(move, returned)
    now = _return_geometry(move, observation)
    if not after or not now or not origin.get('actor_template'):
        return None, False
    if (after[1] != now[1] or now[1] != origin['actor_template']
            or any(point[2] not in (None, move['kind']) or abs(point[1] - old[target][1]) > 23
                   for point, _ in (after, now))
            or any(field in observation and field in returned and observation[field] != returned[field]
                   for field in ('gold', 'unit_count', 'relic_count'))):
        return None, True
    if any(other != target and other in old and abs(old[other][1] - old[target][1]) <= 46 for other in options):
        return None, False
    if resuming and (returned['frame'], returned['map_read_id']) == (observation['frame'], observation['map_read_id']):
        return None, True
    graph = observation['map']
    exits = _bright_neighbours(graph, {row['id']: row for row in graph['nodes']})
    if not exits or _changed_exit(returned['map'], graph):
        return None, False
    return dict(method='completed_encounter_return', action=action['type'], kind=move['kind'],
                target=target, region=graph['region'], current=graph['current'], exits=sorted(exits),
                source_frame=origin.get('frame_sha256'), encounter_frame=move['encounter']['frame'],
                completion_frame=before['frame'], returned_frame=returned['frame'], map_frame=observation['frame'],
                map_read_id=observation['map_read_id']), False


def update_map_checkpoint(state, observation, *, resuming=False, previous_map=None, same_binding=False):
    """Return whether this observation can be used. Failed checks leave state intact."""
    move = state.get('move_target')
    if move is not None:
        if state.get('pending') or state.get('pending_action'):
            return False
        if not isinstance(move, dict):
            return False
        origin = move.get('map')
        planned = move.get('target')
        if (type(planned) is not int or planned not in _nodes(origin)
                or type(origin.get('region')) is not int or not 1 <= origin['region'] <= 5
                or origin['current'] == planned):
            return False

    scene = observation.get('scene')
    if scene != 'map':
        if scene == 'area_transition' and move is not None and not move.get('area_transition'):
            state['move_target'] = dict(move, area_transition=True)
        return True

    # Leave the purchase receipt and shelf available to settle the debit.
    if state.get('shop_balance_due') is not None:
        return False
    here = _anchor(observation.get('map'))
    if here is None or ('region' in observation and observation['region'] != here['region']):
        return False
    if move is not None:
        shop_exit = move.get('terminal_shop_exit') is not None and move.get('kind') == 'shop'
        crossed = not shop_exit and move.get('area_transition') is True and here['region'] == origin['region'] + 1
        if not crossed and here['region'] != origin['region']:
            if shop_exit:
                from .screen_shop_area_transfer import shop_area_receipt
                transfer = shop_area_receipt(state, None, previous_map, observation, same_binding=same_binding)
            else:
                from .screen_area_transfer import automatic_area_receipt
                transfer = automatic_area_receipt(state, previous_map, observation, same_binding=same_binding)
            if not transfer:
                return False
            state['last_area_transfer'] = transfer
            state['area_transfer_receipt'] = transfer
            crossed = True
        if not crossed and shop_exit:
            # The old shop tile may flash while the area changes automatically.
            return False
        if not crossed and move.get('kind') == 'relic' and move.get('encounter'):
            from .screen_area_transfer import terminal_move
            if terminal_move(move):
                # An area-ending relic can briefly expose the old map before a
                # further reward or the next area's start. Keep its original edge.
                return False
        if not crossed and move.get('kind') == 'event':
            from .screen_replay_state import slot_exit_verified
            if not slot_exit_verified(state, observation):
                return False
        local, conflict = (None, False) if crossed else completed_encounter_return(
            state, observation, same_binding=same_binding, resuming=resuming)
        if conflict:
            return False
        if local:
            state['last_landing'] = dict(encounter=move['encounter'], registration=local)
        elif not crossed and not landed(origin, here, planned):
            encounter = move.get('encounter') or {}
            if (encounter.get('kind') != move.get('kind') or not encounter.get('scene')
                    or not isinstance(encounter.get('frame'), str) or len(encounter['frame']) != 64):
                return False
            if move.get('kind') == 'shop' and state.get('last_action') == {'type': 'shop_leave_confirm'}:
                from .screen_map_registration import landed_at_single_exit
                landmark = landed_at_single_exit(move, observation['map']) or {}
            else:
                landmark = {}
            if landmark.get('landmark_kind') == 'boss':
                from .screen_shop_return import shop_return_receipt
                receipt = shop_return_receipt(state, previous_map, observation, same_binding=same_binding)
                if not receipt:
                    return False
                state['shop_return_receipt'] = receipt
            else:
                recovery = confirmed_encounter_landing(move, previous_map, observation)
                if not recovery:
                    return False
                state['last_landing'] = dict(encounter=encounter, registration=recovery)
        del state['move_target']
    elif resuming:
        previous = state.get('map_anchor', state.get('position'))
        if previous is not None and not same_position(previous, here):
            return False
    state['map_anchor'] = here
    return True
