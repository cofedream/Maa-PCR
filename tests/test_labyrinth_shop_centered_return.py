"""A wider camera can prove the same shop landing by both registration methods."""
from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_map_registration import landed, landed_at_single_exit
from test_labyrinth_direct_event_real_maps import original_map
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_relic_area_owner import open_owner
from test_labyrinth_shop_return_owner import DUMP, LeavingShop, shop


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['wider_view', 'one_read', 'different_tile'])
def test_general_registration_retains_the_known_shop_inventory(tmp_path, monkeypatch, shop, case):
    path = DUMP / '7s-observed-r316.json'
    if not path.is_file():
        pytest.skip('two real maps from the first cold return to the shop unavailable')
    row, _, original_views = shop
    attempt = json.loads(path.read_bytes())
    assert attempt['source_revision'] == 312 and attempt['observed_revision'] == 316
    views = [original_map(r) for r in attempt['maps']]
    assert [v['map_read_id'] for v in views] == [200000268, 200000317]
    state = row['state']
    move = state['move_target']
    for v in views:
        assert (v['region'], v['unit_count'], v['relic_count'], v['gold']) == (3, 25, 8, 420)
        assert v['map']['current'] == 2 and len(v['map']['nodes']) == 4
        assert landed(move['map'], v['map'], move['target'])
        assert landed_at_single_exit(move, v['map'])['landmark_kind'] == 'boss'
        if case == 'different_tile':
            v['position']['current'] = v['map']['current'] = 3
        if case == 'one_read':
            v['map_read_id'] = views[0]['map_read_id']
    # The first map only acknowledges account navigation in this replay. The
    # two post-identity reads used to identify the location are genuine 7S frames.
    replay = LeavingShop(monkeypatch, [original_views[-1], *views], start='map')
    replay.home = deepcopy(attempt['home'])
    replay.chosen = None
    owner, area, ledger = open_owner(tmp_path, monkeypatch, row, replay)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(ledger.read_bytes())
    assert replay.inputs == ['open_labyrinth', 'continue_labyrinth'] and replay.profile_reads == 1
    if case == 'different_tile':
        assert saved == row and replay.chosen is None and str(stopped.value) == 'screen_observation_unknown'
        return
    assert replay.chosen == dict(type='move', target=3, kind='boss')
    assert str(stopped.value) == 'inspected_next_shop_action'
    returned = saved['state']
    assert returned['map_anchor']['current'] == 2 and returned['gold'] == 420
    assert returned['owned_unit_ids'] == state['owned_unit_ids'] and returned['owned_relic_ids'] == state['owned_relic_ids']
    assert not returned.get('resume_map_inventory') and 'move_target' not in returned
