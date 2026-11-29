"""Recover the third-area Boss's recorded rewards from the actual fourth-area map."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth import screen_account
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_direct_event_real_maps import original_map
from test_labyrinth_formation_continuation_owner import TeamPage
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_link_resume import EVIDENCE
from test_labyrinth_relic_area_owner import open_owner


ROOT = EVIDENCE.parent
RECRUITS = [180801, 105701]


class FourthArea(TeamPage):
    def __init__(self, maps):
        super().__init__(maps[0])
        self.maps = maps

    def observe(self):
        view = self.maps[min(len(self.observations), len(self.maps) - 1)]
        self.observations.append(view['map_read_id'])
        return deepcopy(view)


@pytest.fixture
def after_boss():
    checkpoint = ROOT / 'boss-joined-r397/redacted-checkpoint.json'
    evidence = ROOT / 'formation-r382/after-7v-area4.json'
    if not checkpoint.is_file() or not evidence.is_file():
        pytest.skip('private R397 joined checkpoint or its six original fourth-area map reads unavailable')
    raw = checkpoint.read_bytes()
    assert sha256(raw).hexdigest() == '451b97fdc266c7e65527aabec4e56ba5ab3fa0d61f0b3fb4573d601e11cecf4c'
    row = json.loads(raw)
    readbacks = json.loads(evidence.read_bytes())
    views = [original_map(item) for item in readbacks['native_maps']]
    state, pending = row['state'], row['pending']
    assert row['revision'] == 397 and row['binding'] == BINDING
    assert pending['action'] == {'type': 'close_joined', 'unit_ids': RECRUITS}
    assert pending['before']['added_unit_ids'] == RECRUITS
    origin = state['move_target']['map']
    assert (origin['region'], origin['unit_count'], origin['relic_count'], origin['gold']) == (3, 25, 8, 420)
    assert state['move_target']['boss_awards']['relic']['action']['relic_id'] == 35003
    assert set(state['known_unit_ids']) >= set(RECRUITS) and len(state['known_unit_ids']) == 26
    assert state['known_relic_ids'] == [35003] and 'owned_unit_ids' not in state
    assert [v['map_read_id'] for v in views] == [200001174, 200001227, 200001280, 200001333, 200001386, 200001439]
    for v in views:
        assert (v['region'], v['unit_count'], v['relic_count'], v['gold']) == (4, 27, 9, 3110)
        assert v['map']['current'] == 0 and v['map']['survey'].get('start') is None and len(v['choices']) == 2
    return row, views


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['confirmed', 'same_read', 'wrong_area', 'missing_character', 'missing_relic',
                                  'balance_below_source', 'different_recruit', 'missing_win'])
def test_gui_owner_accounts_for_the_old_boss_join_without_leaving_area_four(tmp_path, monkeypatch, after_boss, case):
    row, views = after_boss
    state, pending = row['state'], row['pending']
    if case == 'different_recruit':
        pending['action']['unit_ids'] = [180801, 101101]
    elif case == 'missing_win':
        del state['move_target']['boss_awards']['win']
    for v in views:
        if case == 'same_read':
            v['map_read_id'] = views[0]['map_read_id']
        elif case == 'wrong_area':
            v['region'] = v['position']['region'] = v['map']['region'] = 5
        elif case == 'missing_character':
            v['unit_count'] = v['map']['unit_count'] = 26
        elif case == 'missing_relic':
            v['relic_count'] = v['map']['relic_count'] = 8
        elif case == 'balance_below_source':
            v['gold'] = v['map']['gold'] = 419

    game = FourthArea(views)
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    # Only the in-game menu probe is absent. The actual cold owner, local
    # checkpoint and reward reconciliation run; no profile or inventory opens.
    game.page = 'unknown'
    monkeypatch.setattr(screen_account, '_install', lambda _: None)
    monkeypatch.setattr(screen_account, '_click', lambda *_: pytest.fail('unexpected game navigation'))
    game.restore_after_identity = lambda *_: pytest.fail('left the current fourth-area map')

    def inspect():
        if json.loads(path.read_bytes())['pending'] is None:
            raise BatchStopped('inspected_boss_rewards')
        assert owner.stop.now() < 100

    monkeypatch.setattr(owner, '_checkpoint', inspect)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_bytes())
    assert game.inputs == []
    if case != 'confirmed':
        assert saved == row and str(stopped.value) != 'inspected_boss_rewards'
        return
    assert str(stopped.value) == 'inspected_boss_rewards'
    assert saved['revision'] == 398 and saved['pending'] is None and not saved['finished']
    assert saved['completed'] == row['completed']
    archive = saved['joined_receipts'][pending['id']]
    assert archive['original'] == pending and archive['evidence'] == saved['state']['joined_receipt']
    receipt = archive['evidence']
    assert receipt['operation_id'] == pending['id'] and receipt['unit_ids'] == RECRUITS
    assert (receipt['region'], receipt['unit_count'], receipt['relic_count']) == (4, 27, 9)
    assert (receipt['gold_before'], receipt['gold_after']) == (420, 3110)
    assert receipt['landing']['method'] == 'boss_awards_next_area' and receipt['landing']['relic_id'] == 35003
    assert receipt['landing']['map_reads'] == game.observations == [v['map_read_id'] for v in views[:2]]
    assert receipt['map_read_id'] in game.observations and receipt['map_frame'] in [v['frame'] for v in views]
    final = saved['state']
    assert final['region'] == 4 and final['gold'] == 3110 and 'move_target' not in final
    assert final['known_unit_ids'] == state['known_unit_ids'] and final['known_relic_ids'] == state['known_relic_ids']
    assert 'owned_unit_ids' not in final and 'owned_relic_ids' not in final
