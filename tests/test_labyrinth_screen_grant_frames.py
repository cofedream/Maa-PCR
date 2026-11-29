"""Read the saved guild-five opening with the real map recognizer and clock."""
from hashlib import sha256
import json
from pathlib import Path
from time import sleep

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import screen_account
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.opening import POST_GRANT_MAP_STABILITY_SECONDS
from pcr_maa.labyrinth.screen_port import ScreenGamePort
from pcr_maa.labyrinth.screen_run import _advance
from pcr_maa.replay import SavedImages


@pytest.mark.private_replay
@pytest.mark.parametrize('viewport', ['initial', 'centered'])
def test_original_guild_five_grant_waits_then_reads_four_roles_without_an_input(tmp_path, monkeypatch, viewport):
    onsite = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-onsite'
    checkpoint = onsite / 'audit/guild5-opening_joined_close-r30-private.json'
    images = [onsite / 'frames/normalized' / f'guild5-after-three-join-map-{suffix}-07c.png'
              for suffix in ('or-effect', 'stable')]
    if viewport == 'centered':
        images = [onsite / 'frames/normalized/guild5-restored-active-07d.png',
                  onsite / 'frames/normalized/guild5-centered-map-07e-four-03.png',
                  onsite / 'frames/normalized/guild5-centered-map-07e-four-00.png']
    if not all(path.is_file() for path in (checkpoint, *images)):
        pytest.skip('requires the original guild-five R30 checkpoint and two CN map captures')
    if viewport == 'centered':
        assert [sha256(image.read_bytes()).hexdigest() for image in images] == [
            'fb72a253ab1d34bc28b19d1860b27522095d8ff34167f6a204439b6d237827cf',
            '37a702a16c28f9e68414e8b4815fbca6357f7c21af66544fc123d8ccbb68a1b3',
            '1eac3fcf2378ee6d89b37bcc76efb8f9be66cea409905c3fb21f1977eeec7a36']
    assert sha256(checkpoint.read_bytes()).hexdigest() == 'ed533c587bb304ec11b18de2dae063b44cba2a48ad7ec8bdfcc27a371dabb3e5'
    row = json.loads(checkpoint.read_bytes())
    pending = row['pending']
    action, before, state = pending['action'], pending['before'], row['state']
    assert row['revision'] == 30 and action['joined_ids'] == before['joined_ids'] == [106801]
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    controller = SavedImages([[native.read_image(path)] for path in images])
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings.parse(row['settings']), 'cn-bilibili', lambda: False)
        port.set_progress(dict(state, pending=pending, pending_action=action))
        first = port.observe()
        assert first['scene'] == 'unknown' and first['opening_wait'] == 'grant_map_stability'
        assert not port.reconcile(action, before, first) and port.choose_action(first, state, None) is None
        controller.stage = 1
        screen_account._install(tasker)
        assert screen_account._page(port) == 'map'
        # Exercise the real timer separately from the capture timestamps. The centered
        # replay deliberately presents a partially occluded frame before a clear one.
        # The four production callbacks have a separate chronological regression.
        sleep(POST_GRANT_MAP_STABILITY_SECONDS)
        if viewport == 'centered':
            interrupted = port.observe()  # Same fork, with the left pillar partly covered by hair.
            assert not port.reconcile(action, before, interrupted)
            assert interrupted['opening_map_visible'] and interrupted['unit_count'] == 4
            assert not interrupted['opening_start_visible']
            controller.stage = 2
        stable = port.observe()
        assert stable['opening_grant_map_seconds'] >= POST_GRANT_MAP_STABILITY_SECONDS
        reads = stable['opening_grant_map_reads']
        assert len(set(reads)) == 2 and all(type(value) is int and value > 0 for value in reads)
        assert first['frame'] != stable['frame'] and stable['opening_grant_map_stable']
        assert port.reconcile(action, before, stable)
        assert (stable['gold'], stable['unit_count'], stable['relic_count']) == (2000, 4, 1)
        updated = _advance(state, action, before, stable)
        assert set(updated['owned_unit_ids']) == {101101, 109101, 117101, 106801}
        assert 'owned_relic_ids' not in updated  # The original R30 stored no observed relic identity.
        port.set_progress(updated)
        plan = port.choose_action(stable, updated, None)
        assert plan['type'] == 'inventory_relics_open'
        assert not controller.clicks and not controller.swipes
    finally:
        assert native.stop_tasker(tasker)['idle']
