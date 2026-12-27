"""Offline guards for formal returns, compact stock portraits and unresolved battles."""
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import cv2
import numpy as np
import pytest

from pcr_maa import clan_battle_daily_native as daily
from pcr_maa.clan_battle_characters import ClanBattleCharacters
from pcr_maa.game_day import current_game_day
from pcr_maa.supported_daily import summary


@pytest.fixture
def notice():
    now = datetime.now(timezone.utc)
    plan = dict(period='2026-12', confirmed_for='slot', boss=1)
    action = dict(kind='regular', boss=1, phase='C', round=4, instance_id='instance')
    intent = dict(action=action, slot_confirmed_for='slot', intent_id='intent', game_day=current_game_day(now))
    files = dict(source_sha256='1'*64, calibration_sha256='2'*64, owner_core_sha256='3'*64)
    auth = dict(reserved_intent_id='intent', authorization_generation='batch', preview=dict(files, kind='regular'))
    intent['ready'] = dict(evidence=dict(consumption_authorization=auth))
    port = NS(consumption_binding=lambda: dict(files, authorization_generation='batch'),
              action=deepcopy(action), started=True, battle_start='sent', pending=deepcopy(intent),
              account_binding_valid=lambda _: True, now=lambda: now)
    execution = {name: dict(target=[40, 50, 12, 12]) for name in daily.POST_KILL_DIALOGS}
    page = daily.ClanBattleDailyExecutionPage(dict(daily=dict(execution=execution)), plan, port)
    page.bound = dict(action, formal=True, period=plan['period'])
    page.current, page.expected = 'result', 'lobby'
    image = np.zeros((720, 1280, 3), np.uint8)
    hits = {f'CBDailyDialog_post_kill_reward_{i}' for i in range(3)}
    page.hit = lambda _, frame, name: name in hits
    ctx = NS(tasker=NS(stopping=False))
    seen = set()
    port._post_kill_gate = (intent, seen, None)
    return page, ctx, image, hits, intent, seen


def test_return_reads_then_rechecks_before_one_click(notice):
    page, ctx, image, hits, intent, seen = notice
    assert page._post_kill(ctx, image, 'Confirm') is None
    assert page._post_kill(ctx, image, 'Read') is not None
    assert not seen
    page.port._post_kill_gate = (intent, seen, 'post_kill_reward')
    hits.remove('CBDailyDialog_post_kill_reward_1')
    assert page._post_kill(ctx, image, 'Confirm') is None and not seen
    hits.add('CBDailyDialog_post_kill_reward_1')
    assert list(page._post_kill(ctx, image, 'Confirm').box) == [40, 50, 12, 12]
    assert page._post_kill(ctx, image, 'Confirm') is None
    assert seen == {'post_kill_reward'}


@pytest.mark.parametrize('fault', ['missing_gate', 'stopped', 'day', 'intent', 'account', 'instance',
    'unverified', 'wrong_page', 'consent', 'owner', 'no_return', 'no_start', 'disconnect', 'ambiguous', 'carry_refund', 'changed'])
def test_notice_cannot_escape_verified_return(notice, fault):
    page, ctx, image, hits, intent, seen = notice
    port = page.port
    port._post_kill_gate = (intent, seen, 'post_kill_reward')
    if fault == 'owner':
        port.consumption_binding = lambda: dict(authorization_generation='other')
    if fault == 'consent':
        for original in (port.pending, intent):
            original['ready']['evidence'].clear()
    if fault == 'missing_gate': port._post_kill_gate = None
    if fault == 'stopped': ctx.tasker.stopping = True
    if fault == 'day': intent['game_day'] = port.pending['game_day'] = '2000-01-01'
    if fault == 'intent': port.pending['intent_id'] = 'changed'
    if fault == 'account': port.account_binding_valid = lambda _: False
    if fault == 'instance': page.bound['instance_id'] = 'other'
    if fault == 'unverified': page.bound['formal'] = False
    if fault == 'wrong_page': page.current = 'battle'
    if fault == 'no_return': page.expected = None
    if fault == 'no_start': port.battle_start = 'unknown'
    if fault == 'disconnect': hits.add('LabyDisconnect6002Observed')
    if fault in ('changed', 'carry_refund', 'ambiguous'):
        if fault != 'ambiguous':
            hits.clear()
        hits.update(f'CBDailyDialog_post_kill_refund_{i}' for i in range(3))
        if fault == 'carry_refund':
            intent['action']['kind'] = port.pending['action']['kind'] = port.action['kind'] = 'carryover'
            for original in (port.pending, intent):
                original['ready']['evidence']['consumption_authorization']['preview']['kind'] = 'carryover'
            port._post_kill_gate = (intent, seen, 'post_kill_refund')
    assert page._post_kill(ctx, image, 'Confirm') is None and not seen


def test_compact_inventory_requires_both_scores_and_preserves_ambiguity():
    reader = object.__new__(ClanBattleCharacters)
    rng = np.random.default_rng(18)
    frame = rng.integers(0, 256, size=(65, 65, 3), dtype=np.uint8)
    frame = cv2.GaussianBlur(frame, (7, 7), 1.4)
    template = frame[15:43, 10:52].copy()
    reader.team = [1, 2]
    reader.carry_templates = {uid: [(template, 8, 13, 59)] for uid in reader.team}
    roi = [0, 0, 65, 65]
    def noisy(sigma):
        return np.clip(frame.astype(float) + rng.normal(0, sigma, frame.shape), 0, 255).astype(np.uint8)
    sample = noisy(9)
    assert reader.match_carry(sample, 1, roi) is None
    assert reader.carry_candidates(sample, roi) == [1, 2]
    assert reader.carry_candidates(noisy(30), roi) == []
    assert reader.carry_candidates(sample, [0, 0, 64, 64]) == []
    reader.carry_templates[1] = [(sample[15:43, 10:52], 8, 13, 59)]
    assert reader.carry_candidates(sample, roi) == [1]


@pytest.mark.parametrize('reason,step,expected', [
    ('clan_consumption_confirmation_expired', None, '未按这份确认单出刀'),
    ('daily_previous_result_unknown', None, '未决记录'),
    ('guide_trial_page_timeout', 'waiting_for_result', '未核实结算'),
    ('clan_battle_daily_result_static', 'waiting_for_result', '相同画面'),
    ('clan_battle_daily_result_header_static', 'waiting_for_result', '持续未变'),
    ('guide_trial_page_timeout', 'return_after_result', '返回大厅'),
    ('guide_trial_page_timeout', 'verify_inventory', '补偿库存'),
])
def test_player_summary_separates_interrupted_stages(reason, step, expected):
    result = dict(outcome='stopped', error=reason, unsettled_step=step)
    message = summary(dict(selected_modules=['clan_battle_daily'], steps=[dict(result=result)]), player=True)
    assert expected in message and '已核实完成' not in message


@pytest.mark.parametrize('fault', ['timeout', 'duplicate', 'unconfirmed', 'wrong_intent'])
def test_return_needs_lobby_and_always_clears_gate(notice, fault):
    page, _, _, _, intent, _ = notice
    port = page.port
    port.calibration = page.calibration
    calls = []

    def wait(names, *, seconds):
        assert names == ['CBDailyPostKillRead', 'CBPage_lobby']
        if calls and fault == 'timeout':
            raise RuntimeError('guide_trial_page_timeout')
        detail = dict(page='post_kill_reward', intent_id='other' if fault == 'wrong_intent' else intent['intent_id'])
        port.last_receipt = dict(nodes=[dict(recognition=dict(best=dict(detail=detail)))])
        return 'CBDailyPostKillRead'

    def run(node, *, click):
        assert node == 'CBDailyPostKillConfirm' and click
        calls.append(node)
        if fault != 'unconfirmed':
            port._post_kill_gate[1].add('post_kill_reward')

    port.wait, port.run = wait, run
    error = 'guide_trial_page_timeout' if fault == 'timeout' else 'clan_battle_post_kill_unverified'
    with pytest.raises(RuntimeError, match=error):
        daily.NativeClanDailyAdapter._return_after_result(port, intent)
    assert port._post_kill_gate is None
    assert len(calls) == (0 if fault == 'wrong_intent' else 1)
