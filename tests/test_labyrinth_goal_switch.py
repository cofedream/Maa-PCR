from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_goal_switch as switch
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Settings
from test_labyrinth_joined_resume import arrival


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / '.runtime/clan-nov28/lab-onsite/frames'
DB = ROOT / '.runtime/clan-nov28/lab-onsite/audit/close_joined-r56-private.json'
NAMES = dict(active='withdraw-old-active-continue-before.png', map='withdraw-old-no-reward-prompt-before.png',
             confirm='withdraw-old-no-reward-confirmed-before.png', idle='withdraw-old-no-reward-confirmed.png',
             actions='actions.jsonl')


def card(n, active, digest):
    return dict(scene='labyrinth_home', handler='entry', frame=digest*64,
                run_active=active, ticket_count=n, tickets=n)


def data():
    store = SimpleNamespace(run_id='a'*32)
    graph = arrival()['map']
    state = dict(actual_guild_id=3, actual_difficulty=2, departure_receipt={'home_tickets':42})
    joined = dict(operation_id='b'*32, run_id=store.run_id, gold_after=2770,
                  unit_count=4, relic_count=1, map_anchor=graph)
    manifest = {'joined_operation_id':joined['operation_id'], 'sha256':{}, 'preview_size':[960,540]}
    clicks = [{'preview_xy':[681,487]}, {'preview_xy':[590, 371], 'at':'2026-11-28T19:11:02.664312+08:00'}]
    views = {switch._ENTRY:card(42, True, '1'), switch._MAP:dict(withdraw_box=[802,617,215,62],frame='a'*64),
             switch._QUOTE:dict(frame='2'*64, tickets_before=42,tickets_after=43,confirm_box=[760,477,60,34]),
             switch._IDLE:card(43, False, '3')}
    return store, state, joined, manifest, clicks, views, [card(43, False, '4'),card(43, False, '5')]


@pytest.mark.parametrize('wrong', ['none','wrong_button','same_tickets','active','rewarded_exit','wrong_run','later_spend'])
def test_only_reads_confirmed_refund_and_same_party_game(wrong):
    args = data()
    store, state, joined, manifest, clicks, views, live = args
    if wrong == 'wrong_button':
        clicks[-1]['preview_xy']=[380,371]
    elif wrong == 'same_tickets':
        views[switch._QUOTE]['tickets_after']=42
    elif wrong == 'active':
        live[1]['run_active']=True
    elif wrong == 'rewarded_exit':
        clicks[-2]['preview_xy']=[855,487]
    elif wrong == 'wrong_run':
        joined['run_id']='c'*32
    elif wrong == 'later_spend':
        live[:] = [card(42, False, 'a'),card(42,False,'b')]
    if wrong != 'none':
        with pytest.raises(BatchStopped):
            switch._receipt(*args)
        return
    result=switch._receipt(*args)
    assert (result['guild_id'],result['difficulty'],result['active_tickets'],result['idle_tickets'])==(3,2,42,43)
    assert result['resolution']=='manual_retreat_without_reward'


def test_clicks_reject_missing_duplicate_or_interposed_input():
    manifest=dict(roles=NAMES,preview_size=[960,540])
    rows=[dict(action='tap', preview_xy=[590,371],before=name,at=f'2026-11-28T19:11:0{i}+08:00')
          for i,name in enumerate((NAMES['active'],NAMES['map'],NAMES['confirm']))]
    def as_log(items):
        return '\n'.join(json.dumps(r) for r in items).encode()
    assert switch._clicks(as_log(rows),manifest)==rows
    for wrong in ([],rows[:-1],rows+[rows[-1]], [rows[0],rows[1],dict(action='tap'),rows[2]]):
        with pytest.raises(BatchStopped):
            switch._clicks(as_log(wrong),manifest)
    rows[-1]['at']='2026-11-28T19:21:02+08:00'
    with pytest.raises(BatchStopped):
        switch._clicks(as_log(rows),manifest)


@pytest.mark.private_replay
def test_actual_manual_retreat_frames(tmp_path):
    if not DB.is_file():
        pytest.skip('Requires the original R56 checkpoint and manual retreat screenshots')
    row=json.loads(DB.read_text(encoding='utf-8'))
    folder=tmp_path/'.runtime/labyrinth-work/retreat-evidence'/row['run_id']
    folder.mkdir(parents=True)
    current=SimpleNamespace(run_id=row['run_id'], binding=row['binding'], pending=row['pending'],state=row['state'])
    content={role:(SITE/('normalized' if role!=switch._ACTIONS else '')/name).read_bytes() for role,name in NAMES.items()}
    binding=json.dumps(row['binding'],ensure_ascii=False,sort_keys=True,separators=(',',':'))
    manifest=dict(version=1,run_id=current.run_id,joined_operation_id=current.pending['id'],roles=NAMES,preview_size=[960,540],
                  binding_sha256=sha256(binding.encode()).hexdigest(),
                  sha256={NAMES[key]:sha256(raw).hexdigest() for key,raw in content.items()})
    for role,raw in content.items():
        (folder/NAMES[role]).write_bytes(raw)
    (folder/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
    assert switch.goal_switch_evidence_ready(tmp_path,current)
    clicks=switch._clicks(content[switch._ACTIONS],manifest)
    port=SimpleNamespace(settings=Settings.parse(row['settings']),server=row['binding']['server'],
                         stop=lambda:False,master_directory=None)
    views=switch._read_history(ROOT,port,row['state'],content,lambda:None)
    assert [views[key]['tickets'] for key in (switch._ENTRY,switch._IDLE)]==[42,43]
    assert views[switch._ENTRY]['run_active'] and views[switch._IDLE]['run_active'] is False
    assert switch._actual_click_in(clicks[-2],views[switch._MAP]['withdraw_box'],manifest['preview_size'])
    assert switch._actual_click_in(clicks[-1],views[switch._QUOTE]['confirm_box'],manifest['preview_size'])
    (folder/NAMES['actions']).write_bytes(content[switch._ACTIONS]+b' ')
    assert not switch.goal_switch_evidence_ready(tmp_path,current)


@pytest.mark.private_replay
def test_saved_r56_manual_refund_archives_only_old_run_and_builds_new_settings(tmp_path,monkeypatch):
    from pcr_maa import native
    from test_labyrinth_archived_join import APP, original

    store=original(tmp_path)
    if not switch.goal_switch_evidence_ready(APP,store):
        pytest.skip('Requires the current manually captured, run-bound retreat bundle')
    old_id=store.run_id
    old_counts=store.completed
    idle_file=SITE/'normalized/withdraw-old-empty43-stable.png'
    if not idle_file.is_file():
        pytest.skip('Requires the separate stable post-retreat card')
    monkeypatch.setattr(native,'RUNTIME',tmp_path/'replay-native')
    live=SimpleNamespace(settings=Settings.parse(store.selected_settings),server=store.binding['server'],
                         stop=lambda:False,master_directory=None)
    # Each read comes from a separate saved in-game home screenshot.
    from pcr_maa.replay import SavedImages
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    snapshots=[native.read_image(SITE/'normalized'/NAMES['idle']),native.read_image(idle_file)]
    ctrl=SavedImages([[frame] for frame in snapshots])
    resource=native.load_resource(APP/'assets/resource',cpu_only=True)
    tasker=native.bind(resource,ctrl)
    try:
        reader=ScreenGamePort(tasker,live.settings,live.server,live.stop)
        def observe():
            result=reader.observe()
            ctrl.stage=min(ctrl.stage+1,len(snapshots)-1)
            return result
        live.observe=observe
        result=switch.switch_after_manual_exit(live,store,store.binding,app_root=APP,checkpoint=lambda:None)
        assert not ctrl.clicks and not ctrl.swipes
    finally:
        assert native.stop_tasker(tasker)['idle']
    assert result['active_tickets']==42 and result['idle_tickets']==43 and store.run_id!=old_id
    archived=json.loads((tmp_path/'finished'/f'{old_id}.json').read_text(encoding='utf-8'))
    assert archived['completed']==old_counts=={'3':0} and archived['terminal_status']=='closed_without_clear'
    assert archived['state']['joined_receipt']['unit_ids']==[130901] and archived['pending'] is None
    assert store.saved_settings['difficulty']==3 and store.completed=={'5':0} and not store.state
