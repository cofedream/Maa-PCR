"""Advance clear screens and record the finished run after returning home."""

from .batch import BatchStopped
from .config import valid_guild_id
from .scene import classify_scene


_ANIMATIONS = {'clear_reward_animation', 'clear_congratulations', 'clear_chest_animation'}
_RESULT_SCREENS = _ANIMATIONS | {'clear_character_summary', 'score_result', 'final_clear'}
SCENES = frozenset(_RESULT_SCREENS | {'chest', 'item_reward'})
_HOME_ACTIONS = {'settle_clear', 'settle_external_clear'}


def _page_action(kind):
    if kind == 'item_reward':
        return 'close', 'close_reward'
    if kind in _ANIMATIONS:
        return 'advance', 'advance_final_animation'
    return 'next', 'settlement_next'


def observe(port, scene):
    if scene.kind not in SCENES:
        return None
    payload = scene.payload
    if payload.get('same_frame') is not True or payload.get('source') != 'maa':
        return None
    if scene.kind == 'item_reward':
        # The identical dialog is also used by events and relic acquisition.
        # Its origin must be the settlement transaction, including on recovery.
        progress = port.progress
        origin = progress.get('pending_action') or progress.get('last_action') or {}
        if origin.get('type') != 'advance_clear_screen' and not (
                origin.get('type') == 'close_joined' and progress.get('clear_seen') is True):
            return None
    # A score screen shares the RESULT logo. Only the classifier's dedicated
    # CLEAR anchors prove completion, and only after our last Boss was won.
    clear = (scene.kind == 'final_clear'
             and classify_scene(payload['anchors'])[0] == 'final_clear')
    control, _ = _page_action(scene.kind)
    anchor = payload.get('controls', {}).get(control)
    return dict(scene=scene.kind, raw_scene=scene.kind, clear_verified=clear,
                settlement_control=anchor['anchor'] if anchor else None)


def _idle_with_tickets(observed):
    tickets = observed.get('ticket_count')
    return (observed.get('scene') == 'labyrinth_home'
            and observed.get('run_active') is False
            and type(tickets) is int and tickets >= 0)


def choose(port, before, progress, decision):
    guild = progress.get('actual_guild_id')
    external = progress.get('external_run') is True and guild is None
    if not external and (not valid_guild_id(guild) or guild != progress.get('guild_id')):
        return None
    final_win = progress.get('final_boss_victory') is True
    if final_win and _idle_with_tickets(before) and progress.get('clear_seen') is True:
        if external:
            return dict(type='settle_external_clear', ticket_count=before['ticket_count'])
        return dict(type='settle_clear', guild_id=guild, ticket_count=before['ticket_count'])
    page = before['scene']
    if page not in SCENES or not before.get('settlement_control'):
        return None
    if not final_win and not (page in _RESULT_SCREENS and progress.get('last_boss_victory') is True):
        return None
    if page == 'final_clear' and before.get('clear_verified') is not True:
        return None
    action = dict(type='advance_clear_screen', page=page, control=before['settlement_control'])
    if not external:
        action['guild_id'] = guild
    return action


def dispatch(port, action, before):
    if choose(port, before, port.progress, None) != action:
        raise BatchStopped('screen_clear_evidence_changed')
    if action['type'] in _HOME_ACTIONS:
        # The player is already home. A fresh observation verifies this local
        # journal operation without sending a game input or starting a new run.
        after = port.observe()
        if not reconcile(action, before, after):
            raise BatchStopped('screen_clear_home_readback_unknown')
        return dict(input_sent=False, scene=after['scene'], ticket_count=after['ticket_count'])
    scene = port.last_scene
    current = observe(port, scene) if scene is not None else None
    if current is None or choose(port, current, port.progress, None) != action:
        raise BatchStopped('screen_clear_evidence_changed')
    _, name = _page_action(scene.kind)
    return port.runtime.perform(scene, name)


def reconcile(action, before, after):
    if action.get('type') in _HOME_ACTIONS:
        if action['type'] == 'settle_clear' and not valid_guild_id(action.get('guild_id')):
            return False
        if action['type'] == 'settle_external_clear' and 'guild_id' in action:
            return False
        return (_idle_with_tickets(before) and _idle_with_tickets(after)
                and type(action.get('ticket_count')) is int
                and before['ticket_count'] == action.get('ticket_count') == after['ticket_count'])
    if action.get('type') != 'advance_clear_screen' or before.get('scene') != action.get('page'):
        return False
    page = after.get('scene')
    if page == 'labyrinth_home':
        return _idle_with_tickets(after)
    return page != before['scene'] and page in SCENES | {'joined'}
