"""Account for the third area's Boss awards when the game moves directly to area four."""

from .screen_area_transfer import next_start_receipt, visible_terminal_target
from .screen_map_registration import _bright_neighbours, _nodes
from .screen_move_resume import _digest


def _boundary(move):
    if not isinstance(move, dict) or move.get('kind') != 'boss':
        return None
    graph = move.get('map')
    if not isinstance(graph, dict) or graph.get('region') != 3 or graph.get('total_areas') != 5:
        return None
    encounter = move.get('encounter') or {}
    if (not isinstance(encounter, dict) or encounter.get('kind') != 'boss'
            or encounter.get('scene') not in ('boss_challenge', 'team')
            or not _digest(encounter.get('frame'))):
        return None
    if visible_terminal_target(move, 3, 'boss'):
        return 'visible_end' if graph['survey']['end'] == move['target'] else 'clipped_end_scenery'
    # The third area's only Boss is its endpoint. A verified Boss challenge
    # after taking its unique illuminated bridge also identifies that endpoint
    # when the animated Boss obscures the background used by the end survey.
    survey = graph.get('survey') or {}
    target = move.get('target')
    points = _nodes(graph)
    if (not isinstance(survey, dict) or encounter['scene'] != 'boss_challenge'
            or type(target) is not int or target not in points
            or points[target][2] != 'boss' or not _digest(graph.get('frame_sha256'))
            or survey.get('frame_sha256') != graph['frame_sha256'] or survey.get('end') is not None):
        return None
    rows = {row['id']: row for row in graph['nodes']}
    if _bright_neighbours(graph, rows) == {target}:
        return 'reachable_boss_challenge'
    return None


def _battle(state):
    return (state.get('battle_started') is True and state.get('challenge_kind') == 'boss_challenge'
            and state.get('challenge_region') == 3 and state.get('challenge_total_areas') == 5
            and not state.get('final_boss_victory') and not state.get('external_run')
            and type(state.get('actual_guild_id')) is int and state['actual_guild_id'] > 0
            and state.get('target_guild_id') == state['actual_guild_id'])


def _source(move):
    return dict(original_frame=move['map']['frame_sha256'], target=move['target'],
                encounter_frame=move['encounter']['frame'])


def _page(view, kind):
    return (isinstance(view, dict) and view.get('scene') == kind and view.get('handler') == 'encounters'
            and _digest(view.get('frame')))


def track_boss_rewards(saved, action, before, after, updated):
    """Retain selection proofs after each original action has reconciled."""
    move = updated.get('move_target')
    if not _battle(updated) or not _boundary(move):
        return
    evidence = dict(move.get('boss_awards') or {})
    kind = action.get('type')
    if (kind == 'battle_next' and before.get('scene') in ('battle_victory', 'boss_summary')
            and before.get('handler') == 'battle' and before.get('boss_victory_verified') is True
            and _digest(before.get('frame'))):
        evidence['source'] = _source(move)
        evidence.setdefault('win', before['frame'])
    elif not evidence.get('win') or evidence.get('source') != _source(move):
        return
    elif (kind == 'select_relic' and _page(before, 'relic_choice') and _page(after, 'relic_obtained')
            and action in (before.get('candidate_actions') or ()) and action.get('remaining') == 1
            and type(action.get('relic_id')) is int and action['relic_id'] > 0 and after.get('quantity') == 1
            and after.get('relic_id') == action['relic_id'] and after.get('added_relic_ids') == [action['relic_id']]):
        evidence['relic'] = dict(action=action, selected_frame=before['frame'], obtained_frame=after['frame'])
    elif (kind == 'close_relic' and _page(before, 'relic_obtained') and evidence.get('relic')
            and action in (before.get('candidate_actions') or ())
            and dict(action, type='select_relic') == evidence['relic']['action']
            and before.get('added_relic_ids') == [action['relic_id']] and before.get('quantity') == 1):
        evidence['relic_close'] = before['frame']
    elif kind == 'select_unit' and evidence.get('relic_close') and _page(before, 'unit_choice'):
        picks = evidence.get('picks') or []
        unit = action.get('unit_id')
        # The CN area-three reward offers two successive selections. Each
        # card must be identified on its own screen, including the second.
        if (action not in (before.get('candidate_actions') or ()) or type(unit) is not int or unit <= 0
                or len(picks) >= 2 or any(pick['unit_id'] == unit for pick in picks)
                or type(before.get('remaining')) is not int or before['remaining'] != 2 - len(picks)):
            return
        evidence['picks'] = [*picks, dict(unit_id=unit, frame=before['frame'])]
    else:
        return
    updated['move_target'] = dict(move, boss_awards=evidence)


def boss_joined_units(progress, pending):
    """Return the two selected units only after the actual joined dialog confirms both."""
    move = progress.get('move_target')
    if (not _battle(progress) or not _boundary(move) or progress.get('last_boss_victory') is not True
            or not isinstance(pending, dict)):
        return None
    awards = move.get('boss_awards') or {}
    picks = awards.get('picks') or []
    relic = awards.get('relic') or {}
    selection = relic.get('action') or {}
    if (awards.get('source') != _source(move) or not _digest(awards.get('win')) or not _digest(awards.get('relic_close'))
            or not _digest(relic.get('selected_frame')) or not _digest(relic.get('obtained_frame'))
            or selection.get('type') != 'select_relic' or type(selection.get('relic_id')) is not int
            or selection['relic_id'] <= 0 or len(picks) != 2
            or not all(isinstance(p, dict) and type(p.get('unit_id')) is int and p['unit_id'] > 0
                       and _digest(p.get('frame')) for p in picks)
            or picks[0]['frame'] == picks[1]['frame']):
        return None
    before = pending.get('before') or {}
    admitted = progress.get('last_after') or {}
    action = pending.get('action') or {}
    units = action.get('unit_ids')
    if (action.get('type') != 'close_joined' or action not in (before.get('candidate_actions') or ())
            or not isinstance(units, list) or len(units) != 2 or not all(type(u) is int for u in units)
            or len(set(units)) != 2 or set(units) != {p['unit_id'] for p in picks}
            or not _page(before, 'joined') or not _page(admitted, 'joined')
            or before.get('added_unit_ids') != units or admitted.get('added_unit_ids') != units
            or before.get('awaiting_join_ids') or admitted.get('awaiting_join_ids')):
        return None
    return units


def boss_area_landing(progress, pending, previous, seen):
    """Provide a landing witness to the joined owner, which validates the account and roster."""
    from .screen_joined_resume import recruit_count_change

    units = boss_joined_units(progress, pending)
    if not units or progress.get('shop_balance_due'):
        return None
    move = progress['move_target']
    origin = move['map']
    receipt = next_start_receipt(origin, previous, seen)
    if not receipt:
        return None
    award = move['boss_awards']['relic']['action']['relic_id']
    complete = progress.get('owned_relic_ids')
    relics = complete if complete is not None else progress.get('known_relic_ids')
    if (not isinstance(relics, list) or award not in relics or type(origin.get('relic_count')) is not int
            or (complete is not None and len(complete) != seen['relic_count'])
            or len(relics) > seen['relic_count'] or seen['relic_count'] != origin['relic_count'] + 1
            or type(origin.get('gold')) is not int or seen['gold'] < origin['gold']
            or not recruit_count_change(progress, units, seen['unit_count'])):
        return None
    return dict(receipt, method='boss_awards_next_area', boundary=_boundary(move),
                win_frame=move['boss_awards']['win'], relic_id=award, unit_ids=units)
