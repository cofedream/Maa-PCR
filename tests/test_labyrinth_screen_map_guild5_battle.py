"""Replay the first guild-five battle landing and its three visible outgoing edges."""
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest


@pytest.mark.parametrize('viewport', ('post_battle', 'centered'))
def test_real_upper_battle_landing_and_next_link(tmp_path, monkeypatch, record_property, viewport):
    directory = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not directory:
        pytest.skip('requires the guild five battle checkpoint and the two actual map frames')
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from pcr_maa.labyrinth import screen_map
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_map_registration import landed, landed_after_encounter
    from pcr_maa.labyrinth.screen_port import ScreenGamePort

    normalized = Path(directory)
    archive = normalized.parents[2]
    checkpoint = json.loads((archive / 'lab-onsite/audit/guild5-close_joined-r59-private.json').read_text(encoding='utf-8'))
    move = checkpoint['state']['move_target']
    assert checkpoint['revision'] == 59 and move['target'] == 1 and move['kind'] == 'normal'
    captures = (
        (archive / 'integration/lab/app/.runtime/player-logs/labyrinth/2d8d41c1e82c40688911e069904bf752/'
         'image-614b50f2a23845b3ac9011e306ab03de.png',
         'ae276511d2f7f7f8f6cded3587d4667e7a37ca6d87f165bdadc264cc138ea8d6'),
        (normalized / 'guild5-ordinary-one-stable-00.png',
         '6fb91eacf95c9c8f54565bb47936eea2693e37553dac657a71dbae0e77b236f0'),
    )
    if viewport == 'centered':
        captures = (
            (normalized / 'guild5-r59-return-centered.png',
             'd722a3de2247ff5ccc5ccd6ff423d9eacb56f55af371d79b5ba3ba3d364130fd'),
            (normalized / 'guild5-r59-centered-independent-00.png',
             '492b123406004d388c9e1cfaf49079731aee79e85aa46de1ac130f2b7843f0e4'),
            (normalized / 'guild5-r59-centered-independent-01.png',
             '44f9cb134db9eb24c5964a4437d4669a5c921f35ef917b13ac34b9d3df330361'),
        )
    images = []
    for path, digest in captures:
        assert sha256(path.read_bytes()).hexdigest() == digest
        images.append([native.read_image(path)])
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    controller = SavedImages(images)
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings((Goal(5, 1),), difficulty=3), None, lambda: False)
        observed = []
        for index in range(len(captures)):
            controller.stage = index
            seen = port.observe()
            record_property('post_battle_map_' + str(index + 1), json.dumps(seen, separators=(',', ':')))
            assert seen['scene'] == seen['handler'] == 'map'
            assert (seen['region'], seen['total_areas'], seen['gold'], seen['unit_count'], seen['relic_count']) == (1, 5, 2760, 5, 1)
            graph = seen['map']
            assert graph['actor_template'] == 'labyrista' and graph['frame_sha256'] == seen['frame']
            actor = screen_map._node(graph, graph['current'])
            assert abs(actor['box'][0] - (565 if viewport == 'centered' else 215)) <= 2
            if viewport == 'post_battle':
                assert not landed(move['map'], graph, move['target'])
            assert landed_after_encounter(move, graph)
            assert not landed_after_encounter(dict(move, target=2), graph)
            assert [screen_map._node(graph, uid)['kind'] for uid in seen['choices']] == ['link', 'event', 'event']
            observed.append(seen)
        assert len({row['frame'] for row in observed}) == len(captures)
        assert len({row['map_read_id'] for row in observed}) == len(captures)
        assert not controller.clicks and not controller.swipes
        last = observed[-1]
        action = screen_map.choose(port, last, {}, None)
        assert action == dict(type='move', target=last['choices'][0], kind='link')
        assert screen_map.dispatch(port, action, last)['native_ok']
        x, y, w, h = screen_map._node(last['map'], action['target'])['box']
        assert controller.clicks == [[x + w//2, y + int(h*.32 + .5)]]
    finally:
        assert tasker.post_stop().wait().succeeded
