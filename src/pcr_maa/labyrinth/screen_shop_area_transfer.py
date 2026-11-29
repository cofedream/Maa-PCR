"""Reconcile the area-four shop exit on the following area's starting platform."""

from . import screen_area_transfer as transfer
from .config import valid_guild_id
from .screen_move_resume import _digest
from .screen_run_store import _valid_id
from .shop_execution import _is_exit_confirmation, _normalized, _text


def _shop_reading(page, expected):
    if not isinstance(page, dict) or page.get('scene') != 'shop' or page.get('handler') != 'shop':
        return None
    reading = page.get('shop_reading')
    if (page.get('shop_state') == expected and _digest(page.get('frame')) and isinstance(reading, dict)
            and reading.get('state') == expected and reading.get('same_frame') is True
            and reading.get('status') == 'observed' and reading.get('source') == 'maa'):
        return reading
    return None


def _exit_dialog(page):
    reading = _shop_reading(page, 'exit_confirmation')
    words = reading.get('words') if reading else None
    if not isinstance(words, dict):
        return False
    for field in ('DialogTitle', 'DialogBody', 'Confirm'):
        rows = words.get(field)
        if not isinstance(rows, list) or not rows or any(
                not isinstance(w, dict) or not isinstance(w.get('text'), str) for w in rows):
            return False
    return _is_exit_confirmation(_text(words['DialogTitle']), _normalized(_text(words['DialogBody'])), words)


def _shop_move(state):
    if (not isinstance(state, dict) or not _valid_id(state.get('run_id')) or state.get('external_run')
            or not valid_guild_id(state.get('actual_guild_id'))
            or state.get('target_guild_id') != state['actual_guild_id']
            or state.get('shop_balance_due') is not None):
        return None
    move = state.get('move_target')
    if not isinstance(move, dict) or not transfer.visible_terminal_target(move, 4, 'shop'):
        return None
    entry = move.get('encounter')
    if (isinstance(entry, dict) and entry.get('kind') == 'shop' and entry.get('scene') == 'shop'
            and _digest(entry.get('frame')) and move['map'].get('total_areas') == 5):
        return move
    return None


def selected_shop_exit(state, pending):
    """Bind a leave confirmation to the last settled shelf; currency is not shown on the dialog."""
    move = _shop_move(state)
    if (not move or not isinstance(pending, dict) or not _valid_id(pending.get('id'))
            or pending.get('action') != {'type': 'shop_leave_confirm'}
            or state.get('last_action') != {'type': 'shop_leave'}):
        return None
    shelf, opened, confirming = state.get('last_before'), state.get('last_after'), pending.get('before')
    reading = _shop_reading(shelf, 'shop')
    if not reading or not _exit_dialog(opened) or not _exit_dialog(confirming):
        return None
    gold = shelf.get('gold')
    if (type(gold) is not int or gold < 0 or type(reading.get('balance')) is not int or reading['balance'] != gold
            or type(state.get('gold')) is not int or state['gold'] != gold):
        return None
    return dict(operation_id=pending['id'], run_id=state['run_id'], guild_id=state['actual_guild_id'],
                target=move['target'], source_frame=move['map']['frame_sha256'],
                encounter_frame=move['encounter']['frame'], shelf_frame=shelf['frame'],
                opened_frame=opened['frame'], confirmed_frame=confirming['frame'], exit_gold=gold)


def validate_shop_exit_home(state, pending, home):
    return bool(selected_shop_exit(state, pending) and transfer.validate_area_home(state, home))


def _settled_exit(state, move):
    proof = move.get('terminal_shop_exit')
    if (not isinstance(proof, dict)
            or proof.get('run_id') != state['run_id'] or proof.get('guild_id') != state['actual_guild_id']
            or proof.get('target') != move['target'] or proof.get('source_frame') != move['map']['frame_sha256']
            or proof.get('encounter_frame') != move['encounter']['frame'] or not _valid_id(proof.get('operation_id'))
            or not all(_digest(proof.get(k)) for k in ('shelf_frame', 'opened_frame', 'confirmed_frame'))
            or type(proof.get('exit_gold')) is not int or proof['exit_gold'] < 0):
        return None
    action = state.get('last_action')
    before = state.get('last_before') or {}
    if action == {'type': 'shop_leave_confirm'}:
        return proof if _exit_dialog(before) and before['frame'] == proof['confirmed_frame'] else None
    # A next-area button can follow the old shop tile. Its settled receipt
    # replaces last_action, but the original exit and balance are still bound.
    after = state.get('last_after') or {}
    graph = after.get('map') or {}
    if (action == {'type': 'next_area', 'region': 4} and move.get('area_transition') is True
            and before.get('handler') == 'map' and before.get('scene') == 'area_transition' and _digest(before.get('frame'))
            and after.get('handler') == 'map' and after.get('scene') == 'map' and after.get('region') == 5
            and graph.get('region') == 5 and _digest(after.get('frame')) and after['frame'] == graph.get('frame_sha256')
            and type(after.get('map_read_id')) is int and after['map_read_id'] > 0):
        return proof
    return None


def shop_area_receipt(state, pending, previous, seen, *, same_binding=False, home=None):
    """Read the two area-five starts; never submit or infer a purchase or another exit."""
    move = _shop_move(state)
    if not move or same_binding is not True:
        return None
    if home is not None and not validate_shop_exit_home(state, pending, home):
        return None
    proof = selected_shop_exit(state, pending) if pending is not None else _settled_exit(state, move)
    if not proof:
        return None
    origin = move['map']
    receipt = transfer.next_start_receipt(origin, previous, seen, require_inventory=False)
    if not receipt or receipt['gold'] != proof['exit_gold']:
        return None
    for count, field in (('unit_count', 'owned_unit_ids'), ('relic_count', 'owned_relic_ids')):
        if count not in receipt:
            continue
        owned = state.get(field)
        initial = origin.get(count)
        if (type(initial) is not int or initial < 0 or receipt[count] < initial or
                owned is not None and (not isinstance(owned, list) or len(owned) != receipt[count]
                or any(type(uid) is not int or uid <= 0 for uid in owned))):
            return None
    boundary = 'visible_end' if origin['survey'].get('end') == move['target'] else 'clipped_end_scenery'
    return dict(receipt, registration='automatic_shop_exit', boundary=boundary, run_id=state['run_id'],
                guild_id=state['actual_guild_id'], shop_exit=proof, operation_id=proof['operation_id'],
                home_frame=home.get('frame') if home else None, home_tickets=home.get('ticket_count') if home else None)
