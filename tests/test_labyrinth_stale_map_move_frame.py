"""Read a real route, then let the actual Maa click guard see a different map."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import screen_inventory_gold, screen_map
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.scene import MaaSceneRuntime
from pcr_maa.replay import SavedImages


def test_real_map_change_before_click_proves_no_input_started(tmp_path, monkeypatch):
    images = Path(__file__).with_name('data')
    controller = SavedImages([[native.read_image(images / 'labyrinth-map-portal-20261102.png')],
                              [native.read_image(images / 'labyrinth-map-ex-20261022-target.png')]])
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(native.RESOURCE, cpu_only=True)
    screen_inventory_gold.install(resource)
    tasker = native.bind(resource, controller)
    try:
        runtime = MaaSceneRuntime(tasker, stopped=lambda: False)
        port = SimpleNamespace(tasker=tasker, runtime=runtime, settings=Settings((Goal(1, 1),)))
        before = screen_map.observe(port, runtime.observe())
        action = screen_map.choose(port, before, {}, None)
        assert action['type'] == 'move' and action['kind'] == 'shop'
        controller.stage = 1
        with pytest.raises(native.NativeInputNotSent) as error:
            screen_map.dispatch(port, action, before)
        receipt = error.value.receipt
        proof = receipt['native_evidence']
        assert receipt['input_execution'] == 'not_sent' and receipt['tasker_inited']
        assert proof['source'] == 'native_task_events' and proof['entry'] == screen_map._MOVE
        assert proof['task_id'] == receipt['task_id'] and proof['complete'] and proof['finished']
        assert proof['recognition_failed'] and not proof['action_started']
        assert not controller.clicks and not controller.swipes
    finally:
        assert tasker.post_stop().wait().succeeded
