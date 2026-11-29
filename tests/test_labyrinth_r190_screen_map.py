"""Replay the actual restored event tile through the ordinary GUI screen port."""
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_original_restored_event_and_next_relic(tmp_path, monkeypatch, record_property):
    folder = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not folder:
        pytest.skip('requires the two original restored-GUI captures and the independent event map')
    from pcr_maa import native
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_map_progress import terminal_relic
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    archive = Path(folder).parents[2]
    output = archive / 'lab-screen-run/direct-event-r190'
    checkpoint = json.loads((archive / 'lab-onsite/audit/guild5-close_joined-r190-private.json').read_text(encoding='utf-8'))
    store = SimpleNamespace(**{key: checkpoint[key] for key in ('state', 'revision', 'run_id', 'binding', 'pending')})
    old = json.loads((output / 'attempt-2-7m.json').read_text(encoding='utf-8'))
    captures = (
        ('integration/lab/app/.runtime/labyrinth-work/runs/6ded377477dd405abc5f5b7f38ee6455/'
         'screen-frames/01-map-e4537e9ef0f3.png', 'dc06550de7a22a19fa4b500386821605bd16f416e857f9237a49c017357a6aeb'),
        ('integration/lab/app/.runtime/player-logs/labyrinth/de836f24b8b54279a9e075b1888f9c87/'
         'image-0fd6d3aeb5774f2f88bc9728b374eab4.png', '53ff73d13fc0ecb21c47f7853ad208da8683a13d6a75567cbf847b5abe19d9f9'),
        ('lab-onsite/frames/normalized/guild5-r190-centered-source.png',
         '9e6ff9bb37b7ff5044a2a48551d54c1c80f79c12f75187ae6c35ad9e0651fa7f'),
    )
    images, sources = [], []
    for relative, digest in captures:
        path = archive / relative
        assert sha256(path.read_bytes()).hexdigest() == digest
        frame = native.read_image(path)
        sources.append(dict(name=path.name, path=relative, png_sha256=digest, raw_sha256=sha256(frame.tobytes()).hexdigest()))
        images.append([frame])
    earlier = {row['graph']['frame_sha256']: row for row in old['maps']}
    assert [earlier[row['raw_sha256']]['task_id'] for row in sources[:2]] == [200000253, 200000498]
    assert all('unit_count' not in earlier[row['raw_sha256']]['graph'] for row in sources[:2])
    assert sources[-1]['raw_sha256'] not in earlier
    assert len({row['raw_sha256'] for row in sources}) == len(captures)
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    controller = SavedImages(images)
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings((Goal(5, 1),), difficulty=3), None, lambda: False)
        port.restore_map_history(archive / 'integration/lab/app', store, lambda: None)
        port.set_progress(store.state)
        observed = []
        for index, source in enumerate(sources):
            controller.stage = index
            view = port.observe()
            record_property(source['name'], json.dumps(view, separators=(',', ':')))
            observed.append(view)
        assert not controller.clicks and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded
    for source, view in zip(sources, observed):
        assert view['scene'] == view.get('handler') == 'map'
        graph = view['map']
        assert view['frame'] == source['raw_sha256'] == graph['frame_sha256']
        assert (view['region'], view.get('unit_count'), view.get('gold'), view.get('relic_count')) == (2, 17, 6380, 3)
        assert graph['actor_template'] == 'labyrista' and graph['route_column']['column'] == 6
        assert len(view['choices']) == 1
        target = view['choices'][0]
        assert graph['edges'] == [[graph['current'], target]] and terminal_relic(graph, target)
        assert type(view['map_read_id']) is int and view['map_read_id'] > 0
    assert len({view['map_read_id'] for view in observed}) == len(captures)
    payload = dict(version=1, producer='ScreenGamePort/SavedImages', captures=sources, maps=observed)
    destination = output / 'centered-maps.json'
    temporary = destination.with_suffix(f'.{os.getpid()}.tmp')
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    temporary.replace(destination)
