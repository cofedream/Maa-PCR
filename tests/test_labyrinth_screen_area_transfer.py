from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest

from pcr_maa.labyrinth import screen_area_transfer as transfer


def digest(text):
    return sha256(str(text).encode()).hexdigest()


def map_view(region, read, *, start=False):
    frame = digest(read)
    x = 565 if not start else 215
    kind = 'link' if start else 'relic'
    rows = [dict(id=0, box=[x, 262, 149, 166], active=False, kind=None),
            dict(id=1, box=[x + 350, 257, 150, 174], active=True, kind=kind, block_id=177)]
    graph = dict(region=region, total_areas=5, actor_template='labyrista', nodes=rows, current=0,
                 edges=[[0, 1]], frame_sha256=frame, gold=4580, unit_count=10, relic_count=2 if start else 1,
                 survey=dict(frame_sha256=frame, start=0 if start else None, end=None, columns=[[1]],
                             expected_columns=6 if region == 1 else 7, map_layout_version='202611131613'),
                 rails=dict(frame_sha256=frame, pairs=[dict(source=0, target=1, state='connected',
                                                           evidence='bright_ribbon')]))
    return dict(handler='map', scene='map', region=region, total_areas=5, map=graph, frame=frame,
                map_read_id=read, choices=[1], gold=4580, relic_count=graph['relic_count'], unit_count=10)


def case(region=1):
    origin = map_view(region, 50)['map']
    if region == 2:
        origin['terminal_column'] = dict(target=1, start_block_id=141, block_id=177, column=7,
                                         layout_version='202611131613', frame_sha256=origin['frame_sha256'])
    selected = dict(type='select_relic', choice_num=1, relic_id=21001, name='流烈耳饰', remaining=1)
    close = dict(selected, type='close_relic')
    obtained = dict(scene='relic_obtained', handler='encounters', frame=digest(53), quantity=1,
                    added_relic_ids=[21001], relic_id=21001, remaining=1, candidate_actions=[close])
    pending = dict(id='1' * 32, action=close, before=deepcopy(obtained))
    state = dict(run_id='2' * 32, target_guild_id=5, actual_guild_id=5, entry_tickets=43,
                 move_target=dict(map=origin, target=1, kind='relic', encounter=dict(
                     scene='relic_choice', kind='relic', frame=digest(51))),
                 last_action=selected, last_before=dict(scene='relic_choice', handler='encounters',
                     frame=digest(52), remaining=1, candidate_actions=[selected]),
                 last_after=obtained, owned_relic_ids=[40005, 21001])
    home = dict(scene='labyrinth_home', handler='entry', run_active=True, ticket_count=42, frame=digest(54))
    return state, pending, home, map_view(region + 1, 55, start=True), map_view(region + 1, 56, start=True)


@pytest.mark.parametrize('region, kind', [(1, 'clipped_end_scenery'), (2, 'registered_terminal_column')])
def test_selected_relic_recovers_across_automatic_next_area(region, kind):
    state, pending, home, first, second = case(region)
    before = deepcopy(state)
    assert transfer.selected_relic_close(state, pending)
    assert transfer.validate_relic_home(state, pending, home)
    receipt = transfer.relic_area_receipt(state, pending, first, second, same_binding=True, home=home)
    assert receipt['boundary'] == kind
    assert (receipt['from_region'], receipt['to_region']) == (region, region + 1)
    assert receipt['operation_id'] == pending['id'] and receipt['home_tickets'] == 42
    assert receipt['map_reads'] == [55, 56] and receipt['map_anchor']['current'] == 0
    assert state == before


def test_terminal_close_remains_attached_through_secondary_acquisition():
    state, pending, _, first, second = case()
    move = state['move_target']
    move['map']['survey']['end'] = move['target']
    close = transfer.terminal_relic_close(move, pending['action'], pending['before'])
    assert close
    move['terminal_relic_close'] = close
    joined = dict(type='close_joined', unit_ids=[131701])
    state.update(last_action=joined, owned_unit_ids=[*range(1, 11), 131701], last_before=dict(
        scene='joined', handler='encounters', added_unit_ids=[131701], candidate_actions=[joined], frame=digest(57)))
    for view in (first, second):
        view['unit_count'] = view['map']['unit_count'] = 11
    receipt = transfer.automatic_area_receipt(state, first, second, same_binding=True)
    assert receipt['boundary'] == 'visible_end' and receipt['relic'] == close
    assert transfer.automatic_area_receipt(state, first, second, same_binding=False) is None
    for field in ('gold', 'relic_count', 'unit_count'):
        for view in (first, second):
            view[field] += 1
            view['map'][field] += 1
        assert transfer.automatic_area_receipt(state, first, second, same_binding=True) is None
        for view in (first, second):
            view[field] -= 1
            view['map'][field] -= 1
    move['terminal_relic_close']['source_frame'] = digest('another tile')
    assert transfer.automatic_area_receipt(state, first, second, same_binding=True) is None


@pytest.mark.parametrize('change', [
    lambda s, p, h, first, v: s.update(external_run=True),
    lambda s, p, h, first, v: s.update(target_guild_id=3),
    lambda s, p, h, first, v: h.update(run_active=False),
    lambda s, p, h, first, v: h.update(ticket_count=41),
    lambda s, p, h, first, v: s.update(opening_grant_receipt={'guild_id': 5, 'home_tickets': 41}),
    lambda s, p, h, first, v: p['before'].update(quantity=2),
    lambda s, p, h, first, v: p['action'].update(name='别的遗物'),
    lambda s, p, h, first, v: s['last_after'].update(added_relic_ids=[32004]),
    lambda s, p, h, first, v: s['move_target']['encounter'].update(scene='unit_choice'),
    lambda s, p, h, first, v: s['move_target']['map']['survey'].update(expected_columns=7),
    lambda s, p, h, first, v: s['move_target']['map']['survey'].update(columns=[]),
    lambda s, p, h, first, v: s['move_target']['map']['nodes'][1]['box'].__setitem__(1, 150),
    lambda s, p, h, first, v: s['move_target']['map']['nodes'][1]['box'].__setitem__(0, 750),
    lambda s, p, h, first, v: s['move_target']['map']['rails']['pairs'][0].update(evidence='ambiguous_corridor'),
    lambda s, p, h, first, v: first.update(map_read_id=v['map_read_id']),
    lambda s, p, h, first, v: v['map']['survey'].update(start=1),
    lambda s, p, h, first, v: v['map'].update(actor_template='other'),
    lambda s, p, h, first, v: v['map'].update(rails={}),
    lambda s, p, h, first, v: v['map']['nodes'][1].update(kind='shop'),
    lambda s, p, h, first, v: v['map'].update(region=3),
    lambda s, p, h, first, v: v.update(frame=digest('stale')),
    lambda s, p, h, first, v: v.update(gold=None),
    lambda s, p, h, first, v: s.update(owned_relic_ids=[40005]),
    lambda s, p, h, first, v: s['move_target']['map'].update(unit_count=9),
    lambda s, p, h, first, v: s['move_target']['map'].update(gold=4500),
])
def test_changed_account_reward_destination_or_incomplete_reads_stop(change):
    state, pending, home, first, seen = case()
    change(state, pending, home, first, seen)
    assert transfer.relic_area_receipt(state, pending, first, seen, same_binding=True, home=home) is None


def test_region_two_rejects_wrong_column_or_wrong_frame_of_registered_path():
    state, pending, home, first, seen = case(2)
    witness = state['move_target']['map']['terminal_column']
    original = witness.copy()
    for change in (dict(target=0), dict(start_block_id=177), dict(block_id=182),
                   dict(column=5), dict(layout_version='wrong'), dict(frame_sha256=digest(1))):
        witness.update(change)
        assert transfer.relic_area_receipt(state, pending, first, seen, same_binding=True, home=home) is None
        witness.update(original)


def test_region_two_walked_columns_bind_the_terminal_relic_to_its_original_run():
    state, pending, home, first, second = case(2)
    move = state['move_target']
    graph = move['map']
    del graph['terminal_column']
    graph['route_column'] = dict(run_id=state['run_id'], region=2, column=6,
                                 start_frame=digest('area-two-start'), frame=graph['frame_sha256'])

    def read():
        return transfer.relic_area_receipt(state, pending, first, second, same_binding=True, home=home)

    assert read()['boundary'] == 'verified_route_column'
    assert not transfer.relic_area_receipt(state, pending, first, first, same_binding=True, home=home)
    for key, value in [('run_id', '3' * 32), ('frame', digest('other')), ('column', 5)]:
        original = graph['route_column'][key]
        graph['route_column'][key] = value
        assert read() is None
        graph['route_column'][key] = original
    graph['survey']['end'] = 0
    assert read() is None
    graph['survey']['end'] = None
    graph['terminal_column'] = {'target': 0}
    assert read() is None


def test_middle_relic_can_reenter_existing_game_but_cannot_settle_on_another_area():
    state, pending, home, first, seen = case()
    state['move_target']['map']['survey']['columns'] = []
    assert transfer.selected_relic_close(state, pending)
    assert transfer.validate_relic_home(state, pending, home)
    assert transfer.terminal_relic_close(state['move_target'], pending['action'], pending['before']) is None
    assert transfer.relic_area_receipt(state, pending, first, seen, same_binding=True, home=home) is None


def test_partial_old_inventory_does_not_block_an_independently_confirmed_new_relic():
    state, pending, home, first, seen = case(2)
    del state['owned_relic_ids']
    state['known_relic_ids'] = [pending['action']['relic_id']]
    original = deepcopy(state)
    receipt = transfer.relic_area_receipt(state, pending, first, seen, same_binding=True, home=home)
    assert receipt['relic']['relic_id'] == pending['action']['relic_id'] and receipt['relic_count'] == 2
    assert 'owned_relic_ids' not in receipt and state == original
    for bad_full_inventory in (None, [40005], [40005, 24004], [True, 21001]):
        assert transfer.relic_area_receipt(dict(state, owned_relic_ids=bad_full_inventory),
                                           pending, first, seen, same_binding=True, home=home) is None
    for view in (first, seen):
        view['relic_count'] = view['map']['relic_count'] = 1
    assert transfer.relic_area_receipt(state, pending, first, seen, same_binding=True, home=home) is None


@pytest.mark.parametrize('region,kind,top,columns', [(3, 'boss', 366, 7), (4, 'shop', 257, 8)])
def test_later_terminal_scenery_and_verified_successor(region, kind, top, columns):
    state, _, _, _, _ = case()
    move = state['move_target']
    graph = move['map']
    graph['region'] = region
    graph['nodes'][1].update(kind=kind, box=[915, top, 150, 128])
    graph['survey']['expected_columns'] = columns
    move['kind'] = kind
    assert transfer.visible_terminal_target(move, region, kind)
    assert transfer.terminal_move(move) is None
    graph['survey']['columns'] = []
    assert not transfer.visible_terminal_target(move, region, kind)
    graph['survey']['end'] = 1
    assert transfer.visible_terminal_target(move, region, kind)
    assert not transfer.visible_terminal_target(move, region - 1, kind)
    first, second = [map_view(region + 1, n, start=True) for n in (70, 71)]
    receipt = transfer.next_start_receipt(graph, first, second)
    assert receipt['map_anchor']['region'] == region + 1 and receipt['map_reads'] == [70, 71]
    graph['total_areas'] = region
    assert transfer.next_start_receipt(graph, first, second) is None


def test_original_bound_close_relic_if_supplied():
    path = os.environ.get('PCR_TEST_AREA_TRANSFER_R112')
    if not path:
        pytest.skip('requires the private original R112 checkpoint')
    row = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    proof = transfer.selected_relic_close(row['state'], row['pending'])
    assert proof['relic_id'] == 21001 and proof['operation_id'] == row['pending']['id']
    assert transfer.terminal_move(row['state']['move_target']) == 'clipped_end_scenery'


def test_original_r112_with_independent_saved_images_reads_if_supplied():
    checkpoint, evidence = (os.environ.get(key) for key in ('PCR_TEST_AREA_TRANSFER_R112', 'PCR_TEST_AREA_MAPS_R112'))
    if not checkpoint or not evidence:
        pytest.skip('requires the original R112 checkpoint, home readback and three labelled SavedImages maps')
    state = json.loads(Path(checkpoint).read_text(encoding='utf-8-sig'))
    directory = Path(evidence)
    maps = json.loads((directory/'centered-maps.json').read_text(encoding='utf-8-sig'))['maps']
    home = json.loads((directory/'sources.json').read_text(encoding='utf-8-sig'))['home']
    for first, second in zip(maps, maps[1:]):
        receipt = transfer.relic_area_receipt(state['state'], state['pending'], first, second,
                                              same_binding=True, home=home)
        assert receipt['map_reads'] == [first['map_read_id'], second['map_read_id']]
        assert [receipt[k] for k in ('to_region', 'gold', 'unit_count', 'relic_count')] == [2, 4580, 10, 2]
