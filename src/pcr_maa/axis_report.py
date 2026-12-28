"""Player-facing words for one axis-runner report. Display only: no IO, no dispatch.

The axis runner owns its own execution modules (`axis_runner`, `axis_runner_native`,
`axis_contract`, `axis_calibration`); this file only turns the saved result fields
into the short text the Agent and GUI show the player. Unknown fields stay
unconfirmed instead of being invented.
"""
from .axis_contract import readback_words


def _page_label(page):
    return {'AXPage_boss_detail': '魔物详情页', 'AXPage_formation': '编队页',
        'AXPage_battle': '战斗页', 'AXPage_paused': '暂停菜单',
        'AXPage_abandon': '放弃确认页', 'AXPage_training_list': '训练场列表',
        'AXPage_training_mode': '训练模式弹窗',
        'AXPage_clan_lobby': '会战页面', 'AXPage_result': '战斗结果页'}.get(
        page, str(page) if page else '未知页面')


def _return_text(result):
    """Player words for the page confirmed after 下一步."""
    page = result.get('return_page')
    if result.get('returned_to_list') is True or page == 'AXPage_training_list':
        return '已点击“下一步”并确认返回训练场列表。'
    if page == 'AXPage_clan_lobby':
        return '已点击“下一步”并确认返回会战页面。'
    if page == 'AXPage_boss_detail':
        return '已点击“下一步”并确认返回魔物详情页。'
    if page == 'AXPage_training_mode':
        return '已点击“下一步”并确认返回训练模式弹窗（本场景的全流程终点）。'
    return '未能确认收到“下一步”的返回列表画面，请核对当前画面。'


def _unconfirmed_label(key):
    return {'title': '胜负', 'damage': '伤害合计', 'score': '获得分数',
        'ratio': '伤害比例'}.get(key, str(key))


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
    moment = ('倒计时 ' + str(seconds) + ' 秒') if type(seconds) is int else '倒计时 01 秒'
    damage = pause.get('damage')
    read = ('伤害合计 ' + str(damage)) if type(damage) is int else '伤害合计读不到'
    return ('已按结束设置“01暂停”结束：' + moment + '时读到' + read
        + '，已点击“菜单”暂停战斗，战斗仍停在暂停菜单。')


def _executed_text(result):
    """The first console line: how many axis steps ran."""
    axis = result.get('axis') or {}
    executed = axis.get('executed') or []
    seconds = axis.get('battle_seconds', result.get('battle_seconds', 90))
    return_mode = axis.get('return_mode', result.get('return_mode')) is True
    if return_mode or (type(seconds) is int and seconds < 90):
        offset = axis.get('offset', result.get('offset', 90 - seconds))
        source_total = axis.get('source_total', result.get('source_total', 0))
        skipped = axis.get('skipped_steps', result.get('skipped_steps', 0))
        return ('打轴器：返时刀本次战斗 ' + str(seconds) + ' 秒（整体前移 '
            + str(offset) + ' 秒）：战斗内已按轴执行 '
            + str(len(executed)) + '/' + str(axis.get('total', 0)) + ' 步（原轴 '
            + str(source_total) + ' 步，本场跳过 '
            + str(skipped)
            + ' 步；含 UB 释放确认、AUTO／SET 切换与跳秒行）。')
    return ('打轴器：战斗内已按轴执行 ' + str(len(executed)) + '/'
        + str(axis.get('total', 0)) + ' 步（含 UB 释放确认、AUTO／SET 切换与跳秒行）。')


def _ending_text(result):
    """The second console line: how the selected 结束设置 stopped the task."""
    mode = _end_mode(result)
    early = isinstance(result.get('early_end'), dict) and bool(result['early_end'].get('reason'))
    result_words = result_page_text(result.get('result_page'))
    if early:
        prefix = ('打轴器：战斗在轴走完前结束，未等到 01 秒'
            if mode == 'pause_01' else '打轴器：战斗在轴走完前结束')
        if mode == 'full':
            return (prefix + '；已读取结果页：' + result_words + '；'
                + _return_text(result) + '无需人工处理。')
        return (prefix + '；已读取结果页：' + result_words
            + '；未点击“下一步”，停留在结果页，无需人工处理。')
    if mode == 'pause_01':
        text = _pause_text(result)
        if text is not None:
            return '打轴器：' + text
        return ('打轴器：已按结束设置“01暂停”结束：战斗没有等到 01 秒，'
            '已读取结果页：' + result_words
            + '；未点击“下一步”，停留在结果页。')
    if mode == 'result':
        return ('打轴器：已按结束设置“结算页”结束：' + result_words
            + '；未点击“下一步”，任务停留在结果页。')
    return ('打轴器：已按结束设置“全流程”结束：' + result_words
        + '；' + _return_text(result))


def result_page_text(page):
    """Player words for the calibrated result page; unknown fields stay unconfirmed.

    Shared by the saved-report ending and the live early-end notification so both
    read the same victory/damage/score/ratio fields from the actual result page.
    """
    if not isinstance(page, dict):
        return '未读取战斗结果页'
    if page.get('victory') is True:
        parts = ['胜利']
    elif page.get('victory') is False:
        parts = ['失败']
    elif page.get('title'):
        parts = ['战斗结束（未显示胜利）']
    else:
        parts = ['战斗结束（胜负未确认）']
    if page.get('damage') is not None:
        parts.append(f"伤害合计 {page['damage']}")
    if page.get('score') is not None:
        parts.append(f"获得分数 {page['score']}")
    if page.get('ratio'):
        parts.append(f"伤害比例 {page['ratio']}")
    unconfirmed = page.get('unconfirmed') or []
    if unconfirmed:
        parts.append('未确认：' + '、'.join(_unconfirmed_label(key) for key in unconfirmed))
    return '，'.join(parts)


def _reason(reason, readback=None):
    """Short player words for the axis-runner error codes; unknown stays raw."""
    if reason.startswith('axis_calibration_'):
        return '轴校准缺失或损坏，当前不可执行；请先完成校准。'
    if reason.startswith('axis_runner_opening_readback_mismatch'):
        words = readback_words(readback)
        return ('暂停菜单读回不一致' + ('（' + words + '）' if words else '')
            + '，已停止且未继续操作。')
    if reason.startswith('axis_runner_team_recognition_failed'):
        return ('编队选人时无法识别角色，已停止且未继续操作；请确认游戏停在队伍编组页、'
            '角色列表完整可见后重新开始。')
    if reason.startswith('axis_runner_miss:ub_release'):
        # Whether the battle was actually left paused is reported from the pause
        # readback (result.paused_for_user), never assumed here.
        return ('记录秒没有确认到该角色的 UB 发动；继续执行会让后面的轴整体错位，'
            '需要暂停战斗等待手动处理（不补点、不重试）。')
    if reason.startswith('axis_runner_state_apply_failed'):
        return ('暂停菜单里没能确认应用该步的 SET／AUTO；继续执行会让后面的轴整体错位，'
            '需要暂停战斗等待手动处理（不补点、不重试）。')
    for prefix, message in (
            ('axis_runner_speed_unsupported', '战斗内打轴只支持 1 倍速或 2 倍速；请把战斗倍速改为 1 或 2 并重新核对保存。'),
            ('axis_runner_battle_speed_unsupported', '战斗内倍速变成了 4 倍速；打轴无法逐秒确认，已停止且不补点。'),
            ('axis_runner_step_seconds_unsupported', '轴里有步骤的剩余秒数超过 85；开局暂停后无法保证执行这些步，请把超过的步改到 85 或以内并重新核对保存。'),
            ('axis_runner_manual_start_timeout', '等待手动确认超时（训练编队页手动开战）。请核对游戏画面，不要直接重启任务。'),
            ('axis_runner_manual_start_required', '请核对当前编队和开始场景，在游戏内手动开战。'),
            ('axis_runner_carry_time_unverified', '打轴器只接手标准 90 秒普通刀。已停在返还时间确认框，程序未确认使用返还时间。'),
            ('axis_runner_battle_seconds_start_page_invalid', '返时刀必须从队伍编组页开始。请在游戏内手动选好“使用延长时间”并停在编队页后再重新开始；本次未发出任何输入。'),
            ('axis_runner_battle_seconds_invalid', '返时时间设置无效：只有公会战正式战与模拟战可以填写 6 到 90 秒的返时时间，训练模式固定 90 秒。本次未发出任何输入。'),
            ('axis_runner_no_executable_steps', '按本次返时后的实际目标换算，轴里没有任何可执行的步骤；本次未发出任何输入。请把返时时间调大或调整轴后再试。'),
            ('axis_runner_training_formal_dialog', '训练模式出现正式挑战确认框，请在游戏内取消。'),
            ('axis_runner_start_dialog_unexpected', '开战弹窗顺序异常。已停止，请核对游戏画面。'),
            ('axis_runner_start_page_invalid', '请按打轴器页的“开始设置”把游戏停在对应页面（魔物详情页或队伍编组页），再重新开始。'),
            ('axis_runner_start_scene_mismatch', '起始页与打轴器页“开始设置”里的场景不一致；本次未发出任何输入，请把游戏停在对应页面后重试。'),
            ('axis_runner_start_scene_unverified', '未能确认编队页上的“战斗开始”按钮。请检查当前编队、游戏弹窗和开始设置。'),
            ('axis_runner_training_formation_unverified', '未读到训练编队的“战斗开始”按钮。本次未修改编队或开战，请核对编队页和开始设置。'),
            ('axis_runner_formal_start_unverified', '未能识别公会战正式战的开始按钮；本次未发出开战输入，请手动核对编队页。'),
            ('axis_runner_clan_battle_not_simulation', '未能确认公会战模拟战编队（编队页未见“设定为模拟战”或“模拟战开始”）；本次未发出开战，请确认在模拟战编队后重试。'),
            ('axis_runner_team_mismatch', '编队无法核对：当前队伍与本轴不一致，已停止且未继续操作。'),
            ('axis_runner_character_not_found', '编队无法核对：未找到本轴角色，已停止且未继续操作。'),
            ('axis_runner_formation_', '编队无法核对，已停止且未继续操作。'),
            ('axis_runner_edit_readback_unknown', '编队修改后人数读回不符，已停止且未继续操作。'),
            ('axis_runner_add_readback_unknown', '加入角色后站位读回不符，已停止且未继续操作。'),
            ('axis_runner_team_not_cleared', '未能清空原有编队，已停止且未继续操作。'),
            ('axis_runner_list_unchanged_no_retry', '角色列表滚动后没有位移，已停止且未继续操作。'),
            ('axis_runner_list_position_unknown', '读不到角色列表的滚动位置，已停止且未继续操作。'),
            ('axis_runner_list_top_not_verified', '无法确认角色列表已回到顶部，已停止且未继续操作。'),
            ('axis_runner_frame_unknown', '读取不到编队画面，已停止且未继续操作。'),
            ('axis_runner_candidate_ambiguous', '角色头像识别异常，已停止且未继续操作。'),
            ('axis_runner_candidate_clipped', '角色头像被列表边缘截断，已停止且未继续操作。'),
            ('axis_runner_page_unknown', '页面识别不明，已停止且未继续操作。'),
            ('axis_runner_opening_window_missed', '错过了开局暂停窗口，已停止且不补点。'),
            ('axis_runner_miss:ub_release', '目标角色到记录秒数时仍未释放 UB（AUTO／SET 或 TP 状态不符）；已暂停战斗，等待手动处理。'),
            ('axis_runner_miss:passed_second', '错过了目标秒，需要暂停战斗，等待手动处理。'),
            ('axis_runner_miss:', '执行过程中错过或未确认某一步，已停止且不补点。'),
            ('axis_runner_battle_finished_early', '战斗在轴走完前结束，已停止且不补点。'),
            ('axis_runner_axis_stalled', '战斗读秒长时间没有变化（疑似卡住或掉线），已停止且不补点。'),
            ('axis_runner_axis_timeout', '战斗内执行超时，已停止且不补点。'),
            ('axis_runner_battle_auto_unknown', '无法确认战斗内 AUTO 状态，已停止且不补点。'),
            ('axis_runner_auto_readback_unknown', 'AUTO 读回不一致，已停止且不补点。'),
            ('axis_runner_tick_page_unknown', '未确认当前为战斗 HUD 页面，已停止且不补点。'),
            ('axis_runner_tick_clock_auto_unknown', '战斗 HUD 的剩余秒数和 AUTO 状态都读不到，已停止且不补点。'),
            ('axis_runner_tick_clock_unknown', '战斗 HUD 的剩余秒数读不到，已停止且不补点。'),
            ('axis_runner_tick_auto_unknown', '战斗 HUD 的 AUTO 状态读不到，已停止且不补点。'),
            ('axis_runner_tick_', '战斗 HUD 读取不明，已停止且不补点。'),
            ('axis_runner_pause_unverified', '暂停菜单页面识别超时，已停止且不补点。'),
            ('axis_runner_page_timeout', '页面识别超时，已停止且不补点。'),
            ('axis_runner_switch_readback_unknown', '开局设置读回不一致，已停止且未继续操作。'),
            ('axis_runner_speed_readback_unknown', '战斗倍速读回与保存不一致，已停止且不补点。'),
            ('axis_runner_resume_unverified', '恢复战斗后读回不一致，已停止且未继续操作。'),
            ('axis_runner_result_unverified', '未能确认战斗结果页，已停止；请手动核对当前画面。'),
            ('axis_runner_result_reward_unverified', '确认“获得挑战报酬”弹窗后仍未露出战斗结果页，已停止；请手动核对当前画面。'),
            ('axis_runner_result_', '战斗结果页读取失败，已停止；请手动核对当前画面。'),
            ('axis_runner_return_unverified', '未能确认“下一步”后的返回页面，已停止；请手动核对当前画面。'),
            ('axis_runner_disconnected_6002', '游戏已断线（6002），已停止；请手动重连并核对战斗结果。')):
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
        stopped = f"战斗内已按轴执行 {len(axis.get('executed') or [])}/{axis['total']} 步后停止。"
        seconds = axis.get('battle_seconds', result.get('battle_seconds'))
        return_mode = axis.get('return_mode', result.get('return_mode')) is True
        if return_mode or (type(seconds) is int and seconds < 90):
            stopped += (f"（返时刀本次战斗 {seconds} 秒，整体前移 "
                f"{axis.get('offset', result.get('offset', 90 - seconds))} 秒；原轴 "
                f"{axis.get('source_total', result.get('source_total', 0))} 步，本场跳过 "
                f"{axis.get('skipped_steps', result.get('skipped_steps', 0))} 步。）")
        detail.append(stopped)
    if result.get('paused_for_user'):
        detail.append('已暂停战斗并发送弹窗通知，等待手动处理；程序不会补点或重试。')
    elif result.get('battle_start') == 'player_observed':
        detail.append('已识别到手动开战，战斗可能仍在运行，请核对游戏画面。')
    elif result.get('battle_start') == 'awaiting_player':
        detail.append('程序未点击开战或确认消耗次数，不会自动重试。')
    elif result.get('battle_start') == 'sent':
        detail.append('本次已发出开战，战斗可能仍在运行；程序不会补点或重试。')
    elif result.get('battle_start') == 'unknown':
        detail.append('本次开战是否发出无法确认，请核对游戏当前画面。')
    elif result.get('battle_start') == 'not_sent':
        detail.append('本次未发出开战。')
    if isinstance(result.get('result_page'), dict):
        detail.append('已读取战斗结果页：' + result_page_text(result['result_page']) + '。')
    cleanup = result.get('cleanup')
    if isinstance(cleanup, dict):
        page = cleanup.get('page')
        if page == 'AXPage_training_list':
            detail.append('已确认游戏返回训练场列表。')
        elif type(page) is str and page:
            detail.append('未能返回训练场列表，游戏仍停留在' + _page_label(page)
                          + '，请手动核对当前画面。')
        else:
            detail.append('未能确认游戏是否已返回训练场列表，请手动核对当前画面。')
    if message is None:
        message = '执行过程中停止，结果未确认；请保留日志交维护端核查，不要直接重跑。'
        if reason:
            message += '\n诊断信息：' + reason
    return '\n'.join(['打轴器：已停止。', '原因：' + message, *detail])
