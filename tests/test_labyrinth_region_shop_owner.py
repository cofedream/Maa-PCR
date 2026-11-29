"""Drive the regular screen owner across the area-four shop without resending its exit."""
from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth import screen_shop
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.screen_run import run_screen_batch
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_screen_shop_area_transfer import case, map_view


class ShopExitReplay:
    def __init__(self, pages, store):
        self.pages, self.store = pages, store
        self.reads, self.snapshots, self.plans = [], [], []

    def set_progress(self, saved):
        self.progress = saved

    def observe(self):
        i = min(len(self.reads), len(self.pages) - 1)
        page = deepcopy(self.pages[i])
        self.reads.append(page['map_read_id'])
        self.snapshots.append(deepcopy((self.store.pending, self.store.state)))
        return page

    def reconcile(self, action, before, after):
        return screen_shop.reconcile(action, before, after)

    def choose_action(self, observed, progress, decision):
        self.plans.append((observed, deepcopy(progress)))
        raise BatchStopped('inspected_next_plan')

    def dispatch(self, action, observed):
        pytest.fail(f'shop exit recovery must need no new game input: {action}')


def drive(tmp_path, state, pending, home, views, *, binding=BINDING):
    settings = Settings((Goal(5, 1, 'attempts'),), difficulty=3)
    row = dict(version=1, run_id=state['run_id'], revision=42, finished=False, completed={'5': 0},
               settings=settings.payload(), state=state, pending=pending, binding=BINDING)
    path = tmp_path / 'current.json'
    path.write_text(json.dumps(row), encoding='utf-8')
    store = ScreenRunStore(tmp_path, BINDING, settings.payload())
    port = ShopExitReplay(views, store)
    now = [0.0]
    def pause(seconds):
        now[0] += seconds
    with pytest.raises(BatchStopped) as stopped:
        run_screen_batch(port, None, store, settings, account_id=UID, current_binding=binding,
                         restored_shop_exit_home=home, checkpoint=lambda: None, clock=lambda: now[0], sleep=pause)
    return json.loads(path.read_text(encoding='utf-8')), port, str(stopped.value)


def previous_area(*, at_shop=False, gold=400):
    page = map_view(4, 46, gold=gold)
    if at_shop:
        graph = page['map']
        graph.update(current=1, edges=[])
        graph['nodes'][0].update(kind='normal', active=False)
        graph['nodes'][1].update(kind=None, active=False)
        graph['rails']['pairs'], page['choices'] = [], []
    return page


@pytest.mark.parametrize('old_map', ['none', 'origin', 'shop'])
def test_cash_checked_on_the_shelf_follows_the_original_shop_to_the_fifth_area(tmp_path, old_map):
    state, pending, home, first, second = case()
    state.update(region=4, total_areas=5, actual_difficulty=3)
    pages = [first, second]
    if old_map != 'none':
        pages.insert(0, previous_area(at_shop=old_map == 'shop'))
    saved, port, reason = drive(tmp_path, state, pending, home, pages)
    assert reason == 'inspected_next_plan' and saved['pending'] is None and saved['completed'] == {'5': 0}
    proof = saved['state']['area_transfer_receipt']
    assert proof['operation_id'] == pending['id'] and proof['map_reads'] == [47, 48]
    assert proof['shop_exit']['exit_gold'] == proof['gold'] == 400 and (proof['from_region'], proof['to_region']) == (4, 5)
    assert proof['map_anchor']['current'] == second['map']['current'] and saved['state']['gold'] == 400
    assert 'move_target' not in saved['state'] and not saved['finished']
    assert len(port.plans) == 1 and port.plans[0][0]['region'] == 5
    if old_map == 'none':
        assert proof['home_tickets'] == 42 and proof['home_frame'] == home['frame']
        assert all(not state.get('area_transfer_receipt') for _, state in port.snapshots[:2])
    else:
        # Returning to the old shop settles just the confirmation. Remaining on that platform cannot release routing.
        old_pending, holding = port.snapshots[1]
        assert old_pending is None and holding['move_target']['terminal_shop_exit']['operation_id'] == pending['id']
        assert 'area_transfer_receipt' not in holding and port.reads[:3] == [46, 47, 48]


@pytest.mark.parametrize(('conflict', 'old_first'), [
    ('tickets', False), ('tickets', True), ('debit', False), ('debit', True),
    ('wrong_owner', True), ('old_balance', True), ('next_balance', False), ('wrong_region', False), ('same_read', False)])
def test_an_unverified_terminal_shop_keeps_its_original_operation(tmp_path, conflict, old_first):
    state, pending, home, first, second = case()
    state.update(region=4, total_areas=5, actual_difficulty=3)
    binding = BINDING
    if conflict == 'tickets':
        home['ticket_count'] = 41
    elif conflict == 'debit':
        state['shop_balance_due'] = dict(before=1000, price=600)
    elif conflict == 'wrong_owner':
        binding = dict(binding, account_id=UID + 1)
    elif conflict == 'next_balance':
        for view in (first, second):
            view['map']['gold'] = view['gold'] = 399
    elif conflict == 'wrong_region':
        for view in (first, second):
            view['map']['region'] = view['region'] = 3
    elif conflict == 'same_read':
        second['map_read_id'] = first['map_read_id']
    pages = [first, second]
    if old_first:
        pages = [previous_area(at_shop=True, gold=399 if conflict == 'old_balance' else 400)]
    saved, port, reason = drive(tmp_path, state, pending, home, pages, binding=binding)
    assert reason != 'inspected_next_plan' and not port.plans
    assert saved['revision'] == 42 and saved['pending'] == pending and saved['state'] == state
    assert saved['completed'] == {'5': 0} and not saved['finished']
