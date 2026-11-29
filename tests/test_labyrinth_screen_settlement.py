from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_settlement as settlement
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.scene import Scene


def result(badge=True):
    anchors = {name: {'score': .97} for name in ('RUN_RESULT_LOGO', 'RUN_RESULT_CLOSE_BUTTON')}
    if badge:
        anchors['RUN_CLEAR_BADGE'] = {'score': .97}
    return Scene('final_clear' if badge else 'score_result', {},
                 dict(anchors=anchors, controls={'next': {'anchor': 'RUN_RESULT_CLOSE_BUTTON'}},
                      source='maa', same_frame=True))


def state(**changes):
    return dict(dict(actual_guild_id=2, guild_id=2, final_boss_victory=True, clear_seen=True), **changes)


HOME = dict(scene='labyrinth_home', run_active=False, ticket_count=43)


def test_score_logo_never_supplies_clear_proof():
    assert not settlement.observe(None, result(False))['clear_verified']
    assert settlement.observe(None, result())['clear_verified']


def test_clear_page_acknowledged_once_and_only_after_final_win():
    calls = []
    scene = result()
    port = SimpleNamespace(progress=state(), last_scene=scene,
                           runtime=SimpleNamespace(perform=lambda *args: calls.append(args)))
    seen = settlement.observe(port, scene)
    assert settlement.choose(port, seen, state(final_boss_victory=False), None) is None
    action = settlement.choose(port, seen, port.progress, None)
    assert action['type'] == 'advance_clear_screen'
    settlement.dispatch(port, action, seen)
    assert calls == [(scene, 'settlement_next')]
    assert settlement.reconcile(action, seen, dict(scene='chest'))
    assert not settlement.reconcile(action, seen, seen)
    assert not settlement.reconcile(action, seen, dict(scene='map'))


def test_dispatch_requires_same_button_and_clear_evidence():
    port = SimpleNamespace(progress=state(), last_scene=result(),
                           runtime=SimpleNamespace(perform=lambda *_: pytest.fail('unexpected click')))
    before = settlement.observe(port, port.last_scene)
    action = settlement.choose(port, before, port.progress, None)
    port.last_scene.payload['controls'].clear()
    with pytest.raises(BatchStopped, match='screen_clear_evidence_changed'):
        settlement.dispatch(port, action, before)
    port.last_scene = result()
    del port.last_scene.payload['anchors']['RUN_CLEAR_BADGE']
    with pytest.raises(BatchStopped, match='screen_clear_evidence_changed'):
        settlement.dispatch(port, action, before)


def test_won_boss_can_advance_exclusive_results_with_unknown_region():
    progress = state(final_boss_victory=False, clear_seen=False, last_boss_victory=True)
    observed = settlement.observe(None, result(False))
    assert settlement.choose(None, observed, progress, None)['type'] == 'advance_clear_screen'
    for page in ('chest', 'item_reward', 'unknown'):
        assert settlement.choose(None, dict(observed, scene=page), progress, None) is None
    assert settlement.choose(None, HOME, progress, None) is None


def test_generic_reward_owned_only_after_settlement_input():
    calls = []
    scene = Scene('item_reward', {}, dict(source='maa', same_frame=True,
                  controls={'close': {'anchor': 'ITEM_REWARD_CLOSE'}}))
    port = SimpleNamespace(progress=state(last_action={'type': 'event_select'}), last_scene=scene,
                           runtime=SimpleNamespace(perform=lambda *args: calls.append(args)))
    assert settlement.observe(port, scene) is None
    port.progress['pending_action'] = {'type': 'advance_clear_screen'}
    before = settlement.observe(port, scene)
    action = settlement.choose(port, before, port.progress, None)
    settlement.dispatch(port, action, before)
    assert calls == [(scene, 'close_reward')]
    assert not settlement.reconcile(action, before, before)
    assert settlement.reconcile(action, before, HOME)


@pytest.mark.parametrize('change', [dict(final_boss_victory=False), dict(clear_seen=False),
                                   dict(actual_guild_id=None), dict(actual_guild_id=3)])
def test_no_settlement_without_same_guild_and_both_result_proofs(change):
    assert settlement.choose(None, HOME, state(**change), None) is None


@pytest.mark.parametrize('change', [dict(scene='home'), dict(run_active=True),
                                   dict(ticket_count=None), dict(ticket_count=-1), dict(ticket_count=True)])
def test_requires_real_idle_labyrinth_home_and_readable_tickets(change):
    assert settlement.choose(None, dict(HOME, **change), state(), None) is None


def test_settlement_uses_two_home_reads_no_click_and_rejects_changed_balance():
    port = SimpleNamespace(progress=state(), observe=lambda: HOME.copy())
    action = settlement.choose(port, HOME, port.progress, None)
    assert action == dict(type='settle_clear', guild_id=2, ticket_count=43)
    assert settlement.dispatch(port, action, HOME)['input_sent'] is False
    assert settlement.reconcile(action, HOME, HOME)
    port.observe = lambda: dict(HOME, ticket_count=42)
    with pytest.raises(BatchStopped, match='screen_clear_home_readback_unknown'):
        settlement.dispatch(port, action, HOME)


def test_resumed_external_run_keeps_its_guild_unknown():
    progress = state(external_run=True, actual_guild_id=None, final_boss_victory=False,
                     clear_seen=False, last_boss_victory=True)
    seen = settlement.observe(None, result(False))
    advance = settlement.choose(None, seen, progress, None)
    assert advance['type'] == 'advance_clear_screen' and 'guild_id' not in advance
    assert settlement.choose(None, HOME, progress, None) is None
    progress['final_boss_victory'] = True
    assert settlement.choose(None, HOME, progress, None) is None
    progress['clear_seen'] = True
    port = SimpleNamespace(progress=progress, observe=lambda: HOME.copy())
    action = settlement.choose(port, HOME, progress, None)
    assert action == dict(type='settle_external_clear', ticket_count=43)
    assert settlement.dispatch(port, action, HOME)['input_sent'] is False
    assert not settlement.reconcile(dict(action, guild_id=2), HOME, HOME)
    assert not settlement.reconcile(action, HOME, dict(HOME, ticket_count=42))
    assert settlement.choose(port, HOME, dict(progress, actual_guild_id=3), None) is None
