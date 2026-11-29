from types import SimpleNamespace

import numpy as np
import pytest

from pcr_maa.labyrinth import scene
from test_labyrinth_recognition_perf_r50 import SceneContext
from test_labyrinth_screen_port import port


def classify(keys, *, expect_joined):
    context = SceneContext(keys)
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    args = SimpleNamespace(image=frame, custom_recognition_param={
        'probe_kinds': tuple(scene._RULES), 'expect_joined': expect_joined})
    return context.observer.analyze(context, args).detail, context.calls


@pytest.mark.parametrize('overlay', [None, *scene._THROUGH_JOINED[:-1], 'item_reward',
                                     'team', 'map', 'date_changed', 'disconnected'])
def test_invited_role_popup_keeps_global_priority(overlay):
    keys = set(scene._RULES['joined'][0])
    if overlay in ('date_changed', 'disconnected'):
        keys.add('DATE' if overlay == 'date_changed' else 'DISCONNECT')
    elif overlay:
        keys.update(scene._RULES[overlay][0])
    full, full_calls = classify(keys, expect_joined=False)
    fast, fast_calls = classify(keys, expect_joined=True)
    assert (fast['kind'], fast['payload']['score']) == (full['kind'], full['payload']['score'])
    if fast['kind'] == 'joined':
        assert fast['payload']['recognition_scope'] == 'joined_modal'
        assert not fast['payload']['global_scene_complete']
        assert len(fast_calls) < len(full_calls)
    else:
        assert fast['payload']['global_scene_complete']


@pytest.mark.parametrize('other', ['map', 'team', 'role_reward', 'event', None])
def test_missing_role_popup_finishes_original_same_frame_scan(other):
    keys = scene._RULES[other][0] if other else []
    full, full_calls = classify(keys, expect_joined=False)
    fallback, fallback_calls = classify(keys, expect_joined=True)
    assert fallback == full
    assert sorted(fallback_calls) == sorted(full_calls)


@pytest.mark.parametrize(('progress', 'hint'), [
    ({'pending_action': {'type': 'select_unit'}}, True),
    ({'last_action': {'type': 'select_unit'}, 'last_after': {'scene': 'joined'}}, True),
    ({'last_action': {'type': 'select_unit'}, 'last_after': {'scene': 'unit_choice'}}, False),
    ({'pending_action': {'type': 'close_joined'}, 'last_action': {'type': 'select_unit'},
      'last_after': {'scene': 'joined'}}, False),
    ({}, False),
])
def test_screen_owner_predicts_only_the_invitation_result(port, progress, hint):
    owner, writes, current, _ = port
    calls = []
    def observe(**options):
        calls.append(options)
        return current
    owner.runtime.observe = observe
    owner.set_progress(progress)
    owner.observe()
    assert len(calls) == 1 and bool(calls[0].get('expect_joined')) == hint
    assert set(calls[0]['probe_kinds']) == set(scene._RULES)
    assert writes == []
