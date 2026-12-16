"""Narrow boss label recovery must not create a team from a tab colour."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

from pcr_maa.labyrinth import scene


def hit(text, box, score=.99):
    word = dict(text=text, box=box, score=score)
    return NS(hit=True, reco_id=13, raw_detail=dict(all=[word], filtered=[word], best=word))


def observe(*, tab=1, label=None, missing=None, conflict=None, bad=None, guarded=False):
    image = np.full((720, 1280, 3), 255, np.uint8)
    for i, x in enumerate((79, 236, 394), 1):
        if tab == i or tab == 'all':
            image[105:133, x:x+103] = (45, 186, 253)
    name = 'LabySceneWord_'
    strip = 'LabySceneBossMemberStrip'
    primary = [dict(text=conflict or '人伍', box=[91, 507, 40, 18], score=.85)]
    miss = NS(hit=False, reco_id=7, raw_detail=dict(all=primary, filtered=[], best=None))
    responses = {name+'BOSS_MEMBER':miss}
    for key, text in [('TEAM_TITLE', '队伍编组'), *[('BOSS_TAB'+str(i), '队伍'+str(i)) for i in range(1, 4)]]:
        if key != missing:
            responses[name+key] = hit(text, scene._OCR[key][1])
    if bad == 'no_id':
        miss.reco_id = 0
    if bad == 'incomplete':
        del miss.raw_detail['best']
    if bad == 'ambiguous':
        miss.hit = True
        miss.raw_detail['filtered'] = primary * 2
    if bad == 'normal':
        responses[name+'MEMBERS_WORD'] = hit('当前的成员', scene._OCR['MEMBERS_WORD'][1])
    if bad == 'primary':
        responses[name+'BOSS_MEMBER'] = hit('◆队伍1', [83, 506, 61, 24])
    if bad == 'error':
        del responses[name+'BOSS_MEMBER']
    if bad == 'wrong_tab':
        responses[name+'BOSS_TAB2'] = hit('队伍3', scene._OCR['BOSS_TAB2'][1])
    if bad == 'absent':
        primary.clear()
    calls = []

    class Context:
        def run_recognition(self, node, frame):
            assert frame is image
            calls.append(node)
            if node == strip:
                box = scene.scene_pipeline()[strip]['roi']
                result = hit(label or '队伍1', box, .89 if bad == 'low' else .99)
                if bad == 'outside':
                    result.raw_detail['filtered'][0]['box'] = [10, 12, 50, 18]
                if bad == 'bad_id':
                    result.reco_id = False
                if bad == 'two':
                    result.raw_detail['filtered'] *= 2
                return result
            return responses.get(node)

    params = {'probe_kinds':['team']}
    if guarded:
        params['kind'] = 'team'
    result = scene.SceneRecognition().analyze(Context(), NS(image=image, custom_recognition_param=params))
    return result, calls.count(strip)


@pytest.mark.parametrize('tab', [1, 2, 3])
def test_approved_only_when_header_all_tabs_and_member_label_agree(tab):
    result, count = observe(tab=tab, label='队伍'+str(tab))
    assert count == 1 and result.detail['kind'] == 'team'
    payload = result.detail['payload']
    assert payload['team_mode'] == 'boss' and payload['member_label'] == '队伍'+str(tab)
    proof = payload['anchors']['BOSS_MEMBER']
    assert proof['reco_id'] == 13 and proof['native']['filtered'][0]['text'] == proof['text']


@pytest.mark.parametrize('kwargs', [
    {'tab':None}, {'tab':'all'}, {'missing':'TEAM_TITLE'}, {'missing':'BOSS_TAB2'},
    {'conflict':'队伍2'}, {'conflict':'认伍3'}, {'conflict':'当前的成员'}, {'guarded':True},
    *[{'bad':x} for x in ('error', 'ambiguous', 'no_id', 'incomplete', 'normal', 'wrong_tab')],
])
def test_missing_or_conflicting_evidence_does_not_attempt_second_read(kwargs):
    result, count = observe(**kwargs)
    assert count == 0 and result.detail['kind'] == 'unknown'


@pytest.mark.parametrize('kwargs', [
    {'label':'队伍2'}, {'label':'队伍'}, {'label':'?队伍1'}, {'bad':'two'},
    {'bad':'outside'}, {'bad':'low'}, {'bad':'bad_id'},
])
def test_narrow_read_cannot_guess_or_extrapolate(kwargs):
    result, count = observe(**kwargs)
    assert count == 1 and result.detail['kind'] == 'unknown'


def test_standard_diamond_label_keeps_its_own_receipt():
    result, count = observe(bad='primary')
    assert count == 0 and result.detail['payload']['member_label_raw'] == '◆队伍1'

