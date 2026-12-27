"""Narrow wallet evidence for the two paid stages of the same slot event.

An event's description and the planner's expected winnings never count as a
receipt. A lower bound can permit a stake. Only an absolute wallet observation
can be used as a balance in a subsequent shopping projection.
"""
from dataclasses import dataclass

from .event_outcomes import PRINCIPAL


@dataclass(frozen=True, slots=True)
class _SlotLink:
    route: object
    offset: int
    next_event: int
    floor: int


def protocol_floor(forecast, event_id, link):
    if (isinstance(link, _SlotLink) and event_id == link.next_event
            and link.route is forecast.route and link.offset == forecast.offset):
        return link.floor
    return None


def next_protocol_link(forecast, result):
    """Keep one in-memory continuation after a confirmed, unreplaced click."""
    if forecast is None or forecast.route is None or not isinstance(result, dict):
        return None
    route, offset = forecast.route, forecast.offset
    uid = result.get('choice_id')
    if (uid not in (13161, 23161) or result.get('event_id') != uid // 10
            or result.get('verified') is not True or not result.get('operation_id')
            or result.get('source') != 'maa' or result.get('phase') != 'event_choice_observed'
            or result.get('event_rejections') != [] or result.get('choices_attempted') != [uid]
            or result.get('page') not in ('item_reward', 'event', 'event_animation')
            or type(offset) is not int or not 0 < offset <= len(route.nodes)
            or route.source != 'protocol' or result.get('enter_id') != route.enter_id
            or route.nodes[offset - 1].block_type != 5
            or result.get('block_id') != route.nodes[offset - 1].block_id):
        return None
    receipt = result.get('input_native') or {}
    if (receipt.get('native_ok') is not True
            or not any(row.get('name') == 'LabyEventSelectOnce' and row.get('completed') is True
                       and (row.get('action') or {}).get('success') is True
                       for row in receipt.get('nodes', ()))):
        return None
    amount = forecast.wallet if uid == 13161 else forecast.state.get('event_gold_floor')
    stake = PRINCIPAL.get(uid, 0)
    if (type(amount) is not int or not stake <= amount <= 9_999_999 or forecast.state.get('conflict')):
        return None
    # Never add an expected 2,000 or 4,000. The stake is debited even if the
    # prize is unobserved. The same proof cannot authorize a different stage.
    return _SlotLink(route, offset, uid // 10 + 1000, amount - stake)


_SLOT_SEQUENCE = (13161, 23161, 33161)


def _screen_key(progress):
    from .screen_move_resume import _digest
    move = progress.get('move_target') or {}
    source = move.get('map') or {}
    entry = move.get('encounter') or {}
    run = progress.get('decision_run_id')
    if (move.get('kind') != 'event' or entry.get('kind') != 'event' or entry.get('scene') != 'event'
            or not _digest(entry.get('frame')) or not _digest(source.get('frame_sha256'))
            or type(run) is not int or run <= 0 or type(move.get('target')) is not int
            or type(source.get('gold')) is not int or not 0 <= source['gold'] <= 9_999_999
            or type(source.get('region')) is not int or source['region'] != progress.get('region')):
        return None
    return [run, source['region'], move['target'], source['frame_sha256'], entry['frame'], source['gold'],
            progress.get('actual_guild_id'), move.get('event_origin_id')]


def _source_reads(saved, before):
    """No extra capture. Require two separate map tasks at the same departure point."""
    from .screen_map_registration import same_position
    from .screen_move_resume import _digest
    previous = saved.get('last_after') or {}
    old, new = previous.get('map') or {}, before.get('map') or {}
    reads = [previous.get('map_read_id'), before.get('map_read_id')]
    if (not all(type(i) is int and i > 0 for i in reads) or reads[0] == reads[1]
            or any(page.get('scene') != 'map' or page.get('handler') != 'map'
                   or not _digest(page.get('frame')) or page['frame'] != graph.get('frame_sha256')
                   or type(page.get('gold')) is not int or page['gold'] != graph.get('gold')
                   for page, graph in ((previous, old), (before, new)))
            or old.get('gold') != new.get('gold') or old.get('region') != new.get('region')
            or not same_position(old, new)):
        return None
    return reads


def departure_balance(progress, event_id):
    """Two independent same-node wallet readings, before accepting any reward."""
    move = progress.get('move_target') or {}
    reads = move.get('event_wallet_reads')
    if (not _screen_key(progress) or type(event_id) is not int or move.get('event_origin_id') != event_id
            or not isinstance(reads, list) or len(reads) != 2
            or not all(type(n) is int and n > 0 for n in reads) or reads[0] == reads[1]
            or progress.get('shop_balance_due') or progress.get('pending') or progress.get('pending_action')):
        return None
    gold = move['map']['gold']
    return gold if progress.get('gold') == gold else None


def _chain_rows(state):
    from .screen_move_resume import _digest
    move = state.get('move_target') or {}
    proof = move.get('slot_receipts')
    if not isinstance(proof, dict) or not proof.get('key') or proof['key'] != _screen_key(state):
        return None
    rows = proof.get('rows')
    if not isinstance(rows, list) or not 1 <= len(rows) <= len(_SLOT_SEQUENCE):
        return None
    for index, row in enumerate(rows):
        if (not isinstance(row, dict) or row.get('choice') != _SLOT_SEQUENCE[index]
                or not _digest(row.get('offer')) or not _digest(row.get('reward'))
                or type(row.get('amount')) is not int or not 0 < row['amount'] <= 9_999_999):
            return None
    return rows


def track_screen_funds(saved, action, before, after, updated):
    """Called only after the existing screen runner has reconciled its pending input."""
    from .screen_event_choice import _alpha_coin_amount
    from .screen_move_resume import _digest
    move = updated['move_target']
    if action['type'] in ('move', 'confirm_move'):
        if action['type'] == 'move':
            reads = _source_reads(saved, before)
            if reads:
                move = dict(move, event_wallet_reads=reads)
        if after.get('scene') == 'event' and type(after.get('event_id')) is int:
            move = dict(move, event_origin_id=after['event_id'])
        updated['move_target'] = move
        return
    if action['type'] != 'close_event_result':
        return
    source = action.get('event_source') or {}
    uid = source.get('choice_id')
    if uid not in _SLOT_SEQUENCE:
        return
    key = _screen_key(updated)
    offer = saved.get('last_before') or {}
    prior = saved.get('last_after') or {}
    amount = _alpha_coin_amount(before.get('items'))
    index = _SLOT_SEQUENCE.index(uid)
    rows = _chain_rows(saved) if index else []
    signature = ['获得道具', f'阿尔法金币×{amount}']
    if (not key or move.get('event_origin_id') != 1316 or rows is None or len(rows) != index or amount is None
            or source != dict(type='event_select', event_id=uid // 10, choice_id=uid)
            or source != saved.get('last_action') or source not in offer.get('candidate_actions', ())
            or offer.get('scene') != 'event' or offer.get('event_id') != uid // 10
            or not _digest(offer.get('frame')) or not _digest(before.get('frame')) or not _digest(prior.get('frame'))
            or any(page.get('scene') != 'event_obtained' or page.get('event_source') != source
                   or page.get('signature') != signature or page.get('items') != before['items']
                   for page in (prior, before))
            or action.get('signature') != signature or action not in before.get('candidate_actions', ())
            or not (after.get('scene') == 'map' or (after.get('scene') == 'event'
                    and index < 2 and after.get('event_id') == _SLOT_SEQUENCE[index + 1] // 10))):
        return
    row = dict(choice=uid, amount=amount, offer=offer['frame'], reward=before['frame'])
    updated['move_target'] = dict(move, slot_receipts=dict(key=key, rows=[*rows, row]))


def screen_floor(before, progress):
    """Use the old wallet minus stakes, only after the correct reward closed."""
    stage = {2316: 1, 3316: 2}.get(before.get('event_id'))
    if not stage or progress.get('shop_balance_due'):
        return None
    rows = _chain_rows(progress)
    gold = departure_balance(progress, 1316)
    if gold is None or not rows or len(rows) != stage:
        return None
    from .screen_event_choice import _alpha_coin_amount
    from .screen_move_resume import _digest
    last = progress.get('last_action') or {}
    award = progress.get('last_before') or {}
    arrived = progress.get('last_after') or {}
    uid = rows[-1]['choice']
    source = dict(type='event_select', event_id=uid // 10, choice_id=uid)
    signature = ['获得道具', f"阿尔法金币×{rows[-1]['amount']}"]
    if (last.get('type') != 'close_event_result' or last.get('event_source') != source
            or last.get('signature') != signature or last not in award.get('candidate_actions', ())
            or award.get('event_source') != source or award.get('signature') != signature
            or award.get('frame') != rows[-1]['reward'] or award.get('scene') != 'event_obtained'
            or _alpha_coin_amount(award.get('items')) != rows[-1]['amount']
            or arrived.get('scene') != 'event' or arrived.get('event_id') != before['event_id']
            or not _digest(arrived.get('frame')) or not _digest(before.get('frame'))):
        return None
    remaining = gold - sum(PRINCIPAL.get(row['choice'], 0) for row in rows)
    return remaining if remaining >= 0 else None


def slot_return_matches(state, uid, amount, gold):
    """Only exact observed awards enter the reconciliation, never the planning floor."""
    rows = _chain_rows(state)
    if not rows or type(gold) is not int:
        return False
    if amount is None:
        # Stopping the chain pays nothing and spends nothing.
        if (len(rows), uid) not in ((1, 23162), (2, 33162)):
            return False
    elif rows[-1]['choice'] != uid or rows[-1]['amount'] != amount:
        return False
    before = state['move_target']['map']['gold']
    return gold == before + sum(row['amount'] - PRINCIPAL.get(row['choice'], 0) for row in rows)


def slot_exit_verified(state, observation):
    """A geometrically correct landing cannot replace a missing paid-event receipt."""
    from .screen_event_choice import _alpha_coin_amount
    action = state.get('last_action') or {}
    origin = state.get('move_target') or {}
    if action.get('type') == 'close_event_result':
        source = action.get('event_source') or {}
        uid = source.get('choice_id')
        if uid not in (23161, 33161) and not (uid == 13161 and 'slot_receipts' in origin):
            return True
        award = state.get('last_before') or {}
        amount = _alpha_coin_amount(award.get('items'))
        if (amount is None or source != dict(type='event_select', event_id=uid // 10, choice_id=uid)
                or award.get('event_source') != source or award.get('scene') != 'event_obtained'
                or award.get('signature') != ['获得道具', f'阿尔法金币×{amount}']
                or action.get('signature') != award.get('signature') or action not in award.get('candidate_actions', ())):
            return False
    elif (action.get('type') == 'event_select' and action.get('choice_id') in (23162, 33162)
          and 'slot_receipts' in origin):
        uid, amount = action['choice_id'], None
        if action.get('event_id') != uid // 10:
            return False
    else:
        return True
    returned = state.get('last_after') or {}
    gold = observation.get('gold')
    if returned.get('scene') == 'map' and returned.get('gold') != gold:
        return False
    return ((observation.get('map') or {}).get('gold', gold) == gold
            and slot_return_matches(state, uid, amount, gold))
