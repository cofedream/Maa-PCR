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


def pending_chest_animation(state, pending):
    """An old owner could try to skip the auto-advancing chest title after CLEAR."""
    from .screen_map_registration import _bright_neighbours, _nodes
    from .screen_move_resume import _digest

    guild = state.get('actual_guild_id')
    if (not valid_guild_id(guild) or state.get('target_guild_id') != guild or state.get('external_run')
            or state.get('shop_balance_due') is not None or state.get('challenge_kind') != 'boss_challenge'
            or any(state.get(k) is not True for k in ('battle_started', 'last_boss_victory',
                                                     'final_boss_victory', 'clear_seen'))
            or any(state.get(k) != 5 for k in ('region', 'challenge_region', 'total_areas', 'challenge_total_areas'))
            or state.get('last_action') != dict(type='advance_clear_screen', page='final_clear',
                                                control='RUN_RESULT_CLOSE_BUTTON', guild_id=guild)
            or pending.get('action') != dict(type='advance_clear_screen', page='clear_chest_animation',
                                             control='CHEST_ANIMATION', guild_id=guild)):
        return False
    move, clear = state.get('move_target'), state.get('last_before')
    animation, before = state.get('last_after'), pending.get('before')
    if not all(isinstance(row, dict) for row in (move, clear, animation, before)):
        return False
    graph, target, encounter = move.get('map'), move.get('target'), move.get('encounter')
    nodes = _nodes(graph)
    if (move.get('kind') != 'boss' or type(target) is not int or target not in nodes
            or nodes[target][2] != 'boss' or graph.get('region') != 5 or not _digest(graph.get('frame_sha256'))
            or _bright_neighbours(graph, {n['id']: n for n in graph['nodes']}) != {target}
            or not isinstance(encounter, dict) or encounter.get('kind') != 'boss'
            or encounter.get('scene') != 'boss_challenge' or not _digest(encounter.get('frame'))):
        return False
    return (clear.get('clear_verified') is True and clear.get('scene') == clear.get('raw_scene') == 'final_clear'
            and clear.get('settlement_control') == 'RUN_RESULT_CLOSE_BUTTON'
            and all(v.get('handler') == 'settlement' and _digest(v.get('frame')) for v in (clear, animation, before))
            and all(v.get('scene') == v.get('raw_scene') == 'clear_chest_animation'
                    and v.get('settlement_control') == 'CHEST_ANIMATION'
                    and v['frame'] != clear['frame'] for v in (animation, before)))


def verified_chest_result(before, after):
    from .screen_move_resume import _digest

    return (after.get('handler') == 'settlement' and after.get('scene') == after.get('raw_scene') == 'chest'
            and after.get('settlement_control') == 'RUN_CLEAR_CHEST_CONFIRM_BUTTON'
            and _digest(after.get('frame')) and after['frame'] != before['frame'])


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
    if page == 'clear_chest_animation' and before['settlement_control'] == 'CHEST_ANIMATION':
        # “获得宝箱” is an automatic transition, not a button. The actual
        # confirmation only appears after the chests have finished opening.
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
