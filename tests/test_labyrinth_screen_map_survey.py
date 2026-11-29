from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np
import pytest

from pcr_maa.labyrinth import screen_map_survey as surveyor


def _map_frame(slots, *, kind='event', region=2):
    image = np.zeros((720, 1280, 3), np.uint8)
    body = surveyor._art('node/node_'+kind+'_active.png')
    h, w = body.shape[:2]
    nodes = []
    for index, cy in enumerate(slots):
        y = cy-132
        image[y:y+h, 565:565+w] = body
        nodes.append(dict(id=index, kind=kind, active=True, box=[565, y, w, h]))
    return image, dict(region=region, current=0, nodes=nodes)


def _observe(image, graph):
    return surveyor.survey(image, dict(graph, frame_sha256=sha256(image.tobytes()).hexdigest()))


@pytest.mark.parametrize('slots', [(295, 495), (220, 395, 570)])
def test_observed_slots_fit_exactly_one_complete_cn_layout(slots):
    image, graph = _map_frame(slots)
    result = _observe(image, graph)
    assert result['columns'] == [list(range(len(slots)))]
    assert result['expected_columns'] == 7
    assert result['map_layout_version'] == '202611131613'
    assert result['start'] is result['end'] is None


def test_four_slot_layout_with_one_occluded_slot_is_incomplete():
    image, graph = _map_frame((185, 335, 485))
    assert _observe(image, graph)['columns'] == []


def test_matching_glyphs_without_matching_platform_flanks_leave_column_unverified():
    image, graph = _map_frame((220, 395, 570))
    x, y, _, _ = graph['nodes'][1]['box']
    image[y+116:y+155, x:x+22] = 0
    assert _observe(image, graph)['columns'] == []


def test_single_central_node_cannot_distinguish_one_and_three_slots():
    image, graph = _map_frame((395,), kind='relic', region=1)
    assert _observe(image, graph)['columns'] == []
    assert _observe(image, graph)['end'] is None


def test_only_the_same_frame_can_certify_nodes():
    image, graph = _map_frame((295, 495))
    graph['frame_sha256'] = sha256(image.tobytes()).hexdigest()
    image[0, 0, 0] = 1
    assert surveyor.survey(image, graph) == dict(
        start=None, end=None, columns=[], frame_sha256=None)


@pytest.mark.parametrize('x', [215, 565])
def test_area_one_occupied_start_needs_both_pillars_on_the_same_frame(x):
    path = Path(__file__).parent/'data/labyrinth-saren-lit-fork-20261128.png'
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == 'fdc70792eaf240c8c2ea7002b49c0bc3c72241c0281909205eb62f1f35cf4f06'
    crop = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    image = np.zeros((720, 1280, 3), np.uint8)
    h, w = crop.shape[:2]
    image[147:147+h, x-25:x-25+w] = crop
    node = dict(id=0, kind=None, active=False, box=[x, 262, 149, 166])
    graph = dict(region=1, current=0, nodes=[node])
    proof = _observe(image, graph)
    assert proof['start'] == graph['current']
    assert proof['frame_sha256'] == sha256(image.tobytes()).hexdigest()
    image[278:360, x+98:x+145] = 0
    assert _observe(image, graph)['start'] is None


@pytest.mark.private_replay
@pytest.mark.parametrize('hidden', [(218, 345, 13, 20), (319, 280, 39, 67),
                                     (222, 394, 135, 37)])
def test_labyrista_start_requires_exposed_left_corner_far_pillar_and_deck(hidden):
    path = Path(__file__).parent/'data/labyrinth-labyrista-lit-fork-20261128.png'
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == '02bd74874b14a99eb6e48aab4fdb87f0a6e9e20cd995352f6484c38818af0427'
    crop = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    image = np.zeros((720, 1280, 3), np.uint8)
    image[146:578, 182:728] = crop
    graph = dict(region=1, current=0, nodes=[
        dict(id=0, kind=None, active=False, box=[215, 262, 149, 166])])
    assert _observe(image, graph)['start'] == 0
    x, y, w, h = hidden
    image[y:y+h, x:x+w] = 0
    assert _observe(image, graph)['start'] is None


@pytest.mark.private_replay
def test_area_two_pillars_do_not_prove_all_rows_and_require_both_sides():
    path = Path(__file__).parent/'data/labyrinth-labyrista-lit-fork-20261128.png'
    crop = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    image = np.zeros((720, 1280, 3), np.uint8)
    image[146:578, 182:728] = crop
    graph = dict(region=2, current=0, actor_template='labyrista',
                 nodes=[dict(id=0, kind=None, active=False, box=[215, 262, 149, 166])])
    proof = _observe(image, graph)
    assert proof['start'] == 0 and proof['columns'] == []
    assert _observe(image, dict(graph, region=4))['start'] is None
    image[338:381, 208:249] = 0
    assert _observe(image, graph)['start'] is None


@pytest.mark.private_replay
@pytest.mark.parametrize('index,x,expected', [(0, 215, 0), (1, 215, None),
                                             (2, 565, 0), (3, 565, None)])
def test_area_three_natural_and_reentered_gate(index, x, expected):
    raw = (Path(__file__).parent/'data/labyrinth-area3-start-gate-20261128.png').read_bytes()
    assert sha256(raw).hexdigest() == '7f6d3c08d43319246835a3054140511b1cc5b7ffd5890c98cc7fae771cb586a0'
    strips = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    image = np.zeros((720, 1280, 3), np.uint8)
    image[282:436, x-4:x+157] = strips[:, 161*index:161*(index+1)]
    graph = dict(region=3, actor_template='labyrista', current=0,
                 nodes=[dict(id=0, kind=None, active=False, box=[x, 262, 149, 166])])
    proof = _observe(image, graph)
    assert proof['start'] == expected
    assert proof['frame_sha256'] == sha256(image.tobytes()).hexdigest()


def test_area_three_occupied_platform_before_boss_has_no_start_gate():
    path = Path(__file__).parent/'data/labyrinth-boss-active-20261104.png'
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    graph = dict(region=3, actor_template='saren', current=0,
                 nodes=[dict(id=0, kind=None, active=False, box=[215, 262, 149, 166])])
    assert _observe(image, graph)['start'] is None


@pytest.mark.private_replay
@pytest.mark.parametrize('index, expected', [(0, 0), (1, 0), (2, None)])
def test_centered_labyrista_with_occluded_near_pillar(index, expected):
    data = Path(__file__).parent/'data'
    raw = (data/'labyrinth-labyrista-start-left-poses-20261128.png').read_bytes()
    assert sha256(raw).hexdigest() == 'd3fcbcc4b99e2a358ea934ced0b9e6c492d5a8753b6561a51a0388eea0b5ed1a'
    poses = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    crop = cv2.imdecode(np.frombuffer((data/'labyrinth-labyrista-lit-fork-20261128.png').read_bytes(),
                                      np.uint8), cv2.IMREAD_COLOR)
    image = np.zeros((720, 1280, 3), np.uint8)
    image[146:578, 532:1078] = crop
    image[340:371, 565:590] = poses[:, 25*index:25*(index+1)]
    graph = dict(region=1, actor_template='labyrista', current=0,
                 nodes=[dict(id=0, kind=None, active=False, box=[565, 262, 149, 166])])
    assert _observe(image, graph)['start'] == expected
    if expected is not None:
        assert _observe(image, dict(graph, actor_template='saren'))['start'] is None
        for y, h in ((345, 9), (361, 10)):
            occluded = image.copy()
            occluded[y:y+h, 566:573] = 0
            assert _observe(occluded, graph)['start'] is None


def test_terminal_column_requires_visible_scenery_in_each_possible_next_layout():
    image, graph = _map_frame((395,), kind='relic', region=1)
    other = dict(graph['nodes'][0], id=1, box=graph['nodes'][0]['box'].copy())
    other['box'][0] -= 350
    x, y, w, h = other['box']
    image[y:y+h, x:x+w] = image[y:y+h, x+350:x+w+350]
    graph['nodes'].append(other)
    cx = 640
    for prefix, x, samples in (
        ('area1_end_', cx, (('upper', 220), ('lower', 570))),
        ('area1_end_beyond_', cx+350, (('one', 395), ('two', 295), ('four', 185))),
    ):
        for name, cy in samples:
            reference = surveyor._art('map_survey/'+prefix+name+'.png')
            assert reference is not None
            image[cy-15:cy+15, x-48:x+48] = reference
    assert _observe(image, graph)['end'] == 0
    image[170:200, 942:1038] = 0
    incomplete = _observe(image, graph)
    assert incomplete['columns'] == [[0]]
    assert incomplete['end'] is None
