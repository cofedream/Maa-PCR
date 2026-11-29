"""A partially obscured start belongs only to the pending relic that led there."""
from copy import deepcopy
import json
import os
from pathlib import Path

import pytest

from pcr_maa.labyrinth import screen_area_transfer as transfer
from test_labyrinth_screen_area_transfer import case


def gate(view, *, occluded):
    graph = view['map']
    fork = [dict(id=1, kind='normal', box=[565, 162, 149, 166], active=True),
            dict(id=2, kind='relic', box=[565, 362, 149, 166], active=True)]
    graph['nodes'] = [graph['nodes'][0], *fork]
    graph['edges'] = [[0, 1], [0, 2]]
    view['choices'] = [1, 2]
    graph['rails']['pairs'] = [
        dict(source=0, target=i, state='connected', evidence='bright_ribbon') for i in (1, 2)]
    if occluded:
        graph['survey']['start'] = None
        graph['entry_gate'] = dict(kind='occluded_entry_pillars', region=view['region'], current=0,
                                   actor_template=graph['actor_template'], frame_sha256=view['frame'], targets=[1, 2])
    return view


def receipt(state, pending, home, first, second, *, bound=True):
    return transfer.relic_area_receipt(state, pending, first, second, same_binding=bound, home=home)


@pytest.mark.parametrize('region', [1, 2])
@pytest.mark.parametrize('first_weak,second_weak', [(True, True), (True, False), (False, True)])
def test_only_the_original_relic_may_use_partly_hidden_successor(region, first_weak, second_weak):
    state, pending, home, first, second = case(region)
    gate(first, occluded=first_weak)
    gate(second, occluded=second_weak)
    original = deepcopy((state, pending, first, second))
    result = receipt(state, pending, home, first, second)
    assert result and result['operation_id'] == pending['id']
    assert result['map_anchor']['region'] == region + 1 and result['map_reads'] == [55, 56]
    assert result['start_evidence'] == [
        'occluded_entry_pillars' if weak else 'visible_start' for weak in (first_weak, second_weak)]
    assert (state, pending, first, second) == original
    origin = state['move_target']['map']
    assert transfer.next_start_receipt(origin, first, second) is None
    settled = dict(state, last_action=pending['action'], last_before=pending['before'])
    assert transfer.automatic_area_receipt(settled, first, second, same_binding=True) is None


def duplicate_pixels(_, first, second):
    digest = first['frame']
    second['frame'] = digest
    for source in (second['map'], second['map']['rails'], second['map']['survey'], second['map']['entry_gate']):
        source['frame_sha256'] = digest


def replace_relic_target(state, first, second):
    graph = state['move_target']['map']
    graph['survey'].update(end=None, columns=[])
    graph.pop('terminal_column', None)


@pytest.mark.parametrize('alter', [
    lambda s, a, b: b['map'].pop('entry_gate'),
    lambda s, a, b: b['map']['entry_gate'].update(kind='gate'),
    lambda s, a, b: b['map']['entry_gate'].update(current=1),
    lambda s, a, b: b['map']['entry_gate'].update(region=2),
    lambda s, a, b: b['map']['entry_gate'].update(actor_template='saren'),
    lambda s, a, b: b['map']['entry_gate'].update(frame_sha256=a['frame']),
    lambda s, a, b: b['map']['entry_gate'].update(targets=[1]),
    lambda s, a, b: b['map']['entry_gate'].update(targets=[1, 1]),
    lambda s, a, b: b['map']['survey'].update(frame_sha256=a['frame']),
    lambda s, a, b: b['map']['rails']['pairs'][1].update(evidence='grey_ribbon'),
    lambda s, a, b: b['map']['nodes'][1].update(kind='shop'),
    lambda s, a, b: b['map'].update(actor_template='saren'),
    lambda s, a, b: b.update(map_read_id=a['map_read_id']),
    duplicate_pixels,
    lambda s, a, b: s.update(external_run=True),
    lambda s, a, b: s['last_action'].update(relic_id=31001),
    lambda s, a, b: s['last_after'].update(quantity=2),
    lambda s, a, b: s.update(owned_relic_ids=[40005]),
    replace_relic_target,
])
def test_independent_gate_receipts_source_and_guards_all_matter(alter):
    state, pending, home, first, second = case(2)
    gate(first, occluded=True)
    gate(second, occluded=True)
    assert receipt(state, pending, home, first, second, bound=False) is None
    alter(state, first, second)
    assert receipt(state, pending, home, first, second) is None


@pytest.mark.parametrize('field,amount', [('gold', 1), ('unit_count', 1), ('relic_count', -1)])
def test_two_agreeing_new_maps_must_still_match_old_hud(field, amount):
    state, pending, home, first, second = case(2)
    for view in (first, second):
        gate(view, occluded=True)
        view[field] += amount
        view['map'][field] = view[field]
    assert receipt(state, pending, home, first, second) is None


@pytest.mark.parametrize('region,kind', [(3, 'boss'), (4, 'shop')])
def test_playable_map_after_boss_or_shop_cannot_settle_a_relic_transaction(region, kind):
    state, pending, home, first, second = case(2)
    origin = state['move_target']['map']
    origin.update(region=region)
    state['move_target'].update(kind=kind)
    origin['nodes'][1].update(kind=kind)
    origin['survey']['end'] = 1
    for view in (first, second):
        view['map']['region'] = view['region'] = region + 1
        gate(view, occluded=True)
    assert receipt(state, pending, home, first, second) is None
    for view in (first, second):
        del view['map']['entry_gate']
    landing = transfer.next_start_receipt(origin, first, second)
    assert landing and landing['to_region'] == region + 1
    assert receipt(state, pending, home, first, second) is None


def test_four_original_frames_and_frozen_operations_if_supplied():
    storage = os.environ.get('PCR_TEST_RELIC_GATE_RECEIPTS')
    if not storage:
        pytest.skip('requires two private original operations and labelled ScreenGamePort SavedImages observations')
    storage = Path(storage)

    def load(path):
        return json.loads(path.read_text(encoding='utf-8-sig'))

    examples = load(storage/'relic-area-r198/context-gate-maps.json')
    assert len(examples['maps']) == 4
    r112, r198_first, r198_second, old_map = examples['maps']
    assert all(view['map']['survey']['start'] is None for view in examples['maps'])
    assert 'entry_gate' not in old_map['map']
    for revision, weak in ((112, r112), (198, r198_first)):
        folder = storage/f'relic-area-r{revision}'
        original = load(folder/'redacted-checkpoint.json')
        state, pending = original['state'], original['pending']
        home = load(folder/'sources.json')['home']
        strong_reads = load(folder/'centered-maps.json')['maps']
        strong = next(view for view in strong_reads if view['map']['survey']['start'] == view['map']['current']
                      and view['map_read_id'] != weak['map_read_id'] and view['frame'] != weak['frame'])
        for first, second in ((strong, weak), (weak, strong)):
            result = receipt(state, pending, home, first, second)
            assert result and result['operation_id'] == pending['id']
            assert result['map_reads'] == [first['map_read_id'], second['map_read_id']]
            assert result['relic']['relic_id'] == pending['action']['relic_id']
            assert result['start_evidence'] == ['visible_start' if v is strong else 'occluded_entry_pillars'
                                                for v in (first, second)]
        if revision == 198:
            both = receipt(state, pending, home, weak, r198_second)
            assert both and [both[k] for k in ('to_region', 'gold', 'unit_count', 'relic_count')] == [3, 6380, 17, 4]
            assert both['start_evidence'] == ['occluded_entry_pillars'] * 2
            assert receipt(state, pending, home, weak, old_map) is None
