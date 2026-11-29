"""Verify a paid, outstanding Labyrinth departure after a fresh player identity check."""
from .batch import BatchStopped
from .config import valid_guild_id


def validate_paid_home(progress, pending, home):
    action = pending.get('action') or {}
    quote = pending.get('before') or {}
    guild = action.get('guild_id')
    tickets = progress.get('entry_tickets')
    price = quote.get('ticket_price')
    if not (action.get('type') == 'confirm_departure' and valid_guild_id(guild)
            and quote.get('handler') == 'entry' and quote.get('scene') == 'guild_confirmation' and quote.get('frame')
            and quote.get('quoted_guild_id') == guild == progress.get('target_guild_id')
            and not progress.get('actual_guild_id') and not progress.get('external_run')
            and type(price) is int and price == 1 and type(tickets) is int and tickets >= price
            and home.get('handler') == 'entry' and home.get('scene') == 'labyrinth_home'
            and home.get('run_active') is True and type(home.get('ticket_count')) is int
            and home['ticket_count'] == tickets - price and home.get('frame')):
        raise BatchStopped('screen_old_run_resume_unknown')


def paid_departure_receipt(progress, pending, home, after):
    validate_paid_home(progress, pending, home)
    guild = pending['action']['guild_id']
    # The planned guild is not a readback. The observer returns actual_guild_id
    # only for guild-specific rewards or a uniquely identified starting roster.
    if (after.get('scene') != 'opening' or after.get('actual_guild_id') != guild
            or not after.get('frame')):
        return None
    return dict(operation_id=pending['id'], guild_id=guild, entry_tickets=progress['entry_tickets'],
                home_tickets=home['ticket_count'], ticket_price=pending['before']['ticket_price'],
                quote_frame=pending['before']['frame'], home_frame=home['frame'], opening_frame=after['frame'])


def is_pending_grant(progress, pending):
    action = (pending or {}).get('action') or {}
    return (action.get('type') == 'opening_joined_close' and action.get('guild_id') == 5
            and action.get('await_reward') == 'relic_or_map')


def _confirmed_opening_members(progress, pending):
    if (not is_pending_grant(progress, pending) or not pending.get('id')
            or progress.get('actual_guild_id') != 5 or progress.get('target_guild_id') != 5
            or type(progress.get('actual_difficulty')) is not int
            or progress.get('actual_difficulty') != progress.get('difficulty')
            or progress.get('opening_active') is not True or progress.get('external_run')
            or progress.get('shop_balance_due') or progress.get('move_target')):
        return None
    from .character_recognition import game_unit_id
    starters = progress.get('opening_selected') or []
    if (not isinstance(starters, list) or len(starters) != 3
            or any(not isinstance(i, str) or len(i) not in (4, 6) or not i.isascii() or not i.isdigit()
                   for i in starters)):
        return None
    selected = {game_unit_id(i) for i in starters}
    if len(selected) != 3 or 106801 in selected:
        return None
    previous = progress.get('last_action') or {}
    if previous.get('type') != 'opening_joined_close' or previous.get('guild_id') != 5:
        return None
    groups = []
    for action, page in ((previous, progress.get('last_before') or {}),
                         (pending['action'], pending.get('before') or {})):
        ids = action.get('joined_ids') or []
        if (page.get('handler') != 'entry' or page.get('scene') != 'opening'
                or page.get('opening_step') != 'joined' or page.get('guild_id') != 5 or not page.get('frame')
                or ids != page.get('joined_ids') or any(type(uid) is not int for uid in ids)
                or len(set(ids)) != len(ids)):
            return None
        groups.append(set(ids))
    if not (selected in groups and {106801} in groups):
        return None
    expected = selected | {106801}
    known = progress.get('owned_unit_ids', progress.get('known_unit_ids')) or []
    return list(known) if (isinstance(known, list) and len(known) == 4
                           and all(type(uid) is int for uid in known) and set(known) == expected) else None


def validate_grant_home(progress, pending, home):
    original = progress.get('entry_tickets')
    return bool(_confirmed_opening_members(progress, pending) and type(original) is int and original > 0
                and home.get('handler') == 'entry' and home.get('scene') == 'labyrinth_home'
                and home.get('run_active') is True and type(home.get('ticket_count')) is int
                and home['ticket_count'] == original - 1 and home.get('frame'))


def grant_map_receipt(progress, pending, home, seen):
    if not validate_grant_home(progress, pending, home):
        return None
    graph = seen.get('map') or {}
    survey = graph.get('survey') or {}
    if (seen.get('scene') != 'map' or seen.get('handler') != 'map'
            or seen.get('opening_grant_map_stable') is not True or seen.get('unit_count') != 4
            or seen.get('region') != 1 or seen.get('frame') != graph.get('frame_sha256')
            or type(survey.get('start')) is not int or survey.get('start') != graph.get('current')
            or survey.get('frame_sha256') != seen['frame']
            or type(seen.get('map_read_id')) is not int or seen['map_read_id'] <= 0
            or type(seen.get('gold')) is not int or seen['gold'] < 0
            or type(seen.get('relic_count')) is not int or seen['relic_count'] < 0):
        return None
    return dict(operation_id=pending['id'], guild_id=5, difficulty=progress['actual_difficulty'],
                unit_ids=_confirmed_opening_members(progress, pending), home_frame=home['frame'],
                home_tickets=home['ticket_count'], run_active=True, map_frame=seen['frame'], map_read_id=seen['map_read_id'],
                map_reads=seen.get('opening_grant_map_reads'), stable_seconds=seen.get('opening_grant_map_seconds'),
                region=seen['region'], gold=seen['gold'], relic_count=seen['relic_count'])
