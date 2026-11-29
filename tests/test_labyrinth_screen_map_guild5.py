"""Replay two real frames of the first playable guild five fork."""
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest


@pytest.mark.parametrize('viewport', ('opening', 'centered'))
def test_labyrista_first_fork_two_real_frames(tmp_path, monkeypatch, record_property, viewport):
    directory = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not directory:
        pytest.skip('requires the two CN guild five difficulty three first-map captures')
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from pcr_maa.labyrinth import screen_map
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_map_registration import same_position
    from pcr_maa.labyrinth.screen_port import ScreenGamePort

    normalized = Path(directory)
    captures = (
        ('guild5-after-three-join-map-or-effect-07c.png',
         '77ae03df1c08873236536d427a00a85e9f9269e35b47aa634d88a037204d8f1f'),
        ('guild5-after-three-join-map-stable-07c.png',
         '7bd2beae492f74685aca50174137e178c76a8dce1c26a0b4b2f354259e8a23f7'),
    )
    if viewport == 'centered':
        captures = (
            (normalized.parents[2] / 'integration/lab/app/.runtime/player-logs/labyrinth/'
             '8547c1bb79fe4e63aa02422dd1a92a63/image-a0f286d3f4fa4e1db10244960ec7f539.png',
             '794a91f38c53e6111ee69c63f7781d78b4ab2739762c6ddf6dda657727d1f52e'),
            ('guild5-restored-active-07d.png',
             'fb72a253ab1d34bc28b19d1860b27522095d8ff34167f6a204439b6d237827cf'),
        )
    images = []
    for filename, digest in captures:
        source = normalized / filename
        assert sha256(source.read_bytes()).hexdigest() == digest
        images.append([native.read_image(source)])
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
            record_property('guild5_first_map_' + str(index + 1), json.dumps(seen, separators=(',', ':')))
            assert seen['scene'] == seen['handler'] == 'map'
            assert (seen['region'], seen['total_areas'], seen['gold'], seen['unit_count'], seen['relic_count']) == (1, 5, 2000, 4, 1)
            graph = seen['map']
            assert graph['frame_sha256'] == seen['frame']
            assert graph['actor_template'] == 'labyrista'
            assert graph['survey']['start'] == graph['current']
            source = screen_map._node(graph, graph['current'])
            assert abs(source['box'][0] - (565 if viewport == 'centered' else 215)) <= 2
            choices = [screen_map._node(graph, uid) for uid in seen['choices']]
            assert len(choices) == 2
            assert all(row['active'] and row['kind'] == 'normal' for row in choices)
            assert choices[0]['box'][1] < source['box'][1] < choices[1]['box'][1]
            observed.append(seen)
        first, second = observed
        assert first['frame'] != second['frame'] and first['map_read_id'] != second['map_read_id']
        assert same_position(first['map'], second['map'])
        assert not controller.clicks and not controller.swipes
        # Exercise the map input only on the replay controller.
        action = screen_map.choose(port, second, {}, None)
        assert action == dict(type='move', target=second['choices'][0], kind='normal')
        assert screen_map.dispatch(port, action, second)['native_ok']
        x, y, width, height = screen_map._node(second['map'], action['target'])['box']
        assert controller.clicks == [[x + width//2, y + int(height*.32 + .5)]]
        assert not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded
