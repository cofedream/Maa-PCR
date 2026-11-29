"""Settle the direct event only with original map geometry and independently observed HUD values."""
from copy import deepcopy
import json

import pytest

from pcr_maa.labyrinth import screen_event_navigation_store as event_journal
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_map_registration import landed
from test_labyrinth_direct_event_resume import DUMP, JOINED, RELICS, DirectReward, direct_event, open_run
from test_labyrinth_guild_browse_recovery import BINDING


def original_map(observed):
    graph = observed['graph']
    position = {k: graph[k] for k in ('region', 'current', 'edges', 'nodes')}
    hud = {k: graph[k] for k in ('region', 'unit_count', 'total_areas', 'gold', 'relic_count') if k in graph}
    return dict(scene='map', handler='map', map=graph, frame=graph['frame_sha256'], position=position,
                map_read_id=observed['task_id'], choices=[b for a, b in graph['edges'] if a == graph['current']], **hud)


@pytest.mark.private_replay
@pytest.mark.parametrize('replayed_ocr', [False, True])
def test_previously_closed_r190_popup_uses_only_recovered_counts_bound_to_its_original_maps(
        tmp_path, monkeypatch, direct_event, replayed_ocr):
    if not all((DUMP / name).exists() for name in ('attempt-1-7m.json', 'attempt-2-7m.json')):
        pytest.skip('the two November 28 GUI attempts are unavailable')
    row, _ = direct_event
    closed = json.loads((DUMP / 'attempt-1-7m.json').read_text(encoding='utf-8'))['sidecar']
    attempt = json.loads((DUMP / 'attempt-2-7m.json').read_text(encoding='utf-8'))
    assert closed['status'] == attempt['sidecar_status'] == 'closed' and closed['award']['amount'] == 200
    assert closed['award']['gold'] == 6380 and closed['event_battle']['event_kind'] == 'direct_recruit'
    assert attempt['event_notice_close_inputs'] == 0 and attempt['result_revision'] == row['revision'] == 190
    assert attempt['same_pending']
    views = [original_map(r) for r in attempt['maps']]
    assert [v['map_read_id'] for v in views] == [200000204, 200000253, 200000302, 200000351, 200000400, 200000449, 200000498]
    move = row['state']['move_target']
    for view in views:
        assert view.get('unit_count') is None and view['map'].get('unit_count') is None
        assert (view['region'], view['gold'], view['relic_count'], view['map']['current']) == (2, 6380, 3, 2)
        assert landed(move['map'], view['map'], move['target'])
    if replayed_ocr:
        path = DUMP / 'centered-maps.json'
        if not path.is_file():
            pytest.skip('new screen-port reads of the original #253/#498 PNG files unavailable')
        updated = json.loads(path.read_text(encoding='utf-8'))
        assert updated['version'] == 1 and updated['producer'] == 'ScreenGamePort/SavedImages'
        by_frame = {view['frame']: view for view in updated['maps']}
        captures = {capture['raw_sha256']: capture['png_sha256'] for capture in updated['captures']}
        corrected = []
        for original, photo in zip((views[1], views[-1]), attempt['capture_frames'], strict=True):
            assert original['frame'] == photo['raw_sha256'] and captures[original['frame']] == photo['png_sha256']
            view = by_frame[original['frame']]
            assert (view['region'], view['unit_count'], view['gold'], view['relic_count']) == (2, 17, 6380, 3)
            assert view['map']['frame_sha256'] == original['frame'] and view['map']['current'] == original['map']['current']
            assert view['map']['unit_count'] == 17 and landed(move['map'], view['map'], move['target'])
            corrected.append(view)
        assert len({v['map_read_id'] for v in corrected}) == 2
        # #204 acknowledged continue. Only #253 and #498 have saved PNGs; fresh Maa task IDs belong to this replay.
        views = [views[0], *corrected]
    game = DirectReward(monkeypatch, row, 'confirmed')
    game.page, game.maps, game.home = 'map', views, deepcopy(attempt['home'])
    owner, area, store_path, side = open_run(tmp_path, monkeypatch, row, game)
    context = event_journal.event_context(store_path.parent, BINDING['server'], BINDING['device'])
    event_journal.prepare_event_close(store_path.parent, context, dict(closed['award'],
        first_read=closed['first_read'], event_battle=closed['event_battle']))
    event_journal.mark_event_closed(store_path.parent, context, closed['after'])
    original_side = side.read_bytes()
    with pytest.raises(BatchStopped) as result:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(store_path.read_text(encoding='utf-8'))
    assert game.inputs == ['open_labyrinth', 'continue_labyrinth'] and game.profile_reads == 1
    assert not game.close_count and side.read_bytes() == original_side
    if not replayed_ocr:
        assert str(result.value) == 'screen_pending_readback_unknown' and saved == row
        assert set(game.reads) == {v['map_read_id'] for v in views}
        return
    assert str(result.value) == 'inspected_direct_reward' and saved['revision'] == 191 and not saved['pending']
    proof = saved['event_reward_receipts'][row['pending']['id']]['joined']
    assert proof['unit_ids'] == JOINED and proof['owned_unit_ids'] == row['state']['owned_unit_ids']
    assert (proof['home_tickets'], proof['gold_before'], proof['amount'], proof['gold_after']) == (42, 6180, 200, 6380)
    assert proof['map_reads'] == [v['map_read_id'] for v in corrected] and proof['map_frame'] == corrected[-1]['frame']
    assert proof['landing']['method'] == 'map_registration' and proof['map_anchor']['current'] == 2
    assert saved['state']['owned_relic_ids'] == RELICS
