"""Recover the real, interrupted second guild-five battle and its ninth partner."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_joined_resume import EVIDENCE, JoinAfterFirstBattle, map_view, owner_with_replay, recover


DUMP = EVIDENCE.parent / 'joined-resume-r86'
OLD_TEAM = [101101, 109101, 117101, 106801, 130101, 181001, 101701, 109401]
NINTH = 133201


@pytest.fixture
def second_battle():
    manifest = DUMP / 'sources.json'
    if not manifest.is_file():
        pytest.skip('November 28 R86 private battle recruitment journal and map readbacks unavailable')
    source = json.loads(manifest.read_text(encoding='utf-8'))
    data = (DUMP / 'redacted-checkpoint.json').read_bytes()
    assert sha256(data).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(data)
    assert row['revision'] == 86 and row['pending']['action'] == dict(type='close_joined', unit_ids=[NINTH])
    state = row['state']
    assert state['link_reward_receipt']['owned_unit_ids'] == OLD_TEAM and state['owned_unit_ids'] == [*OLD_TEAM, NINTH]
    assert state['last_action'] == dict(type='select_unit', unit_id=NINTH, choice_num=3)
    move = state['move_target']
    assert move['kind'] == move['encounter']['kind'] == 'normal' and move['target'] == 4
    assert move['map']['edges'] == [[1, 4], [1, 5]] and any(
        n['id'] == 6 and n['active'] is False and n['kind'] == 'normal' for n in move['map']['nodes'])
    views = [map_view(v['graph'], v['task_id']) for v in source['native_maps']]
    assert len(views) >= 3 and len({v['map_read_id'] for v in views}) == len(views)
    assert all((v['unit_count'], v['gold'], v['relic_count']) == (9, 3570, 1) for v in views)
    return row, source, views


def centered_views(source):
    path = DUMP / 'centered-maps.json'
    if not path.is_file():
        pytest.skip('Maa replay of the three independently captured centered R86 maps unavailable')
    output = json.loads(path.read_text(encoding='utf-8'))
    assert output['version'] == 1 and output['producer'] == 'ScreenGamePort/SavedImages'
    views = output['maps']
    assert len(views) == 3 and len({v['map_read_id'] for v in views}) == 3
    frames = {capture['role']: capture['raw_sha256'] for capture in source['capture_frames']}
    assert [v['frame'] for v in views] == [frames[k] for k in source['manual_observations']['map_evidence_roles']]
    for view in views:
        assert view['handler'] == view['scene'] == 'map' and view['frame'] == view['map']['frame_sha256']
        assert (view['unit_count'], view['gold'], view['relic_count']) == (9, 3570, 1)
    return views


@pytest.mark.private_replay
@pytest.mark.parametrize('camera', ['original', 'centered'])
def test_original_second_battle_recovers_the_ninth_partner_at_the_selected_upper_tile(
        tmp_path, monkeypatch, second_battle, camera):
    row, source, views = second_battle
    if camera == 'centered':
        views = centered_views(source)
    game = JoinAfterFirstBattle(monkeypatch, views)
    game.home = source['home']
    assert game.home['run_active'] is True and game.home['ticket_count'] == 42
    owner, area, path = owner_with_replay(tmp_path, monkeypatch, row, game, row['settings'])

    def examine_before_next_move():
        state = json.loads(path.read_text(encoding='utf-8'))
        if state['revision'] == 87:
            raise BatchStopped('inspected_ninth_partner')
        assert len(game.observed) <= len(views) + 2, 'second battle failed to settle from the supplied real map reads'

    monkeypatch.setattr(owner, '_checkpoint', examine_before_next_move)
    with pytest.raises(BatchStopped, match='inspected_ninth_partner'):
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved['pending'] is None and not saved['finished'] and saved['completed'] == {'5': 0}
    close = saved['joined_receipts'][row['pending']['id']]
    assert close['original'] == row['pending']
    proof = close['evidence']
    assert saved['state']['joined_receipt'] == proof and proof['unit_ids'] == [NINTH]
    assert saved['state']['owned_unit_ids'] == proof['owned_unit_ids'] == [*OLD_TEAM, NINTH]
    assert saved['link_reward_receipts'] == row['link_reward_receipts'] and saved['state']['owned_relic_ids'] == [40005]
    assert proof['original_target'] == 4 and proof['origin_frame'] == row['state']['move_target']['map']['frame_sha256']
    after = next(v for v in views if v['map_read_id'] == proof['map_read_id'])
    assert proof['map_frame'] == after['frame'] and proof['observed_current'] == after['map']['current']
    if proof['landing']['method'] == 'encounter_column':
        reads = proof['landing']['arrival_reads']
        assert len(set(reads)) == 2 and reads[-1] == after['map_read_id'] and all(r in game.observed for r in reads)
    assert (proof['gold_before'], proof['gold_after'], proof['unit_count'], proof['relic_count']) == (2760, 3570, 9, 1)
    assert 'move_target' not in saved['state'] and game.profile_reads == 1
    assert game.inputs == ['open_labyrinth', 'continue_labyrinth'] and not game.next_plans


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['selected_dark_sibling', 'selected_lower_lit_sibling', 'actor_on_sibling',
                                  'eight_people', 'different_ninth_partner', 'other_uid'])
def test_second_battle_preserves_the_original_operation_on_a_conflicting_receipt(
        tmp_path, monkeypatch, second_battle, case):
    row, source, views = second_battle
    if case == 'selected_dark_sibling':
        row['state']['move_target']['target'] = 6
    elif case == 'selected_lower_lit_sibling':
        row['state']['move_target']['target'] = 5
    for view in views:
        if case == 'actor_on_sibling':
            graph = view['map']
            sibling = next(n['id'] for n in graph['nodes'] if n['id'] != graph['current'] and n['kind'] == 'normal')
            graph['current'] = view['position']['current'] = sibling
        elif case == 'eight_people':
            view['unit_count'] = view['map']['unit_count'] = 8
        elif case == 'different_ninth_partner':
            view['owned_unit_ids'] = [*OLD_TEAM, 103601]
    game = JoinAfterFirstBattle(monkeypatch, views, uid=UID + 1 if case == 'other_uid' else UID)
    game.home = deepcopy(source['home'])
    with pytest.raises(BatchStopped):
        recover(tmp_path, row, game)
    assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row
    assert game.inputs == ([] if case == 'other_uid' else ['open_labyrinth', 'continue_labyrinth'])
    assert not game.next_plans
