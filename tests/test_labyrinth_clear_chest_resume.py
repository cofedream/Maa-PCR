"""The automatic '获得宝箱' transition must never become another reward click."""
import json

import pytest

from pcr_maa.labyrinth import screen_account, screen_settlement as settlement
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_boss_items_resume import interrupted_summary
from test_labyrinth_formation_continuation_owner import TeamPage
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_relic_area_owner import open_owner


def closing_run():
    row, _ = interrupted_summary()
    state = row['state']
    state['move_target']['map']['region'] = 5
    # Final area maps have no transfer to the next area's first column.
    state['move_target']['map']['survey']['end'] = None
    def page(name, control, ch):
        return dict(handler='settlement', scene=name, raw_scene=name, clear_verified=name == 'final_clear',
                    settlement_control=control, frame=ch * 64)
    state.update(region=5, challenge_region=5, actual_guild_id=1, target_guild_id=1, guild_id=1,
                 entry_tickets=43, final_boss_victory=True, clear_seen=True,
                 last_action=dict(type='advance_clear_screen', page='final_clear',
                                  control='RUN_RESULT_CLOSE_BUTTON', guild_id=1),
                 last_before=page('final_clear', 'RUN_RESULT_CLOSE_BUTTON', '7'),
                 last_after=page('clear_chest_animation', 'CHEST_ANIMATION', '8'))
    row['pending'].update(action=dict(type='advance_clear_screen', page='clear_chest_animation',
                                      control='CHEST_ANIMATION', guild_id=1),
                          before=page('clear_chest_animation', 'CHEST_ANIMATION', '9'))
    return row, page('chest', 'RUN_CLEAR_CHEST_CONFIRM_BUTTON', 'a')


def test_title_only_waits_until_result_button_is_ready():
    row, result = closing_run()
    assert settlement.choose(None, row['pending']['before'], row['state'], None) is None
    assert settlement.choose(None, result, row['state'], None) == dict(
        type='advance_clear_screen', page='chest', control='RUN_CLEAR_CHEST_CONFIRM_BUTTON', guild_id=1)


@pytest.mark.parametrize('case', ['verified', 'no_clear', 'no_win', 'no_evidence', 'no_route', 'other_area',
                                  'other_action', 'stale', 'wrong_account', 'missing_button', 'same_page',
                                  'unrelated', 'changed_handoff', 'same_frame', 'debit', 'external', 'wrong_guild'])
def test_restart_can_only_continue_the_recorded_clear(tmp_path, monkeypatch, case):
    row, result = closing_run()
    state, pending = row['state'], row['pending']
    if case == 'no_clear':
        state.pop('clear_seen')
    if case == 'no_win':
        state.pop('last_boss_victory')
    if case == 'no_evidence':
        state['last_before']['clear_verified'] = False
    if case == 'no_route':
        state['move_target']['map']['rails']['pairs'].clear()
    if case == 'other_area':
        state['challenge_region'] = 3
    if case == 'other_action':
        pending['action']['control'] = 'CONFIRM'
    if case == 'missing_button':
        result['settlement_control'] = None
    if case == 'same_page':
        result = pending['before']
    if case == 'unrelated':
        result['scene'] = 'item_reward'
    if case == 'same_frame':
        result['frame'] = pending['before']['frame']
    if case == 'debit':
        state['shop_balance_due'] = {'price': 1}
    if case == 'external':
        state['external_run'] = True
    if case == 'wrong_guild':
        state['actual_guild_id'] = 2
    game = TeamPage(result)
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    owner.request.account_id = BINDING['account_id'] + (case == 'wrong_account')
    def unreadable():
        raise BatchStopped('unverified')
    def dispatch(action, before):
        assert before == result and game.observations.count('chest') >= 2
        assert action == dict(type='advance_clear_screen', page='chest',
                              control='RUN_CLEAR_CHEST_CONFIRM_BUTTON', guild_id=1)
        game.inputs.append(action)
        raise BatchStopped('inspected_result_button')
    game.read_account_id = unreadable
    game.choose_action = lambda *a: settlement.choose(game, *a)
    game.dispatch = dispatch
    read = screen_account.read_formation_continuation
    def handoff(*a):
        proof = read(*a)
        if case == 'changed_handoff':
            game.view = dict(result, scene='item_reward')
        if case == 'stale':
            proof['operation_id'] = 'a' * 32
        return proof
    monkeypatch.setattr(screen_account, 'read_formation_continuation', handoff)
    with pytest.raises(BatchStopped) as exc:
        owner._run_screen(BINDING['server'], area)
    after = json.loads(path.read_bytes())
    if case == 'verified':
        assert str(exc.value) == 'inspected_result_button'
        assert after['revision'] == row['revision'] + 2 and after['pending']['id'] != pending['id']
        assert game.inputs == [after['pending']['action']] and after['state']['last_action'] == pending['action']
        assert after['completed'] == {'1': 0} and not after['finished']
    else:
        assert not game.inputs and after == row
