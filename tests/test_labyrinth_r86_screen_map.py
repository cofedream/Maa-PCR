"""Replay the second battle and both camera positions from the real guild-five run."""
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest


def test_second_normal_battle_two_views_and_next_events(tmp_path, monkeypatch, record_property):
    directory = os.environ.get('PCR_LABYRINTH_GUILD5_MAP_DIR')
    if not directory:
        pytest.skip('requires the private second-battle checkpoint and the two camera views')
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from pcr_maa.labyrinth import screen_map
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_map_registration import landed_after_encounter
    from pcr_maa.labyrinth.screen_port import ScreenGamePort

    directory = Path(directory)
    archive = directory.parents[2]
    ledger = archive / 'lab-onsite/audit/guild5-close_joined-r86-private.json'
    checkpoint = json.loads(ledger.read_text(encoding='utf-8'))
    move = checkpoint['state']['move_target']
    assert checkpoint['revision'] == 86 and move['target'] == 4 and move['kind'] == 'normal'
    assert move['encounter']['scene'] == 'normal_challenge'
    assert move['map']['edges'] == [[1, 4], [1, 5]]
    assert [(screen_map._node(move['map'], uid)['kind'], screen_map._node(move['map'], uid)['active'])
            for uid in (4, 5, 6)] == [('normal', True), ('normal', True), ('normal', False)]
    captures = (
        (archive / 'integration/lab/app/.runtime/player-logs/labyrinth/3b13dd7babda45d3b5b7a449e22e0b72/'
         'image-56df86723d56497aa723cfa2a3452c7e.png',
         '629dcfbec60e708ee41fab9616c0ca69cd459fe11fca31a30840fff94f454be4'),
        (directory / 'guild5-second-battle-reward.png',
         'a57854ce4f9e9467efb1ccef69bf9da2d6b23212e352bdf7af640dd844a58920'),
        (directory / 'guild5-r86-return-centered.png',
         '999b12e914bdef4e9d3594c824889dbaaf68e86297959f3cc0cadfce06f52eb8'),
        (directory / 'guild5-r86-centered-independent-00.png',
         'f1d74a314f87ef85f6e51859f239df5aecfaf9be73c9f32f6de547be1e956e14'),
        (directory / 'guild5-r86-centered-independent-01.png',
         '97759d28f47e08fc715a3c6a30a1020dd7af061f212fbaca5323002eb45d0f46'),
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
        port.set_progress(checkpoint['state'])
        observed = []
        for index in range(len(captures)):
            controller.stage = index
            seen = port.observe()
            record_property('post_second_battle_map_' + str(index + 1), json.dumps(seen, separators=(',', ':')))
            assert seen['scene'] == seen.get('handler') == 'map'
            assert (seen['region'], seen['total_areas'], seen['gold'], seen['unit_count'], seen['relic_count']) == (1, 5, 3570, 9, 1)
            graph = seen['map']
            assert graph['actor_template'] == 'labyrista' and graph['frame_sha256'] == seen['frame']
            actor = screen_map._node(graph, graph['current'])
            assert abs(actor['box'][0] - (215 if index < 2 else 565)) <= 2
            proof = landed_after_encounter(move, graph)
            assert proof and proof['current'] == graph['current'] and proof['target'] == 4
            assert not landed_after_encounter(dict(move, target=5), graph)
            assert not landed_after_encounter(dict(move, target=6), graph)
            assert [screen_map._node(graph, uid)['kind'] for uid in seen['choices']] == ['event', 'event']
            observed.append(seen)
        assert len({view['frame'] for view in observed}) == len(captures)
        assert len({view['map_read_id'] for view in observed}) == len(captures)
        assert not controller.clicks and not controller.swipes
        # The owner replay consumes the same complete observations without running OCR again.
        dest = archive / 'lab-screen-run/joined-resume-r86/centered-maps.json'
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(version=1, producer='ScreenGamePort/SavedImages',
                       source_checkpoint_sha256=sha256(ledger.read_bytes()).hexdigest(),
                       captures=[dict(name=p.name, png_sha256=d) for p, d in captures[2:]], maps=observed[2:])
        temporary = dest.with_suffix(f'.{os.getpid()}.tmp')
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        temporary.replace(dest)
        last = observed[-1]
        action = screen_map.choose(port, last, {}, None)
        assert action == dict(type='move', target=last['choices'][0], kind='event')
        assert screen_map.dispatch(port, action, last)['native_ok']
        x, y, w, h = screen_map._node(last['map'], action['target'])['box']
        assert controller.clicks == [[x + w//2, y + int(h*.32 + .5)]]
    finally:
        assert tasker.post_stop().wait().succeeded
