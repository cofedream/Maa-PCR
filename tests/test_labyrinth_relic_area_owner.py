"""An obtained terminal relic can be settled from two fresh maps at the next area's gate."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth import screen_account, screen_run
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_joined_resume import owner_with_replay
from test_labyrinth_link_resume import EVIDENCE, LinkReplay


DUMP = EVIDENCE.parent / 'relic-area-r112'


@pytest.fixture
def area_images():
    if not all((DUMP / name).is_file() for name in ('redacted-checkpoint.json', 'centered-maps.json', 'sources.json')):
        pytest.skip('private R112 close and three screen-port observations of the second area are unavailable')
    source = json.loads((DUMP / 'sources.json').read_text(encoding='utf-8'))
    data = (DUMP / 'redacted-checkpoint.json').read_bytes()
    assert sha256(data).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(data)
    assert row['revision'] == 112 and row['binding'] == BINDING
    action = row['pending']['action']
    assert action == dict(type='close_relic', choice_num=1, relic_id=21001, name='流烈耳饰', remaining=1)
    assert row['state']['last_action'] == dict(action, type='select_relic')
    assert row['state']['last_after']['added_relic_ids'] == [21001] and row['state']['owned_relic_ids'] == [40005, 21001]
    result = json.loads((DUMP / 'centered-maps.json').read_text(encoding='utf-8'))
    assert result['producer'] == 'ScreenGamePort/SavedImages'
    views = result['maps']
    assert len(views) == 3 and len({s['map_read_id'] for s in views}) == 3
    assert [s['frame'] for s in views] == [photo['raw_sha256'] for photo in result['captures']]
    for view in views:
        assert view['map']['current'] == view['map']['survey']['start']
        assert (view['region'], view['unit_count'], view['relic_count'], view['gold']) == (2, 10, 2, 4580)
    return row, source, views


def open_owner(tmp_path, monkeypatch, row, game):
    owner, area, path = owner_with_replay(tmp_path, monkeypatch, row, game, row['settings'])
    now = [0.0]
    def pause(dt):
        now[0] += dt
    owner.stop.now = lambda: now[0]
    monkeypatch.setattr(screen_account, 'sleep', pause)
    monkeypatch.setattr(screen_account, 'monotonic', owner.stop.now)
    monkeypatch.setattr(screen_account, '_page', lambda _: game.page)
    batch = screen_run.run_screen_batch
    def with_clock(*args, **kwargs):
        return batch(*args, **dict(kwargs, sleep=pause))
    monkeypatch.setattr(screen_run, 'run_screen_batch', with_clock)
    def inspect():
        saved = json.loads(path.read_text(encoding='utf-8'))
        if saved['revision'] == 113 and saved['pending'] is None:
            raise BatchStopped('inspected_relic_transfer')
        assert now[0] < 100
    monkeypatch.setattr(owner, '_checkpoint', inspect)
    return owner, area, path


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['confirmed', 'wrong_region', 'wrong_source', 'same_read', 'wrong_relic',
                                  'different_gold', 'wrong_account', 'wrong_tickets'])
def test_original_gui_relic_close_recovers_from_the_next_areas_start(tmp_path, monkeypatch, area_images, case):
    row, source, views = area_images
    if case == 'wrong_source':
        move = row['state']['move_target']
        move['target'] = move['map']['current']
    if case == 'wrong_relic':
        row['state']['owned_relic_ids'] = [40005, 21002]
    for view in views:
        if case == 'wrong_region':
            view['region'] = view['map']['region'] = view['position']['region'] = 3
        elif case == 'same_read':
            view['map_read_id'] = views[0]['map_read_id']
        elif case == 'different_gold':
            view['gold'] = view['map']['gold'] = 4579
    game = LinkReplay(monkeypatch, views, start='map', uid=UID + (case == 'wrong_account'))
    game.home = deepcopy(source['home'])
    assert game.home['scene'] == 'labyrinth_home' and game.home['ticket_count'] == 42 and game.home['run_active']
    if case == 'wrong_tickets':
        game.home['tickets'] = game.home['ticket_count'] = 41
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert not game.close_count and set(game.inputs) <= {'open_labyrinth', 'continue_labyrinth'}
    if case != 'confirmed':
        assert saved == row and 'inspected_relic_transfer' not in str(stopped.value)
        return
    assert str(stopped.value) == 'inspected_relic_transfer'
    proof = saved['state']['area_transfer_receipt']
    assert proof['operation_id'] == row['pending']['id'] and proof['relic']['relic_id'] == 21001
    assert proof['from_region'] == 1 and proof['to_region'] == 2 and proof['registration'] == 'automatic_area_start'
    assert proof['map_reads'] == [s['map_read_id'] for s in views[-2:]]
    assert proof['frames'] == [s['frame'] for s in views[-2:]]
    assert (proof['home_tickets'], proof['gold'], proof['relic_count'], proof['unit_count']) == (42, 4580, 2, 10)
    assert proof['home_frame'] == game.home['frame'] and proof['relic']['obtained_frame'] == row['pending']['before']['frame']
    assert saved['state']['owned_relic_ids'] == [40005, 21001] and 'move_target' not in saved['state']
    assert saved['state']['owned_unit_ids'] == row['state']['owned_unit_ids'] and saved['completed'] == row['completed']
    assert not saved['finished'] and game.inputs == ['open_labyrinth', 'continue_labyrinth'] and game.profile_reads == 1
