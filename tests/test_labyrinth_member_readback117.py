"""Run117: post-ACK member reads keep real identities within the original budget."""
from pathlib import Path
from types import SimpleNamespace as NS
import json
import time
import pytest
from pcr_maa import native
from pcr_maa.labyrinth import character_recognition as m
from pcr_maa.labyrinth.batch import Batch,Binding,BatchStopped
from pcr_maa.labyrinth.config import Settings,Goal
from pcr_maa.labyrinth.timing import NativeTimings,Timings
from pcr_maa.preset_execution import Journal
from pcr_maa.replay import SavedImages
from test_labyrinth_character_port import offline


@pytest.mark.parametrize('mismatch', [None, 'tab', 'role', 'untrusted'])
def test_boss_start_checks_all_three_fresh_member_views_before_one_guarded_click(monkeypatch, mismatch):
    from pcr_maa.labyrinth.team_execution import MaaTeam
    key = (1, 30701)
    parties = [['1051'], ['1059'], ['1076']]
    tab = [3]
    checked, clicks = [], []
    def read(batch, page, *, roster, members_only=False):
        index = tab[0]
        if members_only:
            checked.append(index)
        bad = mismatch if members_only and index == 2 else None
        return dict(boss_tab=1 if bad=='tab' else index,
            selected=[] if bad=='role' else parties[index-1],
            members=[dict(trusted=bad!='untrusted')]), {}
    def move(self, batch, enter, page, before, **kwargs):
        tab[0] = kwargs['tab']
        return read(batch, page, roster=())[0]
    def run(suffix, params, *, input):
        assert input and suffix == 'StartOnce' and params['expected_teams'] == parties
        assert params['expected_selected'] == parties[-1] and 'members_only' not in params
        clicks.append(suffix)
        return None, {}
    monkeypatch.setattr(m.CharacterNavigation, 'move', move)
    team = object.__new__(MaaTeam)
    team.pages, team.prepared, team.boss_all_teams = {key:'boss'}, {key: parties[0]}, {key: parties}
    team.started, team.roster, team._characters = set(), tuple(r[0] for r in parties), NS(read=read, run=run)
    team.stamp = lambda **fields: fields
    batch = NS(checkpoint=lambda: None, transaction=lambda op, fields, send: send('offline'),
        observation=lambda value, **kw: value)
    result = lambda enter, block: dict(verified=True, outcome='won', enter_id=enter, block_id=block)
    if mismatch:
        with pytest.raises(BatchStopped, match='team_readback_unknown'):
            team.start_once(batch, *key, result)
        assert checked == [1, 2] and not clicks
    else:
        assert team.start_once(batch, *key, result)['outcome'] == 'won'
        assert checked == [1, 2, 3] and clicks == ['StartOnce']

ROOT=Path(__file__).resolve().parents[1]
Q=ROOT.parent/'evidence/resume-20261006/upstream-complete-20261007/isolation-after109'
SCREEN=ROOT/'.runtime/acceptance-after109/.runtime/labyrinth-work/runs/fae5ea0af024459ab94990d88a510fa5/acceptance-ending/screen.png'
ROSTER=['1059','1075','1351','1051','1297','1112','1001','1105','1145','1143','1264','1027','1260','1082','1355']
SELECTED=['1082','1112','1297','1351']


@pytest.fixture(scope='module')
def saved117():
    if not SCREEN.is_file():pytest.skip('private run117 evidence is excluded from public source')
    image=native.read_image(SCREEN)
    baseline=m.CharacterRecognizer().recognize(image,'battle',roster=ROSTER,current_filter='ALL')
    assert baseline['selected']==SELECTED and len(baseline['members'])==4
    assert all(c['trusted'] for c in baseline['members'])
    return image,baseline


def test_actual117_member_scope_keeps_original_identity_scores_without_candidate_scan(saved117,monkeypatch):
    image,baseline=saved117
    def no_candidates(*a,**k):raise AssertionError('member read scanned the available-card grid')
    monkeypatch.setattr(m,'detect_grid',no_candidates)
    recognizer=m.CharacterRecognizer();calls=[];match=recognizer.matcher.match
    def member_match(frame,box,**kw):
        assert box[1]>=500
        calls.append(box)
        return match(frame,box,**kw)
    monkeypatch.setattr(recognizer.matcher,'match',member_match)
    first=recognizer.recognize(image,'battle',roster=ROSTER,current_filter='ALL',members_only=True)
    second=recognizer.recognize(image,'battle',roster=ROSTER,current_filter='ALL',members_only=True)
    assert len(calls)>=8 and not first['stable'] and second['stable']  # Original member refine may try more than one crop.
    for seen in (first,second):
        assert seen['members']==baseline['members'] and seen['selected']==SELECTED
        assert seen['members_only'] is True and seen['cards']==[] and seen['boxes']==[]
        assert not seen.get('empty_effective_verified')


def test_actual117_native_member_feedback_finishes_within_unchanged_budget(saved117,tmp_path,monkeypatch):
    image,baseline=saved117
    monkeypatch.setattr(native,'RUNTIME',tmp_path/'native')
    controller=SavedImages([[image]]);owner=native.bind(native.load_resource(ROOT/'assets/resource'),controller)
    timings=Timings();evidence=NativeTimings(owner,controller,timings)
    chars=m.MaaCharacters(owner,timings=timings)
    journal=Journal(tmp_path/'ledger');batch=Batch(Settings((Goal(1,1),)),NS(),journal,Binding(123,'offline-member117'))
    started=time.monotonic();receipt=None
    try:
        actual,receipt=chars.wait_for(batch,'battle',
            lambda v:v['selected']==SELECTED and all(c['trusted'] for c in v['members']),
            roster=ROSTER,members_only=True)
        elapsed=time.monotonic()-started
        assert elapsed<12 and actual['stable'] and actual['members']==baseline['members']
        assert actual['members_only'] and not actual['cards']
        assert not controller.clicks and not controller.swipes and not journal.events()
        (tmp_path/'member-feedback.json').write_text(json.dumps(dict(elapsed_seconds=elapsed,
            observation=actual,native=receipt,actual_device_inputs=0),ensure_ascii=False,indent=2),encoding='utf-8')
    finally:
        assert native.wait_job(owner.post_stop(),seconds=10).succeeded
        evidence.close()


@pytest.mark.parametrize('page,mode',[('opening','read'),('roster','read'),('battle','toggle'),
    ('battle','filter'),('battle','scroll'),('battle','start'),('boss','tab'),('boss','invite')])
def test_member_scope_cannot_authorize_other_pages_or_inputs(saved117,page,mode):
    image,_=saved117
    def forbidden(*a,**k):raise AssertionError('unsupported member scope reached recognition')
    result=m.CharacterRecognition('Scope',m.CharacterRecognizer()).analyze(
        NS(tasker=NS(stopping=False),run_recognition=forbidden),
        NS(image=image,custom_recognition_param=json.dumps(dict(page=page,mode=mode,members_only=True))))
    assert result is None


def test_member_scope_is_not_an_empty_effective_list(saved117,monkeypatch):
    image,_=saved117;names=[]
    monkeypatch.setattr(m,'_filter_blue',lambda frame,box:1 if tuple(box)==m._filter_rects('battle')[-1] else 0)
    def read(name,image):
        names.append(name)
        if name in ('LabyDateChangedObserved','LabyDisconnect6002Observed'):return None
        if 'Filter' in name and not name.endswith('FilterEFFECTIVE_EFFECT'):return None
        assert name!='ScopeEffectiveEmptyNotice'
        word=dict(text='有效效果',box=[50,130,90,30],score=.99)
        return NS(hit=True,raw_detail=dict(filtered=[word],best=word))
    result=m.CharacterRecognition('Scope',m.CharacterRecognizer()).analyze(
        NS(tasker=NS(stopping=False),run_recognition=read),
        NS(image=image,custom_recognition_param=json.dumps(dict(mode='read',page='battle',
            members_only=True,roster=ROSTER))))
    assert result is not None
    detail=json.loads(result.detail) if isinstance(result.detail,str) else result.detail
    assert detail['filter']=='EFFECTIVE_EFFECT' and detail['selected']==SELECTED
    assert detail['members_only'] and not detail['cards'] and not detail.get('empty_effective_verified')
    assert 'ScopeEffectiveEmptyNotice' not in names


def test_untrusted_actual_member_is_not_filled_from_expected_roster(saved117,monkeypatch):
    from dataclasses import replace
    image,_=saved117;recognizer=m.CharacterRecognizer();match=recognizer.matcher.match
    def unknown_first(frame,box,**kw):
        actual=match(frame,box,**kw)
        return replace(actual,character_id=None,trusted=False) if box[0]<300 else actual
    monkeypatch.setattr(recognizer.matcher,'match',unknown_first)
    monkeypatch.setattr(recognizer.matcher,'refine',lambda frame,box,match,**kw:match)
    actual=recognizer.recognize(image,'battle',roster=ROSTER,current_filter='ALL',members_only=True)
    assert len(actual['members'])==4 and actual['members'][0]['character_id'] is None
    assert not actual['members'][0]['trusted'] and actual['selected']==['1112','1297','1351']


@pytest.mark.parametrize('page,tab', [('battle', None), ('boss', 2)])
def test_next_add_uses_cards_from_confirmation_frame(monkeypatch, page, tab):
    from pcr_maa.labyrinth.team_execution import MaaTeam
    selected=['1059','1105'];calls=[]
    stable=False
    def view(partial=False):
        return dict(selected=sorted(selected),members=[dict(character_id=r,trusted=True) for r in selected],
            stable=stable, boss_tab=tab,
            cards=[] if partial else [dict(character_id=r,trusted=True) for r in SELECTED],
            **({'members_only':True} if partial else {}))
    def read(*a,members_only=False,**kw):
        nonlocal stable
        calls.append('members' if members_only else 'full')
        value=view(members_only)
        stable=True
        return value,{}
    def run(suffix,params,**kw):
        nonlocal stable
        assert suffix=='ToggleOnce' and kw['input'] is True and 'members_only' not in params
        assert params.get('expected_tab')==tab and params['expected_selected']==sorted(selected)
        stable=False
        role=params['role_id'];calls.append('toggle:'+role)
        selected.remove(role) if role in selected else selected.append(role)
        return None,dict(native_ok=True)
    chars=object.__new__(m.MaaCharacters)
    chars.read,chars.run=read,run
    class Navigation:
        def __init__(self,*a,roster):assert roster==ROSTER
        def seek(self,batch,enter,page,observation,targets,**kw):
            assert observation['stable'] and not observation.get('members_only') and observation['cards']
            calls.append('seek');return observation,[dict(character_id=targets[0],trusted=True)]
    monkeypatch.setattr(m,'CharacterNavigation',Navigation)
    batch=NS(checkpoint=lambda:None,transaction=lambda kind,fields,send:send('offline-input'),
        observation=lambda value,**kw:value)
    team=object.__new__(MaaTeam);team._characters=chars;team.stamp=lambda **v:v
    team.roster=ROSTER;team.optimizer=NS(profiles={r:NS(data={'attribute':'DARK'}) for r in ROSTER})
    actual,_=team._edit(batch,117,20502,page,['1075','1351'],view())
    assert actual['selected']==['1075','1351'] and not actual.get('members_only')
    # The last removal and first addition supply the next seek's cards.
    assert calls==['toggle:1059','members','members','toggle:1105','members','full',
                   'seek','toggle:1351','members','full','seek','toggle:1075','members','members','full']


def test_candidate_confirmation_rechecks_members_and_tab_after_a_change():
    chars = object.__new__(m.MaaCharacters)
    frames = iter([(1, True), (2, False), (1, True), (2, False), (2, True)])
    scopes = []
    def read(*args, members_only=False, **kwargs):
        tab, stable = next(frames)
        scopes.append(members_only)
        return dict(boss_tab=tab, stable=stable, members_only=members_only), {}
    chars.read = read
    actual, _ = chars.wait_for(NS(checkpoint=lambda: None), 'boss', lambda v: v['boss_tab']==2,
                               confirm_candidates=True)
    assert scopes == [True, True, False, True, False]
    assert actual['stable'] and not actual['members_only'] and actual['boss_tab']==2


@pytest.mark.parametrize('role,expected,filter_name,fast,allowed',[
    ('1001',['1001'],'ALL',True,True),
    ('1001',['1001'],'EFFECTIVE_EFFECT',False,True),
    ('1001',['1001'],None,False,True),
    ('1001',['1001','1002'],'FIRE',True,False),
    ('1002',['1001'],'FIRE',False,True),
])
def test_toggle_uses_member_scope_only_for_guarded_removal(monkeypatch,role,expected,filter_name,fast,allowed):
    monkeypatch.setattr(m,'_selected_filter',lambda *_:filter_name)
    scopes=[]
    def recognize(*args,**kwargs):
        scopes.append(kwargs.get('members_only',False))
        card=lambda uid:dict(character_id=uid,trusted=True,box=[40,60,100,100])
        return dict(stable=True,selected=['1001'],members=[card('1001')],
            cards=[] if scopes[-1] else [card('1002')])
    reader=m.CharacterRecognition('Test',NS(stopped=lambda:False,matcher=NS(names={'1001','1002'}),recognize=recognize))
    ctx=NS(tasker=NS(stopping=False),run_recognition=lambda name,img:NS(hit=name in ('LabyTeamTitle','LabyTeamMembersLabel')))
    result=reader.analyze(ctx,NS(image=None,custom_recognition_param=json.dumps(dict(
        mode='toggle',page='battle',role_id=role,expected_selected=expected))))
    assert scopes==[fast] and (result is not None)==allowed


def test_boss_removal_refuses_a_different_tab_even_with_the_right_member(monkeypatch):
    monkeypatch.setattr(m,'_selected_filter',lambda *_:'ALL')
    member=dict(character_id='1001',trusted=True,box=[60,540,110,110])
    def recognize(*a,**kw):
        assert kw['members_only']
        return dict(stable=True,boss_tab=2,selected=['1001'],members=[member],cards=[])
    reader=m.CharacterRecognition('Test',NS(stopped=lambda:False,matcher=NS(names={'1001'}),recognize=recognize))
    ctx=NS(tasker=NS(stopping=False),run_recognition=lambda name,img:NS(hit='BossTabLabel' in name or name=='LabyTeamTitle'))
    params=dict(mode='toggle',page='boss',role_id='1001',expected_selected=['1001'])
    for tab in (1,2):
        result=reader.analyze(ctx,NS(image=None,custom_recognition_param=json.dumps(dict(params,expected_tab=tab))))
        assert (result is not None)==(tab==2)
