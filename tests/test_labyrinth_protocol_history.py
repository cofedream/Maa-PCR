"""Only the exclusive account worker can release detached Maa task records."""
from threading import Thread
from types import SimpleNamespace as NS

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import owned_runtime
from pcr_maa.labyrinth.batch import BatchStopped


@pytest.fixture
def worker(monkeypatch):
    clears = []
    actions = {'Watch': 'DoNothing', 'Click': 'Click', 'Pipeline': 'DoNothing'}

    def node(name):
        return dict(action={'type': actions[name]}, next=['Click'] if name == 'Pipeline' else [], rate_limit=0)

    control = owned_runtime.StopSignal(None, response_interval_ms=0)
    owner = owned_runtime.OwnedRuntime(NS(access_mode='protocol'), control, lambda _: None)
    owner.tasker = NS(resource=NS(get_node_data=node), running=False, stopping=False,
                      _own=True, clear_cache=lambda: clears.append('clear') or True)
    owner.exclusive_process = True
    monkeypatch.setattr(owned_runtime, '_HISTORY_INTERVAL', 3)
    return owner, control, clears


def test_clear_only_between_completed_observations(worker):
    owner, control, clears = worker
    owner._enable_protocol_history_limit()
    for entry in ['Watch', 'Click', 'Pipeline', 'Watch']:
        control.before_dispatch(owner.tasker, entry)
    with control.defer():
        control.before_dispatch(owner.tasker, 'Watch')
    borrowed = NS(**vars(owner.tasker))
    control.before_dispatch(borrowed, 'Watch')
    callback = Thread(target=control.before_dispatch, args=(owner.tasker, 'Watch'))
    callback.start()
    callback.join(3)
    assert not callback.is_alive() and not clears
    control.before_dispatch(owner.tasker, 'Watch')
    assert clears == ['clear']
    control.finish()
    assert control.history_owner is None


@pytest.mark.parametrize('fault', ['shared', 'non_owner', 'running', 'stopping', 'blocked',
                                   'receipt', 'debug', 'unavailable', 'cancelled'])
def test_history_preserved_when_unsafe(worker, monkeypatch, fault):
    owner, control, clears = worker
    tasker = owner.tasker
    if fault == 'shared':
        owner.exclusive_process = False
    elif fault == 'non_owner':
        tasker._own = False
    elif fault in ('running', 'stopping'):
        setattr(tasker, fault, True)
    elif fault == 'blocked':
        monkeypatch.setattr(native, 'tasker_blocked', lambda _: True)
    elif fault == 'receipt':
        tasker._pcr_receipt_interrupted = True
    elif fault == 'debug':
        tasker._pcr_debug_restore_failed = True
    elif fault == 'unavailable':
        del tasker.clear_cache
    owner._enable_protocol_history_limit()
    for i in range(3):
        if fault == 'cancelled' and i == 2:
            control.request()
            with pytest.raises(BatchStopped, match='stopped'):
                control.before_dispatch(tasker, 'Watch')
        else:
            control.before_dispatch(tasker, 'Watch')
    assert not clears


def test_rejected_cleanup_does_not_repeat_every_dispatch(worker):
    owner, control, clears = worker
    owner.tasker.clear_cache = lambda: clears.append('rejected') or False
    owner._enable_protocol_history_limit()
    for _ in range(5):
        control.before_dispatch(owner.tasker, 'Watch')
    assert clears == ['rejected']
