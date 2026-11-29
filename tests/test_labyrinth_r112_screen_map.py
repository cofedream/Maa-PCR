"""Read the actual area-two entry and its restored viewport through the GUI's screen port."""
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest


def test_relic_exit_and_restored_area_two_start(tmp_path, monkeypatch, record_property):
    directory = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not directory:
        pytest.skip('requires the private guild-five area-two entry and centered frames')
    from pcr_maa import native
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    directory = Path(directory)
    archive = directory.parents[2]
    output = archive / 'lab-screen-run/relic-area-r112'
    checkpoint = json.loads((output / 'redacted-checkpoint.json').read_text(encoding='utf-8'))
    assert checkpoint['revision'] == 112 and checkpoint['pending']['action']['type'] == 'close_relic'
    assert checkpoint['state']['region'] == 1
    captures = (
        ('guild5-first-relic-after-close-actual.png', 'c31fe980379e2c2f67f4848379f8006c971101f127b482d2b795290188c5a96b'),
        ('guild5-r112-region2-centered.png', '099e4b2b4e2dcf474b1773b5211b4341679ee9e3653e72e5789c367c343c078a'),
        ('guild5-r112-centered-independent-00.png', 'fde7d66f25afa930d279e9ad6c78ef69ad9c875b7344184730a5165afb644a18'),
        ('guild5-r112-centered-independent-01.png', '64cb243df7e7d77afd808e5fe7edc280c33b16a99a3f72958cce40a45851f211'),
    )
    images, sources = [], []
    for name, digest in captures:
        path = directory / name
        assert sha256(path.read_bytes()).hexdigest() == digest
        image = native.read_image(path)
        images.append([image])
        sources.append(dict(name=name, path=path.relative_to(archive).as_posix(), png_sha256=digest,
                            raw_sha256=sha256(image.tobytes()).hexdigest()))

    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    controller = SavedImages(images)
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings((Goal(5, 1),), difficulty=3), None, lambda: False)
        port.set_progress(checkpoint['state'])
        observations = []
        for index, source in enumerate(sources):
            controller.stage = index
            view = port.observe()
            observations.append(view)
            record_property(source['name'], json.dumps(view, ensure_ascii=False, separators=(',', ':')))
        assert not controller.clicks and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded

    for index, (source, view) in enumerate(zip(sources, observations)):
        assert view['scene'] == view.get('handler') == 'map', source['name']
        graph = view['map']
        assert view['frame'] == graph['frame_sha256'] == graph['survey']['frame_sha256'] == source['raw_sha256']
        assert (view['region'], view['total_areas'], view.get('unit_count'), view.get('gold'),
                view.get('relic_count')) == (2, 5, 10, 4580, 2), source['name']
        current = graph['current']
        assert graph['actor_template'] == 'labyrista', source['name']
        nodes = {node['id']: node for node in graph['nodes']}
        assert abs(nodes[current]['box'][0] - (215 if index == 0 else 565)) <= 2
        # On the first arrival the character's hair obscures the near pillar.
        # An occupied platform and three bright routes alone cannot certify START.
        assert graph['survey']['start'] == (None if index == 0 else current), source['name']
        assert ([current] in graph['survey']['columns']) == (index != 0)
        choices = sorted(view['choices'], key=lambda node_id: nodes[node_id]['box'][1])
        assert [nodes[node_id]['kind'] for node_id in choices] == ['link', 'event', 'event']
        assert graph['rails']['frame_sha256'] == view['frame']
        lit = {(row['source'], row['target']) for row in graph['rails']['pairs']
               if row['state'] == 'connected' and row['evidence'] == 'bright_ribbon'}
        assert set(map(tuple, graph['edges'])) == {(current, target) for target in choices} == lit
        assert type(view['map_read_id']) is int and view['map_read_id'] > 0
    assert len({view['map_read_id'] for view in observations}) == len(captures)
    assert len({view['frame'] for view in observations}) == len(captures)

    # The owner tests use the independent, restored viewport. Keep the natural arrival
    # as a separate control in the test report, outside the three recovery observations.
    payload = dict(version=1, producer='ScreenGamePort/SavedImages', captures=sources[1:], maps=observations[1:])
    destination = output / 'centered-maps.json'
    temporary = destination.with_suffix(f'.{os.getpid()}.tmp')
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    temporary.replace(destination)
