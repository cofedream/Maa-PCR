import pytest

from copy import deepcopy

from pcr_maa.labyrinth.screen_map_registration import landed, landed_after_encounter, landed_via_source_recovery, same_position


def view(current, dx=0, dy=0, region=2, indices=(0, 1, 2, 3)):
    platforms = ((180, 250, 'start'), (515, 170, 'event'), (515, 370, None), (865, 250, 'normal'))
    return dict(region=region, current=indices[current], nodes=[
        dict(id=key, box=[x + dx, y + dy, 110, 72], kind=kind)
        for key, (x, y, kind) in zip(indices, platforms)])


def test_move_registers_visible_geometry_not_frame_indices():
    before = view(0)
    after = view(1, -95, 3, indices=(2, 0, 3, 1))
    assert landed(before, after, 1)
    assert not landed(before, after, 2)
    assert not same_position(before, after)
    assert same_position(before, view(0, -95, 3, indices=(3, 2, 1, 0)))


def test_edge_omission_at_scrolled_view_boundary():
    before = view(2)
    after = view(3, -246)
    after['nodes'].pop(0)
    assert landed(before, after, 3)
    assert not same_position(before, after)


def test_vacated_unknown_tile_may_lose_its_only_identifiable_artwork():
    before, after = view(0), view(1)
    before['nodes'][0]['kind'] = None
    after['nodes'].pop(0)
    after['nodes'][0]['kind'] = None
    assert landed(before, after, 1)
    assert not landed(before, after, 2)


def test_short_icon_crop_replaced_by_occupied_platform():
    before, after = view(0), view(1)
    before['nodes'][1].update(box=[515, 170, 144, 131], kind='normal')
    after['nodes'][1].update(box=[514, 175, 149, 166], kind=None)
    assert landed(before, after, 1)


def test_partially_overlaid_outer_platforms_do_not_invalidate_registered_central_nodes():
    before, after = view(0), view(1)
    for frame in (before, after):
        frame['nodes'].extend([dict(id=5, box=[515, 52, 110, 129], kind='ex'),
                               dict(id=6, box=[515, 496, 110, 145], kind='normal')])
    assert landed(before, after, 1)


@pytest.mark.parametrize('fault', ['region', 'kind', 'missing_interior', 'shape', 'duplicate', 'same_node'])
def test_stop_on_inconsistent_or_incomplete_observation(fault):
    before, after = view(0), view(1)
    if fault == 'region':
        after['region'] = 1
    if fault == 'kind':
        after['nodes'][3]['kind'] = 'boss'
    if fault == 'missing_interior':
        after['nodes'].pop(3)
    if fault == 'shape':
        after['nodes'][2]['box'][1] += 70
    if fault == 'duplicate':
        after['nodes'][3]['id'] = 1
    if fault == 'same_node':
        after['current'] = 0
    assert not landed(before, after, 1)


def test_repetitive_lane_is_not_a_location_fingerprint():
    row = dict(region=1, current=2, nodes=[
        dict(id=i, box=[5 + 320 * i, 250, 110, 72], kind='normal') for i in range(4)])
    assert not same_position(row, row)


@pytest.mark.parametrize('unread', [None, 0, '', 'UNKNOWN'])
def test_unknown_categories_do_not_count_as_an_independent_landmark(unread):
    state = view(0)
    for node in state['nodes']:
        node['kind'] = unread
    assert not same_position(state, state)


def test_two_plausible_repeated_viewports_do_not_pick_expected_answer():
    # Deliberately sparse coverage near the viewport's sides. Both repeated
    # groups exhibit the same fork and labels, but refer to different tiles.
    nodes = [dict(id=i, box=[x, y, 90, 60], kind=kind) for i, (x, y, kind) in enumerate((
        (5, 250, 'normal'), (175, 160, 'shop'), (175, 360, 'normal'),
        (355, 250, 'normal'), (525, 160, 'shop'), (525, 360, 'normal'),
        (705, 250, 'normal'), (875, 160, 'shop'), (875, 360, 'normal'),
        (1055, 250, 'normal'), (1225, 160, 'shop')))]
    # Crop off the last partially visible platform for both observations.
    state = dict(region=2, nodes=nodes[:-1], current=4)
    assert not same_position(state, state)


def _audited_start_views():
    def node(i, x, y, kind, active=False):
        return dict(id=i, box=[x, y, 149, 166], kind=kind, active=active, block_id=10001+i)
    def fork(digest, rows, start):
        pairs = [dict(source=0, target=i, state='connected', evidence='bright_ribbon') for i in (1, 2)]
        return dict(region=1, current=0, frame_sha256=digest*64, actor_template='saren',
                    nodes=rows, edges=[[0,1],[0,2]], rails=dict(frame_sha256=digest*64, pairs=pairs),
                    survey=dict(frame_sha256=digest*64, start=start))
    rich = fork('a', [node(0,215,262,None), node(1,565,158,'normal',True),
                node(2,565,358,'normal',True), node(3,915,88,'event'),
                node(4,915,254,'link'), node(5,915,438,'event')], None)
    origin = fork('b', [node(0,565,262,None), node(1,915,158,'normal',True),
                        node(2,915,358,'normal',True)], 0)
    after = dict(region=1, current=6, frame_sha256='f'*64, nodes=[
        node(6,215,162,None), node(7,215,361,'normal'), node(8,565,88,'event',True),
        node(9,565,254,'link'), node(10,565,438,'event'), node(11,915,88,'normal')])
    move = dict(map=origin, target=1, kind='normal')
    previous = dict(id='8'*32, action=dict(type='move', target=1, kind='normal'),
                    before=dict(handler='map', scene='map', region=1, frame='a'*64, map=rich, choices=[1,2]))
    readings = [dict(registration='start_pillars_actor_fork', frame=letter*64, map_read_id=rid,
                start=0, current=0, target=1, branches=[1,2], actor_template='saren',
                source_box=[565,262,149,166], target_box=[915,158,149,166],
                source_block_id=10001, target_block_id=10002) for letter, rid in (('c',55),('d',59))]
    proof = dict(operation_id=previous['id'], resolution='move_source_reobserved', region=1,
                 original_target=1, original_source=0, original_branches=[1,2],
                 source_frame='a'*64, readings=readings)
    return move, after, dict(original=previous, evidence=deepcopy(proof)), proof


def test_use_the_audited_wider_view_of_the_original_target():
    move, after, recovery, receipt = _audited_start_views()
    assert not landed(move['map'], after, move['target'])
    assert landed_via_source_recovery(move, after, recovery, receipt)


@pytest.mark.parametrize('fault', ['other_branch', 'different_action', 'different_entry',
    'unrelated_receipt', 'wrong_tile', 'repeated_frame', 'same_native_read', 'wrong_source',
    'covered_start', 'unread_rails', 'read_geometry', 'read_branch', 'unrelated_area'])
def test_recovery_cannot_substitute_a_different_move_or_reuse_unbound_evidence(fault):
    move, after, recovery, receipt = _audited_start_views()
    if fault == 'other_branch':
        move['target'] = 2
    elif fault == 'different_action':
        recovery['original']['action']['type'] = 'confirm_move'
    elif fault == 'different_entry':
        recovery['original']['id'] = '7'*32
    elif fault == 'unrelated_receipt':
        recovery['evidence']['source_frame'] = 'e'*64
    elif fault == 'wrong_tile':
        after['current'] = 7
    elif fault == 'repeated_frame':
        receipt['readings'][1]['frame'] = receipt['readings'][0]['frame']
    elif fault == 'same_native_read':
        receipt['readings'][1]['map_read_id'] = receipt['readings'][0]['map_read_id']
    elif fault == 'wrong_source':
        receipt['original_source'] = 2
    elif fault == 'covered_start':
        move['map']['survey']['start'] = None
    elif fault == 'unread_rails':
        move['map']['rails']['pairs'][0]['state'] = 'unknown'
    elif fault == 'read_geometry':
        receipt['readings'][1]['target_box'][1] += 200
    elif fault == 'read_branch':
        receipt['readings'][1]['target'] = 2
    elif fault == 'unrelated_area':
        after['region'] += 1
    if fault != 'unrelated_receipt':
        recovery['evidence'] = deepcopy(receipt)
    assert not landed_via_source_recovery(move, after, recovery, receipt)


def _encounter(actor='labyrista', lower=False):
    move, after, _, _ = _audited_start_views()
    before = move['map']
    before['actor_template'] = after['actor_template'] = actor
    before['survey']['columns'] = [[1,2]]
    after['survey'] = dict(frame_sha256=after['frame_sha256'], columns=[[6,7],[8,9,10]], start=None)
    current = after['current']
    if lower:
        move['target'] = 2
        current = after['current'] = 7
        after['nodes'][0]['kind'] = 'normal'
        after['nodes'][1]['kind'] = None
    children = [8,9,10] if actor == 'labyrista' else [8]
    for row in after['nodes']:
        row['active'] = row['id'] in children
    after['edges'] = [[current, i] for i in children]
    after['rails'] = dict(frame_sha256=after['frame_sha256'], pairs=[
        dict(source=current, target=i, state='connected', evidence='bright_ribbon') for i in children])
    return move, after


@pytest.mark.parametrize('actor', ['saren', 'labyrista'])
@pytest.mark.parametrize('lower', [False, True])
def test_one_verified_encounter_can_locate_either_branch_after_horizontal_scroll(actor, lower):
    move, after = _encounter(actor, lower)
    proof = landed_after_encounter(move, after)
    assert proof['current'] == after['current'] and proof['target'] == move['target']
    assert proof['dx'] == -700
    assert proof['siblings'] == [dict(before=1 if lower else 2, after=6 if lower else 7, kind='normal')]
    assert not landed(move['map'], after, move['target'])


@pytest.mark.parametrize('fault', ['unselected_branch', 'changed_leader', 'wrong_region', 'wrong_encounter',
    'source_not_lit', 'sibling_still_lit', 'sibling_gone', 'sibling_changed_kind', 'outgoing_missing',
    'wrong_y', 'sibling_moves_independently', 'partial_origin', 'partial_arrival', 'uncertified_source',
    'wrong_source_row', 'no_outgoing_rail', 'different_region_layout'])
def test_partial_fork_or_contradictory_encounter_evidence_never_settles(fault):
    move, after = _encounter()
    origin = move['map']
    if fault == 'unselected_branch':
        move['target'] = 2
    elif fault == 'changed_leader':
        after['actor_template'] = 'other'
    elif fault == 'wrong_region':
        after['region'] = 2
    elif fault == 'wrong_encounter':
        move['kind'] = 'ex'
    elif fault == 'source_not_lit':
        origin['rails']['pairs'][1]['evidence'] = 'grey_ribbon'
    elif fault == 'sibling_still_lit':
        after['nodes'][1]['active'] = True
    elif fault == 'sibling_gone':
        del after['nodes'][1]
    elif fault == 'sibling_changed_kind':
        after['nodes'][1]['kind'] = 'event'
    elif fault == 'outgoing_missing':
        after['edges'] = []
    elif fault == 'wrong_y':
        for n in after['nodes']:
            n['box'][1] += 29
    elif fault == 'sibling_moves_independently':
        after['nodes'][1]['box'][0] += 15
    elif fault == 'partial_origin':
        origin['survey']['columns'] = [[move['target']]]
    elif fault == 'partial_arrival':
        after['survey']['columns'] = [[after['current']]]
    elif fault == 'uncertified_source':
        origin['survey']['frame_sha256'] = '0'*64
    elif fault == 'wrong_source_row':
        origin['nodes'][0]['box'][1] += 84
    elif fault == 'no_outgoing_rail':
        after['rails']['pairs'][0]['state'] = 'unknown'
    elif fault == 'different_region_layout':
        after['nodes'].append(dict(id=99, box=[215,450,149,166], kind='link', active=False))
    assert landed_after_encounter(move, after) is None


def test_an_observed_nonstart_fork_keeps_the_selected_event_and_its_link_sibling():
    move, after = _encounter('saren')
    origin = move['map']
    origin['survey']['start'] = None
    move['kind'] = origin['nodes'][1]['kind'] = 'event'
    origin['nodes'][2]['kind'] = after['nodes'][1]['kind'] = 'link'
    assert landed_after_encounter(move, after)['siblings'] == [dict(before=2, after=7, kind='link')]


def test_two_geometrically_plausible_columns_cannot_prove_the_branch():
    move, after = _encounter('saren')
    origin = move['map']
    for row in origin['nodes']:
        row['box'][0] -= 530
    origin['nodes'].append(dict(id=21, box=[735,88,149,166], kind='event', active=False))
    after['nodes'] = [dict(row, box=list(row['box'])) for row in after['nodes'][:3]]
    for row in after['nodes']:
        row['box'][0] -= 130
    for i, y in ((12,162), (13,361)):
        after['nodes'].append(dict(id=i, box=[1120,y,149,166], kind='normal', active=False))
    after['survey']['columns'] = [[6,7],[8],[12,13]]
    assert landed_after_encounter(move, after) is None
