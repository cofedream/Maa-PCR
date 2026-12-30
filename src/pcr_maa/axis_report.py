"""Player-facing words for one axis-runner report. Display only: no IO, no dispatch.

The axis runner owns its own execution modules (`axis_runner`, `axis_runner_native`,
`axis_contract`, `axis_calibration`); this file only turns the saved result fields
into the short text the Agent and GUI show the player. Unknown fields stay
unconfirmed instead of being invented.
"""
from .axis_contract import readback_words
from .i18n import t


def _page_label(page):
    return {'AXPage_boss_detail': t('pcr.axis.report.page_label_2'), 'AXPage_formation': t('pcr.axis.report.page_label'),
        'AXPage_battle': t('pcr.axis.report.page_label_3'), 'AXPage_paused': t('pcr.axis.report.page_label_4'),
        'AXPage_abandon': t('pcr.axis.report.page_label_5'), 'AXPage_training_list': t('pcr.axis.report.page_label_6'),
        'AXPage_training_mode': t('pcr.axis.report.page_label_7'),
        'AXPage_clan_lobby': t('pcr.axis.report.page_label_8'), 'AXPage_result': t('pcr.axis.report.page_label_9')}.get(
        page, str(page) if page else t('pcr.axis.report.page_label_10'))


def _return_text(result):
    """Player words for the page confirmed after 下一步."""
    page = result.get('return_page')
    if result.get('returned_to_list') is True or page == 'AXPage_training_list':
        return t('pcr.axis.report.return_text')
    if page == 'AXPage_clan_lobby':
        return t('pcr.axis.report.return_text_2')
    if page == 'AXPage_boss_detail':
        return t('pcr.axis.report.return_text_3')
    if page == 'AXPage_training_mode':
        return t('pcr.axis.report.return_text_4')
    return t('pcr.axis.report.return_text_5')


def _unconfirmed_label(key):
    return {'title': t('pcr.axis.report.unconfirmed_label_2'), 'damage': t('pcr.axis.report.unconfirmed_label'), 'score': t('pcr.axis.report.unconfirmed_label_3'),
        'ratio': t('pcr.axis.report.unconfirmed_label_4')}.get(key, str(key))


END_MODE_LABELS = {'full': '全流程', 'result': '结算页', 'pause_01': '01暂停'}


def _end_mode(result):
    """The page-level ending this report was run with; unknown data reads full."""
    mode = result.get('end_mode')
    return mode if mode in END_MODE_LABELS else 'full'


def _pause_text(result):
    """Player words for the intentional 01 pause; unreadable damage stays explicit."""
    pause = result.get('pause')
    if type(pause) is not dict or pause.get('paused') is not True:
        return None
    seconds = pause.get('remaining_seconds')
    moment = t('pcr.axis.report.pause_text.moment_2', seconds) if type(seconds) is int else t('pcr.axis.report.pause_text.moment')
    damage = pause.get('damage')
    read = t('pcr.axis.report.pause_text.read', damage) if type(damage) is int else t('pcr.axis.report.pause_text.read_2')
    return t('pcr.axis.report.pause_text',
        moment, read)


def _executed_text(result):
    """The first console line: how many axis steps ran."""
    axis = result.get('axis') or {}
    executed = axis.get('executed') or []
    return t('pcr.axis.report.executed_text',
        len(executed), axis.get('total', 0))


def _ending_text(result):
    """The second console line: how the selected 结束设置 stopped the task."""
    mode = _end_mode(result)
    early = isinstance(result.get('early_end'), dict) and bool(result['early_end'].get('reason'))
    if early:
        if mode == 'pause_01':
            return t('pcr.axis.report.ending_text')
        if mode == 'result':
            return t('pcr.axis.report.ending_text_2')
        return t('pcr.axis.report.ending_text_3', _return_text(result))
    if mode == 'pause_01':
        text = _pause_text(result)
        if text is not None:
            return t('pcr.axis.report.ending_text_4', text)
        return t('pcr.axis.report.ending_text_5')
    if mode == 'result':
        return t('pcr.axis.report.ending_text_6',
            _result_text(result.get('result_page')))
    return t('pcr.axis.report.ending_text_7',
        _result_text(result.get('result_page')), _return_text(result))


def _result_text(page):
    """Player words for the calibrated result page; unknown fields stay unconfirmed."""
    if not isinstance(page, dict):
        return t('pcr.axis.report.result_text')
    if page.get('victory') is True:
        parts = [t('pcr.axis.report.result_text.parts')]
    elif page.get('victory') is False:
        parts = [t('pcr.axis.report.result_text.parts_2')]
    elif page.get('title'):
        parts = [t('pcr.axis.report.result_text.parts_3')]
    else:
        parts = [t('pcr.axis.report.result_text.parts_4')]
    if page.get('damage') is not None:
        parts.append(t('pcr.axis.report.pause_text.read', page['damage']))
    if page.get('score') is not None:
        parts.append(t('pcr.axis.report.result_text_2', page['score']))
    if page.get('ratio'):
        parts.append(t('pcr.axis.report.result_text_3', page['ratio']))
    unconfirmed = page.get('unconfirmed') or []
    if unconfirmed:
        parts.append(t('pcr.axis.report.result_text_4', '、'.join(_unconfirmed_label(key) for key in unconfirmed)))
    return '，'.join(parts)


def _reason(reason, readback=None):
    """Short player words for the axis-runner error codes; unknown stays raw."""
    if reason.startswith('axis_calibration_'):
        return t('pcr.axis.report.reason')
    if reason.startswith('axis_runner_opening_readback_mismatch'):
        words = readback_words(readback)
        return t('pcr.axis.report.reason_2',
            ('（' + words + '）') if words else '')
    if reason.startswith('axis_runner_team_recognition_failed'):
        return t('pcr.axis.report.reason_3')
    if reason.startswith('axis_runner_miss:ub_release'):
        # Whether the battle was actually left paused is reported from the pause
        # readback (result.paused_for_user), never assumed here.
        return t('pcr.axis.report.reason_4')
    if reason.startswith('axis_runner_state_apply_failed'):
        return t('pcr.axis.report.reason_5')
    for prefix, message in (
            ('axis_runner_speed_unsupported', t('pcr.axis.report.reason_6')),
            ('axis_runner_battle_speed_unsupported', t('pcr.axis.report.reason_7')),
            ('axis_runner_step_seconds_unsupported', t('pcr.axis.report.reason_8')),
            ('axis_runner_manual_start_timeout', t('pcr.axis.report.reason_9')),
            ('axis_runner_manual_start_required', t('pcr.axis.report.reason_10')),
            ('axis_runner_carry_time_unverified', t('pcr.axis.report.reason_11')),
            ('axis_runner_training_formal_dialog', t('pcr.axis.report.reason_12')),
            ('axis_runner_start_dialog_unexpected', t('pcr.axis.report.reason_13')),
            ('axis_runner_start_page_invalid', t('pcr.axis.report.reason_14')),
            ('axis_runner_start_scene_mismatch', t('pcr.axis.report.reason_15')),
            ('axis_runner_start_scene_unverified', t('pcr.axis.report.reason_16')),
            ('axis_runner_training_formation_unverified', t('pcr.axis.report.reason_17')),
            ('axis_runner_formal_start_unverified', t('pcr.axis.report.reason_18')),
            ('axis_runner_clan_battle_not_simulation', t('pcr.axis.report.reason_19')),
            ('axis_runner_team_mismatch', t('pcr.axis.report.reason_20')),
            ('axis_runner_character_not_found', t('pcr.axis.report.reason_21')),
            ('axis_runner_formation_', t('pcr.axis.report.reason_22')),
            ('axis_runner_edit_readback_unknown', t('pcr.axis.report.reason_23')),
            ('axis_runner_add_readback_unknown', t('pcr.axis.report.reason_24')),
            ('axis_runner_team_not_cleared', t('pcr.axis.report.reason_25')),
            ('axis_runner_list_unchanged_no_retry', t('pcr.axis.report.reason_26')),
            ('axis_runner_list_position_unknown', t('pcr.axis.report.reason_27')),
            ('axis_runner_list_top_not_verified', t('pcr.axis.report.reason_28')),
            ('axis_runner_frame_unknown', t('pcr.axis.report.reason_29')),
            ('axis_runner_candidate_ambiguous', t('pcr.axis.report.reason_30')),
            ('axis_runner_candidate_clipped', t('pcr.axis.report.reason_31')),
            ('axis_runner_page_unknown', t('pcr.axis.report.reason_32')),
            ('axis_runner_opening_window_missed', t('pcr.axis.report.reason_33')),
            ('axis_runner_miss:ub_release', t('pcr.axis.report.reason_34')),
            ('axis_runner_miss:passed_second', t('pcr.axis.report.reason_35')),
            ('axis_runner_miss:', t('pcr.axis.report.reason_36')),
            ('axis_runner_battle_finished_early', t('pcr.axis.report.reason_37')),
            ('axis_runner_axis_stalled', t('pcr.axis.report.reason_38')),
            ('axis_runner_axis_timeout', t('pcr.axis.report.reason_39')),
            ('axis_runner_battle_auto_unknown', t('pcr.axis.report.reason_40')),
            ('axis_runner_auto_readback_unknown', t('pcr.axis.report.reason_41')),
            ('axis_runner_tick_', t('pcr.axis.report.reason_42')),
            ('axis_runner_pause_unverified', t('pcr.axis.report.reason_43')),
            ('axis_runner_page_timeout', t('pcr.axis.report.reason_44')),
            ('axis_runner_switch_readback_unknown', t('pcr.axis.report.reason_45')),
            ('axis_runner_speed_readback_unknown', t('pcr.axis.report.reason_46')),
            ('axis_runner_resume_unverified', t('pcr.axis.report.reason_47')),
            ('axis_runner_result_unverified', t('pcr.axis.report.reason_48')),
            ('axis_runner_result_reward_unverified', t('pcr.axis.report.reason_49')),
            ('axis_runner_result_', t('pcr.axis.report.reason_50')),
            ('axis_runner_return_unverified', t('pcr.axis.report.reason_51')),
            ('axis_runner_disconnected_6002', t('pcr.axis.report.reason_52'))):
        if reason == prefix or reason.startswith(prefix + ':') or (
                prefix.endswith('_') and reason.startswith(prefix)):
            return message
    return None


def summary(report, *, player=False):
    """Short player words for one axis-runner report; performs no IO.

    The `player` flag is accepted for a uniform signature with the daily summary;
    the axis report has only one audience and does not vary its wording.
    """
    result = report['steps'][0].get('result', {})
    if (report.get('outcome') == 'complete' and result.get('outcome') == 'complete'
            and result.get('error') is None):
        # The end prompt stays to two console lines: the executed-step count and the
        # selected ending. Per-step misses, HUD artifacts and release details are in
        # the run report/evidence files, not repeated in the live log console.
        return '\n'.join([_executed_text(result), _ending_text(result)])
    reason = str(result.get('error') or result.get('character_error') or '')
    message = _reason(reason, result.get('readback'))
    detail = []
    axis = result.get('axis')
    if isinstance(axis, dict) and axis.get('total'):
        detail.append(t('pcr.axis.report.summary', len(axis.get('executed') or []), axis['total']))
    if result.get('paused_for_user'):
        detail.append(t('pcr.axis.report.summary_2'))
    elif result.get('battle_start') == 'player_observed':
        detail.append(t('pcr.axis.report.summary_3'))
    elif result.get('battle_start') == 'awaiting_player':
        detail.append(t('pcr.axis.report.summary_4'))
    elif result.get('battle_start') == 'sent':
        detail.append(t('pcr.axis.report.summary_5'))
    elif result.get('battle_start') == 'unknown':
        detail.append(t('pcr.axis.report.summary_6'))
    elif result.get('battle_start') == 'not_sent':
        detail.append(t('pcr.axis.report.summary_7'))
    if isinstance(result.get('result_page'), dict):
        detail.append(t('pcr.axis.report.summary_8', _result_text(result['result_page'])))
    cleanup = result.get('cleanup')
    if isinstance(cleanup, dict):
        page = cleanup.get('page')
        if page == 'AXPage_training_list':
            detail.append(t('pcr.axis.report.summary_9'))
        elif type(page) is str and page:
            detail.append(t('pcr.axis.report.summary_10', _page_label(page)))
        else:
            detail.append(t('pcr.axis.report.summary_11'))
    if message is None:
        message = t('pcr.axis.report.summary.message')
        if reason:
            message += '\n' + t('pcr.axis.report.summary_12', reason)
    return '\n'.join([t('pcr.axis.report.summary_14'), t('pcr.axis.report.summary_13', message), *detail])
