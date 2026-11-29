"""Read a missing roster while a verified battle recruitment remains pending."""
from time import monotonic, sleep as wait

from .batch import BatchStopped
from .screen_map_registration import same_position
from .screen_move_resume import _digest


def install_resume_panel(tasker):
    """Register the account-navigation guard for a paused read-only role tab."""
    from maa.custom_recognition import CustomRecognition
    from ..frame_recognition import same_frame_context
    from .roster import roster_pipeline
    from .scene import _primitive, runtime_resource
    from .screen_inventory import status_tab_selected

    resource = runtime_resource(tasker)
    if getattr(resource, '_labyrinth_resume_role_bag', None) is not None:
        return
    words = tuple('LabyRoster' + name for name in ('Close', 'Title', 'RoleTab', 'RelicTab', 'All', 'Sort'))

    class RoleTab(CustomRecognition):
        def analyze(self, context, argv):
            image = argv.image
            if context.tasker.stopping or not status_tab_selected(image, 'roles'):
                return None
            frame = same_frame_context(context, image)
            hits = [_primitive(frame.run_recognition(word, image), word) for word in words]
            if all(hits):
                return self.AnalyzeResult(box=hits[0]['box'], detail={'tab': 'roles'})
            return None

    name = 'LabyScreenResumeRoleBag'
    source = roster_pipeline()
    nodes = {word: source[word] for word in words}
    read = dict(recognition='Custom', custom_recognition=name, roi=[0, 0, 1280, 720],
                timeout=1000, next=[], pre_delay=0, post_delay=0)
    nodes[name] = dict(read, action='DoNothing')
    nodes[name + 'Close'] = dict(read, action='Click', target=True, max_hit=1)
    reader = RoleTab()
    if not resource.override_pipeline(nodes) or not resource.register_custom_recognition(name, reader):
        raise BatchStopped('screen_inventory_registration_failed')
    resource._labyrinth_resume_role_bag = reader


def _roster(value, count):
    return (isinstance(value, list) and len(value) == count
            and all(type(unit) is int and unit > 0 for unit in value)
            and len(set(value)) == count)


def read_joined_inventory(port, progress, pending, seen, *, checkpoint, clock=monotonic,
                          sleep=wait, interval=.3):
    """After the owner verifies the destination, read just the character tab and return to it.

    The original close_joined intent stays in the store. These three navigation
    commands cannot move, buy anything, select a character or start a battle.
    """
    count = seen.get('unit_count')
    if (seen.get('scene') != 'map' or seen.get('handler') != 'map'
            or type(count) is not int or count < 1 or not isinstance(seen.get('map'), dict)
            or not _digest(seen.get('frame')) or seen['frame'] != seen['map'].get('frame_sha256')
            or type(seen.get('map_read_id')) is not int or seen['map_read_id'] <= 0
            or (pending.get('action') or {}).get('type') != 'close_joined'
            or progress.get('shop_balance_due')):
        raise BatchStopped('screen_inventory_incomplete')
    if progress.get('owned_unit_ids') is not None or seen.get('owned_unit_ids') is not None:
        return seen
    original_context = dict(progress, pending=pending, pending_action=pending['action'])
    # The original pending and move are already verified by the owner. Allow
    # the normal inventory chooser to issue only the read-only role tab action.
    context = dict(original_context, pending_action=None, move_target=None,
                   verify_joined_inventory=True, resume_map_inventory=True, inventory_attempts={})
    required = pending['action'].get('unit_ids')
    known = progress.get('known_unit_ids', [])
    if (not isinstance(required, list) or not required or not isinstance(known, list)
            or any(type(unit) is not int or unit <= 0 for unit in [*required, *known])):
        raise BatchStopped('screen_inventory_incomplete')
    before = seen
    allowed = {'inventory_roles_open'}
    try:
        for _ in range(50):  # open, at most 48 bounded scrolls, then close
            checkpoint()
            port.set_progress(context)
            action = port.choose_action(before, context, None)
            if isinstance(action, dict) and action.get('type') == 'inventory_roles_close' and not action.get('inventory_complete'):
                # A visible role tab may be recognized before its cards settle.
                # Wait for that same panel to become readable, without clicking.
                deadline = clock() + 35
                while clock() < deadline:
                    checkpoint()
                    sleep(interval)
                    reread = port.observe()
                    if (reread.get('scene') != 'inventory_roles' or reread.get('handler') != 'inventory'
                            or reread.get('unit_count') != count or reread.get('region') != seen['region']):
                        continue
                    before = reread
                    action = port.choose_action(before, context, None)
                    if isinstance(action, dict) and (action.get('type') == 'inventory_roles_scroll'
                                                     or action.get('inventory_complete') is True):
                        break
            if (not isinstance(action, dict) or action.get('type') not in allowed
                    or action.get('region') != seen['region'] or action.get('unit_count') != count):
                raise BatchStopped('screen_inventory_incomplete')
            closing = action['type'] == 'inventory_roles_close'
            if closing:
                roster = before.get('owned_unit_ids')
                if (not _digest(before.get('frame')) or action.get('inventory_complete') is not True or not _roster(roster, count)
                        or action.get('owned_unit_ids') != roster or not set([*known, *required]).issubset(roster)):
                    raise BatchStopped('screen_inventory_incomplete')
            checkpoint()
            context['pending_action'] = action
            port.set_progress(context)
            port.dispatch(action, before)
            deadline = clock() + 35
            while True:
                checkpoint()
                after = port.observe()
                expected = 'map' if closing else 'inventory_roles'
                if (after.get('scene') == expected and
                        after.get('handler') == ('map' if closing else 'inventory') and
                        port.reconcile(action, before, after)):
                    break
                if clock() >= deadline:
                    raise BatchStopped('screen_inventory_incomplete')
                sleep(interval)
            if closing:
                if (not _digest(after.get('frame')) or after['frame'] != (after.get('map') or {}).get('frame_sha256')
                        or type(after.get('map_read_id')) is not int or after['map_read_id'] <= 0
                        or after['map_read_id'] == seen['map_read_id']
                        or after.get('owned_unit_ids') != roster or after.get('gold') != seen.get('gold')
                        or after.get('relic_count') != seen.get('relic_count')
                        or not same_position(seen['map'], after.get('map'))):
                    raise BatchStopped('screen_inventory_incomplete')
                return dict(after, joined_inventory_readback=dict(
                    operation_id=pending['id'], roster_frame=before['frame'], owned_unit_ids=list(roster),
                    open_map_frame=seen['frame'], close_map_frame=after['frame'],
                    open_map_read_id=seen['map_read_id'], close_map_read_id=after['map_read_id']))
            allowed = {'inventory_roles_scroll', 'inventory_roles_close'}
            before = after
    finally:
        port.set_progress(original_context)
    raise BatchStopped('screen_inventory_incomplete')
