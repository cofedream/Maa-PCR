from copy import deepcopy
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_account, screen_entry, screen_link_choice, screen_link_navigation
from pcr_maa.labyrinth import screen_opening_invite, screen_reward_navigation_store as journal
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore


SERVER = 'cn-bilibili'
DEVICE = 'test-device'
FIRE_UNITS = [100101, 100401, 100501]


def joined(units):
    return dict(scene='joined', handler='encounters', frame='b' * 64, added_unit_ids=list(units),
                candidate_actions=[dict(type='close_joined', unit_ids=list(units))])


def map_page():
    return dict(scene='map', handler='map', frame='c' * 64, map_read_id=19, region=1,
                map=dict(current=1, region=1, nodes=[dict(id=0), dict(id=1)], edges=[[0, 1]],
                         frame_sha256='c' * 64))


def ticket(directory, **extra_state):
    store = ScreenRunStore(directory, dict(server=SERVER, device=DEVICE, account_id=123),
                           dict(goals=[dict(guild_id=5, clears=1)]))
    close = dict(type='close_ticket', element='火', ticket_id=31100000, count=3, remaining=1, choice_num=2)
    select = dict(close, type='select_ticket')
    before = dict(scene='link_obtained', handler='encounters', element='火', ticket_id=31100000,
                  quantity=3, frame='a' * 64, candidate_actions=[close])
    store.update(dict(run_id=store.run_id, entry_tickets=43, target_guild_id=5, actual_guild_id=5,
                      actual_difficulty=4, region=1, last_action=select, last_after=before,
                      last_before=dict(scene='ticket_choice', candidate_actions=[select]), **extra_state))
    store.begin(close, before)
    return store


class Screen:
    def __init__(self, page):
        self.page = page
        self.progress = {}
        self.closes = []
        self.observations = 0

    def set_progress(self, progress):
        self.progress = progress

    def observe(self):
        self.observations += 1
        return deepcopy(self.page)

    def reconcile(self, action, before, observed):
        if action['type'] == 'close_joined':
            return screen_link_choice.reconcile_joined_close(action, before, observed)
        return screen_link_choice.reconcile(action, before, observed)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(screen_link_navigation, 'monotonic', lambda: now[0])
    monkeypatch.setattr(screen_link_navigation, 'sleep', lambda seconds: now.__setitem__(0, now[0] + seconds))


def run(screen, path):
    return screen_link_navigation.prepare_identity_navigation(screen, path, SERVER, DEVICE, lambda: None)


def test_write_once_close_then_read_map_preserves_original_intent(tmp_path, monkeypatch):
    store = ticket(tmp_path)
    original = store.path.read_bytes()
    context = journal.pending_ticket_context(tmp_path, SERVER, DEVICE)
    screen = Screen(joined(FIRE_UNITS))

    def guarded_close(port, units):
        prepared = journal.read_reward_close(tmp_path, context)
        assert prepared['status'] == 'prepared' and prepared['operation_id'] == store.pending['id']
        assert prepared['joined']['link_grant']['unit_ids'] == units == FIRE_UNITS
        assert store.path.read_bytes() == original
        port.closes.append(list(units))
        port.page = map_page()

    monkeypatch.setattr(screen_opening_invite, 'close_joined_once', guarded_close)
    run(screen, tmp_path)
    closed = journal.read_reward_close(tmp_path, context)
    assert closed['status'] == 'closed' and closed['after'] == map_page()
    assert closed['source_ticket_id'] == store.pending['id']
    assert closed['navigation_id'] != store.pending['id']
    assert screen.closes == [FIRE_UNITS] and store.path.read_bytes() == original
    screen.page = joined(FIRE_UNITS)
    assert run(screen, tmp_path) == closed
    assert screen.closes == [FIRE_UNITS] and journal.read_reward_close(tmp_path, context) == closed


def test_click_exception_then_same_popup_preserves_prepared_without_resend(tmp_path, monkeypatch):
    store = ticket(tmp_path)
    original = store.path.read_bytes()
    context = journal.pending_ticket_context(tmp_path, SERVER, DEVICE)
    screen = Screen(joined(FIRE_UNITS))

    def unknown_click(port, units):
        port.closes.append(list(units))
        raise BatchStopped('input_outcome_unknown')

    monkeypatch.setattr(screen_opening_invite, 'close_joined_once', unknown_click)
    with pytest.raises(BatchStopped):
        run(screen, tmp_path)
    receipt = journal.read_reward_close(tmp_path, context)
    assert receipt['status'] == 'prepared'
    with pytest.raises(BatchStopped, match='screen_reward_close_pending'):
        run(screen, tmp_path)
    assert journal.read_reward_close(tmp_path, context) == receipt and screen.closes == [FIRE_UNITS]
    screen.page = dict(scene='adventure', handler='entry', frame='a' * 64)
    assert run(screen, tmp_path) == receipt
    assert journal.read_reward_close(tmp_path, context) == receipt
    screen.page = map_page()
    run(screen, tmp_path)
    assert journal.read_reward_close(tmp_path, context)['status'] == 'closed'
    assert screen.closes == [FIRE_UNITS] and store.path.read_bytes() == original


def test_unissued_close_on_map_cannot_create_receipt(tmp_path, monkeypatch):
    ticket(tmp_path)
    context = journal.pending_ticket_context(tmp_path, SERVER, DEVICE)
    monkeypatch.setattr(screen_opening_invite, 'close_joined_once', lambda *_: pytest.fail('unexpected input'))
    assert run(Screen(map_page()), tmp_path) is None
    assert journal.read_reward_close(tmp_path, context) is None


@pytest.mark.parametrize('units', [FIRE_UNITS[:2], [100101, 100401, 103601]])
def test_incomplete_or_wrong_element_cannot_prepare_close(tmp_path, monkeypatch, units):
    store = ticket(tmp_path)
    original = store.path.read_bytes()
    context = journal.pending_ticket_context(tmp_path, SERVER, DEVICE)
    screen = Screen(joined(units))
    screen.progress = {'prior': True}
    monkeypatch.setattr(screen_opening_invite, 'close_joined_once', lambda *_: pytest.fail('unexpected input'))
    with pytest.raises(BatchStopped, match='screen_reward_navigation_unknown'):
        run(screen, tmp_path)
    assert store.path.read_bytes() == original and journal.read_reward_close(tmp_path, context) is None
    assert screen.progress == {'prior': True}


def test_pending_shop_payment_is_never_closed_or_settled_as_ticket(tmp_path, monkeypatch):
    store = ticket(tmp_path, shop_balance_due=dict(kind='role_imprint', price=300, before=800))
    original = store.path.read_bytes()
    screen = Screen(joined(FIRE_UNITS))
    monkeypatch.setattr(screen_opening_invite, 'close_joined_once', lambda *_: pytest.fail('unexpected input'))
    assert run(screen, tmp_path) is None
    assert screen.observations == 0 and store.path.read_bytes() == original
    assert not (tmp_path / 'reward-navigation').exists()


@pytest.mark.parametrize(('count', 'active'), [(42, True), (41, True), (42, False)])
def test_after_identity_only_verified_active_ticket_card_is_continued(tmp_path, monkeypatch, count, active):
    move = dict(kind='link', encounter=dict(kind='link', scene='ticket_choice', frame='e' * 64))
    store = ticket(tmp_path, move_target=move)
    home = dict(scene='labyrinth_home', handler='entry', tickets=count, ticket_count=count,
                run_active=active, frame='d' * 64)
    pages = iter([home, map_page()])
    inputs = []
    port = SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False, set_progress=lambda value: None,
                           observe=lambda: next(pages))

    monkeypatch.setattr(screen_entry, 'dispatch', lambda port, action, before: inputs.append(action['type']))
    if count == 42 and active:
        assert screen_account.restore_after_identity(port, store.state, store.pending) == {'link_home': home}
        assert inputs == ['continue_labyrinth']
    else:
        with pytest.raises(BatchStopped, match='screen_old_run_resume_unknown'):
            screen_account.restore_after_identity(port, store.state, store.pending)
        assert not inputs
