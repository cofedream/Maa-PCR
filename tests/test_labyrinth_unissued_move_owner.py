"""Resume the third area's unissued map click using its native trace and the occupied fork."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_link_resume import EVIDENCE, LinkReplay
from test_labyrinth_relic_area_owner import open_owner


DUMP = EVIDENCE.parent / 'move-guard-r200'
PREVIOUS_AREA = EVIDENCE.parent / 'relic-area-r198'


@pytest.mark.private_replay
@pytest.mark.parametrize('case', [
    'confirmed', 'one_visible_gate', 'two_obscured_gates', 'no_native_trace', 'different_map_read', 'changed_target',
    'same_read_twice', 'missing_branch', 'wrong_balance', 'wrong_ticket', 'wrong_account',
])
def test_owner_retires_only_the_proven_unissued_move_at_its_original_source(tmp_path, monkeypatch, case):
    checkpoint = DUMP / 'redacted-checkpoint.json'
    trace_app = DUMP / 'trace-app'
    if not checkpoint.is_file() or not (trace_app / '.runtime').is_dir():
        pytest.skip('R200 account-redacted checkpoint and authentic GUI/Maa task trace unavailable')
    capture_file = PREVIOUS_AREA / 'centered-maps.json'
    source_file = DUMP / 'sources.json'
    if not capture_file.exists() or not source_file.exists():
        pytest.skip('independent saved third-area gate photos and the active-card readback unavailable')
    data = checkpoint.read_bytes()
    source = json.loads(source_file.read_bytes())
    assert sha256(data).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(data)
    assert row['revision'] == 200 and row['binding'] == BINDING
    pending = row['pending']
    before = pending['before']
    assert before['map_read_id'] == 200000354 and before['frame'] == before['map']['frame_sha256']
    assert source['source_native_map']['task_id'] == before['map_read_id']
    assert before['frame'] == 'a0e98e80c0e4b9421753565c8cd02128cf04c72e40a1d4dfc45e23d6364de2a2'
    assert pending['action'] == dict(type='move', target=1, kind='normal')
    assert before['choices'] == [1, 2, 3]
    assert before['map']['nodes'][1]['block_id'] == 30002
    assert 'departure_receipt' not in row['state']
    assert row['state']['opening_grant_receipt']['home_tickets'] == 42

    # These three photos were taken at the same occupied gate before task 363.
    # Their independent saved-image reads model the live camera at resume.
    capture = json.loads(capture_file.read_bytes())
    assert capture['producer'] == 'ScreenGamePort/SavedImages'
    views = capture['maps'][:3]
    assert len({v['map_read_id'] for v in views}) == 3
    assert [v['frame'] for v in views] == [item['raw_sha256'] for item in capture['captures'][:3]]
    for view in views:
        assert (view['region'], view['gold'], view['unit_count'], view['relic_count']) == (3, 6380, 17, 4)
        assert view['choices'] == [1, 2, 3] and view['map']['current'] == view['map']['survey']['start'] == 0
    if case in ('confirmed', 'one_visible_gate', 'two_obscured_gates'):
        after_stop = DUMP / 'centered-maps.json'
        if not after_stop.exists():
            pytest.skip('independent screen-port reads from the three post-failure screenshots unavailable')
        captured = json.loads(after_stop.read_bytes())
        assert captured['producer'] == 'ScreenGamePort/SavedImages'
        assert [v['frame'] for v in captured['maps']] == [c['raw_sha256'] for c in captured['captures']]
        assert len({v['map_read_id'] for v in captured['maps']}) == len(captured['maps']) >= 3
        strong = [v for v in captured['maps'] if v['map']['survey']['start'] == v['map']['current'] == 0]
        weak = [v for v in captured['maps'] if v['map']['survey']['start'] is None]
        assert len(weak) >= 2
        # The first observation acknowledges the continue button. Both source
        # confirmations below come exclusively from photos taken after the failed input.
        if case == 'confirmed':
            assert len(strong) >= 2
            pair = [strong[0], strong[-1]]
        elif case == 'one_visible_gate':
            pair = [strong[0], weak[0]]
        else:
            pair = weak[:2]
        views = [views[0], *pair]
    if case == 'different_map_read':
        before['map_read_id'] += 1
    if case == 'changed_target':
        pending['action']['target'] = 2
    for view in views:
        if case == 'same_read_twice':
            view['map_read_id'] = views[0]['map_read_id']
        if case == 'missing_branch':
            view['choices'] = [1, 2]
        if case == 'wrong_balance':
            view['gold'] = view['map']['gold'] = 6381
    game = LinkReplay(monkeypatch, views, start='map', uid=UID + int(case == 'wrong_account'))
    game.home = deepcopy(source['home'])
    assert game.home['ticket_count'] == 42 and game.home['run_active']
    if case == 'wrong_ticket':
        game.home['ticket_count'] = game.home['tickets'] = 41
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    owner.root = tmp_path / 'no-original-trace' if case == 'no_native_trace' else trace_app

    def inspect():
        saved = json.loads(path.read_bytes())
        if saved['revision'] == 201 and saved['pending'] is None:
            raise BatchStopped('inspected_unissued_move')
        assert owner.stop.now() < 100

    monkeypatch.setattr(owner, '_checkpoint', inspect)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_bytes())
    assert game.profile_reads == 1 and game.close_count == 0
    assert set(game.inputs) <= {'open_labyrinth', 'continue_labyrinth'}
    if case not in ('confirmed', 'one_visible_gate'):
        assert str(stopped.value) != 'inspected_unissued_move' and saved == row
        return
    assert str(stopped.value) == 'inspected_unissued_move'
    assert game.inputs == ['open_labyrinth', 'continue_labyrinth']
    assert saved['state'] == row['state'] and saved['completed'] == row['completed']
    journal = saved['guard_miss_receipts'][pending['id']]
    assert journal['original'] == pending
    evidence = journal['evidence']
    assert evidence['resolution'] == 'native_guard_not_sent_source_reobserved'
    assert evidence['home'] == game.home and evidence['operation_id'] == pending['id']
    trace = evidence['native_trace']
    assert (trace['map_read_id'], trace['task_id'], trace['recognition_id']) == (200000354, 200000363, 400000599)
    assert trace['source_frame'] == before['frame'] and trace['target_block_id'] == 30002
    assert trace['native_evidence']['action_started'] is False
    assert [r['map_read_id'] for r in evidence['readings']] == [v['map_read_id'] for v in views[-2:]]
    assert [r['start_observed'] for r in evidence['readings']] == [True, case == 'confirmed']
    assert all(r['current'] == 0 and r['branches'] == [1, 2, 3] and r['target'] == 1 for r in evidence['readings'])
    assert 'move_source_recoveries' not in saved or pending['id'] not in saved['move_source_recoveries']
    assert game.reads[:3] == [v['map_read_id'] for v in views]
