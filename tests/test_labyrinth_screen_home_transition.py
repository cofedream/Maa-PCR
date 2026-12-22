from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import screen_account, screen_entry
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.scene import Scene


HOME = 'LabyHomeObserved'
SITE = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28'
FAILURE_PNG = 'image-0d25f4a8aff641bf81f403600ab87ea4.png'
FAILURE_HASH = '949bb3d35c649c88632f8e13701dd7c1953841e101a7a5627ec59ad5dc7439fa'


def miss(**overrides):
    proof = dict(source='native_task_events', entry=HOME, task_id=7, started=True, finished=True,
                 complete=True, recognition_failed=True, action_started=False)
    proof.update(overrides)
    return dict(task_id=7, tasker_inited=True, native_ok=False, nodes=[], native_evidence=proof)


def done():
    return dict(task_id=8, tasker_inited=True, native_ok=True, nodes=[dict(name=HOME, completed=True)])


@pytest.mark.parametrize('blocked', [False, True])
def test_map_preview_back_waits_out_home_fade_without_replaying_back(monkeypatch, blocked):
    entry = 'LabyClientResumeHomeObserved'
    calls = []

    def run(tasker, node):
        assert node == entry
        calls.append(node)
        if len(calls) == 1:
            return miss(entry=node, action_started=blocked)
        ready = done()
        ready['nodes'][0]['name'] = entry
        return ready

    monkeypatch.setattr(native, 'run', run)
    port = SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False)
    if blocked:
        with pytest.raises(BatchStopped, match='game_session_readback_unknown'):
            screen_account._wait(port, entry)
    else:
        screen_account._wait(port, entry)
    assert calls == [entry] * (1 if blocked else 2)


@pytest.mark.parametrize('initial', ['ready', 'loading'])
def test_ready_home_returns_immediately_and_clean_miss_only_reads_again(monkeypatch, initial):
    calls = []

    def run(tasker, node):
        assert node == HOME
        calls.append(node)
        return miss() if initial == 'loading' and len(calls) == 1 else done()

    monkeypatch.setattr(native, 'run', run)
    screen_account._wait(SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False), HOME)
    assert len(calls) == (2 if initial == 'loading' else 1)


@pytest.mark.parametrize('damage', [dict(entry='LabyHomeDepart'), dict(complete=False),
                                    dict(action_started=True), dict(task_id=8), dict(recognition_failed=False)])
def test_other_or_incomplete_sdk_evidence_cannot_retry(monkeypatch, damage):
    calls = []

    def run(tasker, node):
        assert node == HOME and not calls
        calls.append(node)
        return miss(**damage)

    monkeypatch.setattr(native, 'run', run)
    with pytest.raises(BatchStopped, match='game_session_readback_unknown'):
        screen_account._wait(SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False), HOME)
    assert calls == [HOME]


def test_cancellation_during_loading_stops_before_next_read(monkeypatch):
    calls = []

    def run(tasker, node):
        assert node == HOME and not calls
        calls.append(node)
        return miss()

    monkeypatch.setattr(native, 'run', run)
    with pytest.raises(BatchStopped, match='stopped'):
        screen_account._wait(SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: bool(calls)), HOME)
    assert calls == [HOME]


def test_sdk_exception_remains_a_failure_without_replaying_any_node(monkeypatch):
    calls = []

    def run(tasker, node):
        assert node == HOME and not calls
        calls.append(node)
        raise RuntimeError('SDK invocation failed')

    monkeypatch.setattr(native, 'run', run)
    with pytest.raises(RuntimeError, match='SDK invocation failed'):
        screen_account._wait(SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False), HOME)
    assert calls == [HOME]


@pytest.mark.parametrize('owner_budget', [7, 90])
def test_complete_misses_end_at_earlier_deadline_and_restore_owner_budget(monkeypatch, owner_budget):
    from pcr_maa.labyrinth.scene import OBSERVATION_TIMEOUT_SECONDS

    active = [10.0]
    expected = active[0] + min(owner_budget, OBSERVATION_TIMEOUT_SECONDS)
    owner_deadline = active[0] + owner_budget
    calls = []

    def run(tasker, node):
        assert node == HOME and active[0] < expected and native.RUN_DEADLINE.get() == expected
        calls.append(node)
        active[0] += 1
        return miss()

    monkeypatch.setattr(native, 'active_now', lambda: active[0])
    monkeypatch.setattr(native, 'run', run)
    token = native.RUN_DEADLINE.set(owner_deadline)
    try:
        with pytest.raises(BatchStopped, match='game_session_readback_unknown'):
            screen_account._wait(SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False), HOME)
        assert len(calls) == min(owner_budget, OBSERVATION_TIMEOUT_SECONDS) and active[0] == expected
        assert native.RUN_DEADLINE.get() == owner_deadline
    finally:
        native.RUN_DEADLINE.reset(token)


@pytest.mark.private_replay
def test_r190_comic_timeout_then_confirmed_active_42_home_without_input(monkeypatch):
    from pcr_maa.replay import SavedImages

    archived = SITE / 'integration/lab/app/.runtime/player-logs/labyrinth'
    loading = next((p for p in archived.glob('*/' + FAILURE_PNG) if sha256(p.read_bytes()).hexdigest() == FAILURE_HASH), None)
    stable = SITE / 'lab-onsite/frames/normalized/guild5-r190-home-identify-stopped.png'
    if loading is None or not stable.is_file():
        pytest.skip('Private R190 comic failure and stable 42-ticket home frames are unavailable')
    frames = [native.read_image(p) for p in (loading, stable)]
    images = SavedImages([[frames[0]]])
    resource = native.load_resource(cpu_only=True)
    tasker = native.bind(resource, images)
    tasker._resource_holder = resource
    port = SimpleNamespace(tasker=tasker, stop=lambda: False, progress={})
    run = native.run
    outcomes = []

    def read_with_one_transition(tasker, node, **kwargs):
        assert node == HOME
        receipt = run(tasker, node, **kwargs)
        outcomes.append(receipt['native_ok'])
        if len(outcomes) == 1:
            images.stages = [[frames[1]]]
            images.frame = 0
        return receipt

    try:
        screen_account._install(tasker)
        with monkeypatch.context() as active:
            active.setattr(native, 'run', read_with_one_transition)
            screen_account._wait(port, HOME)
        assert outcomes == [False, True]
        screen_entry.prepare(port)
        observed = screen_entry.observe(port, Scene('home', {}, {}))
        assert observed['run_active'] is True and observed['ticket_count'] == 42
        assert not images.clicks and not images.swipes
    finally:
        stopped = native.stop_tasker(tasker)
        assert stopped['idle'] and stopped['stop_completed']
