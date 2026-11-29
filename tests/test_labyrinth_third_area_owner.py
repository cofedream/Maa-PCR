"""Recover the second area's relic using the original paid run and the third area's gate."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_area_transfer import selected_relic_close, terminal_move
from test_labyrinth_direct_event_real_maps import original_map
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_link_resume import EVIDENCE, LinkReplay
from test_labyrinth_relic_area_owner import open_owner


DUMP = EVIDENCE.parent / 'relic-area-r198'
RELICS = [40005, 21001, 21004, 24005]


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['original_five', 'confirmed', 'other_run_column', 'same_map_read'])
def test_close_of_registered_second_area_relic_requires_two_third_area_gate_reads(tmp_path, monkeypatch, case):
    names = ['redacted-checkpoint.json', 'sources.json']
    if case != 'original_five':
        names.append('centered-maps.json')
    if not all((DUMP / name).is_file() for name in names):
        pytest.skip('R198 private checkpoint, map evidence or three fresh third-area gate reads unavailable')
    checkpoint = (DUMP / names[0]).read_bytes()
    source = json.loads((DUMP / names[1]).read_bytes())
    assert sha256(checkpoint).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(checkpoint)
    state = row['state']
    move = state['move_target']
    close = row['pending']
    assert row['revision'] == 198 and row['binding'] == BINDING
    assert close['action'] == dict(type='close_relic', choice_num=3, relic_id=24005, name='樱坚牢战衣', remaining=1)
    assert state['last_action'] == dict(close['action'], type='select_relic')
    assert state['last_after']['added_relic_ids'] == [24005] and state['owned_relic_ids'] == RELICS
    assert selected_relic_close(state, close)['acquired_frame'] == state['last_after']['frame']
    route = move['map']['route_column']
    assert (route['run_id'], route['region'], route['column']) == (state['run_id'], 2, 6)
    assert terminal_move(move) == 'verified_route_column'
    assert len(state['owned_unit_ids']) == 17
    old_views = [original_map(read) for read in source['native_maps']]
    assert [v['map_read_id'] for v in old_views] == [200000549, 200000598, 200000647, 200000696, 200000745]
    assert all((v['region'], v['unit_count'], v['relic_count'], v['gold']) == (3, 17, 4, 6380) for v in old_views)
    assert all(v['map']['survey']['start'] is None for v in old_views)

    views = old_views
    if case != 'original_five':
        report = json.loads((DUMP / 'centered-maps.json').read_bytes())
        assert report['version'] == 1 and report['producer'] == 'ScreenGamePort/SavedImages'
        views = report['maps'][:3]
        assert len(views) == len({v['map_read_id'] for v in views}) == 3
        assert [v['frame'] for v in views] == [c['raw_sha256'] for c in report['captures'][:3]]
        for view in views:
            assert view['map']['survey']['start'] == view['map']['current'] == 0
            assert (view['region'], view['unit_count'], view['relic_count'], view['gold']) == (3, 17, 4, 6380)
    if case == 'other_run_column':
        route['run_id'] = '9' * 32
    if case == 'same_map_read':
        for view in views:
            view['map_read_id'] = views[0]['map_read_id']

    game = LinkReplay(monkeypatch, views, start='map')
    game.home = deepcopy(source['home'])
    assert game.home['ticket_count'] == 42 and game.home['run_active']
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)

    def inspect():
        saved = json.loads(path.read_bytes())
        if saved['revision'] == 199 and saved['pending'] is None:
            raise BatchStopped('inspected_third_area')
        assert owner.stop.now() < 100

    monkeypatch.setattr(owner, '_checkpoint', inspect)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    actual = json.loads(path.read_bytes())
    assert game.profile_reads == 1 and game.close_count == 0
    assert game.inputs == ['open_labyrinth', 'continue_labyrinth']
    if case != 'confirmed':
        assert str(stopped.value) == 'screen_pending_readback_unknown' and actual == row
        if case == 'original_five':
            assert set(game.reads) == {v['map_read_id'] for v in old_views}
        return

    assert str(stopped.value) == 'inspected_third_area' and not actual['finished']
    proof = actual['state']['area_transfer_receipt']
    assert proof['operation_id'] == close['id'] and proof['relic']['relic_id'] == 24005
    assert proof['relic']['acquired_frame'] == state['last_after']['frame']
    assert proof['boundary'] == 'verified_route_column' and proof['registration'] == 'automatic_area_start'
    assert (proof['from_region'], proof['to_region'], proof['home_tickets']) == (2, 3, 42)
    assert (proof['unit_count'], proof['relic_count'], proof['gold']) == (17, 4, 6380)
    assert proof['map_reads'] == [v['map_read_id'] for v in views[-2:]]
    assert proof['frames'] == [v['frame'] for v in views[-2:]]
    assert 'move_target' not in actual['state'] and actual['state']['owned_relic_ids'] == RELICS
    assert actual['state']['owned_unit_ids'] == state['owned_unit_ids'] and actual['completed'] == row['completed']
