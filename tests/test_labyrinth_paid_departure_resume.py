"""Prove a paid departure once using this account's ticket delta and the actual starting guild."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_account, screen_guild_entry
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.screen_run import run_screen_batch
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_guild_browse_recovery import BINDING, Replay, UID, checkpoint
from test_labyrinth_screen_guild_entry import DEPARTURE_WORDS


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / '.runtime/clan-nov28/lab-screen-run/paid-departure-r16'
OPERATION = '3' * 32
PRICE_FRAME = '3dffe730c41f9b14517b34116ec60b13d242957b85e09269b5e451c41114b50c'
ACTIVE_FRAME = '5b7ae85fb937cb008e8d3d7fafe6f6f96e535f531563d4bca634a233ebc3569a'
REWARD_FRAME = 'fda6cf8dc8025cb2b290767b5b82ff550f2f682c089696b90387ac3b321e2ccc'
PICKER_FRAME = '57472585a056e9fe6d30d648f067c3d8cdb7e8c021792995b708da3de40493b6'


def paid_checkpoint():
    row = checkpoint()
    quote = dict(scene='guild_confirmation', handler='entry', quoted_guild_id=3, ticket_price=1,
                 frame=PRICE_FRAME, controls={'confirm_departure': [909, 615, 61, 36]})
    action = dict(type='confirm_departure', guild_id=3, difficulty=2)
    row.update(revision=16, pending=dict(id=OPERATION, action=action, before=quote))
    row['state'].update(last_action=dict(type='select_guild', guild_id=3, difficulty=2), last_after=quote)
    return row


def departure_reward():
    return dict(screen_guild_entry.classify(DEPARTURE_WORDS, None), handler='entry', frame=REWARD_FRAME)


class PaidReplay(Replay):
    def __init__(self, monkeypatch, after, *, uid=UID, tickets=42, active=True):
        super().__init__(monkeypatch, after, uid=uid, tickets=tickets, active=active)
        self.home['frame'] = ACTIVE_FRAME
        self.after = after
        self.next_plans = []

    def observe(self):
        return deepcopy(self.after) if self.page == 'opening' else super().observe()

    def navigation(self, port, action, before):
        if action['type'] == 'continue_labyrinth':
            assert self.page == 'labyrinth_home' and before['run_active'] is True and before['tickets'] == 42
            self.inputs.append(action['type'])
            self.page = 'opening'
        else:
            super().navigation(port, action, before)

    def reconcile(self, action, before, after):
        return screen_guild_entry.reconcile(action, before, after)

    def choose_action(self, observed, progress, decision):
        self.next_plans.append(deepcopy(observed))
        raise BatchStopped('stop_after_departure_accounted')

    def dispatch(self, action, observed):
        pytest.fail(f'unexpected second game input after resuming paid departure: {action}')


def run_recovery(tmp_path, row, game):
    (tmp_path / 'current.json').write_text(json.dumps(row), encoding='utf-8')
    uid = screen_account.read_account_id(game)
    store = ScreenRunStore(tmp_path, dict(BINDING, account_id=uid), row['settings'])
    recovery = screen_account.restore_after_identity(game, store.state, store.pending)
    elapsed = [0.0]

    def sleep(seconds):
        elapsed[0] += seconds

    run_screen_batch(game, None, store, Settings.parse(row['settings']), account_id=uid,
                     checkpoint=lambda: None, clock=lambda: elapsed[0], sleep=sleep, **recovery)


def assert_paid_once(tmp_path, row, game):
    with pytest.raises(BatchStopped, match='stop_after_departure_accounted'):
        run_recovery(tmp_path, row, game)
    saved = json.loads((tmp_path / 'current.json').read_text(encoding='utf-8'))
    evidence = dict(operation_id=OPERATION, guild_id=3, entry_tickets=43, home_tickets=42, ticket_price=1,
                    quote_frame=PRICE_FRAME, home_frame=ACTIVE_FRAME, opening_frame=game.after['frame'])
    assert saved['state']['departure_receipt'] == evidence
    assert saved['paid_departures'] == {OPERATION: dict(original=row['pending'], evidence=evidence)}
    assert saved['pending'] is None and saved['state']['actual_guild_id'] == 3
    assert saved['completed'] == {'3': 0} and not saved['finished'] and len(game.next_plans) == 1
    assert game.profile_reads == 1 and game.inputs == ['open_labyrinth', 'continue_labyrinth']


def test_paid_departure_recovered_from_guild_rewards(tmp_path, monkeypatch):
    assert_paid_once(tmp_path, paid_checkpoint(), PaidReplay(monkeypatch, departure_reward()))


@pytest.mark.parametrize(('uid', 'tickets', 'active'), [
    (UID + 1, 42, True), (UID, 41, True), (UID, 43, True), (UID, 42, False), (UID, 42, None)])
def test_only_matching_profile_and_exact_deduction_on_an_active_run_can_continue(
        tmp_path, monkeypatch, uid, tickets, active):
    row = paid_checkpoint()
    game = PaidReplay(monkeypatch, departure_reward(), uid=uid, tickets=tickets, active=active)
    with pytest.raises(BatchStopped):
        run_recovery(tmp_path, row, game)
    assert game.inputs == ([] if uid != UID else ['open_labyrinth']) and not game.next_plans
    assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row


@pytest.mark.parametrize('defect', ['wrong_guild', 'planned_only', 'missing_quote_frame'])
def test_ticket_delta_alone_never_settles_the_paid_journal(tmp_path, monkeypatch, defect):
    row = paid_checkpoint()
    seen = departure_reward()
    if defect == 'wrong_guild':
        seen.update(guild_id=4, actual_guild_id=4)
    elif defect == 'planned_only':
        seen = dict(scene='opening', guild_id=3, opening_step='select', handler='entry', frame=PICKER_FRAME)
    else:
        del row['pending']['before']['frame']
    game = PaidReplay(monkeypatch, seen)
    with pytest.raises(BatchStopped):
        run_recovery(tmp_path, row, game)
    assert game.inputs == (['open_labyrinth'] if defect == 'missing_quote_frame'
                           else ['open_labyrinth', 'continue_labyrinth'])
    assert not game.next_plans
    assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row


@pytest.mark.private_replay
def test_real_first_picker_uniquely_identifies_the_guild_before_r16_is_settled(tmp_path, monkeypatch, record_property):
    from pcr_maa import native
    from pcr_maa.labyrinth.team_execution import resource_characters
    from pcr_maa.labyrinth.timing import Timings
    from pcr_maa.replay import SavedImages

    manifest = EVIDENCE / 'sources.json'
    if not manifest.is_file():
        pytest.skip('November 28 private R16 departure and first-picker replay unavailable')
    sources = json.loads(manifest.read_text(encoding='utf-8'))
    path = EVIDENCE / 'redacted-checkpoint.json'
    assert sha256(path.read_bytes()).hexdigest() == sources['redacted_checkpoint_sha256']
    assert sources['source_checkpoint_sha256'] == '5ef692bb408c12aa94544a57127d79a40cc4c007dc9c8f29dfaeac5975a02553'
    for img in sources['frames'].values():
        assert sha256((ROOT / img['file']).read_bytes()).hexdigest() == img['png_sha256']
    row = json.loads(path.read_text(encoding='utf-8'))
    assert row['revision'] == 16 and row['pending']['before']['frame'] == PRICE_FRAME
    image = native.read_image(ROOT / sources['frames']['choice']['file'])
    assert sha256(image.tobytes()).hexdigest() == PICKER_FRAME
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    controller = SavedImages([[image] for _ in range(8)])
    tasker = native.bind(native.load_resource(ROOT / 'assets/resource'), controller)
    try:
        port = SimpleNamespace(tasker=tasker, stop=lambda: False, settings=Settings.parse(row['settings']),
                               progress=dict(row['state'], pending=row['pending'], pending_action=row['pending']['action']),
                               characters=resource_characters(tasker, Timings()))
        for _ in range(5):
            seen = screen_guild_entry.observe(port, SimpleNamespace(kind='free_role_reward'))
            if seen and seen.get('actual_guild_id') is not None:
                break
        assert seen.get('actual_guild_id') == 3 and seen['opening_step'] == 'select' and seen['count'] == 0
        ids = seen['observed_roster_ids']
        assert len(set(ids)) >= 3
        rosters = row['settings']['strategy']['guild_units']
        assert [guild for guild, roster in rosters.items() if set(ids).issubset(roster)] == ['3']
        record_property('recognized_character_ids', ','.join(ids))
        assert not controller.clicks and not controller.swipes
    finally:
        native.wait_job(tasker.post_stop(), seconds=10)
    assert_paid_once(tmp_path, row, PaidReplay(monkeypatch, dict(seen, handler='entry', frame=PICKER_FRAME)))
