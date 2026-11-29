"""Preserve a completed ticket's visible character list before navigating to the player profile."""
from time import monotonic, sleep

from . import screen_reward_navigation_store as journal
from .batch import BatchStopped


def _wait_for_map(screen, directory, context, record, checkpoint):
    observation_intent = dict(id=record['navigation_id'], action=record['action'], before=record['joined'])
    screen.set_progress(dict(context['state'], pending=observation_intent, pending_action=record['action']))
    deadline = monotonic() + 30
    while True:
        checkpoint()
        seen = screen.observe()
        if seen.get('scene') == 'map':
            if screen.reconcile(record['action'], record['joined'], seen) is not True:
                raise BatchStopped('screen_reward_navigation_unknown')
            return journal.mark_reward_closed(directory, context, seen)
        if seen.get('scene') in ('adventure', 'client_home', 'labyrinth_home'):
            # The user can leave the map for the menu after the input. Preserve
            # the intent until the owner has rebound the UID and sees the map.
            return record
        if monotonic() >= deadline:
            raise BatchStopped('screen_reward_close_pending')
        sleep(.25)


def prepare_identity_navigation(screen, directory, server, serial, checkpoint):
    """Close at most one fully identified recruitment result, then leave the map for ordinary UID verification."""
    from .screen_opening_invite import close_joined_once

    checkpoint()
    context = journal.pending_ticket_context(directory, server, serial)
    if context is None:
        return None
    record = journal.read_reward_close(directory, context)
    if record is not None and record['status'] == 'closed':
        return record
    previous = screen.progress
    pending = context['pending']
    screen.set_progress(dict(context['state'], pending=pending, pending_action=pending['action']))
    try:
        if record is not None:
            return _wait_for_map(screen, directory, context, record, checkpoint)
        seen = screen.observe()
        if seen.get('scene') != 'joined':
            return None
        if (seen.get('handler') != 'encounters'
                or screen.reconcile(pending['action'], pending['before'], seen) is not True):
            raise BatchStopped('screen_reward_navigation_unknown')
        members = seen.get('added_unit_ids')
        grant = seen.get('link_grant') or {}
        if (not members or grant.get('unit_ids') != members or len(members) != pending['action']['count']
                or seen.get('candidate_actions') != [dict(type='close_joined', unit_ids=members)]):
            raise BatchStopped('screen_reward_navigation_unknown')
        checkpoint()
        record = journal.prepare_reward_close(directory, context, seen)
        checkpoint()
        # The native input node re-reads the current frame's names, portraits
        # and close control. An interrupted dispatch leaves the intent on disk.
        close_joined_once(screen, members)
        return _wait_for_map(screen, directory, context, record, checkpoint)
    finally:
        screen.set_progress(previous)
