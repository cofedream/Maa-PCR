"""Read partly covered area entrances only while settling the preceding relic."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest


def test_original_last_relic_controls_gate_read_and_preserves_ordinary_map(tmp_path, monkeypatch, record_property):
    folder = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not folder:
        pytest.skip('requires the area-two and area-three relic receipts and original arrival screenshots')
    from pcr_maa import native
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_map import _relic_arrival_region
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    folder = Path(folder)
    storage = folder.parents[2] / 'lab-screen-run'
    cases = (
        (112, 'guild5-first-relic-after-close-actual.png', 'c31fe980379e2c2f67f4848379f8006c971101f127b482d2b795290188c5a96b', True),
        (198, 'guild5-r199-zone3-natural-start-phase02.png', 'a1812798e03db227aa24c9c9a191edfc0e747c3626abecc3db286514d0e8d675', True),
        (198, 'guild5-r198-zone3-centered-ref-00.png', 'fe613145e4809ce41a775475ed65161000043136d13c262de1cb1fd79388b5c2', True),
        (198, 'guild5-r195-selected-last-relic-original.png', '2df1d473c28ccf497799ce195684ba5b0906206490dc3c79a77b920c8b7851e6', False),
    )
    states = {}
    for revision, region in ((112, 2), (198, 3)):
        document = json.loads((storage / f'relic-area-r{revision}/redacted-checkpoint.json').read_text(encoding='utf-8'))
        assert document['revision'] == revision
        progress = dict(document['state'], pending=document['pending'], pending_action=document['pending']['action'])
        assert _relic_arrival_region(progress) == region
        assert _relic_arrival_region(dict(progress, external_run=True)) is None
        assert _relic_arrival_region(dict(progress, pending=None)) is None
        bad = deepcopy(progress)
        bad['pending']['before']['added_relic_ids'] = []
        assert _relic_arrival_region(bad) is None
        states[revision] = progress

    images, digests = [], []
    for _, name, expected, _ in cases:
        path = folder / name
        assert sha256(path.read_bytes()).hexdigest() == expected
        image = native.read_image(path)
        images.append([image])
        digests.append(sha256(image.tobytes()).hexdigest())
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    controller = SavedImages(images)
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings((Goal(5, 1),), difficulty=3), None, lambda: False)
        results = []
        for i, (revision, name, _, should_match) in enumerate(cases):
            controller.stage = i
            port.set_progress(states[revision])
            view = port.observe()
            record_property(name, json.dumps(view, ensure_ascii=False))
            graph = view['map']
            assert view['frame'] == graph['survey']['frame_sha256'] == digests[i]
            assert graph['survey']['start'] is None
            entry = graph.get('entry_gate')
            assert bool(entry) == should_match, name
            if should_match:
                assert entry['frame_sha256'] == digests[i]
                assert entry['current'] == graph['current']
                assert entry['targets'] == sorted(view['choices'])
                assert entry['actor_template'] == graph['actor_template']
                assert entry['region'] == view['region']
            results.append(view)
        controller.stage = 1
        port.set_progress(dict(states[198], pending=None))
        unbound = port.observe()
        assert unbound['frame'] == digests[1] and 'entry_gate' not in unbound['map']
        assert not controller.clicks and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded

    output = storage / 'relic-area-r198/context-gate-maps.json'
    local = output.with_suffix(f'.{os.getpid()}.tmp')
    local.write_text(json.dumps(dict(version=1, producer='ScreenGamePort/SavedImages', maps=results,
                                     captures=[dict(name=row[1], raw_sha256=raw) for row, raw in zip(cases, digests)]),
                                ensure_ascii=False), encoding='utf-8')
    local.replace(output)
