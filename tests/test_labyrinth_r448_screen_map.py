"""Replay the two reachable EVENT tiles after the area-four island whale."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest


def test_original_upper_event_moves_once_across_the_three_saved_frames(tmp_path, monkeypatch, record_property):
    directory = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not directory:
        pytest.skip('requires the R448 map, original guard receipts and independent EVENT screenshots')
    from pcr_maa import native
    from pcr_maa.labyrinth import screen_map
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    folder = Path(directory)
    archive = folder.parents[2]
    runtime = archive/'integration/lab/app/.runtime'
    checkpoint = json.loads((archive/'lab-onsite/audit/guild5-none-r448-private.json').read_text('utf-8-sig'))
    assert checkpoint['revision'] == 448 and checkpoint['pending'] is None
    state = checkpoint['state']
    historical = []
    for receipt in checkpoint['guard_miss_receipts'].values():
        op = receipt['original']
        if op['action'] != {'type': 'move', 'target': 4, 'kind': 'event'}:
            continue
        view, sdk = op['before'], receipt['evidence']['native']
        assert view['map']['region'] == 4 and view['map']['current'] == 1
        assert screen_map._node(view['map'], 4)['box'] == [565, 88, 149, 165]
        assert screen_map._node(view['map'], 5)['box'] == [565, 263, 149, 165]
        assert view['choices'] == [4, 5]
        assert sdk['input_execution'] == 'not_sent' and sdk['native_evidence']['action_started'] is False
        historical.append(view)
    historical.sort(key=lambda v: v['map_read_id'])
    assert [v['map_read_id'] for v in historical] == [200000903, 200000954, 200001005, 200001056]

    cases = (
        (runtime/'labyrinth-work/runs/fa45f69f478b468daf6949a19d8ad7dd/screen-frames/04-map-a6d270292364.png',
         '644469d0adeead1a3e36defcb18c39986df86623b8f0b99dbd561d903dc82c5a'),
        (runtime/'player-logs/labyrinth/ae873609c0b2464babc558af42a1a3fd/image-772cb95376854408ad238122da22c69e.png',
         '267e5b0f5766aa4f08098c658cef65a095dffe1e18eee4843178d23cc696967e'),
        (folder/'guild5-r446-next-node-observation.png',
         'e8a2633bbdc3af2c350f4313f474d26f98293b6a540caa4ef70a115ee86eb88e'),
    )
    images, digests = [], []
    for path, expected in cases:
        assert sha256(path.read_bytes()).hexdigest() == expected, path.name
        image = native.read_image(path)
        images.append([image])
        digests.append(sha256(image.tobytes()).hexdigest())
    assert len(set(digests)) == len(cases)
    assert digests[0] == historical[0]['frame'] == state['last_after']['frame']

    monkeypatch.setattr(native, 'RUNTIME', tmp_path/'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    controller = SavedImages(images)
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings((Goal(5, 1),), difficulty=3), None, lambda: False)
        port.set_progress(state)
        observed = {}
        # Read the failed input frame and the independent capture, then issue the selection
        # on the exact GUI image saved with the first original intent.
        for index in (1, 2, 0):
            controller.stage = index
            view = port.observe()
            record_property(cases[index][0].name, json.dumps(view, ensure_ascii=False, separators=(',', ':')))
            assert view['scene'] == view.get('handler') == 'map'
            assert (view['region'], view['total_areas'], view['unit_count'], view['relic_count'],
                    view['gold']) == (4, 5, 31, 10, 3950)
            graph = view['map']
            assert view['frame'] == graph['frame_sha256'] == digests[index]
            assert graph['actor_template'] == 'labyrista'
            current = graph['current']
            assert screen_map._node(graph, current)['box'] == [215, 87, 149, 166]
            events = sorted((row for row in graph['nodes'] if row['kind'] == 'event'),
                            key=lambda row: row['box'][1])
            assert len(events) == 3
            top, middle, bottom = events
            assert [r['active'] for r in events] == [True, True, False]
            assert [r['box'][:3] for r in events] == [[565, 88, 149], [565, 263, 149], [564, 438, 149]]
            assert view['choices'] == [top['id'], middle['id']]
            assert graph['edges'] == [[current, top['id']], [current, middle['id']]]
            # Frame-local IDs may shift when a partially hidden platform is observed at the map edge.
            action = port.choose_action(view, state, None)
            assert action == {'type': 'move', 'target': top['id'], 'kind': 'event'}
            observed[index] = (view, top, middle, action)

        assert not controller.clicks and not controller.swipes
        fresh, top, middle, _ = observed[1]
        crop_pairs = screen_map._reader(port).anchor.crop_pairs
        for old in historical:
            assert screen_map._corresponding_target(old['map'], 4, fresh['map'], crop_pairs) == top
        # A bright middle EVENT alone must never substitute for the selected top EVENT.
        blocked = deepcopy(fresh['map'])
        blocked['edges'] = [[blocked['current'], middle['id']]]
        assert screen_map._corresponding_target(historical[0]['map'], 4, blocked, crop_pairs) is None

        controller.stage = 1
        source, _, _, action = observed[0]
        receipt = port.dispatch(action, source)
        assert receipt['native_ok'] and receipt['native_evidence']['action_started']
        assert screen_map._root(receipt, screen_map._MOVE)['action']['success'] is True
        assert controller.clicks == [[639, 141]] and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded
