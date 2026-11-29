"""Bind relic-mark counters to the selected map or its explicit read-only preview."""
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_visible_routes_only_read_needed_mark_digits(monkeypatch):
    from pcr_maa.labyrinth import relics, screen_map
    frame = 'b' * 64
    image = object()
    graph = dict(current=0, nodes=[dict(id=0, kind=None), dict(id=1, kind='normal', active=True)],
                 edges=[[0, 1]], frame_sha256=frame,
                 rails=dict(frame_sha256=frame, pairs=[dict(source=0, target=1, state='connected', evidence='bright_ribbon')]))
    reads = []

    def read(context, actual, *, only_mark=None):
        reads.append((actual, only_mark))
        return {'values': {'守备': 1} if only_mark == '守备' else {'加速': 4}}

    monkeypatch.setattr(relics, 'read_map_marks_frame', read)
    for kind in ('normal', 'ex', 'boss'):
        graph['nodes'][1]['kind'] = kind
        screen_map._read_relic_marks(None, image, graph, False)
        assert graph.pop('relic_mark_counts') == dict(frame_sha256=frame, values={'守备': 1})
    assert reads == [(image, '守备')] * 3
    reads.clear()
    graph['nodes'][1]['kind'] = 'shop'
    screen_map._read_relic_marks(None, image, graph, False)
    graph['nodes'][1]['kind'] = 'relic'
    graph['rails']['frame_sha256'] = 'c' * 64
    screen_map._read_relic_marks(None, image, graph, False)
    assert reads == [] and 'relic_mark_counts' not in graph
    graph['rails']['frame_sha256'] = frame
    screen_map._read_relic_marks(None, image, graph, False)
    assert reads == [(image, None)]
    assert graph['relic_mark_counts'] == dict(frame_sha256=frame, values={'加速': 4})
    graph['edges'] = []
    screen_map._read_relic_marks(None, image, graph, True)
    assert reads == [(image, None), (image, None)]


def test_defense_only_ocr_skips_other_badges_and_keeps_missing_unknown():
    import numpy as np
    from pcr_maa.labyrinth import relics
    from test_labyrinth_vision_performance import digit, map_frame

    reads = []
    def read(name, frame):
        reads.append(name)
        return SimpleNamespace(raw_detail=digit(8))

    context = SimpleNamespace(run_recognition=read)
    for marks in (['弱体', '守备', '会心', '加速', '强化'], ['强化', '会心', '弱体', '守备', '加速']):
        image = map_frame(marks)
        assert relics.read_map_marks_frame(context, image, only_mark='守备')['values'] == {'守备': 8}
    assert reads == ['LabyRelicMapDigitScaled'] * 2
    assert not relics.read_map_marks_frame(context, np.zeros_like(image), only_mark='守备')['values']
    assert len(reads) == 2


def test_preview_scope_expires_on_an_interrupted_observation():
    from pcr_maa.labyrinth.screen_map import observe_relic_preview
    port = SimpleNamespace()

    def fail():
        assert port._read_preview_relic_marks is True
        raise RuntimeError('read interrupted')

    port.observe = fail
    with pytest.raises(RuntimeError, match='read interrupted'):
        observe_relic_preview(port)
    assert port._read_preview_relic_marks is False


def test_real_relic_source_and_untouched_offer_preview(tmp_path, monkeypatch, record_property):
    folder = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not folder:
        pytest.skip('requires the private relic approach and the screen opened from the untouched relic offer')
    from pcr_maa import native
    from pcr_maa.labyrinth import screen_map
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    photos = (
        ('guild5-r190-event-map-initial.png', '55d85df67831aa578b9f041e5c557850b9dde24a9bb13683d3881e09b2cba6a3'),
        ('guild5-r195-relic-map-preview.png', '42f82de4cb27192d28583dbfcb77a3e7b491146f5c59c13f387be8bfac6e1e77'),
    )
    frames = []
    for name, digest in photos:
        path = Path(folder) / name
        assert sha256(path.read_bytes()).hexdigest() == digest
        frames.append([native.read_image(path)])
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    controller = SavedImages(frames)
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings((Goal(5, 1),), difficulty=3), None, lambda: False)
        source = port.observe()
        controller.stage = 1
        preview = screen_map.observe_relic_preview(port)
        for index, view in enumerate((source, preview)):
            record_property(photos[index][0], json.dumps(view, ensure_ascii=False, separators=(',', ':')))
            assert view.get('handler') == view['scene'] == 'map'
            assert (view['region'], view['total_areas'], view.get('unit_count'), view.get('relic_count')) == (2, 5, 17, 3)
            graph = view['map']
            assert view['frame'] == graph['frame_sha256'] == sha256(frames[index][0].tobytes()).hexdigest()
            assert graph.get('relic_mark_counts') == dict(frame_sha256=view['frame'], values={'加速': 4, '弱体': 1})
        assert source.get('gold') == 6380 and not source['map'].get('relic_offer_preview')
        assert len(source['choices']) == 1 and screen_map._node(source['map'], source['choices'][0])['kind'] == 'relic'
        assert preview.get('gold') is None and preview['map']['relic_offer_preview'] is True
        assert preview['map']['actor_template'] == 'labyrista'
        assert screen_map.choose(port, preview, {}, None) is None
        assert source['map_read_id'] != preview['map_read_id']
        assert not controller.clicks and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded
