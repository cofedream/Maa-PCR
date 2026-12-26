"""Optional map HUD evidence for the protocol score planner.

Only the two existing map recognitions call this reader. A missing asset
observation never invalidates the map navigation or the relic mark ledger.
"""
from .readback import single_task_node


def install(resource):
    """Install only the read-only HUD nodes on the owner of the map tasker."""
    if getattr(resource, '_labyrinth_score_assets_installed', False) is True:
        return True
    try:
        from . import screen_inventory_gold
        # The normal labyrinth resource supplies this guard. Do not substitute
        # an unguarded read when a reduced resource is in use.
        if not resource.get_node_data('LabyMapFooterBright'):
            return False
        screen_inventory_gold.install(resource)
        resource._labyrinth_score_assets_installed = True
    except Exception:
        return False
    return True


def read_status(context, image):
    """Read the current guarded map frame, without acquiring another image."""
    try:
        from .screen_inventory_gold import read_map_status
        return read_map_status(context, image)
    except Exception:
        # This is supplementary evidence, never a prerequisite for a move.
        return {}


def _read(frame, *, allow_navigation=False):
    if type(frame) is not dict:
        return None, {}
    native = frame.get('native')
    values = frame.get('score_assets')
    if type(values) is not dict:
        return None, {}
    if single_task_node(native, 'LabyRelicBusinessMap') is not None:
        if frame.get('same_frame') is not True or frame.get('status') != 'observed':
            return None, {}
    elif not allow_navigation or single_task_node(native, 'LabyAutoplayTargetWithMarks') is None:
        return None, {}
    return native['task_id'], values


def consensus(first, second, *, known_units=0, known_relics=0):
    """Require independent receipts and per-field agreement on absolute totals.

    A partial observation may still supply useful gold or one collection count.
    A missing value remains unknown. Category stacks are not inventory counts.
    """
    result = dict(inventory_verified=False, gold_verified=False)
    one, left = _read(first)
    two, right = _read(second, allow_navigation=True)
    if one is None or two is None or one == two:
        return result
    for source, name, lower, upper in (
            ('unit_count', 'units', known_units, 999),
            ('relic_count', 'relics', known_relics, 999),
            ('gold', 'gold', 0, 9_999_999)):
        value = left.get(source)
        if (type(value) is int and type(right.get(source)) is int and value == right[source]
                and type(lower) is int and 0 <= lower <= value <= upper):
            result[name] = value
    result['inventory_verified'] = 'units' in result and 'relics' in result
    result['gold_verified'] = 'gold' in result
    return result
