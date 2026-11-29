"""Read the active run's inventory from the map and the game's status window."""

from .batch import BatchStopped
import re


SCENES = frozenset({'inventory_roles', 'inventory_relics'})
_ROLE_READ = 'LabyScreenRosterPanel'
_ROLE_CLOSE = _ROLE_READ + 'Close'
_ROLE_OPEN = 'inventory_roles_open'
_ROLE_SCROLL = 'inventory_roles_scroll'
_ROLE_DONE = 'inventory_roles_close'
_COUNTS = {'unit_count': 'owned_unit_ids', 'relic_count': 'owned_relic_ids'}


def status_tab_selected(image, tab):
    if getattr(image, 'shape', None) != (720, 1280, 3) or tab not in ('roles', 'relics'):
        return False
    # Both tabs retain their captions. Only the selected tab has a blue fill.
    roles = image[105:122, 102:142].astype('int16')
    relics = image[105:122, 458:498].astype('int16')
    selected, other = (roles, relics) if tab == 'roles' else (relics, roles)
    blue, green, red = (selected[:, :, index] for index in range(3))
    active = (blue >= 165) & (blue - red >= 64) & (green - red >= 15)
    inactive = (other.min(axis=2) >= 188) & (other.max(axis=2) - other.min(axis=2) <= 39)
    return bool(active.mean() >= .90 and inactive.mean() >= .90)


def prepare(port):
    from .roster import roster_pipeline
    from .scene import runtime_resource
    from .screen_inventory_gold import install
    resource = runtime_resource(port.tasker)
    install(resource)
    # The distinct filter and sort labels identify the role tab of the status window.
    words = ['LabyRoster' + key for key in ('Close', 'Title', 'RoleTab', 'RelicTab', 'All', 'Sort')]
    source = roster_pipeline()
    nodes = {word: source[word] for word in words}
    guard = dict(recognition='And', all_of=words, next=[], timeout=1200, pre_delay=0, post_delay=0)
    nodes[_ROLE_READ] = dict(guard, action='DoNothing')
    nodes[_ROLE_CLOSE] = dict(guard, action='Click', box_index=0, target=True, max_hit=1)
    if not resource.override_pipeline(nodes):
        raise BatchStopped('screen_inventory_registration_failed')


def _origin(progress):
    for key in ('pending_action', 'last_action'):
        action = progress.get(key)
        if isinstance(action, dict):
            return action
    return {}


def _count(value):
    return type(value) is int and value >= 0


def _valid_list(value, count):
    return (type(value) is list and len(value) == count
            and all(type(item) is int and item > 0 for item in value))


def map_facts(port, observation):
    """An unread counter says nothing about the contents, including an empty list."""
    view = dict(observation)
    progress = port.progress
    close = _origin(progress)
    for count_key, identity_key in _COUNTS.items():
        count = view.get(count_key)
        if not _count(count):
            continue
        if count == 0:
            view[identity_key] = []
        elif (close.get('type') in (_ROLE_DONE, 'inventory_relics_close')
              and close.get(count_key) == count and close.get('region') == view.get('region')
              and close.get('inventory_complete') is True and _valid_list(close.get(identity_key), count)):
            view[identity_key] = list(close[identity_key])
    return view


def choose_map(port, before, progress):
    if (before.get('scene') != 'map' or type(before.get('region')) is not int
            or progress.get('pending_action') or progress.get('move_target') or progress.get('shop_balance_due')):
        return None
    attempted = progress.get('inventory_attempts', {})
    for count_key, identity_key in _COUNTS.items():
        count = before.get(count_key)
        if not _count(count) or not count or attempted.get(count_key) == count:
            continue
        if (not progress.get('resume_map_inventory')
                and _valid_list(before.get(identity_key, progress.get(identity_key)), count)):
            continue
        if count_key == 'unit_count':
            action = dict(type=_ROLE_OPEN, unit_count=count, region=before['region'])
            seed = progress.get('inventory_role_seed')
            if isinstance(seed, dict):
                ids = seed.get('seen_ids')
                if (seed.get('run_id') == progress.get('run_id')
                        and re.fullmatch('[0-9a-f]{32}', str(seed.get('run_id', '')))
                        and seed.get('region') == before['region'] and seed.get('unit_count') == count
                        and re.fullmatch('[0-9a-f]{32}', str(seed.get('source_operation_id', '')))
                        and all(re.fullmatch('[0-9a-f]{64}', str(seed.get(key, '')))
                                for key in ('source_frame', 'source_signature'))
                        and isinstance(ids, list) and 0 < len(ids) < count
                        and all(type(uid) is int and uid > 0 for uid in ids) and ids == sorted(set(ids))):
                    action['seen_ids'] = list(ids)
            return action
        return dict(type='inventory_relics_open', relic_count=count, region=before['region'])
    return None


class _Checkpoint:
    def __init__(self, port):
        self.port = port

    def checkpoint(self):
        self.port._checkpoint()


def _role_view(origin, reading):
    from .character_recognition import game_unit_id
    count = origin.get('unit_count')
    if type(count) is not int or count <= 0:
        return None
    view = dict(scene='inventory_roles', unit_count=count, region=origin['region'])
    if not reading or reading.get('stable') is not True or not reading.get('signature'):
        return view
    ids = []
    for card in reading.get('cards', ()):
        if card.get('trusted') is True:
            ids.append(game_unit_id(card['character_id']))
    if len(set(ids)) != len(ids):
        return view
    previous = origin.get('seen_ids', [])
    seen = sorted(set(previous).union(ids))
    if len(seen) > count:
        return view
    bar = reading.get('scrollbar') or {}
    position = bar.get('position')
    view.update(seen_ids=seen, visible_unit_ids=sorted(ids), signature=reading['signature'],
                position_in_list=position if (bar.get('visible') and bar.get('can_scroll')
                                              and type(position) in (int,float) and 0 <= position <= 1) else None,
                steps=origin.get('steps', 0), direction=origin.get('direction'))
    if bar.get('track') == 'status_roster':
        view.update(scroll_track='status_roster', scroll_edge=bar['edge'])
    if len(seen) == count:
        view['owned_unit_ids'] = seen
    return view


def observe(port, scene):
    from .. import native
    from .game_session import _root
    origin = _origin(port.progress)
    if origin.get('type', '').startswith('inventory_relics_'):
        from . import screen_inventory_relics
        return screen_inventory_relics.observe(port, scene)
    if (scene.kind not in ('unknown', 'inventory_roles', 'map')
            or origin.get('type') not in (_ROLE_OPEN, _ROLE_SCROLL, _ROLE_DONE)):
        return None
    receipt = native.run(port.tasker, _ROLE_READ)
    if not receipt.get('native_ok') or not _root(receipt, _ROLE_READ).get('completed'):
        return None
    try:
        reading, _ = port.characters.read(_Checkpoint(port), 'roster', timeout=4)
    except BatchStopped as exc:
        if str(exc) not in ('character_readback_unknown', 'character_stability_unknown'):
            raise
        reading = None
    # The card reader captured another frame after the panel labels were read.
    if not status_tab_selected(port.tasker.controller.cached_image, 'roles'):
        return None
    return _role_view(origin, reading)


def _roles_action(before):
    count, region = before['unit_count'], before['region']
    owned = before.get('owned_unit_ids')
    if owned is None and before.get('position_in_list') is not None and before['steps'] < 48:
        pos = before['position_in_list']
        # Start at any confirmed viewport. Seek upward once, then cover the rest downward.
        direction = 'up' if before['direction'] != 'down' and pos > .02 else 'down'
        if direction == 'up' or pos < .98:
            return dict(type=_ROLE_SCROLL, region=region, unit_count=count, direction=direction,
                        seen_ids=before['seen_ids'], steps=before['steps'] + 1, signature=before['signature'])
    action = dict(type=_ROLE_DONE, region=region, unit_count=count, inventory_complete=owned is not None)
    if owned is not None:
        action['owned_unit_ids'] = owned
    return action


def choose(port, before, progress, decision):
    if before['scene'] == 'inventory_roles':
        return _roles_action(before)
    if before['scene'] == 'inventory_relics':
        from . import screen_inventory_relics
        return screen_inventory_relics.choose(port, before, progress, decision)
    return None


def dispatch(port, action, before):
    from .. import native
    from .game_session import _root
    kind = action['type']
    if kind.startswith('inventory_relics_'):
        from . import screen_inventory_relics
        return screen_inventory_relics.dispatch(port, action, before)
    if kind == _ROLE_OPEN and before.get('scene') == 'map' and before.get('unit_count') == action['unit_count']:
        return port.runtime.perform(port.last_scene, kind)
    if before.get('scene') != 'inventory_roles' or _roles_action(before) != action:
        raise BatchStopped('screen_inventory_action_unbound')
    if kind == _ROLE_SCROLL:
        _, receipt = port.characters.run('ScrollOnce', dict(page='roster', mode='scroll',
                                         direction=action['direction'], signature=action['signature']), input=True)
        return receipt
    receipt = native.run(port.tasker, _ROLE_CLOSE, reset_hits=(_ROLE_CLOSE,))
    if not receipt.get('native_ok') or _root(receipt, _ROLE_CLOSE).get('action', {}).get('success') is not True:
        raise BatchStopped('screen_inventory_close_unknown')
    return receipt


def reconcile(action, before, after):
    kind = action['type']
    if kind.startswith('inventory_relics_'):
        from . import screen_inventory_relics
        return screen_inventory_relics.reconcile(action, before, after)
    count, region = action.get('unit_count'), action.get('region')
    if (type(count) is not int or count <= 0 or before.get('unit_count') != count
            or after.get('unit_count') != count or after.get('region') != region or before.get('region') != region):
        return False
    if kind == _ROLE_OPEN:
        return before['scene'] == 'map' and after['scene'] == 'inventory_roles'
    if before['scene'] != 'inventory_roles' or _roles_action(before) != action:
        return False
    if kind == _ROLE_DONE:
        return after['scene'] == 'map'
    old, new = before.get('position_in_list'), after.get('position_in_list')
    if after['scene'] != 'inventory_roles' or old is None or new is None:
        return False
    if after.get('scroll_track') == 'status_roster':
        target_edge = 'top' if action['direction'] == 'up' else 'bottom'
        visible = before.get('visible_unit_ids')
        if before.get('steps') == 0 and visible is None:
            # Legacy first-page intents recorded exactly the current visible names.
            visible = before.get('seen_ids')
        if (after.get('scroll_edge') == target_edge and isinstance(visible, list) and visible
                and visible == after.get('visible_unit_ids')):
            # The requested edge was independently observed with the same roster.
            # No new page or newly acquired character is implied by this receipt.
            return True
        if before.get('scroll_track') != after['scroll_track']:
            # Older percentages were sampled from the formation screen's track.
            return False
    if before.get('signature') == after.get('signature'):
        return False
    return old - new > .002 if action['direction'] == 'up' else new - old > .002
