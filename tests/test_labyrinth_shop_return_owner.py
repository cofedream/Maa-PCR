"""Settle the ordinary third-area shop and distinguish its landing from a usable boss route."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_inventory, screen_map, screen_run
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.screen_map_checkpoint import _anchor
from test_labyrinth_direct_event_real_maps import original_map
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_link_resume import EVIDENCE, LinkReplay
from test_labyrinth_relic_area_owner import open_owner


DUMP = EVIDENCE.parent / 'shop-exit-r312'
PHOTOS = EVIDENCE.parent / 'shop-boss-r312' / 'centered-maps.json'


@pytest.fixture
def shop():
    if not all(p.is_file() for p in (DUMP / 'redacted-checkpoint.json', DUMP / 'sources.json')):
        pytest.skip('private R312 shop checkpoint and the original six post-exit map reads unavailable')
    source = json.loads((DUMP / 'sources.json').read_bytes())
    data = (DUMP / 'redacted-checkpoint.json').read_bytes()
    assert sha256(data).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(data)
    state = row['state']
    assert row['revision'] == 312 and row['pending'] is None and row['binding'] == BINDING
    assert state['last_action'] == {'type': 'shop_leave_confirm'} and not state.get('shop_balance_due')
    assert state['last_before']['shop_state'] == 'exit_confirmation' and state['last_after']['scene'] == 'map'
    assert (len(state['owned_unit_ids']), len(state['owned_relic_ids']), state['gold']) == (25, 8, 420)
    assert source['purchase_count'] == 6 and source['initial_balance'] - source['total_spent'] == 420
    pages = [original_map(read) for read in source['native_maps']]
    assert [v['map_read_id'] for v in pages] == [200005606, 200005655, 200005704, 200005753, 200005802, 200005851]
    assert all(v['choices'] == [] and v['map']['current'] == 0 for v in pages)
    return row, source, pages


def read_updated_maps():
    if not PHOTOS.is_file():
        pytest.skip('normal ScreenGamePort reads from the saved shop-to-boss photographs unavailable')
    data = json.loads(PHOTOS.read_bytes())
    views = data['maps']
    assert data['producer'] == 'ScreenGamePort/SavedImages'
    assert len(views) >= 3 and len({v['map_read_id'] for v in views}) == len(views)
    assert [v['frame'] for v in views] == [c['raw_sha256'] for c in data['captures']]
    for v in views:
        assert (v['region'], v['unit_count'], v['relic_count'], v['gold']) == (3, 25, 8, 420)
    return views


@pytest.mark.private_replay
def test_original_warm_shop_accounting_releases_only_the_landing_not_a_boss_click(shop):
    row, _, old_views = shop
    state = row['state']
    # #5606 was already consumed to settle the leave. The next two original map reads are independent.
    first, second = old_views[1:3]
    assert not screen_run._ready_to_plan(state, first, False, None, same_binding=True)
    assert screen_run._ready_to_plan(state, second, False, first, same_binding=True)
    receipt = state['shop_return_receipt']
    assert receipt['map_reads'] == [200005655, 200005704] and receipt['exit_map_read_id'] == 200005606
    assert 'move_target' not in state and len(state['owned_unit_ids']) == 25 and len(state['owned_relic_ids']) == 8
    assert screen_inventory.choose_map(None, second, state) is None
    assert screen_map.choose(None, second, state, None) is None
    updated = read_updated_maps()
    port = SimpleNamespace(settings=Settings.parse(row['settings']))
    assert any(screen_map.choose(port, v, state, None) == dict(type='move', target=1, kind='boss') for v in updated)


class LeavingShop(LinkReplay):
    def choose_action(self, seen, progress, decision):
        action = screen_inventory.choose_map(self, seen, progress) or screen_map.choose(self, seen, progress, decision)
        if action:
            self.chosen = action
            raise BatchStopped('inspected_next_shop_action')


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['corrected_route', 'old_route', 'same_read', 'wrong_balance', 'owed_price',
                                  'reused_exit_read', 'wrong_account', 'ordinary_resume'])
def test_cold_shop_owner_preserves_known_goods_and_waits_for_the_boss_connection(tmp_path, monkeypatch, shop, case):
    row, source, old_views = shop
    state = row['state']
    views = read_updated_maps()[:3] if case == 'corrected_route' else deepcopy(old_views[1:])
    if case == 'same_read':
        for v in views:
            v['map_read_id'] = views[0]['map_read_id']
    if case == 'wrong_balance':
        for v in views:
            v['gold'] = v['map']['gold'] = 421
    if case == 'owed_price':
        state['shop_balance_due'] = dict(before=1320, price=900, kind='relic')
    if case == 'reused_exit_read':
        views = [old_views[1], state['last_after'], *[old_views[2]] * 3]
    if case == 'ordinary_resume':
        # A different cold run with no outstanding visit can relocalize a complete map.
        # Reuse the actual five landmarks at the old source to test the general inventory path.
        state.pop('move_target')
        views = [original_map(source['source_native_map'])]
        state['map_anchor'] = _anchor(views[0]['map'])
    game = LeavingShop(monkeypatch, views, start='map', uid=UID + int(case == 'wrong_account'))
    game.chosen = None
    game.home = deepcopy(source['home'])
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    with pytest.raises(BatchStopped) as stop:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_bytes())
    assert game.profile_reads == 1 and set(game.inputs) <= {'open_labyrinth', 'continue_labyrinth'}
    assert game.close_count == 0 and saved['pending'] is None
    if case == 'ordinary_resume':
        assert game.chosen['type'] == 'inventory_roles_open' and 'shop_return_receipt' not in saved['state']
        return
    if case not in ('corrected_route', 'old_route'):
        assert saved == row and game.chosen is None
        return
    actual = saved['state']
    assert actual['owned_unit_ids'] == state['owned_unit_ids'] and actual['owned_relic_ids'] == state['owned_relic_ids']
    assert not actual.get('resume_map_inventory') and 'move_target' not in actual
    proof = actual['shop_return_receipt']
    assert proof['registration'] == 'ordinary_shop_return' and proof['target'] == 3
    assert (proof['region'], proof['unit_count'], proof['relic_count'], proof['gold']) == (3, 25, 8, 420)
    assert len(set(proof['map_reads'])) == 2 and proof['exit_map_read_id'] == 200005606
    if case == 'old_route':
        assert game.chosen is None and str(stop.value) == 'screen_observation_unknown'
    else:
        assert str(stop.value) == 'inspected_next_shop_action'
        assert game.chosen == dict(type='move', target=1, kind='boss')
