from hashlib import sha256
import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from pcr_maa.labyrinth.screen_map_entry_gate import read_entry_gate
from pcr_maa.labyrinth.screen_map_survey import _art


def _weak_entrance():
    # Compose an occluded gate from an independent real capture. The map and rail
    # receipts below are fixtures; the private-frame cases exercise both producers.
    path = Path(__file__).parent/'data/labyrinth-area3-start-gate-20261128.png'
    crops = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    image = np.zeros((720, 1280, 3), np.uint8)
    image[282:436, 211:372] = crops[:, 161:322]
    for side, top in (('upper', 205), ('lower', 555)):
        image[top:top+30, 242:338] = _art('map_entry_gate/area3_start_'+side+'.png')
    graph = dict(region=3, current=0, actor_template='labyrista', edges=[[0, 1], [0, 2]],
                 nodes=[dict(id=0, kind=None, box=[215, 262, 149, 166], active=False),
                        dict(id=1, kind='normal', box=[565, 162, 149, 166], active=True),
                        dict(id=2, kind='normal', box=[565, 362, 149, 166], active=True)],
                 survey=dict(start=None), rails=dict(pairs=[
                     dict(source=0, target=i, evidence='bright_ribbon', state='connected') for i in (1, 2)]))
    return image, graph


def _bind(image, graph):
    digest = sha256(image.tobytes()).hexdigest()
    for receipt in (graph, graph['rails'], graph['survey']):
        receipt['frame_sha256'] = digest


@pytest.mark.private_replay
def test_occluded_entrance_preserves_frame_local_actor_and_targets():
    image, graph = _weak_entrance()
    _bind(image, graph)
    assert read_entry_gate(image, graph) == dict(kind='occluded_entry_pillars', region=3,
            current=0, actor_template='labyrista', frame_sha256=graph['frame_sha256'], targets=[1, 2])
    assert graph['survey']['start'] is None


@pytest.mark.private_replay
@pytest.mark.parametrize('roi', [(242, 205, 96, 30), (242, 555, 96, 30),
                                 (318, 280, 35, 65), (211, 337, 14, 40), (222, 394, 111, 28)])
def test_both_backgrounds_both_pillars_and_the_deck_are_required(roi):
    image, graph = _weak_entrance()
    x, y, w, h = roi
    image[y:y+h, x:x+w] = 0
    _bind(image, graph)
    assert read_entry_gate(image, graph) is None


@pytest.mark.private_replay
def test_bad_region_ambiguous_actor_and_unproven_fork_get_no_receipt():
    image, graph = _weak_entrance()
    _bind(image, graph)
    assert read_entry_gate(image, dict(graph, region=2)) is None
    assert read_entry_gate(image, dict(graph, region=4)) is None
    assert read_entry_gate(image, dict(graph, actor_template=None)) is None
    assert read_entry_gate(image, dict(graph, edges=[[0, 1]])) is None
    assert read_entry_gate(image, dict(graph, survey=dict(graph['survey'], start=0))) is None
    assert read_entry_gate(image, dict(graph, rails=dict(graph['rails'], frame_sha256='0'*64))) is None
    graph['rails']['pairs'][0]['evidence'] = 'grey_ribbon'
    assert read_entry_gate(image, graph) is None


@pytest.mark.parametrize('area,source,expected', [
    (2, 'guild5-first-relic-after-close-actual.png', True),
    (3, 'guild5-r199-zone3-natural-start-phase02.png', True),
    (3, 'guild5-r198-zone3-centered-ref-00.png', True),
    (3, 'guild5-r195-selected-last-relic-original.png', False),
    (3, 'labyrinth-boss-active-20261104.png', False),
])
def test_region_transition_pixel_replay(area, source, expected):
    from pcr_maa.labyrinth.screen_map_anchor import ScreenMapAnchor

    if source.startswith('guild5'):
        folder = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
        if not folder:
            pytest.skip('requires private guild-five transfer screenshots')
        path = Path(folder)/source
    else:
        path = Path(__file__).parent/'data'/source
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    anchor = ScreenMapAnchor()
    graph = anchor.read_pixels(image, area)
    assert graph is not None
    anchor._details(image, graph)
    assert graph['survey']['start'] is None
    entry = read_entry_gate(image, graph)
    assert (entry is not None) is expected
    if entry is not None:
        assert entry['actor_template'] == 'labyrista'
        assert len(entry['targets']) == 3
        assert entry['frame_sha256'] == sha256(image.tobytes()).hexdigest()
