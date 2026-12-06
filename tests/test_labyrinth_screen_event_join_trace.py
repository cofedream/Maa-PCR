"""Recover the second event dialog only from a matching finished native run."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth.screen_event_join_trace import read_event_join_followup


SOURCE = 'e' * 64
READ = 'LabyCharacters' + 'a' * 32 + 'Read'
CLOSE = READ.removesuffix('Read') + 'OpeningJoinedCloseOnce'
SCENE = 'LabySceneObserved'
SELECT = 'LabyEventSelectOnce'
PROFILE = 'LabyClientProfileObserved'
STOP = 'MaaTaskerPostStop'
SERIAL = '127.0.0.1:16384'
ACCOUNT = 1_111_222_333
DEVICE = dict(uuid='12700116384', hash='2e688e1e08b89dfe')
ACTION = dict(type='event_select', event_id=1112, choice_id=11122)
CLOSE_ACTION = dict(type='close_joined', unit_ids=[104701])


def _custom(name, data):
    return dict(name=name, detail=dict(best=dict(detail=data)))


def _word(name, text, box):
    word = dict(text=text, box=box, score=.98)
    return dict(name=name, algorithm='OCR', box=box, detail=dict(all=[word], best=word, filtered=[word]))


def _task(number, name, recognition=None, point=None, box=None):
    common = dict(task_id=number)
    task = dict(common, entry=name, **DEVICE)
    events = [('Tasker.Task.Starting', task)]
    if recognition is not None:
        node = dict(common, name=name)
        action = dict(name=name, action_id=number+1000, success=True,
                      action='Click' if point else 'DoNothing',
                      box=box or [0, 0, 0, 0], detail=dict(point=point) if point else {})
        events.extend([
            ('Node.Action.Starting', dict(node, action_id=action['action_id'])),
            ('Node.Action.Succeeded', dict(node, action_details=action)),
            ('Node.PipelineNode.Succeeded', dict(node, action_details=action, reco_details=recognition)),
        ])
    return events + [('Tasker.Task.Succeeded', task)]


def _scene(kind, frame, **info):
    return _custom(SCENE, dict(kind=kind, payload=dict(frame_pixel_sha256=frame, same_frame=True, **info)))


def _joined(name, roles, gold=3440):
    detail = dict(page='joined', joined_identity_schema='joined-fullpack-v1', roles_joined=roles,
                  portraits=[dict(character_id=role, trusted=True, slot=i) for i, role in enumerate(roles)])
    if gold is not None:
        detail['gold'] = gold
    return _custom(name, detail)


def _write(path, events, clock, *, closed=False):
    lines = ['[args_=["-s","' + SERIAL + '","shell"]']
    for event, row in events:
        lines.append(f'[2026-12-05 {clock}.000][INF][Px55321] !!!OnEventNotify!!! '
                     f'[msg={event}] [details={json.dumps(row, separators=(",", ":"))}]')
    if closed:
        lines.append('[Logger] Close log')
    path.write_text('\n'.join(lines)+'\n', encoding='utf-8')


def _archive(tmp_path, roles, fault=None, *, gold=3440, last_gold=3440, same_pixels=False):
    owner = tmp_path/'.runtime/labyrinth-work/runs'/('b' * 32)/'native/maa'
    owner.mkdir(parents=True)
    profile = [
        _word('LabyClientProfileTitle', '简介', [80, 12, 80, 52]),
        _word('LabyClientProfileGenerate', '生成简介', [1097, 28, 90, 27]),
        _word('LabyClientProfileChangeRole', '变更角色', [675, 301, 82, 23]),
        _word('LabyClientProfileIdLabel', '玩家ID', [653, 564, 64, 25]),
        _word('LabyClientProfilePlayerId', str(ACCOUNT + (fault == 'account')), [810, 563, 197, 21]),
        _word('LabyClientProfileIdCopy', 'ID复制', [1095, 560, 70, 27]),
    ]
    _write(owner/'maafw.bak.2026.12.05-18.25.00.000.log', _task(12, PROFILE, dict(detail=profile)), '18:23:00')
    guard = dict(event_id=1112, trusted=True, same_frame=True, frame_pixel_sha256='9' * 64)
    choice_box, close_box = [793, 579, 61, 31], [610, 564, 55, 28]
    select = dict(detail=[
        _word('LabyEventSelectWord', '选择', choice_box),
        _custom('LabyEventSelectGuard', dict(guard, choices=[
            dict(choice_id=11121 if fault == 'choice' else 11122, box=[712, 540, 214, 115])
        ])),
    ])
    closing = dict(detail=[
        _word('LabyRoleRewardJoinedClose', '关闭', close_box),
        _joined(CLOSE.removesuffix('CloseOnce')+'Identity', ['1027'] if fault == 'close_role' else ['1047'], gold),
    ])
    events = (
        _task(100, SCENE, _scene('event', SOURCE, event=dict(guard, frame_pixel_sha256=SOURCE))) +
        _task(101, SELECT, select, [832, 592], choice_box) +
        _task(102, READ, _joined(READ, ['1047'], gold)) +
        _task(103, READ, _joined(READ, ['1047'], gold)) +
        _task(104, CLOSE, closing, [680, 566] if fault == 'outside' else [650, 566], close_box) +
        _task(105, SCENE, _scene('joined', '2' * 64)) +
        _task(106, READ, _joined(READ, roles, gold)) +
        _task(107, SCENE, _scene('joined', ('2' if same_pixels else '3') * 64)) +
        _task(106 if fault == 'reused_task' else 108, READ,
              _joined(READ, ['1091'] if fault == 'changed_roles' else roles, last_gold))
    )
    if fault == 'later_action':
        events.extend(_task(109, CLOSE, closing, [650, 566], close_box))
    if fault != 'no_stop':
        events.extend(_task(110, STOP))
    _write(owner/'maafw.log', events, '18:28:00', closed=True)
    return owner


def _context():
    joined = dict(scene='joined', handler='encounters', added_unit_ids=[104701], gold=3440,
                  candidate_actions=[CLOSE_ACTION])
    state = dict(run_id='c' * 32, gold=3440, owned_unit_ids=[104701, 100101],
                 last_before=dict(scene='event', handler='encounters', frame=SOURCE, event_id=1112,
                                  candidate_actions=[ACTION]),
                 last_after=dict(joined, joined_read_id=102, frame='4' * 64), last_action=ACTION)
    return deepcopy(dict(binding=dict(server='cn-bilibili', account_id=ACCOUNT, device=SERIAL),
        run_id=state['run_id'], state=state, revision=394,
        pending=dict(id='d' * 32, before=dict(joined, joined_read_id=103, frame='5' * 64), action=CLOSE_ACTION)))


@pytest.mark.parametrize('roles', [['1356'], ['1356', '1247', '1190']])
def test_archive_returns_only_the_repeated_successor_on_the_original_binding(tmp_path, roles):
    owner = _archive(tmp_path, roles)
    context = _context()
    proof = read_event_join_followup(tmp_path, context, checkpoint=lambda: None)
    assert proof['unit_ids'] == [int(role)*100+1 for role in roles]
    assert proof['binding'] == context['binding']
    assert proof['run_id'] == context['run_id'] and proof['operation_id'] == context['pending']['id']
    assert proof['revision'] == 394 and proof['close_task'] == 104
    assert proof['last_followup_task'] == 108 and proof['profile_task'] == 12
    assert proof['sdk_sha256'] == sha256((owner/'maafw.log').read_bytes()).hexdigest()


@pytest.mark.parametrize(('gold', 'last_gold', 'saved_gold'), [
    (3440, 3439, (3700, 3510, 3470)),
    (None, None, (None, None, None)),
])
def test_archive_ignores_changed_or_missing_background_gold(tmp_path, gold, last_gold, saved_gold):
    _archive(tmp_path, ['1356', '1247'], gold=gold, last_gold=last_gold)
    context = _context()
    faces = (context['state'], context['state']['last_after'], context['pending']['before'])
    for facts, amount in zip(faces, saved_gold):
        if amount is None:
            facts.pop('gold')
        else:
            facts['gold'] = amount
    proof = read_event_join_followup(tmp_path, context, checkpoint=lambda: None)
    assert proof['unit_ids'] == [135601, 124701]
    assert 'gold' not in proof


def test_two_native_reads_may_have_identical_scene_pixels(tmp_path):
    _archive(tmp_path, ['1356', '1247'], same_pixels=True)
    proof = read_event_join_followup(tmp_path, _context(), checkpoint=lambda: None)
    assert proof['first_followup_task'] == 106 and proof['last_followup_task'] == 108


@pytest.mark.parametrize('fault', [
    'account', 'choice', 'close_role', 'outside', 'reused_task', 'changed_roles', 'later_action', 'no_stop',
])
def test_archive_rejects_account_action_and_successor_mismatches(tmp_path, fault):
    _archive(tmp_path, ['1356', '1247'], fault)
    assert read_event_join_followup(tmp_path, _context(), checkpoint=lambda: None) is None


def test_archive_rejects_a_different_pending_read(tmp_path):
    _archive(tmp_path, ['1356', '1247'])
    context = _context()
    context['pending']['before']['joined_read_id'] = 999
    assert read_event_join_followup(tmp_path, context, checkpoint=lambda: None) is None
