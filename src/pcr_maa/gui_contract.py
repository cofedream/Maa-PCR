"""No-IO combination contract for a future GUI/MFA named instance.

Only module choices are restored. The caller supplies fresh execute, game day,
context, device/config and schedule permissions to supported_daily separately.
This module never dispatches work, stores files, or establishes permission.
"""
from . import axis_contract, supported_daily
from .i18n import t


def make_combination(selected_modules, *, rewards_final=False):
    """Return independent version-1 choices preserving the player-selected order."""
    if selected_modules is None:
        raise ValueError('explicit_selected_modules_required')
    if isinstance(selected_modules, (list, tuple)) and 'guide_trial' in selected_modules:
        raise ValueError('guide_trial_removed')
    plan = supported_daily.build_plan(selected_modules=selected_modules, rewards_final=rewards_final)
    return dict(version=1, selected_modules=[n for n in plan if n != 'rewards_final'],
                rewards_final=rewards_final)


def validate_combination(value):
    """Validate restored data; reject every extra field, including authority."""
    if (type(value) is not dict or set(value) != {'version', 'selected_modules', 'rewards_final'}
            or type(value['version']) is not int or value['version'] != 1
            or type(value['selected_modules']) is not list):
        raise ValueError('invalid_combination')
    return make_combination(value['selected_modules'], rewards_final=value['rewards_final'])


def build_plan(combination):
    """Return an offline tuple of step names, including an optional final claim."""
    value = validate_combination(combination)
    return supported_daily.build_plan(selected_modules=value['selected_modules'],
                                      rewards_final=value['rewards_final'])


def result_text(report):
    """Map business reports and Agent exceptions to display text; perform no IO."""
    if 'steps' not in report and report.get('error'):
        error = str(report['error'])
        message = {
            'owner_denied': t('pcr.task_queue.contract.result_text.message'),
            'owner_reply_timeout_no_retry': t('pcr.task_queue.contract.result_text.message_2'),
            'owner_channel_closed_or_invalid': t('pcr.task_queue.contract.result_text.message_3'),
            'alpha_result_publication_failed': t('pcr.task_queue.contract.result_text.message_4'),
            'guide_trial_removed': t('pcr.task_queue.contract.result_text.message_5'),
        }.get(error, t('pcr.task_queue.contract.result_text.message_6'))
        reason = t('pcr.axis.report.summary_13', error)
        if report.get('source_error'):
            reason += t('pcr.task_queue.contract.result_text', report['source_error'])
        return '\n'.join([t('pcr.task_queue.contract.result_text_2'), message,
            t('pcr.task_queue.contract.result_text_3'),
            reason])
    if report.get('kind') == axis_contract.KIND:
        # The axis runner owns its execution and its player-facing words; this
        # module only routes the saved report to the right renderer.
        from .axis_report import summary as axis_summary
        return axis_summary(report, player=True)
    return supported_daily.summary(report, player=True)
