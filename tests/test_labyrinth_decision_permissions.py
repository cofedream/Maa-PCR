import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from pcr_maa.labyrinth import decision_component as component
from pcr_maa.labyrinth import decision_receipts


def denied(*args, **kwargs):
    raise PermissionError('private install path')


@pytest.mark.parametrize('scope', ['list', 'read'])
def test_unreadable_installed_files_report_a_permission_error(tmp_path, monkeypatch, scope):
    if scope == 'list':
        monkeypatch.setattr(Path, 'iterdir', denied)
    else:
        (tmp_path / 'test.dll').touch()
        monkeypatch.setattr(component, 'PAYLOAD_FILES', ('test.dll',))
        monkeypatch.setattr(component, '_digest', denied)
    with pytest.raises(component.DecisionComponentError, match='^decision_payload_access_denied$'):
        component.verify_payload(tmp_path)


@pytest.mark.parametrize('operation,expected', [
    ('mkdtemp', 'decision_work_directory_access_denied'),
    ('socket', 'decision_listener_access_denied'),
    ('Popen', 'decision_execute_access_denied'),
    ('kill_on_parent_exit', 'decision_job_access_denied'),
])
def test_startup_reports_the_denied_step(tmp_path, monkeypatch, operation, expected):
    monkeypatch.setattr(component, 'verify_payload', lambda _: None)
    monkeypatch.setattr(component, 'natural_run_config', lambda _: {})
    child = Mock()
    child.poll.return_value = None
    monkeypatch.setattr(component.subprocess, 'Popen', lambda *args, **kwargs: child)
    owner = {'mkdtemp': component.tempfile, 'socket': component.socket,
             'Popen': component.subprocess, 'kill_on_parent_exit': component}[operation]
    monkeypatch.setattr(owner, operation, denied)
    with pytest.raises(component.DecisionComponentError, match=f'^{expected}$'):
        with component.DecisionComponent(tmp_path, tmp_path / 'run'):
            pytest.fail('a denied startup was accepted')
    if operation == 'kill_on_parent_exit':
        child.terminate.assert_called_once()
        child.wait.assert_called_once()


def test_permission_receipt_distinguishes_install_from_run_directory(tmp_path, monkeypatch):
    messages = []
    monkeypatch.setattr(decision_receipts.player_log, 'text', messages.append)
    for code, kind in [('decision_payload_access_denied', 'relic_choice'),
                       ('decision_work_directory_access_denied', 'event')]:
        receipts = decision_receipts.DecisionReceipts(tmp_path)
        receipts.write(kind, 'unavailable', reason=code + ': private install path')
    rows = [json.loads(line) for line in receipts.path.read_text(encoding='utf-8').splitlines()]
    assert [row['reason'] for row in rows] == ['decision_payload_access_denied', 'decision_work_directory_access_denied']
    assert '安装文件' in messages[0] and '运行目录' in messages[1]
    assert 'private install path' not in str(rows) + str(messages)
