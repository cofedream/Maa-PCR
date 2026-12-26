"""The protocol planner passively consumes two independent guarded map frames."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import relics, scene, score_assets, screen_inventory_gold
from pcr_maa.labyrinth.autoplay import MaaNodeNavigator, MaaRunActions, NodePixels
from pcr_maa.labyrinth.routes import Node, Route
from pcr_maa.replay import SavedImages


def frame(task_id, **values):
    native = dict(native_ok=True, tasker_inited=True, task_id=task_id,
                  nodes=[dict(name='LabyRelicBusinessMap', completed=True)])
    return dict(native=native, score_assets=values, status='observed', same_frame=True)


def test_counts_are_absolute_and_gold_can_be_zero():
    counts = dict(gold=0, unit_count=17, relic_count=3)
    first, second = frame(1, **counts), frame(2, **counts)
    first['values'] = second['values'] = {'守备': 15, '会心': 7}
    assert score_assets.consensus(first, second, known_units=17, known_relics=3) == dict(
        units=17, relics=3, gold=0, inventory_verified=True, gold_verified=True)
    assert score_assets.consensus(first, second, known_units=18, known_relics=4) == dict(
        gold=0, inventory_verified=False, gold_verified=True)
    assert score_assets.consensus(first, second, known_units=18) == dict(
        relics=3, gold=0, inventory_verified=False, gold_verified=True)
    assert score_assets.consensus(first, second, known_relics=4) == dict(
        units=17, gold=0, inventory_verified=False, gold_verified=True)


@pytest.mark.parametrize('bad', [None, {}, {'score_assets': [1]}, {'values': {'会心': 5}},
    dict(native=dict(native_ok=False, task_id=12), score_assets=dict(unit_count=3)),
    dict(native=dict(native_ok=1, task_id=12), score_assets=dict(unit_count=3)),
    frame(11, unit_count=3), frame(0, unit_count=3), frame(-1, unit_count=3),
    frame(True, unit_count=3), frame('12', unit_count=3)])
def test_missing_failed_or_reused_task_never_supplies_an_inventory(bad):
    good = frame(11, unit_count=3)
    for left, right in ((good, bad), (bad, good)):
        assert score_assets.consensus(left, right) == dict(inventory_verified=False, gold_verified=False)


def test_navigation_can_supply_the_second_guarded_read_only():
    one, two = frame(1, gold=1234), frame(2, gold=1234)
    two.pop('same_frame')
    two.pop('status')
    two['native']['nodes'][0]['name'] = 'LabyAutoplayTargetWithMarks'
    assert score_assets.consensus(one, two)['gold'] == 1234
    assert not score_assets.consensus(two, one)['gold_verified']
    two['native']['nodes'][0]['name'] = 'LabyAutoplayPreviewOnce'
    assert not score_assets.consensus(one, two)['gold_verified']


@pytest.mark.parametrize('change', ['dropped', 'multiple', 'miss', 'non_map', 'partial', 'copied'])
def test_malformed_map_job_cannot_certify_a_projection(change):
    one, two = frame(2, unit_count=3, relic_count=4), frame(3, unit_count=3, relic_count=4)
    if change == 'dropped':
        two['native']['tasker_inited'] = False
    elif change == 'multiple':
        two['native']['nodes'] *= 2
    elif change == 'miss':
        two['native']['nodes'][0]['completed'] = False
    elif change == 'non_map':
        two['native']['nodes'][0]['name'] = 'LabyRelicBusinessItem'
    elif change == 'partial':
        two['status'] = 'unknown'
    else:
        two['same_frame'] = False
    assert score_assets.consensus(one, two) == dict(inventory_verified=False, gold_verified=False)


@pytest.mark.parametrize('bad', [-1, 1.0, True, '1', None, 1000, 10_000_000])
def test_only_two_in_range_integers_can_agree(bad):
    invalid = dict(unit_count=bad, relic_count=bad)
    if bad != 1000:
        invalid['gold'] = bad
    for other in (invalid, dict(unit_count=1, relic_count=1, gold=1)):
        for a, b in ((invalid, other), (other, invalid)):
            assert score_assets.consensus(frame(1, **a), frame(2, **b)) == dict(
                inventory_verified=False, gold_verified=False)


def test_partial_or_conflicting_fields_are_independent():
    one = frame(3, gold=3450, unit_count=40, relic_count=12)
    assert score_assets.consensus(one, frame(4, gold=3440, unit_count=40, relic_count=12)) == dict(
        units=40, relics=12, inventory_verified=True, gold_verified=False)
    assert score_assets.consensus(one, frame(4, gold=3450, unit_count=38)) == dict(
        gold=3450, inventory_verified=False, gold_verified=True)


def test_map_guard_missing_and_rejected_optional_install_are_safe():
    nodes = []
    owner = SimpleNamespace(get_node_data=lambda _: None, override_pipeline=lambda data: nodes.append(data))
    assert score_assets.install(owner) is False and not nodes
    owner.get_node_data = lambda name: name == 'LabyMapFooterBright'
    assert score_assets.install(owner) is False and len(nodes) == 1
    assert not getattr(owner, '_labyrinth_score_assets_installed', False)
    assert len(nodes[0]) == 6 and all(row['action'] == 'DoNothing' for row in nodes[0].values())
    owner.override_pipeline = lambda data: nodes.append(data) is None
    assert score_assets.install(owner) and score_assets.install(owner)
    assert len(nodes) == 2


def test_read_failure_never_synthesizes_counts(monkeypatch):
    def fail(*args):
        raise RuntimeError('optional HUD unavailable')
    monkeypatch.setattr(screen_inventory_gold, 'read_map_status', fail)
    assert score_assets.read_status(None, object()) == {}


@pytest.mark.parametrize('kind', ['joined', 'shop_confirmation', 'move_confirmation', 'unknown'])
def test_overlay_cannot_use_counter_values_from_the_map_behind_it(kind, monkeypatch):
    image = SimpleNamespace(shape=(720, 1280, 3))
    def classify(name, frame, params):
        assert frame is image and name == scene.NODE
        return SimpleNamespace(hit=True, raw_detail={'kind': kind})
    observer = relics.RelicBusinessRecognition()
    observer.read_assets = True
    monkeypatch.setattr(score_assets, 'read_status', lambda *_: pytest.fail('map is obscured'))
    assert observer.analyze(SimpleNamespace(run_recognition=classify),
                            SimpleNamespace(image=image, custom_recognition_param='{"mode":"map"}')) is None


def test_protocol_pass_reuses_original_saved_map_jobs_and_resets_old_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    image = native.read_image(Path(__file__).parent / 'data/labyrinth-map-portal-20261102.png')
    replay = SavedImages([[image]])
    owner = native.load_resource(cpu_only=True)
    assert score_assets.install(owner)
    scene.install_scene(owner)
    tasker = native.bind(owner, replay)
    batch = SimpleNamespace(stopped=lambda: False, checkpoint=lambda: None,
                            settings=SimpleNamespace(policy=SimpleNamespace(mode='smart_score')))
    try:
        one = relics.read_map_relic_stacks(tasker, batch)
        two = relics.read_map_relic_stacks(tasker, batch)
        assert score_assets.consensus(one, two) == dict(
            units=31, relics=14, gold=4220, inventory_verified=True, gold_verified=True)
        assert replay.frame == 2
        batch.settings.policy.mode = 'stable'
        monkeypatch.setattr(score_assets, 'read_status', lambda *_: pytest.fail('unneeded HUD'))
        legacy = relics.read_map_relic_stacks(tasker, batch)
        assert legacy['native']['native_ok'] and 'score_assets' not in legacy
        assert legacy['values'] == one['values'] == two['values']
        assert not replay.clicks and not replay.swipes and replay.frame == 3
    finally:
        native.stop_tasker(tasker)


def test_fixed_slot_and_score_totals_share_the_second_navigation_frame(tmp_path, monkeypatch):
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    current = Node(20401, 2, 4, 1, 7, (20503, 20502, 20501))
    target = Node(20502, 2, 5, 2, 3, ())
    route = Route(7, (current, target), (
        current, Node(20503, 2, 5, 3, 2, ()), target, Node(20501, 2, 5, 1, 2, ())), 'protocol')
    image = native.read_image(Path(__file__).parent / 'data/labyrinth-map-ex-20261022-target.png')
    replay = SavedImages([[image]])
    owner = native.load_resource(cpu_only=True)
    tasker = native.bind(owner, replay)
    observations = []
    batch = SimpleNamespace(stopped=lambda: False, checkpoint=lambda: None, timings=None,
                            score=object(), observation=lambda value, **_: observations.append(value),
                            settings=SimpleNamespace(policy=SimpleNamespace(mode='smart_score')))
    try:
        runtime = scene.MaaSceneRuntime(tasker)
        pixels = NodePixels()
        pixels.collect = lambda *_: pytest.fail('fixed-slot search should still succeed')
        navigator = MaaNodeNavigator(tasker, pixels=pixels)
        actions = MaaRunActions(tasker, lambda **data: data, runtime, batch, None)
        location, _ = actions.calibrate_map(route, current, navigator=navigator)
        assert location['status'] == 'target_observed' and location['scan'] == 'fixed_slot'
        assert actions.score_observation == ((7, 20401), dict(
            units=14, relics=3, gold=4290, inventory_verified=True, gold_verified=True))
        assert actions.calibrate_map(route, current, navigator=navigator) is None
        assert len(observations) == 1
        assert observations[0]['relic_map_stacks'] == {'加速': 2, '强化': 1, '守备': 1}
        assert replay.frame == 2 and not replay.clicks and not replay.swipes
    finally:
        native.stop_tasker(tasker)
