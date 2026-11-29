"""Retire an interrupted bag scroll without treating its partial roster as a complete inventory."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth import screen_account
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_port import ScreenGamePort, _handler
from test_labyrinth_direct_event_real_maps import original_map
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_link_resume import EVIDENCE, LinkReplay
from test_labyrinth_relic_area_owner import open_owner


DUMP = EVIDENCE.parent / 'shop-inventory-r316'


class BagReplay(LinkReplay):
    def _checkpoint(self):
        return

    def _prepare(self, name):
        return _handler(name)

    def profile_click(self, port, node):
        if node == screen_account._ROLE_BAG + 'Close':
            assert self.page == 'role_bag'
            self.inputs.append('close_role_bag_for_profile')
            self.page = 'map'
        else:
            super().profile_click(port, node)


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['confirmed', 'wrong_account', 'wrong_ticket', 'other_operation',
                                  'wrong_game', 'missing_cash', 'wrong_cash', 'one_read', 'different_tile'])
def test_cold_owner_rechecks_the_account_and_restarts_an_interrupted_inventory_scan(tmp_path, monkeypatch, case):
    source_file, checkpoint = DUMP / 'sources.json', DUMP / 'redacted-checkpoint.json'
    if not all(p.is_file() for p in (source_file, checkpoint)):
        pytest.skip('R316 account-redacted inventory scroll and the four-landmark return maps unavailable')
    source = json.loads(source_file.read_bytes())
    data = checkpoint.read_bytes()
    assert sha256(data).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(data)
    state, pending = row['state'], row['pending']
    assert row['revision'] == 316 and row['binding'] == BINDING
    assert pending['action']['type'] == 'inventory_roles_scroll' and pending['before']['scene'] == 'inventory_roles'
    seen_ids = pending['action']['seen_ids']
    assert len(set(seen_ids)) == 24 and set(seen_ids) == set(pending['before']['seen_ids'])
    assert pending['action']['unit_count'] == 25 and 112101 not in seen_ids
    assert 'owned_unit_ids' not in state and 'owned_relic_ids' not in state
    views = [original_map(v) for v in source['native_maps'][:2]]
    assert [v['map_read_id'] for v in views] == [200000268, 200000317]
    for v in views:
        assert (v['region'], v['unit_count'], v['relic_count'], v['gold']) == (3, 25, 8, 420)
        assert v['map']['current'] == 2 and len(v['map']['nodes']) == 4

    if case == 'other_operation':
        pending['action']['type'] = 'shop_buy_confirm'
    if case == 'wrong_game':
        state['actual_guild_id'] = 2
    for v in views:
        if case == 'missing_cash':
            del v['gold'], v['map']['gold']
        elif case == 'wrong_cash':
            v['gold'] = v['map']['gold'] = 419
        elif case == 'one_read':
            v['map_read_id'] = views[0]['map_read_id']
        elif case == 'different_tile':
            v['map']['current'] = v['position']['current'] = 3

    # A separate map acknowledges the continue button. Only the next two
    # observations may resolve the old scan; the real file belongs to this run.
    navigation_map = deepcopy(state['last_before'])
    game = BagReplay(monkeypatch, [navigation_map, *views], start='role_bag', uid=UID + int(case == 'wrong_account'))
    game.home = deepcopy(source['home'])
    assert game.home['ticket_count'] == 42 and game.home['run_active']
    if case == 'wrong_ticket':
        game.home['ticket_count'] = game.home['tickets'] = 41
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)

    def inspect():
        current = json.loads(path.read_bytes())
        if current['revision'] > 316 and current.get('pending') is None:
            raise BatchStopped('inspected_reset_scan')
        assert owner.stop.now() < 100

    monkeypatch.setattr(owner, '_checkpoint', inspect)
    with pytest.raises(BatchStopped) as stop:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_bytes())
    assert game.profile_reads == 1 and game.close_count == 0
    assert set(game.inputs) <= {'close_role_bag_for_profile', 'open_labyrinth', 'continue_labyrinth'}
    if case != 'confirmed':
        assert saved == row and str(stop.value) != 'inspected_reset_scan'
        return
    assert str(stop.value) == 'inspected_reset_scan' and game.inputs == [
        'close_role_bag_for_profile', 'open_labyrinth', 'continue_labyrinth']
    archived = saved['inventory_scan_receipts'][pending['id']]
    assert archived['original'] == pending and saved['completed'] == row['completed']
    recovered = saved['state']
    assert set(recovered['inventory_role_seed']['seen_ids']) == set(seen_ids)
    assert set(seen_ids).issubset(recovered['known_unit_ids'])
    assert not recovered.get('resume_map_inventory')
    assert recovered['gold'] == 420 and 'owned_unit_ids' not in recovered and 'owned_relic_ids' not in recovered
    game._latest = views[-1]
    proposal = ScreenGamePort.choose_action(game, views[-1], recovered, None)
    assert proposal is None or proposal['type'] == 'move'
