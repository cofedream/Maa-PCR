"""A failed native override can leave a subset of the nodes installed."""
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import links, relics, rewards
from pcr_maa.labyrinth.batch import BatchStopped


class Resource:
    def __init__(self, *results):
        self.calls = []
        self.results = iter(results)

    def get_node_data(self, key):
        return {"name": key, "expected": "original"}

    def override_pipeline(self, change):
        self.calls.append(change)
        result = next(self.results)
        if isinstance(result, BaseException):
            raise result
        return result


@pytest.fixture(params=["link", "relic", "role_reward"])
def guard(request):
    def create(resource):
        tasker = SimpleNamespace(resource=resource)
        if request.param == "link":
            return links.obtained_guard(tasker, "火", quantity=2)
        if request.param == "role_reward":
            return rewards.joined_guard(tasker, SimpleNamespace(words=[{"text": "步美"}]))
        return relics.obtained_guard(tasker, "红宝石", icon=True)
    return create


@pytest.mark.parametrize("error", [False, ValueError("install raised")])
def test_failed_install_rolls_back_all_originals_without_entering(guard, error):
    resource = Resource(error, True)
    with pytest.raises(ValueError if error else BatchStopped, match="install raised" if error else "_guard_failed"):
        with guard(resource):
            pytest.fail("input must not be sent after a partial install")
    assert len(resource.calls) == 2
    assert resource.calls[1] == {k: resource.get_node_data(k) for k in resource.calls[0]}


def test_missing_original_does_not_install(guard):
    resource = Resource()
    resource.get_node_data = lambda key: None
    with pytest.raises(BatchStopped, match="_guard_failed"):
        with guard(resource):
            pytest.fail("no original node to restore")
    assert not resource.calls


@pytest.mark.parametrize("failure", [False, RuntimeError("sdk refused")])
def test_restore_failure_cannot_erase_action_error(guard, failure):
    resource = Resource(True, failure)
    with pytest.raises(BatchStopped, match="unconfirmed_result"):
        with guard(resource):
            raise BatchStopped("unconfirmed_result")
    assert len(resource.calls) == 2


def test_restore_failure_alone_stops(guard):
    resource = Resource(True, False)
    with pytest.raises(BatchStopped, match="_guard_restore_failed"):
        with guard(resource):
            pass
    assert len(resource.calls) == 2
