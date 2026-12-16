"""Exercise real entry boundaries with a substitute SDK registry, never a controller."""
from types import SimpleNamespace
import gc
import weakref

import pytest

from pcr_maa import native, schedule


class Registry:
    def __init__(self, reject='', drop=''):
        self.reject, self.drop = reject, drop
        self.routes, self.removed = {}, []

    def register_custom_recognition(self, name, callback):
        if name == self.reject or name in self.routes:
            return False
        self.routes[name] = callback
        return True

    def unregister_custom_recognition(self, name):
        self.removed.append(name)
        del self.routes[name]  # SDK 5.16 removes its Python holder before returning the C result.
        if self.drop == 'raise:' + name:
            raise RuntimeError('native removal error')
        return name != self.drop

    register_custom_action = register_custom_recognition
    unregister_custom_action = unregister_custom_recognition


@pytest.mark.parametrize('reject,removed', [
    ('SchedulePage', []),
    ('ScheduleDecision', ['SchedulePage']),
    ('CollectSchedule', ['ScheduleDecision', 'SchedulePage']),
])
def test_schedule_reverts_only_successful_bindings(monkeypatch, reject, removed):
    owner, view = Registry(reject), Registry(reject)
    owner.routes[reject] = previous = object()
    monkeypatch.setattr(schedule, 'run', lambda *a: pytest.fail('partial dispatch'))
    with pytest.raises(RuntimeError, match='Cannot register'):
        schedule.inspect_schedule(SimpleNamespace(_resource_holder=owner, resource=view), start='home')
    assert owner.removed == removed and owner.routes == {reject: previous}
    assert not view.routes and not view.removed


@pytest.mark.parametrize('drop', ['CollectSchedule', 'raise:ScheduleDecision'])
def test_failed_removal_keeps_object_and_blocks_resource_reuse(monkeypatch, drop):
    owner, held = Registry(drop=drop), []
    tasker = SimpleNamespace(_resource_holder=owner, resource=owner)

    def fail(*args):
        held.append(weakref.ref(owner.routes[drop.split(':')[-1]]))
        raise ValueError('original failure')

    monkeypatch.setattr(schedule, 'run', fail)
    with pytest.raises(RuntimeError):
        schedule.inspect_schedule(tasker, start='schedule')
    assert owner.removed == ['CollectSchedule', 'ScheduleDecision', 'SchedulePage']
    gc.collect()
    assert held[0]() is not None
    with pytest.raises(RuntimeError, match='callback'):
        schedule.inspect_schedule(SimpleNamespace(_resource_holder=owner, resource=owner), start='home')
    assert len(held) == 1
    with pytest.raises(RuntimeError, match='blocked'):
        native.run(tasker, 'do_not_dispatch')


def test_quarantined_owner_cannot_release_an_inflight_reader(monkeypatch):
    owner = Registry()
    tasker = SimpleNamespace(_resource_holder=owner, resource=Registry())
    monkeypatch.setattr(native, '_BLOCKED_TASKERS', [])

    def fail(*args):
        native._BLOCKED_TASKERS.append(tasker)
        raise TimeoutError('callback still active')

    monkeypatch.setattr(schedule, 'run', fail)
    with pytest.raises(TimeoutError):
        schedule.inspect_schedule(tasker, start='home')
    assert not owner.removed and set(owner.routes) == {'CollectSchedule', 'SchedulePage', 'ScheduleDecision'}


def test_permanent_group_retains_callbacks_and_rolls_back_on_conflict():
    owner = Registry()
    tasker = SimpleNamespace(_resource_holder=owner, resource=Registry())
    with native.callback_scope(tasker, permanent=True) as bound:
        bound.register_custom_recognition('first', 1)
    with pytest.raises(RuntimeError, match='registration_failed:first'):
        with native.callback_scope(tasker, permanent=True) as bound:
            bound.register_custom_recognition('other', 2)
            bound.register_custom_recognition('first', 3)
    assert owner.removed == ['other'] and owner.routes == {'first': 1}

