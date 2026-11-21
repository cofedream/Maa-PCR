"""Offline axis runner checks: bundled calibration, guarded pipeline, real frames.

These are synthetic/replay checks. They do not prove live training-ground input.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa import axis_calibration, axis_contract, axis_runner_native as module, native
from pcr_maa.replay import SavedImages

ROOT = Path(__file__).resolve().parents[1]
TEAM = [133101, 106701, 180601, 132001, 118101]


def document():
    units = TEAM
    return dict(version=1, units=list(units), stars=[5] * 5, battle_speed=2, auto=True,
        set_by_unit={str(units[0]): True, str(units[1]): False, str(units[2]): True,
                     str(units[3]): True, str(units[4]): False},
        axis=[dict(remaining_seconds=71, unit_id=units[2], action='ub', auto=None, set_by_unit={}),
              dict(remaining_seconds=32, unit_id=0, action='ub', auto=None,
                   set_by_unit={str(units[0]): True})])


def request_from_document(doc):
    names = {str(unit): '角色' + str(unit) for unit in doc['units']}
    request = dict(version=1, kind='axis_runner',
        units=[dict(unit_id=unit, name=names[str(unit)]) for unit in doc['units']],
        stars=list(doc['stars']), battle_speed=doc['battle_speed'], auto=doc['auto'],
        set_by_unit=dict(doc['set_by_unit']),
        axis=[dict(remaining_seconds=step['remaining_seconds'], unit_id=step['unit_id'],
                   name=names.get(str(step['unit_id']), 'BOSS'), action=step['action'],
                   auto=step['auto'], set_by_unit=dict(step['set_by_unit']))
              for step in doc['axis']],
        confirmed_for=axis_contract.fingerprint(doc), adapter='axis_runner_v1', execution_available=True)
    return axis_contract.validate_request(request)


@pytest.fixture(scope='module')
def calibration():
    return axis_calibration.load_calibration()


@pytest.fixture
def axis_request():
    return request_from_document(document())


@pytest.fixture(scope='module')
def resource():
    return native.load_resource()


def sample(calibration, page, name):
    for entry in calibration['samples']:
        if entry['page'] == page and entry['path'].endswith('/' + name):
            return native.read_image(ROOT / entry['path'])
    raise AssertionError('sample missing: ' + page + '/' + name)


def tasker_for(resource, images):
    controller = SavedImages(images)
    tasker = native.bind(resource, controller)
    return tasker, controller


class FrameContext:
    def __init__(self, hits=(), boxes=None, words=None):
        self.tasker = NS(stopping=False)
        self.hits = set(hits)
        self.boxes = boxes or {}
        self.words = words or {}

    def run_recognition(self, name, image):
        if name in self.boxes:
            return NS(hit=True, box=self.boxes[name], raw_detail={})
        if name in self.hits:
            return NS(hit=True, box=[0, 0, 1, 1], raw_detail={})
        if name in self.words:
            word = dict(text=self.words[name], score=.99, box=[10, 10, 20, 20])
            return NS(hit=True, box=word['box'], raw_detail=dict(filtered=[word], best=word))
        return NS(hit=False, box=None, raw_detail={})

    def get_node_data(self, name):
        return None


def argv(params, image):
    return NS(custom_recognition_param=json.dumps(params), image=image)


# --------------------------------------------------------------------------
# contract and document helpers used by the request fixture
# --------------------------------------------------------------------------
def test_request_fixture_recomputes_confirmation():
    doc = document()
    req = request_from_document(doc)
    assert req['confirmed_for'] == axis_contract.fingerprint(doc)
    assert axis_contract.slots_of(req) == list(reversed(TEAM))
    assert axis_contract.units_of(req) == TEAM


# --------------------------------------------------------------------------
# bundled calibration
# --------------------------------------------------------------------------
def test_bundled_calibration_loads_reviewed_frames(calibration):
    assert calibration['calibration_id'] == 'cn-bilibili-axis-training-20261121'
    assert calibration['frame_size'] == [1280, 720]
    pages = {entry['page'] for entry in calibration['samples']}
    assert {'boss_detail', 'formation', 'battle', 'paused', 'abandon', 'training_list',
            'character_detail'} <= pages


def test_calibration_schema_rejects_tampering(calibration, tmp_path):
    value = deepcopy(calibration)
    axis_calibration._validate(value, native.ROOT)  # baseline accepted
    mutations = {
        'profile_keys': lambda data: data.update(extra=True),
        'page_missing': lambda data: data['pages'].pop('battle'),
        'roi_outside': lambda data: data['pages']['boss_detail']['labels'][0].update(roi=[1200, 700, 200, 100]),
        'expected_unbounded': lambda data: data['pages']['formation']['labels'][0].update(expected='队伍编组'),
        'template_missing': lambda data: data['formation']['bottom'].update(template='missing.png'),
        'sample_digest': lambda data: data['samples'][0].update(sha256='0' * 64),
        'control_target': lambda data: data['pages']['paused']['controls'].update(auto=[0, 0, 0, 6]),
        'scroll_page': lambda data: data['actions']['characters_next'].update(page='battle'),
        'team_slots': lambda data: data['pages']['paused']['team_slots'].pop(),
    }
    for name, change in mutations.items():
        broken = deepcopy(value)
        change(broken)
        with pytest.raises(ValueError):
            axis_calibration._validate(broken, native.ROOT)


def test_calibration_loader_rejects_changed_index(tmp_path):
    root = tmp_path / 'root'
    index = root / axis_calibration.INDEX_PATH
    index.parent.mkdir(parents=True)
    index.write_text('{"version":1,"entries":[]}', encoding='utf-8')
    with pytest.raises(ValueError, match='axis_calibration_file_changed'):
        axis_calibration.load_calibration(root=root)
    index.unlink()
    with pytest.raises(RuntimeError, match='axis_calibration_missing'):
        axis_calibration.load_calibration(root=root)


def test_calibration_reading_a_template_verifies_digest(tmp_path):
    target = tmp_path / 'frame.png'
    target.write_bytes(b'not-a-png')
    with pytest.raises(ValueError, match='axis_calibration_file_changed'):
        axis_calibration._read(tmp_path, 'frame.png', '0' * 64, limit=1024)


# --------------------------------------------------------------------------
# guarded pipeline
# --------------------------------------------------------------------------
def test_pipeline_keeps_every_input_guarded(calibration):
    nodes = module.build_pipeline(calibration)
    inputs = {name: node for name, node in nodes.items() if node['action'] != 'DoNothing'}
    expected = {'AXChallenge', 'AXCancel', 'AXAbandon', 'AXAbandonConfirm', 'AXDetailConfirm',
        'AXStartBattle', 'AXEditTeam', 'AXOpenMenu', 'AXOpeningAuto', 'AXOpeningSet', 'AXOpeningSpeed',
        'AXOpeningResume', 'AXScrollTop', 'AXScrollNext'}
    assert set(inputs) == expected
    for name, node in inputs.items():
        if node['action'] in ('Click',):
            assert node.get('max_hit') == 1, name
        if name == 'AXOpenMenu':
            assert node['recognition'] == 'And' and node['target'] == [1204, 31, 6, 6]
        elif node['action'] == 'Swipe':
            assert node['recognition'] == 'Custom' and node['duration'] == 250
            module._roi(node['begin'])
            module._roi(node['end'])
        else:
            assert node['recognition'] == 'Custom' and node['custom_recognition'] == 'AxisCharacters', name
            assert node['target'] is True
    for name in ('AXPage_boss_detail', 'AXPage_formation', 'AXPage_battle', 'AXPage_paused',
                 'AXPage_abandon', 'AXPage_training_list', 'AXPage_character_detail'):
        assert nodes[name]['recognition'] == 'And' and nodes[name]['all_of']
    assert all(node['action'] == 'DoNothing' for name, node in nodes.items() if name.startswith('AXLabel_'))


def test_parse_clock_accepts_only_hud_seconds():
    assert module.parse_clock('1:30') == 90
    assert module.parse_clock('0:05') == 5
    assert module.parse_clock('1：28') == 88
    for text in ('90', '1:3', '2:00', '', None, 90, True):
        with pytest.raises(RuntimeError, match='clock_unknown'):
            module.parse_clock(text)


# --------------------------------------------------------------------------
# real saved frames
# --------------------------------------------------------------------------
def test_real_frames_match_their_pages(resource, calibration):
    tasker, _ = tasker_for(resource, [[sample(calibration, 'boss_detail', 'boss-detail.png')]])
    tasker.resource.override_pipeline(module.build_pipeline(calibration))
    try:
        assert native.run(tasker, 'AXPage_boss_detail')['native_ok'] is True
        assert native.run(tasker, 'AXPage_formation')['native_ok'] is False
    finally:
        tasker.post_stop().wait()


def test_formation_read_sees_known_and_unknown_slots(calibration, axis_request):
    characters = module.AxisCharacters(axis_request, calibration)
    image = sample(calibration, 'formation', 'formation.png')
    detail = characters.read_formation(FrameContext(hits={'AXPage_formation'}), image)
    # The sampled page holds one member outside the request team.
    assert detail['member_count'] == 1 and detail['unknown_count'] == 1
    assert detail['unit_ids'] == [None] * 5


def test_formation_read_verifies_five_unit_order(calibration, axis_request):
    characters = module.AxisCharacters(axis_request, calibration)
    image = sample(calibration, 'formation', 'formation-five.png')
    detail = characters.read_formation(FrameContext(hits={'AXPage_formation'}), image)
    assert detail['member_count'] == 5 and detail['unknown_count'] == 0
    assert detail['unit_ids'] == axis_contract.slots_of(axis_request)
    characters.require_slots(detail, page='formation')


def test_paused_read_reports_exact_opening_state(calibration, axis_request):
    characters = module.AxisCharacters(axis_request, calibration)
    context = FrameContext(hits={'AXPage_paused', 'AXPausedSpeed2'})
    before = characters.read_paused(context, sample(calibration, 'paused', 'paused-before.png'))
    assert before['unit_ids'] == axis_contract.slots_of(axis_request)
    assert before['sets'] == [False] * 5
    assert before['auto'] is True and before['battle_speed'] == 2
    after = characters.read_paused(FrameContext(hits={'AXPage_paused', 'AXPausedSpeed2'}),
        sample(calibration, 'paused', 'paused-after.png'))
    assert after['sets'] == [False, True, True, False, True]
    assert after['auto'] is True and after['battle_speed'] == 2


def test_battle_read_verifies_resumed_state(calibration, axis_request):
    characters = module.AxisCharacters(axis_request, calibration)
    context = FrameContext(hits={'AXPage_battle'}, words={'AXBattleClock': '1:23'})
    state = characters.read_battle(context, sample(calibration, 'battle', 'battle-five.png'))
    assert state['unit_ids'] == axis_contract.slots_of(axis_request)
    assert state['sets'] == [False, True, True, False, True]
    assert state['auto'] is True and state['paused'] is False
    assert state['remaining_seconds'] == 83


def test_opening_control_requires_expected_state(calibration, axis_request):
    characters = module.AxisCharacters(axis_request, calibration)
    image = sample(calibration, 'paused', 'paused-before.png')
    context = FrameContext(hits={'AXPage_paused', 'AXPausedSpeed2'})
    mismatch = characters.analyze(context, argv(dict(mode='opening_read', auto=False), image))
    assert mismatch is None
    hit = characters.analyze(context, argv(dict(mode='opening_read'), image))
    assert hit is not None and hit.detail['auto'] is True
    # A SET toggle is only offered for a slot whose measured value is `previous`.
    toggle = characters.analyze(context, argv(dict(mode='opening_set', slot=1, previous=False,
        desired=True), image))
    assert toggle is not None and toggle.box[0] == 403 + 116 * 1
    wrong = characters.analyze(context, argv(dict(mode='opening_set', slot=1, previous=True,
        desired=False), image))
    assert wrong is None
    auto = characters.analyze(context, argv(dict(mode='opening_auto', previous=True, desired=False), image))
    assert auto is not None and auto.box[:2] == [634, 473]


def test_action_mode_clicks_the_calibrated_label(calibration, axis_request):
    characters = module.AxisCharacters(axis_request, calibration)
    image = sample(calibration, 'boss_detail', 'boss-detail.png')
    context = FrameContext(hits={'AXPage_boss_detail'},
        boxes={'AXActionLabel_challenge': [1080, 600, 60, 30]})
    hit = characters.analyze(context, argv(dict(mode='action', action_name='challenge'), image))
    assert hit is not None and hit.box == [1110, 615, 1, 1]
    wrong = characters.analyze(FrameContext(hits={'AXPage_boss_detail'}),
        argv(dict(mode='action', action_name='challenge'), image))
    assert wrong is None


def test_recognition_rejects_wrong_frame_size(calibration, axis_request):
    characters = module.AxisCharacters(axis_request, calibration)
    assert characters.analyze(FrameContext(hits={'AXPage_formation'}),
        argv(dict(mode='read'), np.zeros((720, 720, 3), np.uint8))) is None
    assert characters.last_error is None or type(characters.last_error) is str


# --------------------------------------------------------------------------
# startup flow orchestration (no device)
# --------------------------------------------------------------------------
class FakeTasker:
    def __init__(self):
        self.resource = NS()
        self.controller = NS(cached_image=None)
        self.stopping = False
        self.inited = True


def runner_for(calibration, axis_request, tmp_path):
    return module.NativeAxisRunner(FakeTasker(), tmp_path, axis_request, calibration)


def test_startup_happy_path_sequence(calibration, axis_request, tmp_path):
    runner = runner_for(calibration, axis_request, tmp_path)
    events = []
    runner.configure = lambda: events.append('configure')

    def run(node, *, click=False):
        events.append(node)
        if node == 'AXStartBattle':
            runner.battle_start = 'sent'
        return dict(native_ok=True, nodes=[dict(name=node, completed=True)])

    runner.run = run
    pages = iter(['AXPage_boss_detail', 'AXPage_formation', 'AXPage_battle', 'AXPage_paused'])
    runner.wait = lambda names, *, seconds=30: next(pages)
    runner.form_team = lambda: dict(member_count=5, unit_ids=axis_contract.slots_of(axis_request))
    runner.read_clock = lambda: 89
    opening = dict(unit_ids=axis_contract.slots_of(axis_request), sets=[True] * 5, auto=True, battle_speed=2)
    runner._read_opening = lambda: dict(opening, sets=[False] * 5, auto=False, battle_speed=1)
    runner._apply_opening = lambda state: (opening, [dict(control='speed', previous=1, target=2)])
    runner.resume_battle = lambda final: dict(opening)
    result = runner.run_startup()
    assert result['outcome'] == 'complete' and result['supported_chain_complete'] is True
    assert result['pause_seconds'] == 89 and result['battle_start'] == 'sent'
    assert events[:4] == ['configure', 'AXChallenge', 'AXStartBattle', 'AXOpenMenu']
    assert result['cleanup'] is None


def test_startup_rejects_wrong_start_page(calibration, axis_request, tmp_path):
    runner = runner_for(calibration, axis_request, tmp_path)
    runner.configure = lambda: None
    runner.wait = lambda names, *, seconds=30: 'AXPage_formation'
    result = runner.run_startup()
    assert result['outcome'] == 'stopped'
    assert result['error'] == 'axis_runner_start_page_invalid:AXPage_formation'
    assert result['cleanup'] is None and result['inputs'] == []


def test_startup_stops_on_missed_opening_window(calibration, axis_request, tmp_path):
    runner = runner_for(calibration, axis_request, tmp_path)
    runner.configure = lambda: None
    runner.form_team = lambda: dict(member_count=5)
    calls = []

    def run(node, *, click=False):
        calls.append(node)
        if node == 'AXStartBattle':
            runner.battle_start = 'sent'
        return dict(native_ok=True, nodes=[])

    runner.run = run
    pages = iter(['AXPage_boss_detail', 'AXPage_formation', 'AXPage_battle'])
    runner.wait = lambda names, *, seconds=30: next(pages)
    runner.read_clock = lambda: 80
    runner.cleanup = lambda: calls.append('cleanup') or dict(attempted=True, page='AXPage_training_list')
    result = runner.run_startup()
    assert result['outcome'] == 'stopped'
    assert result['error'] == 'axis_runner_opening_window_missed:80'
    assert 'cleanup' in calls
    assert result['cleanup'] == dict(attempted=True, page='AXPage_training_list')


def opening_state(axis_request, *, sets, auto, speed):
    return dict(unit_ids=axis_contract.slots_of(axis_request), sets=list(sets), auto=auto,
        battle_speed=speed, paused=True)


def test_apply_opening_orders_and_reads_back(calibration, axis_request, tmp_path):
    runner = runner_for(calibration, axis_request, tmp_path)
    target_sets = {unit: axis_request['set_by_unit'][str(unit)] for unit in axis_contract.units_of(axis_request)}
    display = axis_contract.slots_of(axis_request)
    initial = opening_state(axis_request, sets=[False] * 5, auto=True, speed=1)
    final = opening_state(axis_request, sets=[target_sets[unit] for unit in display], auto=True, speed=2)
    calls = []

    def toggle(node, *, params, confirmed):
        calls.append((node, dict(params), dict(confirmed)))
        return dict(confirmed)

    runner._toggle = toggle
    runner._read_opening = lambda: final
    result, actions = runner._apply_opening(initial)
    assert result == final
    # AUTO is already on, so only the false-target slots and the speed change are sent.
    assert [call[0] for call in calls] == ['AXOpeningSet', 'AXOpeningSet', 'AXOpeningSet', 'AXOpeningSpeed']
    assert [call[1]['slot'] for call in calls[:3]] == [1, 2, 4]
    assert all(call[1]['auto'] is True for call in calls)
    assert actions[-1] == dict(control='speed', previous=1, target=2)


def test_apply_opening_disables_auto_before_set_changes(calibration, tmp_path):
    doc = document()
    doc['auto'] = False
    manual_request = request_from_document(doc)
    runner = runner_for(calibration, manual_request, tmp_path)
    display = axis_contract.slots_of(manual_request)
    target = [manual_request['set_by_unit'][str(unit)] for unit in display]
    initial = opening_state(manual_request, sets=[not value for value in target], auto=True, speed=2)
    final = opening_state(manual_request, sets=target, auto=False, speed=2)
    calls = []
    runner._toggle = lambda node, *, params, confirmed: calls.append((node, dict(params))) or dict(confirmed)
    runner._read_opening = lambda: final
    _, actions = runner._apply_opening(initial)
    assert calls[0][0] == 'AXOpeningAuto' and calls[0][1]['desired'] is False
    assert [action['control'] for action in actions] == ['auto'] + ['set'] * 5


def test_apply_opening_stops_on_readback_mismatch(calibration, axis_request, tmp_path):
    runner = runner_for(calibration, axis_request, tmp_path)
    initial = opening_state(axis_request, sets=[False] * 5, auto=False, speed=1)
    def invalid(node, *, params, confirmed):
        raise RuntimeError('axis_runner_switch_readback_unknown')
    runner._toggle = invalid
    with pytest.raises(RuntimeError, match='axis_runner_switch_readback_unknown'):
        runner._apply_opening(initial)


def test_cleanup_abandons_a_paused_battle(calibration, axis_request, tmp_path):
    runner = runner_for(calibration, axis_request, tmp_path)
    events = []
    pages = iter(['AXPage_paused', 'AXPage_abandon', 'AXPage_training_list'])
    runner.choose = lambda names, timeout=4000: events.append('choose') or next(pages)
    runner.run = lambda node, *, click=False: events.append(node) or dict(native_ok=True, nodes=[])
    runner.wait = lambda names, *, seconds=30: pages_next(names)
    seen = []

    def pages_next(names):
        seen.append(names)
        return names[0]

    evidence = runner.cleanup()
    assert evidence == dict(attempted=True, page='AXPage_training_list')
    assert events == ['choose', 'AXAbandon', 'choose', 'AXAbandonConfirm', 'choose']







# --------------------------------------------------------------------------
# owner channel bounds and child stream encoding
# --------------------------------------------------------------------------
def max_size_request():
    doc = document()
    doc['axis'] = [dict(remaining_seconds=89 - (index % 90), unit_id=TEAM[index % 5] if index % 7 else 0,
        action='ub', auto=(None if index % 3 else bool(index % 2)),
        set_by_unit={str(unit): bool((index + offset) % 2) for offset, unit in enumerate(TEAM)})
        for index in range(90)]
    # Keep the step seconds non-increasing for the contract.
    for index, step in enumerate(doc['axis']):
        step['remaining_seconds'] = 89 - index // 2
    return request_from_document(doc)


def test_owner_channel_line_bound_covers_a_max_axis_grant():
    from pcr_maa import alpha_owner
    request = max_size_request()
    line = 'pcr-owner-request:' + json.dumps(dict(root_task_id=1, controller_uuid='u', combination=request),
        ensure_ascii=False, allow_nan=False) + '\n'
    assert len(line) < alpha_owner.MAX_LINE
    assert len(line.encode('utf-8')) < 64 * 1024


def test_owner_child_decodes_utf8_pipes(monkeypatch):
    import importlib.util
    from types import SimpleNamespace
    spec = importlib.util.spec_from_file_location('axis_owner_launcher', ROOT / 'scripts/start-alpha-owned-agent.py')
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    calls = []

    def recorder(name):
        return SimpleNamespace(reconfigure=lambda **kwargs: calls.append((name, kwargs)))

    streams = {name: recorder(name) for name in ('stdin', 'stdout', 'stderr')}
    for name, stream in streams.items():
        monkeypatch.setattr(launcher.sys, name, stream)
    launcher.bind_utf8_streams()
    assert {(name, kwargs['encoding']) for name, kwargs in calls} == {
        ('stdin', 'utf-8'), ('stdout', 'utf-8'), ('stderr', 'utf-8')}
    assert all(kwargs['errors'] == 'strict' for _, kwargs in calls)
