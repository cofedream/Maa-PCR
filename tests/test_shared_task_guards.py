"""Read-only fixtures for shared guards. No device, credentials or native input."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa import native
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.team_execution import MaaTeam


@pytest.mark.parametrize('failure', ['install', 'input', 'restore', 'missing_result', 'none'])
def test_legacy_start_has_one_intent_and_preserves_a_confirmed_input(monkeypatch, failure):
    key = (7, 10201)
    node = 'LabyDynamicBattleStartOnce'
    events = []
    original = {'custom_recognition_param': {'mode': 'read'}}

    def override(update):
        assert list(update) == [node]
        if update[node] == original:
            events.append('restore')
            return failure not in ('restore', 'input')
        assert update[node] == {'custom_recognition_param': {'mode': 'start', 'expected_selected': ['1001']}}
        events.append('install')
        return failure != 'install'

    def run(tasker, name, *, reset_hits):
        assert name == node and reset_hits == (node,)
        events.append('input')
        if failure == 'input':
            raise RuntimeError('dispatch_unknown')
        return dict(native_ok=True, nodes=[dict(name=node, completed=True, action=dict(success=True))])

    def transaction(operation, fields, send):
        assert operation == 'battle_start' and fields == dict(enter_id=7, block_id=10201, team=['1001'])
        events.append('intent')
        result = send('a' * 32)
        assert result['input_action_verified'] and result['input_native']['native_ok']
        events.append('settled')
        return result

    def result(enter, block):
        events.append('result')
        return dict(verified=failure != 'missing_result', outcome='won', enter_id=enter, block_id=block)

    resource = NS(get_node_data=lambda _: original, override_pipeline=override)
    team = MaaTeam(NS(resource=resource), lambda **fields: fields, optimizer=object())
    team.prepared[key] = ['1001']
    batch = NS(checkpoint=lambda: None, transaction=transaction, observation=lambda record, **_: record)
    monkeypatch.setattr(native, 'run', run)
    errors = {'install': 'team_guard_failed', 'input': 'dispatch_unknown',
              'restore': 'team_guard_restore_failed', 'missing_result': 'battle_result_unknown'}
    if failure == 'none':
        assert team.start_once(batch, *key, result)['outcome'] == 'won'
    else:
        with pytest.raises(RuntimeError if failure == 'input' else BatchStopped, match=errors[failure]):
            team.start_once(batch, *key, result)
    with pytest.raises(BatchStopped, match='battle_already_attempted'):
        team.start_once(batch, *key, result)
    if failure == 'install':
        assert events == ['install', 'restore']
    elif failure == 'input':
        assert events == ['install', 'intent', 'input', 'restore']
    else:
        expected = ['install', 'intent', 'input', 'settled', 'restore']
        assert events == (expected if failure == 'restore' else expected + ['result'])


def test_clan_opening_builds_independent_controls_and_keeps_formal_bindings_separate():
    from pcr_maa.clan_battle_native import opening_control_nodes

    simulation = opening_control_nodes()
    formal = opening_control_nodes(formal=True)
    assert {k: formal[k] for k in simulation} == simulation
    assert formal.keys() - simulation.keys() == {
        'CBOpeningMatch', 'CBDailyOpeningBinding', 'CBDailyOpeningRetryBinding'}
    for k, node in formal.items():
        assert node['on_error'] == ['LabyDisconnect6002Observed']
        assert node['next'] == (['CBOpeningConfirmed'] if k in
            ('CBOpeningAuto', 'CBOpeningSet', 'CBOpeningSpeed') else [])
        if node['action'] == 'Click':
            assert node['max_hit'] == 1 and node['post_delay'] == 300
        else:
            assert node['action'] == 'DoNothing' and not node.get('max_hit')
    formal['CBOpeningAuto']['next'].clear()
    assert simulation['CBOpeningAuto']['next'] == ['CBOpeningConfirmed']


def test_clan_opening_refuses_partial_or_changed_controls():
    from pcr_maa.clan_battle_characters import opening_matches

    state = dict(unit_ids=[1, 2], sets=[False, True], auto=True, battle_speed=1, remaining_seconds=1)
    assert opening_matches(state, dict(mode='opening_read'))
    expected = dict(state, mode='opening_speed')
    assert opening_matches(state, expected)
    for k in ('unit_ids', 'sets', 'auto', 'battle_speed'):
        assert not opening_matches(state, {key: v for key, v in expected.items() if key != k})
    for k, v in [('unit_ids', [2, 1]), ('sets', [True, False]), ('auto', False),
                 ('battle_speed', True), ('remaining_seconds', True), ('remaining_seconds', 2)]:
        assert not opening_matches(state, dict(expected, **{k: v}))


def test_onekey_reads_reset_stale_data_and_distinguish_a_transition(monkeypatch):
    from pcr_maa import schedule_house, schedule_onekey

    reader = NS(last={'state': 'ready'})
    calls = []
    def run(node, *, limit=None):
        assert reader.last is None
        calls.append((node, limit))
        if len(calls) > 1:
            reader.last = dict(state='unknown', reason='still_loading')
        return {}
    monkeypatch.setattr(schedule_house, 'completed', lambda r, node: node == 'OneKeyExecSnapshot')
    once, read = schedule_onekey._snapshot_reads(reader, run)
    with pytest.raises(ValueError, match='capture_or_native_read_failed'):
        once()
    assert once(limit=3.5)['state'] == 'unknown'
    with pytest.raises(ValueError, match='still_loading'):
        read()
    assert calls == [('OneKeyExecRead', None), ('OneKeyExecRead', 3.5), ('OneKeyExecRead', None)]


@pytest.mark.parametrize('change', [
    {'task_id': True}, {'task_id': 0}, {'native_ok': 1}, {'tasker_inited': None},
    {'nodes': {}}, {'nodes': [None]}, {'nodes': []},
    {'nodes': [{'name': 'Other', 'completed': True}]},
    {'nodes': [{'name': 'Here', 'completed': True}] * 2},
])
def test_single_node_rejects_unbound_reads_even_during_passive_wait(change):
    from pcr_maa.labyrinth.readback import single_task_node

    receipt = dict(task_id=1, native_ok=True, tasker_inited=True, nodes=[dict(name='Here', completed=True)])
    assert single_task_node(receipt, 'Here') is receipt['nodes'][0]
    assert single_task_node({**receipt, **change}, 'Here', require_hit=False) is None
    receipt['nodes'][0]['completed'] = False
    assert single_task_node(receipt, 'Here') is None
    assert single_task_node(receipt, 'Here', require_hit=False) is receipt['nodes'][0]


def test_item_close_preserves_raw_observation_and_requires_a_new_signature():
    from pcr_maa.labyrinth.autoplay import MaaRunActions

    actions = MaaRunActions.__new__(MaaRunActions)
    actions.batch = object()
    seen = []
    raw = NS(kind='item_reward', native='frame')
    observed = NS(kind='item_reward', payload=dict(item_result_signature=('new',)))
    readings = iter([NS(payload={}), NS(payload=dict(item_result_signature=['previous'])), observed])
    actions.item_scene = lambda *args: next(readings)

    def wait(batch, allowed, **options):
        assert batch is actions.batch and allowed == {'item_reward', 'map'}
        assert options['reason'] == 'link_result_unknown' and options['timeout'] == 20
        assert options['source'] == 'item_reward' and options['acquisition_fields'] == {'reward_id': 42}
        seen.extend(options['accept'](raw) for _ in range(3))
        return raw

    actions.runtime = NS(wait_for=wait)
    result = actions._after_item_close(None, None, ('previous',), {'item_reward', 'map'},
        reason='link_result_unknown', acquisition_fields={'reward_id': 42})
    assert seen == [False, False, True] and result == (raw, observed)
