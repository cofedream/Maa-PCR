"""Replay the original area-three move, including the shorter active platform artwork."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest


def test_original_move_on_three_saved_frames(tmp_path, monkeypatch, record_property):
    folder = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not folder:
        pytest.skip('requires the R200 GUI feedback, full-height source and two independent area-three captures')
    from pcr_maa import native
    from pcr_maa.labyrinth import screen_map
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    folder = Path(folder)
    archive = folder.parents[2]
    output = archive / 'lab-screen-run/move-guard-r200'
    checkpoint = json.loads((output / 'redacted-checkpoint.json').read_text(encoding='utf-8-sig'))
    pending = checkpoint['pending']
    action = dict(type='move', target=1, kind='normal')
    assert checkpoint['revision'] == 200 and pending['action'] == action
    assert pending['before']['map_read_id'] == 200000354
    expected = pending['before']['map']
    assert screen_map._node(expected, 1)['box'] == [914,83,150,187]
    local = archive / 'integration/lab/app/.runtime'
    cases = (
        (local/'player-logs/labyrinth/940f414074584a0eb9b87f900d77abfe/image-2767efc36f4042d0b47b38aa9aff2e43.png',
         'c626f3cb11e006da26725d81972d8b6cc78a17672c1b0bf41b96189e20e2c6b1'),
        (folder/'guild5-zone3-r201-move-failure-stable.png',
         'ceb7dd0dcd1183e6e6548f9643a3db9eb906e31ba1ba27c64d508a20f8e883ce'),
        (folder/'guild5-r200-no-input-second-stable.png',
         '3ee5edd354de781f91a6f680e02784633b5b9477e9b160f2749744c35cbf612c'),
        (folder/'guild5-r200-source-shift-01.png',
         '05dad5bc40b6681802bd5fb372ecd64d62f1ac342dc4721f444fb19c2001eebe'),
        (folder/'guild5-r200-source-shift-05.png',
         'deccb1d5eeb7fbd67f661f8a4dd91a7e7458c44e7a6e07c65202242f7c4bc0af'),
    )
    captures, images = [], []
    for path, digest in cases:
        assert sha256(path.read_bytes()).hexdigest() == digest
        image = native.read_image(path)
        captures.append(dict(name=path.name, path=path.relative_to(archive).as_posix(), png_sha256=digest,
                             raw_sha256=sha256(image.tobytes()).hexdigest(), viewport='centered'))
        images.append([image])
    assert captures[0]['raw_sha256'] == '82ea0de836b31e87e1bdbec2df4f256b2664c4dc17f1d4660d79f2c4a7b687d7'
    assert [c['raw_sha256'] for c in captures[3:]] == [
        'a538444e7704af2723dfb284a70a4108e0ead3d77e4b2611670b879ed66aa3a9',
        '22d425d2bc5e8e5ad6db64842edd2b36ac017a7f18d77a07d7c8f03429fa77ec',
    ]
    assert len({c['raw_sha256'] for c in captures}) == len(cases)
    # The GUI saved the previous full-height SDK read as a PNG (task 200000256).
    # Its actor, complete fork and selected box must agree with the later exact intent.
    full = local/'labyrinth-work/runs/cf601539e67b48dba76a175f53c865ca/screen-frames/01-map-eac17673b146.png'
    assert sha256(full.read_bytes()).hexdigest() == '60e271bc591517a15d3009a5cf67643d5e922bdcb02033f4daacfb66205db632'
    images.append([native.read_image(full)])
    monkeypatch.setattr(native, 'RUNTIME', tmp_path/'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    controller = SavedImages(images)
    tasker = native.bind(resource, controller)
    maps = []
    try:
        port = ScreenGamePort(tasker, Settings((Goal(5,1),), difficulty=3), None, lambda: False)
        port.set_progress(checkpoint['state'])
        for index, capture in enumerate(captures):
            controller.stage = index
            observation = port.observe()
            assert observation['scene'] == observation.get('handler') == 'map'
            assert (observation['region'], observation['gold'], observation['unit_count'],
                    observation['relic_count']) == (3,6380,17,4)
            graph = observation['map']
            assert graph['actor_template'] == 'labyrista'
            assert observation['frame'] == graph['frame_sha256'] == capture['raw_sha256']
            assert graph['survey']['start'] == (graph['current'] if index in (0,3,4) else None)
            assert observation['choices'] == [1,2,3]
            assert all(screen_map._node(graph, i)['kind'] == 'normal' for i in observation['choices'])
            maps.append(observation)
            record_property(capture['name'], json.dumps(observation, ensure_ascii=False))
        assert not controller.clicks and not controller.swipes
        assert screen_map._node(maps[0]['map'], 1)['box'] == [914,83,150,146]
        controller.stage = len(captures)
        before = port.observe()
        for key in ('current', 'edges', 'region'):
            assert before['map'][key] == expected[key]
        for old in expected['nodes']:
            node = screen_map._node(before['map'], old['id'])
            assert all(node[k] == old[k] for k in ('box','kind','active'))
        assert port.choose_action(before, checkpoint['state'], None) == action
        # Switch only the controller's next frame; leave the issued GUI action intact.
        controller.stage = 0
        receipt = port.dispatch(action, before)
        assert receipt['native_ok'] and receipt['native_evidence']['action_started']
        assert controller.clicks == [[989,143]] and not controller.swipes
        assert screen_map._root(receipt, screen_map._MOVE)['action']['success'] is True
    finally:
        assert tasker.post_stop().wait().succeeded
    payload = dict(version=1, producer='ScreenGamePort/SavedImages', captures=captures, maps=maps)
    destination = output/'centered-maps.json'
    temporary = destination.with_suffix(f'.{os.getpid()}.tmp')
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    temporary.replace(destination)


@pytest.mark.parametrize('change', ['missing_edge','wrong_row','unknown_height','unrelated_alias','valid'])
def test_same_platform_requires_its_exact_active_crop_pair(change):
    from pcr_maa.labyrinth.screen_map import _corresponding_target

    before = dict(region=3, current=0, edges=[[0,1],[0,2],[0,3]], nodes=[
        dict(id=0,kind=None,active=False,box=[565,262,149,166]),
        *[dict(id=i,kind='normal',active=True,box=[914,y,150,187])
          for i,y in ((1,83),(2,258),(3,433))],
    ])
    after = deepcopy(before)
    after['nodes'][1]['box'][3] = after['nodes'][2]['box'][3] = 146
    pairs = {('normal',150,146,187)}
    if change == 'missing_edge':
        after['edges'].remove([0,1])
    elif change == 'wrong_row':
        after['nodes'][1]['box'][1] = after['nodes'][2]['box'][1]
    elif change == 'unknown_height':
        after['nodes'][1]['box'][3] = 144
    elif change == 'unrelated_alias':
        pairs = {('ex',150,146,187)}
    result = _corresponding_target(before,1,after,pairs)
    if change == 'valid':
        assert result == after['nodes'][1]
    else:
        assert result is None
