"""Recover an interrupted intermediate Boss summary only on its distinct WIN items page."""
import json

import pytest

from pcr_maa.labyrinth import screen_account
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_battle_wait_owner import ResultScreen
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_relic_area_owner import open_owner
from test_labyrinth_screen_run import ordinary_settings


def interrupted_summary():
    frame = 'a' * 64
    graph = dict(region=3, total_areas=5, current=0, frame_sha256=frame, actor_template='leader',
                 nodes=[dict(id=0, box=[200, 260, 150, 166]), dict(id=1, kind='boss', active=True,
                        box=[540, 366, 203, 141])], edges=[[0, 1]], survey=dict(end=1, frame_sha256=frame),
                 rails=dict(frame_sha256=frame, pairs=[dict(source=0, target=1, evidence='bright_ribbon',
                                                           state='connected')]))
    move = dict(kind='boss', target=1, map=graph,
                encounter=dict(kind='boss', scene='boss_challenge', frame='b' * 64))
    state = dict(run_id='e' * 32, region=3, total_areas=5, challenge_region=3, challenge_total_areas=5,
                 battle_started=True, challenge_kind='boss_challenge', last_boss_victory=True,
                 move_target=move, last_action=dict(type='start_battle', page='boss'),
                 last_before=dict(scene='team', handler='battle', team_mode='boss', page='boss', frame='c' * 64),
                 last_after=dict(scene='battle', handler='battle', frame='d' * 64))
    before = dict(handler='battle', scene='boss_summary', battle_result_stage='boss_summary',
                  can_advance=True, boss_victory_verified=True, frame='e' * 64)
    pending = dict(id='f' * 32, action=dict(type='battle_next', stage='boss_summary'), before=before)
    row = dict(version=1, run_id=state['run_id'], binding=BINDING, settings=ordinary_settings().payload(),
               revision=336, state=state, pending=pending, finished=False, completed={'1': 0})
    items = dict(scene='battle_victory', handler='battle', can_advance=True, frame='f' * 64,
                 boss_victory_verified=True, battle_result_stage='items')
    return json.loads(json.dumps(row)), items


@pytest.mark.parametrize('case', ['verified', 'account_changed', 'changed_during_handoff', 'stale_intent'])
def test_owner_never_redispatches_the_summary(tmp_path, monkeypatch, case):
    row, items = interrupted_summary()
    port = ResultScreen(items)
    owner, area, path = open_owner(tmp_path, monkeypatch, row, port)
    owner.request.account_id = BINDING['account_id'] + (case == 'account_changed')
    port.read_account_id = lambda: pytest.fail('navigated away from the original battle')
    read = screen_account.read_formation_continuation

    def handoff(*args):
        proof = read(*args)
        assert proof and proof['operation_id'] == row['pending']['id']
        if case == 'changed_during_handoff':
            port.view = dict(items, battle_result_stage='win')
        if case == 'stale_intent':
            proof['operation_id'] = '1' * 32
        return proof

    monkeypatch.setattr(screen_account, 'read_formation_continuation', handoff)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    after = json.loads(path.read_bytes())
    if case == 'verified':
        assert str(stopped.value) == 'inspected_ordinary_win_button'
        assert port.inputs == [('battle_victory', 'settlement_next')]
        assert after['revision'] == 338 and after['pending']['id'] != row['pending']['id']
        assert after['state']['last_action'] == row['pending']['action']
        assert after['state']['last_after'] == items and after['pending']['before'] == items
        assert after['pending']['action'] == dict(type='battle_next', stage='items')
        assert after['completed'] == {'1': 0} and not after['finished']
    else:
        assert str(stopped.value) in ('screen_account_unverified', 'screen_old_run_resume_unknown')
        assert after == row and not port.inputs


@pytest.mark.parametrize('case', ['unverified', 'final', 'other_page', 'same_page', 'no_next', 'no_win',
                                  'same_frame', 'no_target', 'different_stage', 'debit', 'no_start', 'broken_map'])
def test_summary_resume_rejects_ambiguous_pages_and_sources(tmp_path, monkeypatch, case):
    row, items = interrupted_summary()
    pending, state = row['pending'], row['state']
    if case == 'unverified':
        pending['before'].pop('boss_victory_verified')
    if case == 'final':
        state['challenge_region'] = state['region'] = 5
    if case == 'other_page':
        items['scene'] = 'map'
    if case == 'same_page':
        items = pending['before']
    if case == 'no_next':
        items['can_advance'] = False
    if case == 'no_win':
        items.pop('boss_victory_verified')
    if case == 'same_frame':
        items['frame'] = pending['before']['frame']
    if case == 'no_target':
        state['move_target']['target'] = 0
    if case == 'different_stage':
        items['battle_result_stage'] = 'win'
    if case == 'debit':
        state['shop_balance_due'] = {'price': 100}
    if case == 'no_start':
        state['last_action'] = dict(type='retry_battle')
    if case == 'broken_map':
        state['move_target']['map']['rails']['pairs'] = []
    port = ResultScreen(items)
    _, _, path = open_owner(tmp_path, monkeypatch, row, port)
    try:
        proof = screen_account.read_formation_continuation(port, tmp_path, path.parent, BINDING['server'],
                                                          BINDING['device'])
    except BatchStopped as exc:
        assert str(exc) == 'screen_old_run_resume_unknown'
    else:
        assert proof is None
    assert not port.inputs and not port.progress and json.loads(path.read_bytes()) == row

