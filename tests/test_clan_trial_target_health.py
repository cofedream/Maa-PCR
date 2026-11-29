from copy import deepcopy

import pytest

from pcr_maa.clan_trial_target_health import verified_simulation_health


def receipts(text):
    plan = dict(confirmed_for='job', period='2026-11', phase='D', boss=4)
    identity = dict(period='2026-11', phase='D', boss=4)
    observed = dict(text=text, calibration_id='cn', frame_pixel_sha256='a' * 64)
    detail = dict(identity, page='target', simulation=True, live_state='off', health_observation=observed)
    node = dict(name='CBAction_open_formation', completed=True, action={'success': True},
                recognition={'best': {'detail': detail}})
    action = dict(native_ok=True, tasker_inited=True, task_id=2, nodes=[node])
    ready = dict(evidence_kind='device_saved_frame', calibration_id='cn', open_formation=action)
    intent = dict(intent_id='id', confirmed_for='job', team_evidence=dict(native_evidence=ready))
    start = dict(task_id=5, nodes=[dict(name='CBStart', recognition={'best': {'detail': identity}})])
    report = dict(intent_id='id', result=dict(native_evidence=dict(ready=deepcopy(ready), start=start)))
    return report, intent, plan


@pytest.mark.parametrize('text,expected', [
    ('1,660,000,000 / 1,660,000,000', (1_660_000_000, 1_660_000_000)),
    ('229001 / 1660000000', (229001, 1_660_000_000)),
    ('1，234 / 2，345', (1234, 2345)), ('20/19', (None, None)), ('0/5', (None, None)),
    ('12,3/456', (None, None)), ('50', (None, None)), ('HP: 123/456', (None, None)),
])
def test_bound_numeric_health(text, expected):
    assert verified_simulation_health(*receipts(text)) == expected


def test_old_target_missing_reading_and_changed_prestart_target_stay_unknown():
    report, intent, plan = receipts('300/400')
    target = intent['team_evidence']['native_evidence']['open_formation']
    report['result']['native_evidence']['ready']['open_formation']['task_id'] = 1
    assert verified_simulation_health(report, intent, plan) == (None, None)
    del target['nodes'][0]['recognition']['best']['detail']['health_observation']
    report['result']['native_evidence']['ready']['open_formation'] = target
    assert verified_simulation_health(report, intent, plan) == (None, None)


def test_poststart_return_or_other_boss_is_not_prebattle_hp():
    report, intent, plan = receipts('300/400')
    start = report['result']['native_evidence']['start']
    start['nodes'][0]['recognition']['best']['detail']['boss'] = 3
    assert verified_simulation_health(report, intent, plan) == (None, None)
    start['nodes'][0]['recognition']['best']['detail']['boss'] = 4
    start['task_id'] = 1
    assert verified_simulation_health(report, intent, plan) == (None, None)


def test_november_d4_saved_simulation_target_reads_both_hp_on_the_formation_action():
    from pcr_maa import native
    from pcr_maa.clan_battle_calibration import load_calibration
    from pcr_maa.clan_battle_native import ClanBattlePage, _detail, calibration_pipeline
    from pcr_maa.labyrinth.game_session import game_session_pipeline
    from pcr_maa.replay import SavedImages
    from test_clan_opening import sampled_plan

    plan = dict(sampled_plan(), phase='D', boss=4, period='2026-11', content_version='202611131613')
    calibration = load_calibration(plan)
    callback = ClanBattlePage(plan, calibration)
    callback.bound = dict(period=plan['period'], boss=4)
    callback.current_page, callback.expected_page = 'boss_detail', 'target'
    nodes = calibration_pipeline(calibration, plan)
    node = 'CBAction_open_formation'
    nodes[node]['action'] = 'DoNothing'
    frame = native.ROOT / 'assets/resource/clan-battle-calibrations/cn-bilibili-202611131613/samples/d4-simulation.png'
    resource = native.load_resource()
    assert resource.register_custom_recognition('ClanBattlePage', callback)
    assert resource.override_pipeline(game_session_pipeline(int(plan['account_id'])))
    assert resource.override_pipeline(nodes)
    controller = SavedImages([[native.read_image(frame)]])
    tasker = native.bind(resource, controller)
    try:
        receipt = native.run(tasker, node)
        assert receipt['native_ok'] and not controller.clicks
        observation = _detail(receipt)['health_observation']
        assert observation['text'] == '1660000000/1660000000'
        assert observation['calibration_id'] == calibration['calibration_id']
    finally:
        stopped = native.stop_tasker(tasker)
        assert stopped['idle'] and stopped['stop_completed']
