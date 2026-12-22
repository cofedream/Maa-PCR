"""A team edit can narrow one observation, never the next input or a restart."""
from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from pcr_maa.labyrinth import screen_formation as formation
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.scene import Scene, _RULES
from pcr_maa.labyrinth.screen_port import ScreenGamePort


def edit(monkeypatch, *, boss=False, ack=True):
    tasker = SimpleNamespace(controller=SimpleNamespace(cached_image=np.full((720, 1280, 3), 255, np.uint8)))
    port = object.__new__(ScreenGamePort)
    port.tasker, port.stop = tasker, lambda: False
    port._prepared, port._observations_since_history_trim = set(), 0
    port.progress = dict(owned_unit_ids=[100101, 100201])
    page = 'boss' if boss else 'battle'
    roster = ['1001', '1002']
    before = dict(scene='team', page=page, handler='battle', team_mode=page, tab=1 if boss else None,
                  selected=['1001'], visible=roster, roster=roster, roster_complete=True,
                  list_filter='ALL', frame='0' * 64)
    action = dict(type='formation_tab', target_tab=2) if boss else dict(
        type='formation_toggle', role='1002', adding=True)
    action.update(page=page, roster=roster)
    after = dict(before, selected=['1002'] if boss else roster, tab=2 if boss else None)
    port._latest, port._issued = deepcopy(before), ('battle', deepcopy(action))
    reads, scopes, clicks = [], [], []

    def run(suffix, params, *, input):
        assert input is True
        clicks.append(suffix)
        name = 'Units' + suffix
        return None, dict(native_ok=ack, tasker_inited=True, task_id=3,
                          nodes=[dict(name=name, completed=True, action=dict(name=name, success=True))])

    port._characters = SimpleNamespace(run=run, namespace='Units')
    def read(current, kind):
        assert current is port and kind == page
        reads.append(kind)
        return deepcopy(after if clicks else before)
    monkeypatch.setattr(formation, '_read', read)
    payload = dict(same_frame=True, frame_pixel_sha256=port._digest(), team_mode=page,
                   anchors={k: dict(score=.98) for k in (
                       'TEAM_TITLE', 'BOSS_MEMBER', 'BOSS_TAB1', 'BOSS_TAB2', 'BOSS_TAB3',
                       'MEMBERS_WORD', 'START_WORD')})
    def observe(*, probe_kinds):
        scopes.append(set(probe_kinds))
        return Scene('team' if scopes[-1] == set(_RULES) else payload.get('kind', 'team'), {}, payload)
    port.runtime = SimpleNamespace(observe=observe)
    port.dispatch(action, before)
    port.set_progress(dict(port.progress, pending=dict(id='edit', action=action, before=before), pending_action=action))
    return port, payload, scopes, reads, clicks, after


@pytest.mark.parametrize('boss', [False, True])
def test_acknowledged_edit_uses_one_fresh_scoped_observation_only(monkeypatch, boss):
    port, _, scopes, reads, clicks, after = edit(monkeypatch, boss=boss)
    seen = port.observe()
    assert seen == dict(after, frame=port._digest()) and port.is_current_observation(seen)
    assert len(scopes) == 1 and 'team' in scopes[0] and 'final_clear' not in scopes[0]
    assert len(reads) == 2 and len(clicks) == 1
    assert port.observe() == seen
    assert scopes[-1] == set(_RULES) and len(clicks) == 1


@pytest.mark.parametrize('miss', ['ack', 'resume', 'stale', 'action', 'roster'])
def test_missing_ownership_always_uses_the_full_classifier(monkeypatch, miss):
    port, _, scopes, _, clicks, _ = edit(monkeypatch, ack=miss != 'ack')
    if miss == 'resume':
        port._formation_edit = None
    elif miss == 'stale':
        port.progress['pending']['before'].update(frame='4' * 64)
    elif miss == 'action':
        port.progress['pending_action'] = dict(type='start_battle')
    elif miss == 'roster':
        port.progress.pop('owned_unit_ids')
    port.observe()
    assert scopes == [set(_RULES)] and len(clicks) == 1


@pytest.mark.parametrize('miss', ['frame', 'page', 'dim', 'title', 'mode', 'unchanged', 'partial'])
def test_unproven_team_edit_falls_back_without_resending(monkeypatch, miss):
    port, payload, scopes, _, clicks, after = edit(monkeypatch)
    if miss == 'frame':
        payload.update(frame_pixel_sha256='0' * 64)
    elif miss == 'page':
        payload.update(kind='unknown')
    elif miss == 'dim':
        port.tasker.controller.cached_image[:] = 90
        payload.update(frame_pixel_sha256=port._digest())
    elif miss == 'title':
        payload['anchors'].pop('TEAM_TITLE')
    elif miss == 'mode':
        payload['team_mode'] = 'boss'
        original = port.runtime.observe
        def observe(*, probe_kinds):
            if set(probe_kinds) == set(_RULES):
                payload['team_mode'] = 'battle'
            return original(probe_kinds=probe_kinds)
        port.runtime.observe = observe
    elif miss == 'unchanged':
        after['selected'] = ['1001']
    else:
        after['roster_complete'] = False
    port.observe()
    assert len(scopes) == 2 and scopes[-1] == set(_RULES) and len(clicks) == 1


@pytest.mark.parametrize('reason', ['date_changed', 'disconnected', 'stopped'])
def test_interrupts_do_not_fall_through_to_a_second_read(monkeypatch, reason):
    port, payload, scopes, reads, clicks, _ = edit(monkeypatch)
    payload['kind'] = reason
    if reason == 'stopped':
        port.stop = lambda: True
    with pytest.raises(BatchStopped, match=reason):
        port.observe()
    assert len(scopes) <= 1 and len(reads) == len(clicks) == 1
