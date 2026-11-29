"""Read the area-three boss from the natural camera after leaving the shop."""
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest


def test_shop_exit_offers_one_boss_preview_on_the_real_frames(tmp_path, monkeypatch, record_property):
    directory = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not directory:
        pytest.skip('requires the R312 shop-exit checkpoint and five Chinese-server map screenshots')

    from pcr_maa import native
    from pcr_maa.labyrinth import screen_map
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    folder = Path(directory)
    archive = folder.parents[2]
    checkpoint_path = archive/'lab-onsite/audit/guild5-none-r312-private.json'
    checkpoint = json.loads(checkpoint_path.read_text(encoding='utf-8-sig'))
    assert checkpoint['revision'] == 312 and checkpoint['pending'] is None
    state = checkpoint['state']
    assert state['last_action'] == {'type': 'shop_leave_confirm'}
    assert (state['move_target']['kind'], state['region']) == ('shop', 3)
    assert screen_map._node(state['last_after']['map'], 1)['box'] == [539, 366, 203, 141]
    feedback = archive/'integration/lab/app/.runtime/player-logs/labyrinth/a11eef15dc094103a946e64a0107262f'
    cases = (
        (feedback/'image-41292efe822a444b97f856433c7d2baa.png',
         '7ad34944dc4d4b2f98d70692adc158f081f8c7fb9e86d80399a6ffeef5528cf8'),
        (folder/'guild5-zone3-before-natural-boss.png',
         '4402711601b3256abd6ce0ebb89494d378da0ef65822adb937520d4e494ff395'),
        (folder/'guild5-r312-shop-to-boss-00.png',
         '05a5eb8da7bb780ef2ba133917a1e90dcfe3a4f29b9dc774bedceaf442aec33e'),
        (folder/'guild5-r312-shop-to-boss-01.png',
         'c49c1a7f2231c3eb2c0daa4f8bb02a286f58651074c164d6d86675d09c8a321b'),
        (folder/'guild5-r312-shop-to-boss-02.png',
         '6af640b286f0fe9eb2a14aabbab1c7948e13d921bc123552bb2c08aa855c79ce'),
    )
    images, captures = [], []
    for path, digest in cases:
        assert sha256(path.read_bytes()).hexdigest() == digest, path.name
        image = native.read_image(path)
        captures.append(dict(name=path.name, path=path.relative_to(archive).as_posix(),
                             png_sha256=digest, raw_sha256=sha256(image.tobytes()).hexdigest(), viewport='natural'))
        images.append([image])
    assert captures[0]['raw_sha256'] == 'e59f2b5d29f08e91493079bec0642af727a115cb56ff730799fe943f2cd03801'
    assert len({capture['raw_sha256'] for capture in captures}) == len(cases)

    monkeypatch.setattr(native, 'RUNTIME', tmp_path/'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    controller = SavedImages(images)
    tasker = native.bind(resource, controller)
    views = []
    try:
        port = ScreenGamePort(tasker, Settings((Goal(5, 1),), difficulty=3), None, lambda: False)
        port.set_progress(state)
        for index, capture in enumerate(captures):
            controller.stage = index
            view = port.observe()
            record_property(capture['name'], json.dumps(view, ensure_ascii=False, separators=(',', ':')))
            assert view['scene'] == view.get('handler') == 'map', capture['name']
            assert (view['region'], view['total_areas'], view['unit_count'],
                    view['relic_count'], view['gold']) == (3, 5, 25, 8, 420), capture['name']
            graph = view['map']
            assert view['frame'] == graph['frame_sha256'] == graph['rails']['frame_sha256'] == capture['raw_sha256']
            assert graph['actor_template'] == 'labyrista' and graph['current'] == 0
            assert screen_map._node(graph, 0)['box'] == [215, 262, 149, 166]
            boss = screen_map._node(graph, 1)
            assert boss['kind'] == 'boss' and boss['active'] and boss['box'] == [539, 366, 203, 141]
            assert view['choices'] == [1] and graph['edges'] == [[0, 1]]
            lit = [(p['source'], p['target']) for p in graph['rails']['pairs']
                   if p['evidence'] == 'bright_ribbon' and p['state'] == 'connected']
            assert lit == [(0, 1)]
            assert type(view['map_read_id']) is int and view['map_read_id'] > 0
            strong = index != 0
            assert graph['survey']['end'] == (1 if strong else None)
            action = port.choose_action(view, state, None)
            assert action == {'type': 'move', 'target': 1, 'kind': 'boss'}
            views.append(view)
        assert len({view['map_read_id'] for view in views}) == len(cases)
        assert not controller.clicks and not controller.swipes
        # The live click frame shows the reachable Boss while the end scenery is obscured.
        controller.stage = 0
        receipt = port.dispatch(action, views[-1])
        assert receipt['native_ok'] and receipt['native_evidence']['action_started']
        assert screen_map._root(receipt, screen_map._MOVE)['action']['success'] is True
        assert controller.clicks == [[640, 411]] and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded

    output = archive/'lab-screen-run/shop-boss-r312'
    output.mkdir(parents=True, exist_ok=True)
    # Consumers use this common output filename; capture metadata records the actual viewport.
    destination = output/'centered-maps.json'
    temporary = destination.with_suffix(f'.{os.getpid()}.tmp')
    payload = dict(version=1, producer='ScreenGamePort/SavedImages', captures=captures, maps=views)
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    temporary.replace(destination)


@pytest.mark.parametrize(('region', 'total', 'kind'), [(3, 3, 'boss'), (5, 5, 'boss'), (3, 5, 'normal')])
def test_other_fights_do_not_require_third_area_transfer_evidence(region, total, kind):
    from types import SimpleNamespace
    from pcr_maa.labyrinth import screen_map
    from pcr_maa.labyrinth.config import Goal, Settings

    graph = dict(region=region, total_areas=total, current=0, edges=[[0, 1]], nodes=[
        dict(id=0, kind=None, active=False, box=[215, 262, 149, 166]),
        dict(id=1, kind=kind, active=True, box=[539, 366, 203, 141])], survey=dict(end=None))
    port = SimpleNamespace(settings=Settings((Goal(5, 1),), difficulty=3))
    assert screen_map.choose(port, dict(scene='map', map=graph), {}, None) == dict(type='move', target=1, kind=kind)
