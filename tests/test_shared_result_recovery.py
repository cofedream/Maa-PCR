"""No task or controller is started. Bind only the last applicable settled entry."""
from types import SimpleNamespace as NS

import pytest

from pcr_maa import result_checkpoint as cp


def test_regular_closed_journal_does_not_need_another_full_history_read():
    class CheckedHistory:
        def exists(self):
            return True

        def read_bytes(self):
            pytest.fail('the validated journal has no archived follow-up')

    journal = NS(path=CheckedHistory())
    events = [dict(state='in_flight'), dict(state='settled')] * 900
    assert cp.recover(journal, events, 'event') is events


@pytest.mark.parametrize('kind', ['abyss', 'event', 'preset'])
def test_same_valued_terminals_bind_to_their_own_preceding_prefix(kind, tmp_path):
    import hashlib
    import json

    journal = NS(directory=tmp_path, path=tmp_path / 'ledger.jsonl')
    end = dict(state='settled', disposition=cp.DISPOSITION, slot=2)
    events = [dict(state='in_flight', id=1), end, dict(state='in_flight', id=2), end.copy()]
    if kind == 'preset':
        events += [dict(state='in_flight', id=3), dict(state='settled', slot=1)]
    lines = [(json.dumps(row) + '\r\n').encode() for row in events]
    journal.path.write_bytes(b''.join(lines))
    slot = 2 if kind == 'preset' else None
    pending, checkpoint = cp.pending_result(journal, events, kind, slot=slot)
    assert pending is events[3] and checkpoint.original == events[2]
    assert checkpoint.root_sha == hashlib.sha256(b''.join(lines[:3])).hexdigest()
    # A later ordinary settlement wins. Never revive the older one.
    events += [dict(state='in_flight'), dict(state='settled', slot=2)]
    assert cp.pending_result(journal, events, kind, slot=slot) == (None, None)


def test_pending_result_needs_a_matching_record_before_any_followup():
    calls = []
    port = NS(recover_result=calls.append)
    with pytest.raises(ValueError, match='missing_pending_result'):
        cp.resume_result(port, {}, NS(read=lambda: None))
    assert not calls


def test_failed_recovery_remains_blocked_and_preserves_measurement_wrapper():
    port, calls, report = NS(recover_result=lambda r: pytest.fail('bypassed call wrapper')), [], {}

    def timed(name, item):
        calls.append((name, item))
        return dict(recovery_verified=False)

    assert not cp.resume_result(port, report, NS(read=lambda: 'pinned'), call=timed)
    assert calls == [('recover_result', 'pinned')]
    assert report['retry_permitted'] is False
    assert report['outcome'] == 'result_verified_followup_incomplete'

