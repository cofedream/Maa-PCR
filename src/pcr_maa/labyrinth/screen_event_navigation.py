"""Preserve an event's already received gold notice before opening the player profile."""
from time import monotonic, sleep
from types import SimpleNamespace

from . import screen_event_navigation_store as journal
from .batch import BatchStopped
from .screen_event_battle import event_bonus_source


def _event_evidence(context, app_root, checkpoint):
    event = context['state']['move_target'].get('event_battle')
    if event is not None or app_root is None:
        return event
    from .screen_event_battle_trace import read_event_battle

    return read_event_battle(app_root, SimpleNamespace(**context), context['binding'], checkpoint=checkpoint)


def _matches_event(progress, pending, event):
    source = event_bonus_source(progress)
    if not source:
        return False
    selected = progress.get('last_action') or {}
    if selected.get('type') != 'event_select' and event.get('event_kind') != 'direct_recruit':
        return True
    from .screen_event_recovery import direct_event_join

    return (event.get('event_kind') == 'direct_recruit' and selected == source
            and bool(direct_event_join(progress, pending))
            and event.get('unit_ids') == pending['before'].get('added_unit_ids'))


def _wait_for_map(screen, directory, context, record, checkpoint):
    deadline = monotonic() + 30
    state = context['state']
    origin = state['move_target']['map']
    roster = state.get('owned_unit_ids')
    expected = dict(region=state['region'], gold=record['award']['gold'],
                    unit_count=len(roster) if isinstance(roster, list) else None,
                    relic_count=origin.get('relic_count'))
    while True:
        checkpoint()
        seen = screen.observe()
        checkpoint()
        if seen.get('scene') == 'map':
            graph = seen.get('map') or {}
            if seen.get('handler') != 'map' or not isinstance(graph, dict):
                raise BatchStopped('screen_reward_navigation_unknown')
            missing = False
            for key, value in expected.items():
                if value is None:
                    continue
                for reading in (seen.get(key), graph.get(key)):
                    if reading is not None and (type(reading) is not int or reading != value):
                        raise BatchStopped('screen_reward_navigation_unknown')
                if seen.get(key) is None:
                    missing = True
            if not missing:
                if screen.reconcile(record['action'], record['award'], seen) is not True:
                    raise BatchStopped('screen_reward_navigation_unknown')
                return journal.mark_event_closed(directory, context, seen)
        if seen.get('scene') in ('adventure', 'client_home', 'labyrinth_home'):
            return record
        if monotonic() >= deadline:
            raise BatchStopped('screen_reward_close_pending')
        sleep(.25)


def prepare_event_identity_navigation(screen, directory, server, serial, checkpoint, *, app_root=None):
    """Preserve two independent reads and sign the single close before issuing it."""
    from . import screen_event_choice

    checkpoint()
    context = journal.event_context(directory, server, serial)
    if context is None:
        return None
    record = journal.read_event_close(directory, context)
    if record is not None and record['status'] == 'closed':
        return record
    event = record['event_battle'] if record else _event_evidence(context, app_root, checkpoint)
    state = context['state']
    move = dict(state['move_target'], event_battle=event)
    pending = context['pending']
    progress = dict(state, move_target=move, pending=pending, pending_action=pending['action'])
    if not _matches_event(progress, pending, event):
        return None
    previous = screen.progress
    screen.set_progress(progress)
    try:
        if record is None:
            first = screen.observe()
            if first.get('scene') != 'event_gold_obtained':
                return None
            if screen.reconcile(pending['action'], pending['before'], first) is not True:
                raise BatchStopped('screen_reward_navigation_unknown')
            checkpoint()
            second = screen.observe()
            if (screen.reconcile(pending['action'], pending['before'], second) is not True
                    or first.get('signature') != second.get('signature')):
                raise BatchStopped('screen_reward_navigation_unknown')
            award = dict(second, first_read=first, event_battle=event)
            checkpoint()
            record = journal.prepare_event_close(directory, context, award)
            checkpoint()
            # The input guard checks the item's name, quantity, total gold and close button together.
            screen_event_choice.dispatch(screen, record['action'], second)
        intent = dict(id=record['navigation_id'], action=record['action'], before=record['award'])
        screen.set_progress(dict(progress, pending=intent, pending_action=record['action']))
        return _wait_for_map(screen, directory, context, record, checkpoint)
    finally:
        screen.set_progress(previous)
