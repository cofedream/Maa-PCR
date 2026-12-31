"""Battle polling short-circuits recognition while retaining result evidence."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa.labyrinth import autoplay, scene
from test_labyrinth_recognition_perf_r50 import SceneContext
from test_labyrinth_upstream_scene_reuse import Batch, Runtime, actions, owner, receipt


def recognize(keys, *, scoped):
    context = SceneContext(keys)
    context.observer.specs = scene._anchors()
    result = context.observer.analyze(context, NS(image=np.zeros((720, 1280, 3), np.uint8),
        custom_recognition_param=dict(probe_kinds=list(scene._RULES)) if scoped else {}))
    return result.detail, context.calls


def test_battle_poll_uses_all_page_rules(monkeypatch):
    class Poll(Runtime):
        def observe(self, timeout=scene.OBSERVATION_TIMEOUT_SECONDS, *, probe_kinds=None, expect_battle=False):
            assert expect_battle
            assert set(probe_kinds or ()) == set(scene._RULES)
            return super().observe(timeout)

    runtime = Poll([scene.Scene('battle', receipt(), {}), scene.Scene('battle_victory', receipt(), {})])
    monkeypatch.setattr(autoplay.native, 'run', lambda *a, **kw: receipt())
    result = actions(runtime, Batch(), owner()).start_battle(NS(enter_id=7), NS(block_id=101, block_type=2))
    assert result['outcome'] == 'won' and runtime.reads == 2


@pytest.mark.parametrize('key', ['BATTLE_RESULT_BOSS_SUMMARY_NEXT_BUTTON', 'BATTLE_RESULT_NEXT_BUTTON'])
@pytest.mark.parametrize('ocr_next', [False, True])
def test_unknown_boss_result_keeps_original_control(key, ocr_next):
    keys = {key} | ({'NEXT'} if ocr_next else set())
    full, _ = recognize(keys, scoped=False)
    actual, _ = recognize(keys, scoped=True)
    assert full['kind'] == actual['kind'] == 'unknown'
    assert actual['payload']['controls']['next'] == full['payload']['controls']['next']
    node = NS(block_type=8)
    previous = autoplay._owned_boss_summary_scene(scene.Scene('unknown', receipt(), full['payload']), node)
    following = autoplay._owned_boss_summary_scene(scene.Scene('unknown', receipt(), actual['payload']), node)
    assert previous is not None and following is not None
    assert actual['payload']['controls']['next']['anchor'] == ('NEXT' if ocr_next else key)
    assert autoplay._owned_boss_summary_scene(scene.Scene('unknown', receipt(), actual['payload']), NS(block_type=2)) is None


@pytest.mark.parametrize('name', list(scene._RULES) + ['date_changed', 'disconnected'])
@pytest.mark.parametrize('battle_background', [False, True])
def test_short_circuit_retains_all_classification_conflicts(name, battle_background):
    keys = set(scene._RULES[name][0]) if name in scene._RULES else {dict(date_changed='DATE', disconnected='DISCONNECT')[name]}
    if battle_background:
        keys.update(scene._RULES['battle'][0])
    full, full_calls = recognize(keys, scoped=False)
    actual, calls = recognize(keys, scoped=True)
    assert actual['kind'] == full['kind']
    assert actual['payload']['global_scene_complete']
    assert {'LabySceneWord_DATE', 'LabySceneWord_DISCONNECT'} <= set(calls)
    if name == 'move_confirmation':
        assert calls == full_calls
    else:
        assert len(calls) < len(full_calls)
    if full['kind'] in ('battle_victory', 'boss_summary'):
        assert actual['payload']['controls']['next'] == full['payload']['controls']['next']


def test_battle_has_bounded_recognition_work_without_result_claim():
    full, full_calls = recognize(scene._RULES['battle'][0], scoped=False)
    actual, calls = recognize(scene._RULES['battle'][0], scoped=True)
    assert actual['kind'] == full['kind'] == 'battle'
    assert len(calls) < len(full_calls) // 2
    assert actual['payload']['clear_verified'] is False


def battle_scan(*keys, timer='1:02', menu=False, labels=None, **guard):
    context = SceneContext(keys)
    read = context.run_recognition
    miss = NS(hit=False, reco_id=1, raw_detail=dict(all=[], filtered=[], best=None))

    def recognize(name, image):
        if name == 'LabySceneBattleWords' and not set(keys).intersection(scene._BATTLE_WORDS):
            return miss
        if name == 'LabySceneBattleTimer':
            word = dict(text=timer, score=.98, box=[1044, 15, 53, 29])
            return NS(hit=True, reco_id=2, raw_detail=dict(filtered=[word]))
        if name == 'LabySceneBattleMenu':
            context.calls.append(name)
            word = dict(text='菜单', score=.98, box=[1140, 16, 90, 30])
            return NS(hit=True, reco_id=3, raw_detail=dict(filtered=[word])) if menu else miss
        if name == 'LabySceneBattleLabels':
            context.calls.append(name)
            return labels if labels is not None else miss
        return read(name, image)

    context.run_recognition = recognize
    args = dict(probe_kinds=list(scene._RULES), expect_battle=True) | guard
    result = context.observer.analyze(context, NS(image=np.zeros((720, 1280, 3), np.uint8),
                                                  custom_recognition_param=args))
    return result.detail, context.calls


def test_owned_battle_combines_title_misses_on_the_same_frame():
    nodes = scene.scene_pipeline()
    combined = nodes['LabySceneBattleLabels']
    for key in scene._BATTLE_LABELS:
        label = nodes['LabySceneWord_' + key]
        assert scene._inside(label['roi'], combined['roi'])
        assert label['expected'] in combined['expected']
    detail, calls = battle_scan('BATTLE_IN_PROGRESS_MENU_BUTTON')
    assert detail['kind'] == 'battle'
    assert calls.count('LabySceneBattleLabels') == 1
    assert 'LabySceneBattleMenu' not in calls
    assert not {'LabySceneWord_' + key for key in scene._BATTLE_LABELS}.intersection(calls)
    assert {'LabySceneWord_DATE', 'LabySceneWord_DISCONNECT'} <= set(calls)


@pytest.mark.parametrize('menu', [False, True])
def test_timer_and_menu_text_can_skip_titles_but_never_authorize_input(menu):
    detail, calls = battle_scan(menu=menu)
    assert detail['kind'] == 'unknown' and not detail['payload']['controls']
    assert 'LabySceneBattleMenu' in calls
    assert ('LabySceneBattleLabels' in calls) is menu
    assert ('LabySceneWord_CLEAR' in calls) is not menu


@pytest.mark.parametrize('kwargs', [dict(timer=''), dict(timer='1:62'), dict(kind='battle'),
                                    dict(expect_battle=False), dict(probe_kinds=['battle'])])
def test_title_probe_requires_passive_owned_battle_and_timer(kwargs):
    _, calls = battle_scan('BATTLE_IN_PROGRESS_MENU_BUTTON', **kwargs)
    assert 'LabySceneBattleLabels' not in calls
    if 'probe_kinds' not in kwargs:
        assert 'LabySceneWord_CLEAR' in calls


@pytest.mark.parametrize('keys', [('CLEAR',), ('TRANSITION',), ('JOINED','JOINED_CLOSE'),
                                  ('WIN','NEXT'), ('DEFEAT',), ('DISCONNECT',), ('DATE',),
                                  ('BATTLE_RESULT_REWARD_BANNER','BATTLE_RESULT_NEXT_BUTTON')])
@pytest.mark.parametrize('labels', [NS(hit=True), NS(hit=False)])
def test_battle_overlay_and_incomplete_title_probe_keep_original_classification(keys, labels):
    evidence = ('BATTLE_IN_PROGRESS_MENU_BUTTON', *keys)
    original, _ = recognize(evidence, scoped=True)
    actual, calls = battle_scan(*evidence, labels=labels)
    assert actual['kind'] == original['kind']
    if set(keys).intersection(scene._BATTLE_LABELS):
        assert 'LabySceneBattleLabels' in calls
        assert 'LabySceneWord_' + keys[0] in calls
