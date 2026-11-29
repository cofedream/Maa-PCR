"""Close one verified relic acquisition notice so the player profile can be read."""
from time import monotonic, sleep

from . import screen_relic_choice, screen_relic_navigation_store as journal
from .batch import BatchStopped
from .screen_relic_reward_recovery import map_matches_inventory


def _wait_for_map(screen, directory, context, record, checkpoint):
    state, pending = context['state'], context['pending']
    intent = dict(id=record['navigation_id'], action=record['action'], before=record['award'])
    screen.set_progress(dict(state, pending=intent, pending_action=record['action']))
    deadline = monotonic() + 30
    while monotonic() < deadline:
        checkpoint()
        seen = screen.observe()
        checkpoint()
        scene = seen.get('scene')
        if scene == 'map' and map_matches_inventory(state, pending, seen):
            if screen.reconcile(record['action'], record['award'], seen) is not True:
                raise BatchStopped('screen_reward_navigation_unknown')
            return journal.mark_relic_closed(directory, context, seen)
        if scene in ('client_home', 'adventure', 'labyrinth_home'):
            return record
        if scene not in ('unknown', 'map', 'relic_obtained', 'area_transition'):
            raise BatchStopped('screen_reward_navigation_unknown')
        sleep(.25)
    raise BatchStopped('screen_reward_close_pending')


def prepare_relic_identity_navigation(screen, directory, server, serial, checkpoint):
    checkpoint()
    context = journal.relic_context(directory, server, serial)
    if context is None:
        return None
    record = journal.read_relic_close(directory, context)
    if record is not None and record['status'] == 'closed':
        return record
    previous = screen.progress
    pending = context['pending']
    screen.set_progress(dict(context['state'], pending=pending, pending_action=pending['action']))
    try:
        if record is None:
            first = screen.observe()
            checkpoint()
            if first.get('scene') != 'relic_obtained':
                return None
            if screen.reconcile(pending['action'], pending['before'], first) is not True:
                raise BatchStopped('screen_reward_navigation_unknown')
            second = screen.observe()
            checkpoint()
            if screen.reconcile(pending['action'], pending['before'], second) is not True:
                raise BatchStopped('screen_reward_navigation_unknown')
            # The journal binds two separate native reads to the same selected item.
            record = journal.prepare_relic_close(directory, context, dict(second, first_read=first))
            checkpoint()
            screen_relic_choice.dispatch(screen, record['action'], second)
        return _wait_for_map(screen, directory, context, record, checkpoint)
    finally:
        screen.set_progress(previous)
