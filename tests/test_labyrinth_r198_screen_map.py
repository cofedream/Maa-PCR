"""Replay the third-area arrival before and after restoring the camera."""
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest


def test_third_area_start_in_the_original_and_restored_viewports(tmp_path, monkeypatch, record_property):
    folder = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not folder:
        pytest.skip('requires the area-three arrival and independent restored Chinese-server screenshots')
    from pcr_maa import native
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    folder = Path(folder)
    archive = folder.parents[2]
    output = archive / 'lab-screen-run/relic-area-r198'
    checkpoint = json.loads((output / 'redacted-checkpoint.json').read_text(encoding='utf-8'))
    assert checkpoint['revision'] == 198 and checkpoint['pending']['action']['type'] == 'close_relic'
    original = archive / 'integration/lab/app/.runtime/labyrinth-work/runs/3efc3609e6084896bf813b1181bfa506/screen-frames'
    # Hold the ordinary double-pillar proof to the exact same standard in both viewports.
    cases = (
        ('centered', folder / 'guild5-r198-zone3-centered-a.png', '0e4cdb20d5bab946b5e1de9295d8f1bace7732b086e4265a66e9bf039b2b7a47', True),
        ('centered', folder / 'guild5-r198-zone3-centered-ref-01.png', '8f01446ce209b961976cf60995fa04d0ec4402be61fec3c14ca4831c5918c1b8', True),
        ('centered', folder / 'guild5-r198-zone3-centered-ref-02.png', '85e781157a227cf3c04759bb0e56b5525e33fb74b133e35ec33a06a614c35abb', True),
        ('centered', folder / 'guild5-r198-zone3-resume-centered.png', 'e92135ab1502f6f9708e3199fbc67683e385859be76e7a86c7507e3d8e7b7661', True),
        ('centered', folder / 'guild5-r198-zone3-centered-ref-00.png', 'fe613145e4809ce41a775475ed65161000043136d13c262de1cb1fd79388b5c2', False),
        ('natural', original / '02-map-eb06a18c6e7b.png', '5cea284864290da6fd6c40b1c422eece9aec69f9fdb8c137f1cc15edbff865d1', True),
        ('natural', folder / 'guild5-r198-zone3-pause-to42-before.png', '17672d9fb93d1a338da34e7a0ae3f6fc495579e0e0d8505c362a2e31c6046d6d', True),
        ('natural', folder / 'guild5-r195-selected-last-relic-original.png', '2df1d473c28ccf497799ce195684ba5b0906206490dc3c79a77b920c8b7851e6', False),
        ('natural', folder / 'guild5-r199-zone3-natural-start-phase02.png', 'a1812798e03db227aa24c9c9a191edfc0e747c3626abecc3db286514d0e8d675', False),
    )
    captures, images = [], []
    for viewport, path, digest, _ in cases:
        assert sha256(path.read_bytes()).hexdigest() == digest, path.name
        image = native.read_image(path)
        captures.append(dict(name=path.name, path=path.relative_to(archive).as_posix(), png_sha256=digest,
                             raw_sha256=sha256(image.tobytes()).hexdigest(), viewport=viewport))
        images.append([image])
    assert len({item['raw_sha256'] for item in captures}) == len(captures)

    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    controller = SavedImages(images)
    tasker = native.bind(resource, controller)
    views = []
    try:
        port = ScreenGamePort(tasker, Settings((Goal(5, 1),), difficulty=3), None, lambda: False)
        port.set_progress(checkpoint['state'])
        for index, source in enumerate(captures):
            controller.stage = index
            view = port.observe()
            views.append(view)
            record_property(source['name'], json.dumps(view, ensure_ascii=False, separators=(',', ':')))
        assert not controller.clicks and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded

    for (_, path, _, strong), source, view in zip(cases, captures, views):
        assert view['scene'] == view.get('handler') == 'map', path.name
        assert (view['region'], view['total_areas'], view.get('unit_count'), view.get('relic_count'),
                view.get('gold')) == (3, 5, 17, 4, 6380), path.name
        graph = view['map']
        current = graph['current']
        frame = source['raw_sha256']
        assert view['frame'] == graph['frame_sha256'] == graph['survey']['frame_sha256'] == frame
        assert graph['actor_template'] == 'labyrista'
        assert graph['survey']['start'] == (current if strong else None), path.name
        nodes = {row['id']: row for row in graph['nodes']}
        assert len(view['choices']) == 3
        assert all(nodes[target]['kind'] == 'normal' for target in view['choices'])
        lit = {(row['source'], row['target']) for row in graph['rails']['pairs']
               if row['evidence'] == 'bright_ribbon' and row['state'] == 'connected'}
        assert lit == {(current, target) for target in view['choices']} == set(map(tuple, graph['edges']))
        assert graph['rails']['frame_sha256'] == frame
        assert type(view['map_read_id']) is int and view['map_read_id'] > 0
    assert len({view['map_read_id'] for view in views}) == len(cases)
    for name, viewport in [('centered-maps.json', 'centered'), ('natural-maps.json', 'natural')]:
        indices = [i for i, case in enumerate(cases) if case[0] == viewport and case[3]]
        payload = dict(version=1, producer='ScreenGamePort/SavedImages',
                       captures=[captures[i] for i in indices], maps=[views[i] for i in indices])
        destination = output / name
        temporary = destination.with_suffix(f'.{os.getpid()}.tmp')
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        temporary.replace(destination)
