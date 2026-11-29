"""Recover an untouched relic offer from a verified move and a fresh card read."""
from pathlib import Path

from .config import valid_guild_id
from .screen_map_registration import _bright_neighbours, _nodes
from .screen_move_resume import _digest
from .screen_run_store import _read


def _cards(view):
    if (not isinstance(view, dict) or view.get('scene') != 'relic_choice'
            or view.get('handler') != 'encounters' or not _digest(view.get('frame'))
            or type(view.get('remaining')) is not int or view['remaining'] != 1):
        return None
    choices, actions = view.get('choices'), view.get('candidate_actions')
    if not all(isinstance(rows, list) and len(rows) == 3 for rows in (choices, actions)):
        return None
    cards = []
    for slot, (choice, action) in enumerate(zip(choices, actions), 1):
        if not isinstance(choice, dict) or not isinstance(action, dict):
            return None
        relic, name = choice.get('relic_id'), action.get('name')
        if (type(relic) is not int or relic <= 0 or not isinstance(name, str) or not name.strip()
                or type(choice.get('count')) is not int or choice['count'] != 1
                or type(choice.get('choice_num')) is not int or choice['choice_num'] != slot
                or action.get('type') != 'select_relic' or type(action.get('choice_num')) is not int
                or action['choice_num'] != slot or type(action.get('relic_id')) is not int
                or action['relic_id'] != relic or type(action.get('remaining')) is not int
                or action['remaining'] != view['remaining']):
            return None
        cards.append((slot, relic, name, choice['count'], view['remaining']))
    if len({card[1] for card in cards}) != 3 or len({card[2] for card in cards}) != 3:
        return None
    return tuple(cards)


def offer_source(state, pending):
    if not isinstance(state, dict) or pending is not None or state.get('external_run') or state.get('shop_balance_due') is not None:
        return None
    guild, difficulty, tickets = state.get('actual_guild_id'), state.get('actual_difficulty'), state.get('entry_tickets')
    if (not valid_guild_id(guild) or guild != state.get('target_guild_id')
            or type(difficulty) is not int or not 1 <= difficulty <= 5 or type(tickets) is not int or tickets < 1
            or state.get('last_action') != {'type': 'confirm_move', 'kind': 'relic'}):
        return None
    move, before, offer = state.get('move_target'), state.get('last_before'), state.get('last_after')
    if (not isinstance(move, dict) or move.get('kind') != 'relic' or not isinstance(before, dict)
            or before.get('scene') != 'move_confirmation' or before.get('handler') != 'map'
            or before.get('move_target_verified') is not True or before.get('node_kind') != 'relic'
            or not _digest(before.get('frame')) or not isinstance(offer, dict)):
        return None
    graph, target, encounter = move.get('map'), move.get('target'), move.get('encounter')
    nodes = _nodes(graph)
    if (not nodes or type(target) is not int or target not in nodes or nodes[target][2] != 'relic'
            or type(state.get('region')) is not int or type(graph.get('region')) is not int
            or graph['region'] != state['region'] or not _digest(graph.get('frame_sha256'))
            or target not in _bright_neighbours(graph, {r['id']: r for r in graph['nodes']})
            or not isinstance(encounter, dict) or encounter.get('kind') != 'relic'
            or encounter.get('scene') != 'relic_choice' or encounter.get('frame') != offer.get('frame')):
        return None
    return _cards(offer)


def matches_offer(state, seen):
    source = offer_source(state, None)
    return source is not None and source == _cards(seen)


def read_context(directory, server, device):
    row = _read(Path(directory) / 'current.json')
    if row is None or row['finished']:
        return None
    binding, state = row['binding'], row['state']
    if (binding.get('server') != server or binding.get('device') != device
            or type(binding.get('account_id')) is not int or binding['account_id'] <= 0
            or row['run_id'] != state.get('run_id') or not offer_source(state, row['pending'])):
        return None
    return {key: row[key] for key in ('binding', 'run_id', 'revision', 'state', 'pending')}
