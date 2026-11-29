"""An acknowledged terminal shop exit can resume directly on the playable fifth-area map."""
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth import screen_account
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_boss_joined_owner import FourthArea
from test_labyrinth_direct_event_real_maps import original_map
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_link_resume import EVIDENCE
from test_labyrinth_relic_area_owner import open_owner


DUMP = EVIDENCE.parent / 'shop-transfer-r511'


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['unchanged_cash', 'both_counts_unread', 'wrong_cash', 'missing_cash',
                                  'same_read', 'unsettled_purchase', 'other_area', 'missing_confirmation'])
def test_owner_settles_original_chinese_shop_exit_using_two_real_fifth_area_maps(tmp_path, monkeypatch, case):
    ledger, original = DUMP / 'redacted-checkpoint.json', DUMP / 'sources.json'
    if not ledger.is_file() or not original.is_file():
        pytest.skip('private R511 shop exit checkpoint or six native region-five observations unavailable')
    data = ledger.read_bytes()
    assert sha256(data).hexdigest() == '68f0336f633ca9f2fb10c7aef5fb7bb3f8360f17fd6e51d2057e4ad310f296a5'
    row = json.loads(data)
    state, pending = row['state'], row['pending']
    assert row['revision'] == 511 and row['binding'] == BINDING
    assert pending['action'] == {'type': 'shop_leave_confirm'} and state['last_action'] == {'type': 'shop_leave'}
    assert state['last_after']['shop_state'] == pending['before']['shop_state'] == 'exit_confirmation'
    shelf = state['last_before']
    assert shelf['gold'] == shelf['shop_reading']['balance'] == state['gold'] == 5960
    move = state['move_target']
    assert move['map']['survey']['end'] == move['target'] == 2 and move['map']['edges'] == [[1, 2]]
    assert move['map']['unit_count'] == 36 and move['map']['relic_count'] == 11
    assert len(state['known_unit_ids']) == 35 and len(state['known_relic_ids']) == 3
    assert 'owned_unit_ids' not in state and 'owned_relic_ids' not in state
    views = [original_map(source) for source in json.loads(original.read_bytes())['native_maps']]
    assert [v['map_read_id'] for v in views] == [200005872, 200005923, 200005974, 200006025, 200006076, 200006127]
    for v in views:
        assert (v['region'], v['total_areas'], v['unit_count'], v['gold']) == (5, 5, 36, 5960)
        assert v.get('relic_count') is None and v['map'].get('relic_count') is None
        assert v['map']['survey'].get('start') is None and v['map']['current'] == 0 and v['choices'] == [1, 2, 3]
        if case == 'both_counts_unread':
            del v['unit_count'], v['map']['unit_count']
        elif case == 'wrong_cash':
            v['gold'] = v['map']['gold'] = 5959
        elif case == 'missing_cash':
            del v['gold'], v['map']['gold']
        elif case == 'same_read':
            v['map_read_id'] = views[0]['map_read_id']
        elif case == 'other_area':
            v['region'] = v['position']['region'] = v['map']['region'] = 3
    if case == 'unsettled_purchase':
        state['shop_balance_due'] = {'before': 5960, 'price': 600, 'kind': 'relic'}
    elif case == 'missing_confirmation':
        pending['before']['shop_reading']['words']['Confirm'] = []

    game = FourthArea(views)
    owner, area, store_path = open_owner(tmp_path, monkeypatch, row, game)
    game.page = 'unknown'
    monkeypatch.setattr(screen_account, '_install', lambda _: None)
    monkeypatch.setattr(screen_account, '_click', lambda *_: pytest.fail('left the fifth-area map'))
    game.restore_after_identity = lambda *_: pytest.fail('returned to the labyrinth home or reopened the shop')
    def inspect():
        saved = json.loads(store_path.read_bytes())
        if saved['pending'] is None:
            raise BatchStopped('inspected_fifth_area')
        assert owner.stop.now() < 100
    monkeypatch.setattr(owner, '_checkpoint', inspect)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(store_path.read_bytes())
    assert game.inputs == []
    if case not in ('unchanged_cash', 'both_counts_unread'):
        assert saved == row and str(stopped.value) != 'inspected_fifth_area'
        return
    assert str(stopped.value) == 'inspected_fifth_area'
    assert saved['revision'] == 512 and saved['pending'] is None
    final = saved['state']
    receipt = final['area_transfer_receipt']
    assert receipt['registration'] == 'automatic_shop_exit' and receipt['operation_id'] == pending['id']
    assert receipt['map_reads'] == game.observations == [views[0]['map_read_id'], views[1]['map_read_id']]
    assert receipt['gold'] == receipt['shop_exit']['exit_gold'] == 5960
    assert receipt.get('relic_count') is None and receipt.get('unit_count') == views[1].get('unit_count')
    assert (receipt['from_region'], receipt['to_region']) == (4, 5) and final['map_anchor']['current'] == 0
    assert receipt.get('home_frame') is None and 'move_target' not in final
    assert final['region'] == 5 and final['known_unit_ids'] == state['known_unit_ids']
    assert final['known_relic_ids'] == state['known_relic_ids'] and 'owned_relic_ids' not in final
    assert not saved['finished'] and saved['completed'] == row['completed']
