"""Legacy request fixtures and read-only checkpoint reconciliation."""
import json
import pytest

from pcr_maa.labyrinth.batch import BatchStopped, Binding
from pcr_maa.labyrinth.config import Goal, Settings
from pcr_maa.labyrinth.owned_runtime import ConfigurationError, parse_request
from pcr_maa.labyrinth.routes import Policy
from pcr_maa.labyrinth.legacy_checkpoint import pending_checkpoint, reconcile_idle, store_directory


def ordinary_settings():
    return Settings((Goal(1, 1),), policy=Policy(area3_bosses=(), area5_bosses=()), reroll=False)


def request_body(tmp_path):
    adb = tmp_path / 'adb.exe'
    adb.write_bytes(b'test-only; not executed')
    return dict(version=1, access_mode='screen', connection=dict(
        adb_path=str(adb), serial='127.0.0.1:65530'), settings=ordinary_settings().payload())


def test_removed_mode_never_authenticates(tmp_path):
    with pytest.raises(ConfigurationError):
        parse_request(request_body(tmp_path))


def _old_file(root, serial, account=123):
    path = store_directory(root / '.runtime/labyrinth-work', 'cn-bilibili', serial) / 'current.json'
    path.parent.mkdir(parents=True)
    row = dict(version=1, run_id='a'*32, revision=2, pending=None, finished=False, completed={'1': 0},
               binding=dict(server='cn-bilibili', device=serial, account_id=account),
               state=dict(shop_balance_due={'before': 800, 'price': 600}), settings=ordinary_settings().payload())
    path.write_text(json.dumps(row), encoding='utf-8')
    return path


def test_protocol_start_preserves_unread_screen_balance_and_skips_login(tmp_path, monkeypatch):
    from test_labyrinth_owned_startup import runtime
    owner, _, calls = runtime(tmp_path, monkeypatch)
    path = _old_file(tmp_path, owner.request.connection['serial'], owner.request.account_id)
    original = path.read_bytes()
    assert owner.run()['outcome'] == 'screen_pending_readback_unknown'
    assert 'client' not in calls and 'controller' not in calls
    assert path.read_bytes() == original


@pytest.mark.parametrize('active', [True, False])
def test_reconcile_requires_same_owner_and_two_idle_reads_without_changing_history(tmp_path, active):
    from types import SimpleNamespace
    path = _old_file(tmp_path, 'device')
    original = path.read_bytes()
    with pytest.raises(BatchStopped, match='binding_changed'):
        pending_checkpoint(path.parent, 'cn-bilibili', 'device', 777)
    def check():
        return pending_checkpoint(path.parent, 'cn-bilibili', 'device', 123)
    binding = Binding(123, 'device')
    values = iter([False, active])
    def top():
        current = next(values)
        return dict(binding=binding.payload(), frame=next(frames), verified=True,
                    fresh_start=not current, enter_id=int(current))
    frames = iter([1, 2])
    port = SimpleNamespace(binding=binding, top=top)
    if active:
        with pytest.raises(BatchStopped, match='pending_readback'):
            reconcile_idle('cn-bilibili', port, check())
        assert check()
    else:
        reconcile_idle('cn-bilibili', port, check())
        assert check() is None
    assert path.read_bytes() == original
    path.write_text('{', encoding='utf-8')
    with pytest.raises(BatchStopped, match='checkpoint_invalid'):
        check()
