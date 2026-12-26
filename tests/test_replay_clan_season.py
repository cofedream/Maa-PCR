import json
from types import SimpleNamespace

import numpy as np
import pytest

from scripts import replay_clan_season as replay
from scripts.replay_clan_season import summarize
from pcr_maa import clan_battle_native as battle
from pcr_maa.clan_battle_calibration import load_calibration
from test_clan_battle_native import calibration, context_for, plan
from test_clan_opening import sampled_plan


def test_formal_owner_and_replay_can_call_the_same_frame_field_methods():
    from pcr_maa.clan_battle_daily_native import ClanBattleDailyPage
    box = [0, 0, 10, 10]
    word = {'text': '42', 'score': .99, 'box': box}
    seen = SimpleNamespace(hit=True, raw_detail={'best': word, 'filtered': [word]})
    context = SimpleNamespace(run_recognition=lambda node, image: seen,
                              get_node_data=lambda node: {'expected': '^42$', 'roi': box})
    for reader in (battle.ClanPageFields(), battle.ClanBattlePage({}, {}), ClanBattleDailyPage({}, {})):
        assert reader.hit(context, None, 'number')
        assert reader.word(context, None, 'number') == '42'


@pytest.mark.parametrize(('observations', 'status'), [
    ([], 'missing'),
    ([(True, True)], 'positive_only'),
    ([(False, False)], 'unverified'),
    ([(True, True), (False, False)], 'matched'),
    ([(True, True), (False, True)], 'changed'),
    ([(True, False), (False, False)], 'changed'),
    ([(True, True), (False, None)], 'unverified'),
    ([(True, None), (False, False)], 'unverified'),
])
def test_page_replay_status_requires_observed_positive_and_negative(observations, status):
    cases = [dict(page='target', expect=expected, matched=actual)
             for expected, actual in observations]
    assert summarize(cases, ['target', 'formation']) == {'target': status, 'formation': 'missing'}


def test_rejected_action_is_not_a_negative_page_sample():
    cases = [
        dict(page='formation', expect=True, matched=True),
        dict(page='formation', action='start', expect=False, matched=False),
    ]
    assert summarize(cases, ['formation']) == {'formation': 'positive_only'}


def test_labeled_daily_results_and_lobby_require_concrete_expected_values(tmp_path):
    cases = [
        dict(page='formal_result', expect=True, file='regular.png', damage=120000000),
        dict(page='carryover_result', expect=True, file='carry.png', damage=70000000),
        dict(page='formal_lobby', expect=True, file='lobby.png', slots=[9, 9, 10, 10, 10],
             remaining_count=0, carry_count=1),
        dict(page='carryover_result', expect=False, file='simulation.png'),
        dict(page='daily_counters', expect=True, file='lobby.png', remaining_count=0, carry_count=1)]
    manifest = tmp_path / 'frames.json'
    def write(rows):
        manifest.write_text(json.dumps(dict(period='2026-12', content_version='202612111840', cases=rows)),
                            encoding='utf8')
    write(cases)
    assert replay.load_cases(manifest)['cases'] == cases
    manifest.write_bytes(b'\xef\xbb\xbf' + manifest.read_bytes())
    assert replay.load_cases(manifest)['cases'] == cases
    for invalid in [dict(cases[0], damage=True), dict(cases[1], action='start'),
                    dict(cases[3], expect=True), dict(cases[2], slots=[9, 10]),
                    dict(cases[2], damage=0), dict(cases[2], action='open_clan'), dict(cases[2], carry_count=True),
                    dict(cases[2], remaining_count=4), dict(cases[0], carry_count=0),
                    dict(cases[4], slots=[9] * 5), {'file':'x', 'expect':True, 'page':'daily_counters'}]:
        write([invalid])
        with pytest.raises(ValueError):
            replay.load_cases(manifest)
    manifest.write_text('{"period":"2026-11",' + manifest.read_text('utf8')[1:], encoding='utf8')
    with pytest.raises(ValueError, match='duplicate'):
        replay.load_cases(manifest)


def test_result_frames_cannot_be_counted_as_positive_in_two_modes():
    first = dict(page='formal_result', expect=True, sha256='a' * 64)
    other = dict(page='carryover_result', expect=True, sha256='b' * 64)
    replay.check_result_labels([first, other, {**first, 'page': 'result', 'expect': False}])
    for page in ('carryover_result', 'result'):
        with pytest.raises(ValueError, match='result'):
            replay.check_result_labels([first, {**first, 'page': page}])


def test_strict_replay_exits_for_mismatch_or_unobserved_case_and_retains_default_reporting(monkeypatch):
    row = dict(file='test.png', page='result', expect=False, matched=False)
    monkeypatch.setattr(replay, 'replay', lambda *args: dict(cases=[row], pages={'result': 'unverified'}))
    flags = ['--profile', 'profile', '--frames', 'frames', '--output', 'result.json']
    replay.main([*flags, '--require-match'])
    for observation in (None, True):
        row['matched'] = observation
        replay.main(flags)
        with pytest.raises(SystemExit) as exc:
            replay.main([*flags, '--require-match'])
        assert exc.value.code == 2


def test_formal_replay_uses_only_readers_and_preserves_distinct_daily_and_simulation_rois():
    from pcr_maa import clan_battle_daily_native as daily
    plan = sampled_plan()
    profile = load_calibration(plan, capability='formal')
    owner = daily.require_daily_execution(profile, plan)
    for name in replay.DAILY_PAGES:
        nodes = replay.daily_nodes(profile, plan, name)
        assert nodes and all(node['action'] == 'DoNothing' for node in nodes.values())
        assert nodes == {key: owner[key] for key in nodes}
        if name == 'daily_counters':
            assert 'CBDaily_lobby_carry_count' in nodes and 'CBDailyBossRound5' not in nodes
        elif name == 'formal_lobby':
            assert 'CBDailyBossRound5' in nodes
        else:
            assert 'CBDaily_result_damage_verify' in nodes
            assert 'CBDaily_result_rejects_0' in nodes
        assert not any(key.startswith('CBField_') for key in nodes)


def test_read_only_counters_do_not_require_or_grant_daily_execution():
    plan = sampled_plan()
    profile = load_calibration(plan, capability='formal')
    daily = profile['daily']
    daily['version'] = 1
    del daily['execution']
    lobby = daily['pages']['lobby']
    for key in ['period', 'phase']:
        lobby['fields'].pop(key)
    nodes = replay.daily_nodes(profile, plan, 'daily_counters')
    hits = {f'CBDaily_lobby_labels_{index}' for index in range(len(lobby['labels']))}
    text = {'CBDaily_lobby_remaining_count': '0', 'CBDaily_lobby_carry_count': '1'}
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    case = dict(page='daily_counters', remaining_count=0, carry_count=1)
    observed = replay.observe_daily(context_for(nodes, text, hits), image, case, profile, '2026-10')
    assert observed == dict(matched=True, failed=[], fields={'remaining_count': 0, 'carry_count': 1})
    text['CBDaily_lobby_carry_count'] = '0'
    observed = replay.observe_daily(context_for(nodes, text, hits), image, case, profile, '2026-10')
    assert observed['failed'] == ['expected_carry_count']
    hits.add('CBDaily_lobby_rejects_0')
    assert not replay.observe_daily(context_for(nodes, text, hits), image, case, profile, '2026-10')['matched']
    for page in ['formal_lobby', 'formal_result', 'carryover_result']:
        with pytest.raises(ValueError, match='execution_calibration_missing'):
            replay.daily_nodes(profile, plan, page)


@pytest.mark.parametrize('page', ['formal_result', 'carryover_result'])
def test_formal_replay_rejects_simulation_reward_and_disagreeing_damage(page):
    plan = sampled_plan()
    profile = load_calibration(plan, capability='formal')
    nodes = replay.daily_nodes(profile, plan, page)
    hits = {'CBDaily_result_labels_0', 'CBDaily_result_labels_1'}
    text = {'CBDaily_result_damage': '120000000×3.2', 'CBDaily_result_damage_verify': '120000000×3.2'}
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    case = dict(page=page, damage=120000000)
    def observe(labels):
        return replay.observe_daily(context_for(nodes, text, labels), image, case, profile, '2026-10')
    assert observe(hits)['fields'] == {'damage': 120000000}
    for label in ['CBDaily_result_rejects_0', 'CBDaily_result_rejects_1']:
        assert not observe(hits | {label})['matched']
    text['CBDaily_result_damage_verify'] = '12000000×3.2'
    assert observe(hits)['failed'] == ['clan_battle_result_damage_mismatch']


@pytest.mark.parametrize('legacy', [True, False], ids=['legacy-v1', 'october-v2'])
def test_offline_page_and_start_guards_match_nodes_installed_by_owner(legacy, calibration, plan):
    if legacy:
        profile = calibration
    else:
        plan = sampled_plan()
        profile = load_calibration(plan)
    live_nodes = battle.calibration_pipeline(profile, plan)
    for page in profile['pages']:
        replay_nodes = battle.page_recognition_nodes(profile, plan, page)
        assert replay_nodes == {key: live_nodes[key] for key in replay_nodes}
    start = battle.action_label_node('start', profile['actions']['start'], plan)
    assert start == live_nodes['CBActionLabel_start']
    assert start['action'] == 'DoNothing'
    assert start['expected'] == '^(?:模拟战开始|开始模拟战|战斗开始)$'
