"""Formal GUI journal layout. All battles and all journal contents here are synthetic."""
import os

from pcr_maa.clan_battle_batch import execute_batch
from pcr_maa.preset_execution import Journal
from test_clan_battle_batch import NOW, Port, daily_request


def test_candidate_link_rejected_then_original_install_resumes_on_same_lock(tmp_path, daily_request):
    original = tmp_path / '原安装' / '.runtime' / 'clan-battle-daily-work'
    candidate = tmp_path / '候选' / '.runtime' / 'clan-battle-daily-work'
    original.mkdir(parents=True)
    candidate.parent.mkdir(parents=True)
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(str(original), str(candidate))
    else:
        candidate.symlink_to(original, target_is_directory=True)

    def start(directory, port):
        return execute_batch(port, Journal(directory / 'ledger'), daily_request, now=NOW, explicit_start=True)

    port = Port(daily_request)
    stopped = start(candidate, port)
    assert stopped['error'] == 'unsafe_control_path'
    assert stopped['consumption_sent'] is False and stopped['attempts'] == []
    assert port.executions == [] and port.remaining == 3
    assert not list(original.rglob('batch.json')) and not list(original.rglob('transactions.jsonl'))
    lock, = original.rglob('transaction.lock')
    original_lock = lock.stat()

    completed = start(original, port)
    assert completed['outcome'] == 'complete' and completed['regular_settled'] == 3
    assert os.path.samestat(original_lock, lock.stat())
    records, = original.rglob('transactions.jsonl')
    history = records.read_bytes()
    assert len(history.splitlines()) == 6
    assert start(original, port)['remaining_count'] == 0
    assert len(port.executions) == 3 and records.read_bytes() == history
