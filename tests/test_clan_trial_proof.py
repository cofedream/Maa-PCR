"""Offline evidence qualification. These generated observations are test fixtures."""
from copy import deepcopy
import json

import pytest

from pcr_maa.clan_battle import OPERATION, execute_simulation
from pcr_maa.clan_trial_proof import read_trials
from pcr_maa.preset_execution import Journal
from test_clan_battle import plan, Port, reading, bind


def native_node(name, task, detail):
    return dict(native_ok=True, tasker_inited=True, task_id=task, nodes=[
        dict(name=name, completed=True, action=dict(success=True), recognition=dict(best=dict(detail=detail)))])


class CompletedPort(Port):
    def verify_team(self, plan):
        from pcr_maa.labyrinth.profile import PROFILE_NODE, _LABELS

        labels = []
        texts = ('简介', '生成简介', '变更角色', '玩家ID', plan['account_id'], 'ID复制')
        for (label, (roi, _)), text in zip(_LABELS.items(), texts):
            word = dict(text=text, score=1, box=roi)
            labels.append(dict(name=label, algorithm='OCR', box=roi, detail=dict(all=[word], filtered=[word], best=word)))
        self.formation = dict(reading(plan), page='formation', member_count=5)
        self.ready = dict(formation=self.formation, account=dict(native_ok=True, tasker_inited=True, task_id=1, nodes=[
            dict(name=PROFILE_NODE, completed=True, recognition=labels, action=dict(name=PROFILE_NODE, success=True, raw={}))]))
        return reading(plan, native_evidence=self.ready)

    def start_and_read(self, plan):
        result = super().start_and_read(plan)
        target = {key: value for key, value in reading(plan).items() if key in ('boss', 'phase', 'period', 'simulation')}
        self.result = native_node('CBPage_result', 3, dict(target, page='result', damage=result['damage']))
        checked_again = deepcopy(self.ready)
        checked_again['formation']['boxes'] = [[10, 20, 50, 30]]
        result['native_evidence'] = dict(ready=checked_again, result=self.result, start=native_node('CBStart', 2, self.formation))
        result['result_evidence'] = self.result
        settings = result['settings_evidence']
        settings['battle_speed'] = 2
        for key in ('observation', 'opening_evidence'):
            settings[key].update(battle_speed=2, same_frame=True, source='maa', frame_pixel_sha256='a'*64)
        return result

    def return_to_target(self, plan):
        target = reading(plan, page='target', return_verified=True)
        target['native_evidence'] = dict(before=self.result, action=native_node('CBAction_return_to_target', 4, {}),
            target=native_node('CBPage_target', 5,
            {k: target[k] for k in ('boss', 'phase', 'period', 'simulation', 'page')}))
        return target


@pytest.fixture
def trial(tmp_path, plan, request):
    plan['phase'] = getattr(request, 'param', 'B')
    bind(plan)
    runtime = tmp_path / '.runtime'
    journal = Journal(runtime / 'clan-battle-simulation-work/ledger')
    measured = execute_simulation(CompletedPort(plan), journal, plan)
    assert measured['return_verified']
    directory = runtime / 'supported-daily-work' / ('run-' + 'd'*32)
    directory.mkdir(parents=True)
    report = dict(outcome='complete', supported_chain_complete=True, trial_plan=plan, selected_modules=[OPERATION],
                  steps=[dict(name=OPERATION, status='complete', result=measured)])
    path = directory / 'report.json'
    path.write_text(json.dumps(report), encoding='utf-8')
    return tmp_path, plan, path, report


def test_qualified_simulation_requires_return_and_journal(trial):
    repository, plan, path, report = trial
    row = read_trials(repository, {'job': plan})['job']
    assert row == dict(kind='simulation', intent_id=report['steps'][0]['result']['intent_id'],
                       damage=12345678, hp_limit=None)
    assert read_trials(repository, {'job': plan}, battle_speed=1) == {}
    path.unlink()
    assert read_trials(repository, {'job': plan}) == {}


@pytest.mark.parametrize('trial', ['BC'], indirect=True)
def test_one_phase_cannot_qualify_an_unrestricted_two_phase_job(trial):
    repository, plan, _, _ = trial
    assert read_trials(repository, {'bc-job': plan}) == {}


@pytest.mark.parametrize('fault', ['screenshot', 'no_return', 'wrong_boss', 'reused_return', 'wrong_return_before', 'missing_return_click',
                                  'wrong_intent', 'damage', 'unverified_chain'])
def test_incomplete_or_substituted_simulation_is_not_eligible(trial, fault):
    repository, plan, path, outer = trial
    report = outer['steps'][0]['result']
    returned = report['return_evidence']
    if fault == 'screenshot':
        returned['native_evidence'] = {'screenshot': 'return.png'}
    elif fault == 'no_return':
        report['return_verified'] = False
    elif fault == 'wrong_boss':
        returned['native_evidence']['target']['nodes'][0]['recognition']['best']['detail']['boss'] = 1
    elif fault == 'reused_return':
        returned['native_evidence']['target']['task_id'] = 1
    elif fault == 'wrong_return_before':
        returned['native_evidence']['before'] = {}
    elif fault == 'missing_return_click':
        returned['native_evidence']['action']['nodes'][0]['action']['success'] = False
    elif fault == 'wrong_intent':
        report['intent_id'] = 'e'*32
    elif fault == 'damage':
        report['damage'] += 1
    else:
        outer['supported_chain_complete'] = False
    path.write_text(json.dumps(outer), encoding='utf-8')
    assert read_trials(repository, {'job': plan}) == {}


def test_torn_later_event_does_not_hide_a_previous_complete_trial(trial):
    repository, plan, _, _ = trial
    journal = repository / '.runtime/clan-battle-simulation-work/ledger/transactions.jsonl'
    with journal.open('ab') as stream:
        stream.write(b'{"state":"in_flight"')
    assert read_trials(repository, {'job': plan})['job']['damage'] == 12345678


def test_damaged_earlier_event_does_not_hide_a_later_complete_pair(trial):
    repository, plan, _, _ = trial
    journal = repository / '.runtime/clan-battle-simulation-work/ledger/transactions.jsonl'
    journal.write_bytes(b'{torn}\n' + journal.read_bytes())
    assert read_trials(repository, {'job': plan})['job']['damage'] == 12345678


@pytest.mark.parametrize(('hp', 'maximum', 'expected'), [
    (12345678, 15000000, 12345678), (12345678, 12345678, None), (12345678, None, None),
    (12000000, 15000000, None), (13000000, 15000000, None),
])
def test_only_damage_at_the_observed_partial_hp_limit_counts_as_capped(trial, monkeypatch, hp, maximum, expected):
    repository, plan, _, _ = trial
    monkeypatch.setattr('pcr_maa.clan_trial_proof.verified_simulation_health', lambda *_: (hp, maximum))
    assert read_trials(repository, {'job': plan})['job']['hp_limit'] == expected


def test_preexisting_report_binds_original_settings_and_other_invalid_job_does_not_hide_it(trial):
    repository, plan, path, outer = trial
    outer.pop('trial_plan')
    path.write_text(json.dumps(outer), encoding='utf-8')
    assert not read_trials(repository, {'job': plan})
    settings = repository / '.runtime/alpha-agent/settings'
    settings.mkdir(parents=True)
    (settings / ('e'*32 + '.json')).write_text(json.dumps({OPERATION: plan}), encoding='utf-8')
    other = deepcopy(plan)
    other['boss'] += 1
    rows = read_trials(repository, {'invalid': other, 'job': plan})
    assert set(rows) == {'job'} and rows['job']['damage'] == 12345678
