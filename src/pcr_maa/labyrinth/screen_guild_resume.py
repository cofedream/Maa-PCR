"""Reopen a pre-departure guild list after a GUI restart and settle only its scroll."""
from .batch import BatchStopped
from .config import valid_guild_id


def _require(condition):
    if not condition:
        raise BatchStopped('screen_old_run_resume_unknown')


def validate_list(progress, page):
    _require(isinstance(page, dict) and page.get('scene') == 'guild' and page.get('handler') == 'entry'
             and page.get('frame') and type(page.get('difficulty')) is int
             and page['difficulty'] == progress.get('actual_difficulty'))
    visible = page.get('visible_guild_ids')
    _require(isinstance(visible, list) and visible and all(valid_guild_id(guild) for guild in visible)
             and visible == sorted(set(visible)))


def validate_browse(progress, pending):
    _require(isinstance(pending, dict) and isinstance(pending.get('action'), dict))
    action = pending['action']
    guild = action.get('guild_id')
    level = action.get('difficulty')
    _require(action.get('type') == 'browse_guild' and action.get('direction') in ('previous', 'next')
             and valid_guild_id(guild) and guild == progress.get('target_guild_id')
             and type(level) is int and level == progress.get('actual_difficulty') == progress.get('difficulty')
             and type(progress.get('entry_tickets')) is int and progress['entry_tickets'] > 0)
    _require(all(progress.get(key) is None for key in ('actual_guild_id', 'map_anchor', 'move_target',
                                                       'shop_balance_due'))
             and not any(progress.get(key) for key in ('external_run', 'opening_active', 'battle_started',
                                                       'clear_seen')))
    validate_list(progress, pending.get('before'))
    visible = pending['before']['visible_guild_ids']
    _require(guild < min(visible) if action['direction'] == 'previous' else guild > max(visible))


def validate_home(progress, page):
    _require(isinstance(page, dict) and page.get('handler') == 'entry' and page.get('frame')
             and page.get('scene') == 'labyrinth_home' and page.get('run_active') is False
             and type(page.get('ticket_count')) is int and page['ticket_count'] == progress['entry_tickets'])


def validate_open_difficulty(progress, pending):
    """Only a pre-entry request to display the difficulty selector can be replanned here."""
    _require(isinstance(pending, dict) and isinstance(pending.get('action'), dict))
    action = pending['action']
    old_level, desired = progress.get('actual_difficulty'), progress.get('difficulty')
    _require(action.get('type') == 'open_difficulty' and valid_guild_id(action.get('guild_id'))
             and action['guild_id'] == progress.get('target_guild_id')
             and type(old_level) is int and 1 <= old_level <= 5 and type(desired) is int and 1 <= desired <= 5
             and desired != old_level and type(action.get('difficulty')) is int and action['difficulty'] == desired
             and type(progress.get('entry_tickets')) is int and progress['entry_tickets'] > 0)
    _require(all(progress.get(key) is None for key in ('actual_guild_id', 'map_anchor', 'move_target',
                                                       'departure_receipt', 'shop_balance_due'))
             and not any(progress.get(key) for key in ('external_run', 'opening_active', 'battle_started',
                                                       'clear_seen')))
    validate_list(progress, pending.get('before'))


def reconcile_reopened_difficulty(store, recovery):
    pending, progress = store.pending, store.state
    validate_open_difficulty(progress, pending)
    home = recovery['difficulty_home']
    first, second = recovery['first_guild'], recovery['second_guild']
    validate_home(progress, home)
    for page in (first, second):
        validate_list(progress, page)
        _require(type(page.get('guild_read_id')) is int and page['guild_read_id'] > 0)
    _require(first['guild_read_id'] != second['guild_read_id']
             and first['visible_guild_ids'] == second['visible_guild_ids'])
    state = dict(progress, last_action={'type': 'open_departure'}, last_before=home, last_after=second)
    store.settle_reopened_difficulty(state, home, first, second)


def reconcile_reopened_guild(store, recovery):
    from .screen_guild_entry import reconcile
    pending, progress = store.pending, store.state
    validate_browse(progress, pending)
    home, guild = recovery['home'], recovery['guild']
    validate_home(progress, home)
    validate_list(progress, guild)
    # The menu can reset its viewport when reopened. An unchanged ticket count
    # and idle card prove this pre-departure scroll has no economic effect.
    resolution = ('observed_progress' if reconcile(pending['action'], pending['before'], guild)
                  else 'menu_reopened')
    state = dict(progress, last_action={'type': 'open_departure'}, last_before=home, last_after=guild)
    store.settle_reopened_guild(state, home, guild, resolution)
    return resolution
