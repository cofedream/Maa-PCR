"""Keep a cold event continuation bound to the original native readback."""
from types import SimpleNamespace
import sys

import pytest

from pcr_maa.labyrinth import screen_account, screen_encounters, screen_run_store


class SceneReads:
    tasker = None
    stop = staticmethod(lambda: False)

    def __init__(self, frames):
        self._frames = iter(frames)
        self.progress = {'original': True}
        self.reads = []

    def set_progress(self, progress):
        self.progress = progress

    def observe(self):
        self.reads.append(self.progress)
        return next(self._frames)


@pytest.mark.parametrize('case', [
    'confirmed', 'background_differs', 'absent_archive', 'foreign_binding', 'foreign_run', 'stale_revision',
    'foreign_operation', 'changed_first', 'changed_second', 'foreign_recruits', 'unstable',
])
def test_event_join_cold_account_continuation(monkeypatch, case):
    binding = dict(server='cn', device='emulator-5554', account_id=1001)
    pending = dict(id='a' * 32, action=dict(type='close_joined', unit_ids=[104701]), before={})
    state = dict(last_action=dict(type='event_select', event_id=1112, choice_id=11122))
    row = dict(binding=binding, run_id='b' * 32, revision=9, state=state, pending=pending)
    monkeypatch.setattr(screen_run_store, 'existing_screen_context', lambda *args: row)
    proof = dict(binding=binding, run_id=row['run_id'], revision=row['revision'],
                 operation_id=pending['id'], unit_ids=[135601, 124701, 119001])
    first = dict(scene='joined', added_unit_ids=proof['unit_ids'], joined_read_id=100)
    second = dict(first, joined_read_id=101)
    if case == 'absent_archive':
        proof = None
    elif case == 'foreign_binding':
        proof['binding'] = dict(binding, account_id=1002)
    elif case == 'foreign_run':
        proof['run_id'] = 'c' * 32
    elif case == 'stale_revision':
        proof['revision'] -= 1
    elif case == 'foreign_operation':
        proof['operation_id'] = 'd' * 32
    elif case == 'changed_first':
        first['added_unit_ids'] = [120001]
    elif case == 'changed_second':
        second['added_unit_ids'] = [120001]
    elif case == 'foreign_recruits':
        first['added_unit_ids'] = second['added_unit_ids'] = [135601, 124701, 120001]
    elif case == 'background_differs':
        proof['gold'], first['gold'], second['gold'] = 3440, 3640, 3840
    elif case == 'unstable':
        second['joined_read_id'] = first['joined_read_id']
    port = SceneReads([first, second])

    def read_archive(app_root, context, *, checkpoint):
        checkpoint()
        assert app_root == 'app' and context == row
        return proof

    def validate_followup(progress, original, previous, current):
        assert progress == state and original == pending
        assert previous == first and current == second
        if (previous['added_unit_ids'] != current['added_unit_ids']
                or previous['joined_read_id'] == current['joined_read_id']):
            return None
        return dict(operation_id=pending['id'], visible_unit_ids=current['added_unit_ids'])

    module = 'pcr_maa.labyrinth.screen_event_join_trace'
    monkeypatch.setitem(sys.modules, module, SimpleNamespace(read_event_join_followup=read_archive))
    monkeypatch.setattr(screen_encounters, 'event_11122_followup', validate_followup, raising=False)
    result = screen_account.read_formation_continuation(port, 'app', 'checkpoint', 'cn', binding['device'])
    assert port.progress == {'original': True}
    if case in ('confirmed', 'background_differs'):
        assert result == dict(binding=binding, run_id=row['run_id'], revision=9, operation_id=pending['id'],
                              observed=second, event_join_followup=dict(
                                  operation_id=pending['id'], visible_unit_ids=second['added_unit_ids'],
                                  binding=binding, run_id=row['run_id'], revision=9))
    else:
        assert result is None
    required_reads = 0 if case.startswith(('absent_archive', 'foreign_binding', 'foreign_run',
                                            'stale_revision', 'foreign_operation')) else 2
    assert port.reads == [dict(state, pending=pending, pending_action=pending['action'])] * required_reads
