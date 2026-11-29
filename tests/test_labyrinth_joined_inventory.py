from copy import deepcopy

import pytest

from pcr_maa.labyrinth import screen_inventory
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_joined_inventory import read_joined_inventory


UNITS = [102501, 114501, 130801, 130901]
PENDING = {'id': 'join-at-battle-node', 'before': {'scene': 'joined'},
           'action': {'type': 'close_joined', 'unit_ids': [130901]}}
STATE = {'known_unit_ids': UNITS[:3], 'move_target': {'target': 1}}


def field(current=1, read_id=12):
    frame = 'd' * 64 if read_id == 12 else 'f' * 64
    graph = {'region': 1, 'current': current, 'frame_sha256': frame,
             'nodes': [{'id': i, 'kind': kind, 'box': [x, y, 70, 100]}
                       for i, (kind, x, y) in enumerate(
                           [('normal', 210, 210), ('normal', 500, 115), ('event', 810, 240)])]}
    return dict(scene='map', handler='map', map=graph, region=1, gold=2770, unit_count=4, relic_count=1,
                map_read_id=read_id, frame=frame)


def page(*, owned=None, scroll=None):
    view = dict(scene='inventory_roles', handler='inventory', region=1, unit_count=4, frame='a' * 64,
                position_in_list=scroll, signature='top', seen_ids=UNITS[:2],
                steps=0, direction=None)
    if owned is not None:
        view.update(owned_unit_ids=owned, signature='complete')
    return view


class Inventory:
    def __init__(self, pages):
        self.pages = iter(pages)
        self.actions = []
        self.now = 0

    def set_progress(self, progress):
        self.progress = progress

    def choose_action(self, before, context, decision):
        if before['scene'] == 'map':
            return screen_inventory.choose_map(self, before, context)
        return screen_inventory.choose(self, before, context, decision)

    def dispatch(self, action, before):
        self.actions.append(action['type'])

    def observe(self):
        seen = next(self.pages)
        if seen['scene'] == 'map':
            return screen_inventory.map_facts(self, seen)
        return seen

    def reconcile(self, action, before, seen):
        return screen_inventory.reconcile(action, before, seen)

    def sleep(self, seconds):
        self.now += seconds


def run(port, state=None, checkpoint=lambda: None):
    return read_joined_inventory(port, deepcopy(STATE) if state is None else state, PENDING, field(),
                                 clock=lambda: port.now, sleep=port.sleep,
                                 interval=.5, checkpoint=checkpoint)


def test_already_proven_roster_needs_no_inventory_input():
    port = Inventory([])
    assert run(port, dict(STATE, owned_unit_ids=UNITS)) == field()
    assert not port.actions


def test_scan_open_scroll_and_close_read_full_roster_and_return_to_same_node():
    second = dict(page(owned=UNITS), position_in_list=.8)
    port = Inventory([page(scroll=0), second, field(read_id=24)])
    prior = deepcopy(STATE)
    original = deepcopy(PENDING)
    found = run(port, prior)
    assert found['owned_unit_ids'] == UNITS
    assert found['joined_inventory_readback']['close_map_read_id'] == 24
    assert port.actions == ['inventory_roles_open', 'inventory_roles_scroll', 'inventory_roles_close']
    assert port.progress['pending'] == original == PENDING
    assert prior == STATE


def test_inventory_tab_can_appear_before_the_cards_become_readable():
    port = Inventory([page(), page(owned=UNITS), field(read_id=24)])
    assert run(port)['owned_unit_ids'] == UNITS
    assert port.actions == ['inventory_roles_open', 'inventory_roles_close']


def test_four_cards_dont_establish_membership_if_the_recruit_is_missing():
    port = Inventory([page(owned=[*UNITS[:3], 119901])])
    with pytest.raises(BatchStopped, match='screen_inventory_incomplete'):
        run(port)
    assert port.actions == ['inventory_roles_open']
    assert port.progress['pending'] == PENDING


@pytest.mark.parametrize('after', [field(2, 24), dict(field(read_id=24), gold=0),
                                  dict(field(read_id=24), relic_count=2), field()])
def test_conflicting_return_to_map_keeps_the_join_pending(after):
    port = Inventory([page(owned=UNITS), after])
    with pytest.raises(BatchStopped, match='screen_inventory_incomplete'):
        run(port)
    assert port.actions == ['inventory_roles_open', 'inventory_roles_close']
    assert port.progress['pending'] == PENDING


def test_stop_after_opening_never_issues_another_action():
    port = Inventory([])

    def stop():
        if port.actions:
            raise BatchStopped('stopped')

    with pytest.raises(BatchStopped, match='stopped'):
        run(port, checkpoint=stop)
    assert port.actions == ['inventory_roles_open']
    assert port.progress['pending'] == PENDING
