import json
from types import SimpleNamespace as NS

import numpy as np
import pytest
import threading
import time

from pcr_maa import player_log


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(player_log, '_state', None)
    yield
    player_log.close()


def test_disabled_diagnostics_do_not_touch_controller_or_stdout(capsys):
    player_log.text('disabled')
    player_log.observe({'nodes': []}, 'ObserveHome')
    player_log.capture(NS(), 'failed')
    assert capsys.readouterr().out == ''


@pytest.mark.parametrize('function', ['daily', 'clan', 'labyrinth'])
def test_safe_cached_picture_and_bounded_display_packet(tmp_path, function):
    rows = []
    run = 'a' * 32
    player_log.configure(tmp_path, run, function, rows.append)
    player_log.text('开始核对目标')
    player_log.observe({'nodes': [{'name': 'CBPage_battle'}], 'native_ok': True, 'task_id': 1}, 'CBPage_battle')
    frame = np.zeros((720, 1280, 3), np.uint8)
    player_log.capture(NS(controller=NS(cached_image=frame)), 'failed')
    player_log.flush()
    if function == 'labyrinth':
        assert [r['event'] for r in rows] == ['text', 'native', 'text', 'image']
        assert '供对照，最后节点 CBPage_battle，读取于 ' in rows[-2]['text']
        assert rows[-1]['name'] in rows[-2]['text']
    else:
        assert [r['event'] for r in rows] == ['text', 'native', 'image']
    assert all(r['run_id'] == run and r['function'] == function for r in rows)
    saved = tmp_path / '.runtime/player-logs' / function / run / rows[-1]['name']
    assert saved.is_file()
    assert sum(p.stat().st_size for p in saved.parent.iterdir()) <= player_log.QUOTA
    assert frame.shape == (720, 1280, 3)


@pytest.mark.parametrize('page', ['LabyClientTitleObserved', 'LabyClientProfileObserved', 'Captcha', 'Login'])
def test_login_and_identity_frames_are_not_saved(tmp_path, page):
    rows = []
    player_log.configure(tmp_path, 'a' * 32, 'daily', rows.append)
    player_log.observe({'nodes': [{'name': page}], 'native_ok': True}, page)
    player_log.capture(NS(controller=NS(cached_image=np.zeros((720, 1280, 3), np.uint8))), 'failed')
    player_log.flush()
    assert not list(tmp_path.rglob('*.png'))
    assert rows[-1]['event'] == 'text'


def test_diagnostic_sink_failure_does_not_change_business_execution(tmp_path):
    def broken(_): raise OSError('synthetic closed output')
    player_log.configure(tmp_path, 'b' * 32, 'clan', broken)
    player_log.text('info')
    player_log.observe({'nodes': [{'name': 'CBPage_battle'}]}, 'CBPage_battle')
    player_log.capture(NS(), 'failed')


@pytest.mark.parametrize('run,function', [('../escape', 'daily'), ('a'*32, 'other'), ('A'*32, 'clan')])
def test_identity_cannot_select_an_arbitrary_directory(tmp_path, run, function):
    with pytest.raises(ValueError, match='identity'):
        player_log.configure(tmp_path, run, function)


def test_alpha_packet_is_display_only_single_json_line(tmp_path, capsys):
    player_log.configure(tmp_path, 'c' * 32, 'daily')
    player_log.text('一行\n二行')
    player_log.flush()
    output = capsys.readouterr().out
    assert output.count('\n') == 1
    row = json.loads(output[len(player_log.PREFIX):])
    assert row['text'] == '一行\n二行'
    assert not {'ok', 'execute', 'grant', 'consumption_verified'} & row.keys()


def test_slow_logging_never_waits_in_native_business_path(tmp_path):
    entered, release = threading.Event(), threading.Event()
    def slow(_):
        entered.set()
        release.wait(5)
    player_log.configure(tmp_path, 'd'*32, 'clan', slow)
    player_log.text('first')
    assert entered.wait(1)
    start=time.monotonic()
    try:
        for _ in range(1000):
            player_log.observe({'nodes':[{'name':'CBPage_battle'}]}, 'CBPage_battle')
        assert time.monotonic()-start < .5
        assert player_log._state['pending'].qsize() <= 128
    finally:
        release.set()


def test_picture_rotation_preserves_business_files_and_atomic_images(tmp_path):
    rows=[]
    player_log.configure(tmp_path,'e'*32,'clan',rows.append)
    player_log.observe({'nodes':[{'name':'CBPage_battle'}], 'native_ok': True},'CBPage_battle')
    ledger=tmp_path/'.runtime/clan-battle-daily-work/ledger/transactions.jsonl'
    ledger.parent.mkdir(parents=True)
    ledger.write_text('original unknown operation\n',encoding='utf-8')
    tasker=NS(controller=NS(cached_image=np.random.default_rng(1).integers(0,256,(720,1280,3),dtype=np.uint8)))
    for _ in range(8): player_log.capture(tasker,'failed')
    player_log.flush()
    area=tmp_path/'.runtime/player-logs/clan'
    pictures=list(area.rglob('*.png'))
    assert 1 <= len(pictures) < 8
    assert sum(p.stat().st_size for p in pictures) <= player_log.QUOTA
    assert not list(area.rglob('*.tmp'))
    assert ledger.read_text(encoding='utf-8') == 'original unknown operation\n'


def test_failed_observation_cannot_reuse_previous_safe_page(tmp_path):
    rows=[]
    player_log.configure(tmp_path,'e'*32,'daily',rows.append)
    player_log.observe({'nodes':[{'name':'DailyHome'}], 'native_ok':True},'DailyHome')
    player_log.observe({'nodes':[{'name':'DailyHome'}], 'native_ok':False},'DailyHome')
    player_log.capture(NS(controller=NS(cached_image=np.zeros((720,1280,3),np.uint8))),'failed')
    player_log.flush()
    assert not list(tmp_path.rglob('*.png'))
    assert rows[-1]['event'] == 'text'


def test_feedback_preserves_actual_frame_size_and_explains_empty_cache(tmp_path):
    import cv2
    rows = []
    player_log.configure(tmp_path, 'f'*32, 'daily', rows.append)
    player_log.observe({'nodes': [{'name': 'DailyHome'}], 'native_ok': True}, 'DailyHome')
    frame = np.full((720, 1440, 3), 31, np.uint8)
    player_log.capture(NS(controller=NS(cached_image=frame)), 'stopped')
    saved, = tmp_path.rglob('*.png')
    assert np.array_equal(cv2.imdecode(np.fromfile(saved, np.uint8), cv2.IMREAD_COLOR), frame)
    player_log.capture(NS(controller=NS(cached_image=np.empty((0, 0, 3), np.uint8))), 'stopped')
    player_log.flush()
    assert '缓存为空' in rows[-1]['text']


def test_startup_miss_exports_notice_and_exact_failed_recognition(tmp_path, monkeypatch):
    import cv2
    from pathlib import Path
    from pcr_maa import native
    from pcr_maa.labyrinth.game_session import game_session_pipeline
    from pcr_maa.ocr_diagnostics import FailureDiagnostics
    from pcr_maa.replay import SavedImages

    monkeypatch.setattr(native, 'RUNTIME', tmp_path/'native')
    rows = []
    player_log.configure(tmp_path, 'a'*32, 'labyrinth', rows.append)
    data = Path(__file__).parent/'data'
    notice = native.read_image(data/'labyrinth-start-data-download-notice-20261108.png')
    missed = native.read_image(data/'labyrinth-start-data-download-progress-20261108.png')
    controller = SavedImages([[notice], [missed]])
    resource = native.load_resource()
    tasker = native.bind(resource, controller)
    diagnostics = FailureDiagnostics(tmp_path/'ocr', 'test', 'labyrinth', {}).attach(tasker)
    entry = 'LabyGameSessionAfterTitleObserved'
    try:
        assert resource.override_pipeline(game_session_pipeline(123))
        assert resource.override_pipeline({entry: dict(timeout=50)})
        assert native.run(tasker, 'LabyClientNoticeCloseOnce')['native_ok']
        failed = native.run(tasker, entry)
        assert not failed['native_ok']
        player_log.capture(NS(controller=NS(cached_image=notice)), 'stopped')
        player_log.flush()
        images = [r['name'] for r in rows if r['event'] == 'image']
        assert len(images) == 2
        for name, expected in zip(images, [notice, missed]):
            saved, = (tmp_path/'.runtime/player-logs').rglob(name)
            assert np.array_equal(cv2.imdecode(np.fromfile(saved, np.uint8), cv2.IMREAD_COLOR), expected)
        assert any(entry in r.get('text', '') and 'success=False' in r['text'] for r in rows)
        captions = [r['text'] for r in rows if r['event'] == 'text']
        assert any(images[0] in s and '关闭前' in s for s in captions)
        assert any(images[1] in s and '识别失败' in s and entry in s
                   and f"task={failed['task_id']}" in s for s in captions)
        assert len(controller.clicks) == 1
        player_log.observe({'nodes': [{'name': ''}], 'native_ok': False}, 'Login')
        player_log.capture(tasker, 'stopped')
        assert len(list((tmp_path/'.runtime/player-logs').rglob('*.png'))) == 2
    finally:
        diagnostics.finish(False)
        native.stop_tasker(tasker)


def test_failure_picture_requires_the_current_recognition_and_a_shareable_node(tmp_path):
    rows = []
    player_log.configure(tmp_path, 'c'*32, 'labyrinth', rows.append)
    node = 'LabyBusinessObserved'
    frame = np.zeros((12, 16, 3), np.uint8)
    def miss(task_id, entry, observations):
        player_log.observe(dict(nodes=[], native_ok=False, task_id=task_id), entry, observations)
        player_log.capture(NS(), 'stopped')
        player_log.flush()

    def record(task_id, entry, rid, image):
        return (dict(task_id=task_id, reco_id=rid, entry=entry, node=entry, hit=False), image)

    miss(4, node, [record(4, node, 7, frame)])
    miss(5, node, [record(4, node, 7, frame), record(5, node, 8, None)])
    miss(6, 'LabyClientProfileObserved', [record(6, 'LabyClientProfileObserved', 9, frame)])
    assert len(list(tmp_path.rglob('*.png'))) == 1
    assert any('失败原帧' in r.get('text', '') and '未取得' in r['text'] for r in rows)


def test_labyrinth_restart_exports_last_confirmed_business_frame(tmp_path, monkeypatch):
    import cv2
    from pathlib import Path
    from pcr_maa import native
    from pcr_maa.labyrinth.scene import MaaSceneRuntime
    from pcr_maa.ocr_diagnostics import FailureDiagnostics
    from pcr_maa.replay import SavedImages

    monkeypatch.setattr(native, 'RUNTIME', tmp_path/'native')
    rows = []
    player_log.configure(tmp_path, 'b'*32, 'labyrinth', rows.append)
    shop = native.read_image(Path(__file__).parent/'data/labyrinth-shop-relics-20261108.png')
    title = np.full_like(shop, 193)
    controller = SavedImages([[shop], [title]])
    resource = native.load_resource()
    tasker = native.bind(resource, controller)
    diagnostics = FailureDiagnostics(tmp_path/'ocr', 'test', 'labyrinth', {}).attach(tasker)
    entry = 'LabyClientTitleStartOnce'
    try:
        scene = MaaSceneRuntime(tasker).observe(probe_kinds=('shop',))
        assert scene.kind == 'shop'
        assert not list(tmp_path.rglob('*.png'))
        controller.stage = 1
        assert resource.override_pipeline({entry: dict(recognition='DirectHit', action='DoNothing',
                                                       next=[], pre_delay=0, post_delay=0)})
        assert native.run(tasker, entry)['native_ok']
        player_log.capture(NS(controller=NS(cached_image=title)), 'stopped')
        player_log.flush()
        saved, = (tmp_path/'.runtime/player-logs').rglob('*.png')
        assert np.array_equal(cv2.imdecode(np.fromfile(saved, np.uint8), cv2.IMREAD_COLOR), shop)
        assert any('前序业务画面（shop，LabySceneObserved' in log and saved.name in log
                   and f"task={scene.native['task_id']}" in log and '记录于' in log
                   for log in (r.get('text', '') for r in rows))
        assert not controller.clicks and not controller.swipes
    finally:
        diagnostics.finish(False)
        native.stop_tasker(tasker)


def _confirmed_scene(kind, frame, *, task_id=10, frame_task_id=None, reco_id=12):
    node = 'LabySceneObserved'
    receipt = dict(native_ok=True, tasker_inited=True, task_id=task_id, nodes=[
        dict(name=node, completed=True, recognition=dict(kind=kind, payload={}))])
    row = dict(task_id=task_id if frame_task_id is None else frame_task_id,
               entry=node, node=node, hit=True, reco_id=reco_id)
    player_log.observe(receipt, node, [(row, frame)])


@pytest.mark.parametrize('kind,task_id,reco_id', [
    ('unknown', 10, 12), ('home', 10, 12), ('shop', 9, 12), ('shop', 10, 0),
])
def test_labyrinth_unconfirmed_scene_cannot_supply_a_picture_at_login(tmp_path, kind, task_id, reco_id):
    rows = []
    player_log.configure(tmp_path, 'd'*32, 'labyrinth', rows.append)
    frame = np.zeros((12, 16, 3), np.uint8)
    _confirmed_scene(kind, frame, frame_task_id=task_id, reco_id=reco_id)
    node = 'LabyChannelBeforeLoginStopOnce'
    player_log.observe(dict(native_ok=True, nodes=[dict(name=node)]), node)
    player_log.capture(NS(controller=NS(cached_image=frame)), 'stopped')
    player_log.flush()
    assert not list(tmp_path.rglob('*.png'))
    assert '本次黎明界运行没有可分享的业务画面' in rows[-1]['text']


@pytest.mark.parametrize('kind', ['unknown', 'home'])
def test_labyrinth_unapproved_current_scene_falls_back_to_confirmed_picture(tmp_path, kind):
    import cv2
    rows = []
    player_log.configure(tmp_path, 'f'*32, 'labyrinth', rows.append)
    previous = np.full((12, 16, 3), 11, np.uint8)
    current = np.full_like(previous, 22)
    _confirmed_scene('shop', previous)
    _confirmed_scene(kind, current, task_id=11)
    player_log.capture(NS(controller=NS(cached_image=current)), 'stopped')
    player_log.flush()
    saved, = tmp_path.rglob('*.png')
    assert np.array_equal(cv2.imdecode(np.fromfile(saved, np.uint8), cv2.IMREAD_COLOR), previous)
    assert any('前序业务画面（shop' in r.get('text', '') and saved.name in r['text'] for r in rows)


@pytest.mark.parametrize('failure_available', [True, False])
def test_labyrinth_failure_frame_takes_precedence_over_previous_picture(tmp_path, failure_available):
    import cv2
    rows = []
    player_log.configure(tmp_path, 'e'*32, 'labyrinth', rows.append)
    previous = np.full((12, 16, 3), 10, np.uint8)
    failed_frame = np.full_like(previous, 20)
    _confirmed_scene('shop', previous)
    node = 'LabyBusinessObserved'
    row = dict(task_id=20, reco_id=21, entry=node, node=node, hit=False)
    player_log.observe(dict(nodes=[], native_ok=False, task_id=20), node,
                       [(row, failed_frame if failure_available else None)])
    player_log.capture(NS(), 'stopped')
    player_log.flush()
    saved, = tmp_path.rglob('*.png')
    expected = failed_frame if failure_available else previous
    assert np.array_equal(cv2.imdecode(np.fromfile(saved, np.uint8), cv2.IMREAD_COLOR), expected)
    caption = '识别失败原帧' if failure_available else '前序业务画面'
    assert any(caption in r.get('text', '') and saved.name in r['text'] for r in rows)


@pytest.mark.parametrize('case', ['filter_returned', 'filter_evicted', 'settlement_timeout'])
def test_transition_uses_only_its_own_input_and_failure_frames(tmp_path, case):
    import cv2
    rows = []
    settlement = case == 'settlement_timeout'
    operation = 'settlement_next' if settlement else 'character_filter'
    page = 'battle_victory' if settlement else 'boss'
    entry = 'LabySceneActionOnce' if settlement else 'LabyCharactersFilterOnce'
    player_log.configure(tmp_path, 'e' * 32, 'labyrinth', rows.append)
    player_log.begin_transition(operation, 'a' * 32, page, ('item_reward',) if settlement else ('boss',))
    before = np.full((24, 32, 3), 19, np.uint8)
    failed = np.full_like(before, 97)
    input_row = dict(task_id=71, reco_id=601, entry=entry, node=entry, hit=True)
    action = dict(name=entry, success=True, raw=dict(point=[111, 222], output='opaque'))
    receipt = dict(task_id=71, native_ok=True, nodes=[dict(name=entry, action=action)])
    player_log.observe(receipt, entry, [(input_row, before)])
    player_log.transition_confirmed(receipt)
    if settlement:
        # An animation action inside the same wait uses the same native entry.
        player_log.observe(dict(receipt, task_id=72), entry, [(dict(input_row, task_id=72), failed)])
    read = 'LabySceneObserved' if settlement else 'LabyCharactersFilterStable'
    failed_row = dict(task_id=73, reco_id=603, entry=read, node=read, hit=False)
    if case == 'filter_evicted':
        failed_row['image_reason'] = 'native_image_evicted_or_unavailable'
    player_log.observe(dict(task_id=73, native_ok=False, nodes=[]), read,
                       [(failed_row, None if case == 'filter_evicted' else failed)])
    if settlement:
        player_log.wait_failure(reason='autoplay_readback_unknown', budget_ms=30000, timeout_task=74,
                                last_task=72, last_page='unknown')
    else:
        player_log.transition_details(stage='filter_stability', target_filter='EFFECTIVE_EFFECT', team=2)
    player_log.capture(NS(), 'stopped')
    player_log.flush()
    diagnostic, = [row for row in rows if row['event'] == 'diagnostic']
    assert (diagnostic['operation_id'], diagnostic['input_state'], diagnostic['input_task'],
            diagnostic['click_point']) == ('a' * 32, 'confirmed', 71, [111, 222])
    assert 'opaque' not in str(diagnostic)
    images = [row for row in rows if row['event'] == 'image']
    assert [row['role'] for row in images] == {
        'filter_returned': ['failure', 'before'], 'filter_evicted': ['before'],
        'settlement_timeout': ['before', 'prior_miss'],
    }[case]
    for row in images:
        got = cv2.imdecode(np.fromfile(next(tmp_path.rglob(row['name'])), np.uint8), cv2.IMREAD_COLOR)
        assert row['operation_id'] == diagnostic['operation_id']
        if row['role'] in ('failure', 'prior_miss'):
            assert (row['task_id'], row['reco_id']) == (73, 603)
            assert np.array_equal(got, failed)
        else:
            assert (row['task_id'], row['reco_id']) == (71, 601)
            assert np.array_equal(got, before)
    if case == 'filter_evicted':
        assert '缓存淘汰' in diagnostic['missing_failure']
    if settlement:
        assert diagnostic['timeout_task'] == 74 and diagnostic['last_task'] == 72
        assert '原生任务超时' in diagnostic['missing_failure']


@pytest.mark.parametrize('state', ['not_sent', 'sending_unknown'])
def test_transition_reports_input_certain_only_with_native_evidence(tmp_path, state):
    from pcr_maa.native import NativeInputNotSent
    rows = []
    player_log.configure(tmp_path, 'e' * 32, 'labyrinth', rows.append)
    player_log.begin_transition('settlement_next', 'a' * 32, 'battle_victory', ('item_reward',))
    if state == 'not_sent':
        error = NativeInputNotSent(dict(task_id=71, input_execution='not_sent'))
    else:
        error = RuntimeError('deadline')
        error.native_task = ('LabySceneActionOnce', 71)
        error.native_action_started = True
    player_log.transition_error(error)
    player_log.capture(NS(), 'stopped')
    player_log.flush()
    diagnostic, = [row for row in rows if row['event'] == 'diagnostic']
    assert diagnostic['input_state'] == state and diagnostic['input_task'] == 71


def test_filter_history_survives_a_later_timeout_without_mislabeling(tmp_path):
    rows = []
    player_log.configure(tmp_path, 'e' * 32, 'labyrinth', rows.append)
    op = 'b' * 32
    player_log.begin_transition('character_filter', op, 'battle', ('battle',),
                                target_filter='EFFECTIVE_EFFECT', block_id=10501)
    player_log.transition_confirmed(dict(task_id=9))
    for task in range(10, 17):
        entry = 'LabyCharactersaaRead'
        success = task in (10, 16)
        frame = np.full((24, 32, 3), task, np.uint8)
        row = dict(task_id=task, reco_id=task+100, entry=entry, node=entry, hit=success)
        player_log.observe(dict(task_id=task, native_ok=success, nodes=[dict(name=entry)]),
                           entry, [(row, frame)], elapsed_ms=31)
        player_log.character_sample(task, dict(stable=success, filter='ALL') if success
                                    else dict(issue='empty_unconfirmed', empty_verified=False))
    player_log.wait_failure(timeout_task=17, native_idle=True)
    player_log.capture(NS(), 'stopped', timings={'ocr': dict(total_ms=234, count=8)})
    player_log.flush()
    diag, = [r for r in rows if r['event'] == 'diagnostic']
    assert diag['failed_reads'] == 5 and diag['ocr_total_ms'] == 234
    assert diag['last_issue'] == 'filter_mismatch' and diag['issue_task'] == 16
    assert diag['reads'][-2]['issue'] == 'empty_unconfirmed'
    assert diag['reads'][-2]['native_ms'] == 31
    assert 'failure_task' not in diag and diag['timeout_task'] == 17
    assert [(r['role'], r['task_id']) for r in rows if r['event']=='image'] == [
        ('prior_miss', 15), ('prior_miss', 14), ('prior_miss', 13), ('after', 10), ('last', 16)]


def test_failed_team_selection_contains_only_current_operation(tmp_path):
    from pcr_maa.labyrinth.team_execution import MaaTeam
    from pcr_maa.labyrinth.batch import BatchStopped
    rows = []
    player_log.configure(tmp_path, 'd'*32, 'labyrinth', rows.append)
    calls = []
    def run(suffix, params, *, input):
        calls.append(suffix)
        return None, dict(task_id=101)
    def wait(*args, **kwargs):
        error = RuntimeError('Native task exceeded 90 seconds or inspection deadline')
        error.native_task = ('LabyCharactersaaRead', 103)
        error.native_stop = dict(idle=True)
        raise BatchStopped('character_readback_unknown') from error
    team = MaaTeam(NS(), lambda **kw: kw, ('1047', '1297'), optimizer=NS(),
                   characters=NS(run=run, wait_for=wait), combat_kind='boss_challenge')
    batch = NS(checkpoint=lambda: None, transaction=lambda kind, fields, send: send('a'*32))
    with pytest.raises(BatchStopped):
        team._edit(batch, 297, 50801, 'boss', ['1297'],
                   dict(selected=['1047', '1297'], members=[], boss_tab=2))
    player_log.capture(NS(), 'stopped')
    player_log.flush()
    diag, = [r for r in rows if r['event'] == 'diagnostic']
    assert calls == ['ToggleOnce']
    assert diag['operation'] == 'team_toggle' and diag['team'] == 2
    assert diag['block_id'] == 50801 and diag['role_id'] == '1047'
    assert diag['expected_selected'] == ['1297'] and diag['timeout_task'] == 103
    assert diag['input_state'] == 'confirmed' and diag['native_idle']
    assert player_log.role_ids(['123456789']) is None


@pytest.mark.parametrize('function', ['daily', 'labyrinth', 'clan'])
def test_recent_native_tasks_are_bounded_and_exclude_private_nodes(tmp_path, function):
    rows = []
    player_log.configure(tmp_path, 'a'*32, function, rows.append)
    for task in range(1, 9):
        player_log.observe(dict(native_ok=True, task_id=task, nodes=[dict(name='Safe')]),
                           'Safe', elapsed_ms=10)
    player_log.native_timeout('LoginPassword', 9, 3000)
    player_log.native_timeout('Safe', 10, 4000)
    player_log.capture(NS(controller=NS(cached_image=None)), 'failed')
    player_log.flush()
    diag, = [r for r in rows if r['event'] == 'diagnostic']
    assert [item['task_id'] for item in diag['recent']] == [5, 6, 7, 8, 10]
    assert diag['recent'][-1]['result'] == 'timeout'
    assert 'LoginPassword' not in str(rows)


def test_player_replay_only_reads_selected_bound_images(tmp_path):
    import cv2
    import hashlib
    from zipfile import ZipFile
    from scripts.replay_player_feedback import read_bundle

    path = tmp_path / 'feedback.zip'
    data = cv2.imencode('.png', np.zeros((720, 1280, 3), np.uint8))[1].tobytes()
    name = 'image-' + 'f'*32 + '.png'
    image = dict(name=name, role='prior_miss', operation_id='d'*32, sha256=hashlib.sha256(data).hexdigest())
    diagnostic = dict(source_page='boss', roster=['1047'], operation_id='d'*32, mode='toggle')

    def write(**changes):
        with ZipFile(path, 'w') as z:
            z.writestr('manifest.json', json.dumps(dict(schema='pcr-player-log-v1', function='labyrinth',
                diagnostic=diagnostic, exported_images=[dict(image, **changes)])))
            z.writestr(name, data)
            z.writestr('image-'+'a'*32+'.png', b'not selected')

    write()
    _, options, frames = read_bundle(path)
    assert options == dict(mode='read', page='boss', roster=['1047'])
    assert frames == [(image, data)]
    for change, reason in ((dict(sha256='0'*64), 'image_hash_mismatch'),
                           (dict(operation_id='1'*32), 'unrelated_operation'),
                           (dict(name='../image.png'), 'invalid_image_entry')):
        write(**change)
        with pytest.raises(ValueError, match=reason):
            read_bundle(path)
    diagnostic['roster'] = ['123456789']
    write()
    with pytest.raises(ValueError, match='invalid_roster'):
        read_bundle(path)


def test_ocr_measurements_do_not_double_count_recognition():
    from pcr_maa.labyrinth.timing import NativeTimingTrace, Timings
    timings = Timings()
    trace = NativeTimingTrace(timings, None)
    trace._record_trace_line('[VisionNS::OCRer::analyze] [cost=135ms]')
    trace._record_trace_line('[VisionNS::TemplateMatcher::analyze] [cost=19ms]')
    assert (trace.ocr_count, trace.ocr_ms) == (1, 135)
    assert timings.payload()['recognition']['total_ms'] == 154
