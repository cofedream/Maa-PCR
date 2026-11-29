"""Carry visible map mark counters to the unchanged relic offer that follows."""

from .screen_move_resume import _digest
from .strategies import MARKS


def _values(graph):
    counters = graph.get('relic_mark_counts') or {}
    frame = graph.get('frame_sha256')
    if not _digest(frame) or counters.get('frame_sha256') != frame:
        return {}
    return {mark: value for mark, value in (counters.get('values') or {}).items()
            if mark in MARKS and type(value) is int and 0 <= value <= 30}


def _offer_scope(before, progress):
    move = progress.get('move_target') or {}
    prior = progress.get('last_after') or {}
    arrival = move.get('encounter') or {}
    graph = move.get('map') or {}
    if (progress.get('pending') or (progress.get('last_action') or {}).get('type') not in ('move', 'confirm_move')
            or move.get('kind') != 'relic' or arrival.get('kind') != 'relic'
            or arrival.get('scene') != 'relic_choice' or not _digest(arrival.get('frame'))
            or prior.get('frame') != arrival['frame'] or not _digest(graph.get('frame_sha256'))
            or before.get('scene') != 'relic_choice' or prior.get('scene') != before['scene']
            or not isinstance(before.get('choices'), list) or len(before['choices']) != 3
            or prior.get('choices') != before['choices'] or prior.get('remaining') != before.get('remaining')
            or type(before.get('remaining')) is not int or before['remaining'] <= 0
            or not progress.get('run_id') or type(progress.get('region')) is not int
            or progress['region'] != graph.get('region')
            or type(graph.get('gold')) is not int or graph['gold'] != progress.get('gold')
            or type(graph.get('relic_count')) is not int or graph['relic_count'] < 0):
        return None
    owned = progress.get('owned_relic_ids')
    if owned is not None and (not isinstance(owned, list) or len(owned) != graph['relic_count']):
        return None
    cards = []
    for slot, choice in enumerate(before['choices'], 1):
        if (not isinstance(choice, dict) or type(choice.get('choice_num')) is not int
                or choice['choice_num'] != slot or type(choice.get('relic_id')) is not int
                or choice['relic_id'] <= 0 or type(choice.get('count')) is not int or choice['count'] != 1):
            return None
        cards.append(choice['relic_id'])
    return (progress['run_id'], graph['frame_sha256'], arrival['frame'], graph['region'],
            graph['gold'], graph['relic_count'], tuple(cards), before['remaining'])


def bind_preview(port, view, before, progress):
    """Called after identity recovery matched the original ticket count and all three cards."""
    port.relic_offer_marks = None
    scope = _offer_scope(before, progress)
    if scope is None:
        return False
    source = progress['move_target']['map']
    graph = view.get('map') or {}
    if (view.get('scene') != 'map' or view.get('frame') != graph.get('frame_sha256')
            or view.get('region') != graph.get('region') or graph.get('region') != progress['region']
            or type(view.get('offer_gold')) is not int or type(before.get('gold')) is not int
            or view['offer_gold'] != before['gold'] or before['gold'] != progress['gold']
            or graph.get('gold', before['gold']) != before['gold']
            or view.get('relic_count') != source['relic_count'] or graph.get('relic_count') != source['relic_count']
            or type(source.get('unit_count')) is not int or view.get('unit_count') != source['unit_count']
            or graph.get('unit_count') != source['unit_count']):
        return False
    values = _values(graph)
    if values:
        port.relic_offer_marks = (scope, values)
    return bool(values)


def observed_stacks(port, before, progress):
    """Read only counters attached to this offer; an unobserved mark stays absent."""
    scope = _offer_scope(before, progress)
    if scope is None:
        return {}
    source = _values(progress['move_target']['map'])
    preview = getattr(port, 'relic_offer_marks', None)
    if not preview or preview[0] != scope:
        return source
    other = preview[1]
    return {mark: value for mark, value in (source | other).items()
            if mark not in source or mark not in other or source[mark] == other[mark]}
