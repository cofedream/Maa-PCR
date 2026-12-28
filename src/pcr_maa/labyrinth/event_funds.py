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
