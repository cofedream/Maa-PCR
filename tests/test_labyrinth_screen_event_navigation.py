from copy import deepcopy
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_account, screen_encounters, screen_entry, screen_event_choice
from pcr_maa.labyrinth import screen_event_navigation
from pcr_maa.labyrinth import screen_event_navigation_store as journal
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore


SERVER = 'cn-bilibili'
DEVICE = 'event-test-device'
RECRUIT = 131701
AMOUNT = 200
EVENT = dict(type='event_select', event_id=1105, choice_id=11051)
GOLD_BEFORE_BONUS = 4380
ROSTER = [101101, 109101, 117101, 106801, 130101, 181001, 101701, 109401, 133201, RECRUIT]


def map_page(*, read_id=81, frame='d' * 64, gold=GOLD_BEFORE_BONUS + AMOUNT, region=1, count=10):
    hud = dict(region=region, unit_count=count, relic_count=1)
    if gold is not None:
        hud['gold'] = gold
    return dict(scene='map', handler='map', frame=frame, map_read_id=read_id, **hud,
                map=dict(current=5, frame_sha256=frame, nodes=[dict(id=2), dict(id=5)], edges=[[2, 5]], **hud))


class Screen:
    def __init__(self, pages):
        self.pages = list(pages)
        self.progress = {'previous': True}
        self.observations = []

    def set_progress(self, value):
        self.progress = value

    def observe(self):
        if len(self.pages) > 1:
            value = self.pages.pop(0)
        else:
            value = self.pages[0]
        self.observations.append(deepcopy(value))
        return deepcopy(value)

    def reconcile(self, action, before, after):
        return screen_encounters.reconcile(action, before, after)


def event_context():
    pick = dict(type='select_unit', choice_num=3, unit_id=RECRUIT)
    close = dict(type='close_joined', unit_ids=[RECRUIT])
    recruit = dict(scene='joined', handler='encounters', added_unit_ids=[RECRUIT], candidate_actions=[close],
                   frame='a' * 64)
    pending = dict(id='1' * 32, action=close, before=recruit)
    origin = dict(kind='event', target=5, map=dict(region=1, current=2, unit_count=9, relic_count=1,
                                                   frame_sha256='1' * 64),
                  encounter=dict(kind='event', scene='event', frame='e' * 64))
    origin['event_battle'] = dict(event_id=EVENT['event_id'], choice_id=EVENT['choice_id'], amount=AMOUNT,
                                  offer_description='向战斗格子（普通难度）的 敌人发起挑战 ＋阿尔法金币×200',
                                  target=5, region=1, origin_frame='1' * 64, encounter_frame='e' * 64,
                                  offer_frame='2' * 64, challenge_frame='3' * 64, start_frame='4' * 64,
                                  win_frame='5' * 64, challenge_kind='normal_challenge',
                                  gold_before_bonus=GOLD_BEFORE_BONUS, gold_before_bonus_frame=recruit['frame'])
    state = dict(run_id='2' * 32, actual_guild_id=5, target_guild_id=5, actual_difficulty=3,
                 entry_tickets=43, region=1, gold=3570, battle_started=True, challenge_kind='normal_challenge',
                 challenge_region=1,
                 move_target=origin, last_action=pick, last_after=dict(recruit, frame='b' * 64, awaiting_join_ids=[]),
                 last_before=dict(scene='unit_choice', handler='encounters', remaining=1,
                                  candidate_actions=[pick], frame='c' * 64), owned_unit_ids=list(ROSTER),
                 owned_relic_ids=[10001])
    return dict(run_id=state['run_id'], revision=104, binding=dict(server=SERVER, device=DEVICE, account_id=123),
                state=state, pending=pending)


@pytest.fixture
def original(tmp_path):
    model = event_context()
    store = ScreenRunStore(tmp_path, model['binding'], dict(goals=[dict(guild_id=5, clears=1)]))
    store.update(dict(model['state'], run_id=store.run_id))
    store.begin(model['pending']['action'], model['pending']['before'])
    context = journal.event_context(tmp_path, SERVER, DEVICE)
    assert context is not None
    return store, context


def award(read_id, char):
    return dict(scene='event_gold_obtained', handler='encounters', amount=AMOUNT, gold=GOLD_BEFORE_BONUS + AMOUNT,
                result_read_id=read_id, result_frame=char * 64, event_source=EVENT, frame=char * 64,
                signature=['获得道具', f'阿尔法金币×{AMOUNT}'], items=[dict(name='阿尔法金币', quantity=AMOUNT)],
                candidate_actions=[dict(type='close_event_gold', amount=AMOUNT)])


def run(screen, path):
    return screen_event_navigation.prepare_event_identity_navigation(screen, path, SERVER, DEVICE, lambda: None)


def test_two_reads_then_durable_close_preserves_original_role_receipt(tmp_path, original, monkeypatch):
    store, context = original
    original_bytes = store.path.read_bytes()
    first, second = award(70, 'a'), award(71, 'b')
    screen = Screen([first, second, map_page()])
    clicks = []

    def close(port, action, before):
        record = journal.read_event_close(tmp_path, context)
        assert record['status'] == 'prepared' and record['source_join_id'] == store.pending['id']
        assert record['first_read'] == first and record['award'] == second
        assert screen.observations == [first, second] and before == second
        assert store.path.read_bytes() == original_bytes
        clicks.append(action)

    monkeypatch.setattr(screen_event_choice, 'dispatch', close)
    record = run(screen, tmp_path)
    assert record['status'] == 'closed' and record['after'] == map_page()
    assert record['navigation_id'] != store.pending['id']
    screen.pages = [first]
    assert run(screen, tmp_path) == record
    assert clicks == [dict(type='close_event_gold', amount=AMOUNT)] and store.path.read_bytes() == original_bytes


def test_unknown_close_then_still_on_reward_keeps_intent_and_never_resends(tmp_path, original, monkeypatch):
    store, context = original
    original_bytes = store.path.read_bytes()
    screen = Screen([award(70, 'a'), award(71, 'b')])
    now = [0.0]
    monkeypatch.setattr(screen_event_navigation, 'monotonic', lambda: now[0])
    monkeypatch.setattr(screen_event_navigation, 'sleep', lambda seconds: now.__setitem__(0, now[0] + seconds))
    clicks = []

    def interrupted(port, action, before):
        clicks.append(action)
        raise BatchStopped('unknown_input')

    monkeypatch.setattr(screen_event_choice, 'dispatch', interrupted)
    with pytest.raises(BatchStopped, match='unknown_input'):
        run(screen, tmp_path)
    prepared = journal.read_event_close(tmp_path, context)
    assert prepared['status'] == 'prepared'
    with pytest.raises(BatchStopped, match='screen_reward_close_pending'):
        run(screen, tmp_path)
    assert journal.read_event_close(tmp_path, context) == prepared
    screen.pages = [dict(scene='adventure', handler='entry')]
    assert run(screen, tmp_path) == prepared
    screen.pages = [map_page()]
    assert run(screen, tmp_path)['status'] == 'closed'
    assert clicks == [dict(type='close_event_gold', amount=AMOUNT)]
    assert screen.progress == {'previous': True} and store.path.read_bytes() == original_bytes


@pytest.mark.parametrize('following', ['complete', 'still_missing', 'cancel', 'wrong_gold', 'wrong_count', 'wrong_region'])
def test_prepared_event_close_observes_map_until_balance_is_read(tmp_path, original, monkeypatch, following):
    store, context = original
    main_ledger = store.path.read_bytes()
    reward = dict(award(71, 'b'), first_read=award(70, 'a'), event_battle=context['state']['move_target']['event_battle'])
    prepared = journal.prepare_event_close(tmp_path, context, reward)
    # Synthetic frames reproduce the HUD readings and their order after native task 42.
    partial = map_page(read_id=42, frame='4' * 64, gold=None)
    good = map_page(read_id=43)
    conflicts = {'wrong_gold': dict(gold=4579), 'wrong_count': dict(count=9), 'wrong_region': dict(region=2)}
    if following in conflicts:
        pages = [partial, map_page(read_id=43, **conflicts[following]), good]
    elif following == 'complete':
        pages = [partial, good]
    else:
        pages = [partial]
    screen = Screen(pages)
    now = [0.0]
    monkeypatch.setattr(screen_event_navigation, 'monotonic', lambda: now[0])
    monkeypatch.setattr(screen_event_navigation, 'sleep', lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr(screen_event_choice, 'dispatch', lambda *_: pytest.fail('prepared action was sent again'))

    def checkpoint():
        if following == 'cancel' and screen.observations:
            raise BatchStopped('stopped')

    def resume():
        return screen_event_navigation.prepare_event_identity_navigation(screen, tmp_path, SERVER, DEVICE, checkpoint)

    if following == 'complete':
        closed = resume()
        assert closed['status'] == 'closed' and closed['after'] == good
        assert [view['map_read_id'] for view in screen.observations] == [42, 43]
    else:
        message = {'cancel': 'stopped', 'still_missing': 'screen_reward_close_pending'}.get(
            following, 'screen_reward_navigation_unknown')
        with pytest.raises(BatchStopped, match=message):
            resume()
        assert journal.read_event_close(tmp_path, context) == prepared
        if following in conflicts:
            assert len(screen.observations) == 2
        elif following == 'cancel':
            assert len(screen.observations) == 1
        else:
            assert len(screen.observations) > 1
    assert store.path.read_bytes() == main_ledger


@pytest.mark.parametrize('after_prepare', [False, True])
def test_stop_between_independent_reads_and_click(tmp_path, original, monkeypatch, after_prepare):
    store, context = original
    original_bytes = store.path.read_bytes()
    screen = Screen([award(70, 'a'), award(71, 'b')])
    monkeypatch.setattr(screen_event_choice, 'dispatch', lambda *_: pytest.fail('stopped navigation clicked'))

    def stop():
        if len(screen.observations) == 2:
            record = journal.read_event_close(tmp_path, context)
            if (record is not None) == after_prepare:
                raise BatchStopped('stopped')

    with pytest.raises(BatchStopped, match='stopped'):
        screen_event_navigation.prepare_event_identity_navigation(screen, tmp_path, SERVER, DEVICE, stop)
    retained = journal.read_event_close(tmp_path, context)
    if after_prepare:
        assert retained['status'] == 'prepared'
    else:
        assert retained is None
    assert screen.progress == {'previous': True} and store.path.read_bytes() == original_bytes


@pytest.mark.parametrize('bad_page', ['other_item', 'old_read', 'different_gold'])
def test_changed_or_stale_second_read_keeps_both_inputs_untouched(tmp_path, original, monkeypatch, bad_page):
    store, context = original
    original_bytes = store.path.read_bytes()
    first, second = award(70, 'a'), award(71, 'b')
    if bad_page == 'other_item':
        second['items'] = [dict(name='迷宫通行证', quantity=1)]
    elif bad_page == 'old_read':
        second = deepcopy(first)
    else:
        second['gold'] += 1
    screen = Screen([first, second])
    monkeypatch.setattr(screen_event_choice, 'dispatch', lambda *_: pytest.fail('unexpected click'))
    with pytest.raises(BatchStopped):
        run(screen, tmp_path)
    assert journal.read_event_close(tmp_path, context) is None
    assert store.path.read_bytes() == original_bytes


@pytest.mark.parametrize('page', ['original_recruit', 'map', 'unrelated_item'])
def test_other_pages_never_authorize_a_new_close(tmp_path, original, monkeypatch, page):
    store, context = original
    if page == 'original_recruit':
        view = store.pending['before']
    elif page == 'map':
        view = map_page()
    else:
        view = dict(scene='item_reward', handler='encounters', frame='e' * 64,
                    items=[dict(name='迷宫通行证', quantity=1)])
    monkeypatch.setattr(screen_event_choice, 'dispatch', lambda *_: pytest.fail('unexpected click'))
    assert run(Screen([view]), tmp_path) is None
    assert not journal.read_event_close(tmp_path, context)


@pytest.mark.parametrize(('tickets', 'active'), [(42, True), (41, True), (42, False)])
def test_identity_recovery_checks_event_home_before_continuing(monkeypatch, tickets, active):
    context = event_context()
    home = dict(scene='labyrinth_home', handler='entry', tickets=tickets, ticket_count=tickets,
                run_active=active, frame='d' * 64)
    pages = iter([home, {'scene': 'map'}])
    port = SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False, set_progress=lambda progress: None,
                           observe=lambda: next(pages))
    clicks = []
    monkeypatch.setattr(screen_entry, 'dispatch', lambda port, action, before: clicks.append(action['type']))
    if tickets == 42 and active:
        receipt = screen_account.restore_after_identity(port, context['state'], context['pending'])
        assert receipt == {'event_home': home}
        assert clicks == ['continue_labyrinth']
    else:
        with pytest.raises(BatchStopped, match='screen_old_run_resume_unknown'):
            screen_account.restore_after_identity(port, context['state'], context['pending'])
        assert not clicks
