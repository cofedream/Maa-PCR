"""Recover a previously admitted guild-five game after closing the fourth character's reward."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import screen_account, screen_guild_entry, screen_opening_invite
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.screen_run import run_screen_batch
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_difficulty_resume import checkpoint as departure_checkpoint
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_move_resume import fork
from test_labyrinth_paid_departure_resume import PaidReplay


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / '.runtime/clan-nov28/lab-screen-run/opening-grant-r30'
THREE = [101101, 109101, 117101]
GRANT = 106801
ROSTER = [*THREE, GRANT]
GROUP_FRAME = 'bf9c30a09e0205060741f142fb2933fd5211e4c777a5de65d1f1f8f5f93373d9'
GRANT_FRAME = '0dc9dcac05eee0d8303f2003289bdd79d7786186ef0ab17fda360dcd1c065700'


def checkpoint():
    row = departure_checkpoint()
    group = dict(scene='opening', handler='entry', guild_id=5, opening_step='joined',
                 joined_ids=list(THREE), frame=GROUP_FRAME)
    reward = dict(group, joined_ids=[GRANT], frame=GRANT_FRAME)
    row['state'].update(actual_guild_id=5, actual_difficulty=3, opening_active=True,
                        last_action=dict(type='opening_joined_close', guild_id=5, joined_ids=list(THREE), await_reward='grant'),
                        last_before=group, last_after=dict(reward, frame='9' * 64),
                        opening_selected=['1011', '1091', '1171'], known_unit_ids=list(ROSTER))
    action = dict(type='opening_joined_close', guild_id=5, joined_ids=[GRANT], await_reward='relic_or_map')
    row.update(revision=30, pending=dict(id='3' * 32, action=action, before=reward))
    return row


def first_map():
    view = fork('a' * 64)
    view['map'].update(gold=2000, unit_count=4, relic_count=1, actor_template='labyrista',
                       survey=dict(start=0, frame_sha256=view['frame']))
    view.update(gold=2000, unit_count=4, relic_count=1)
    return view


class GrantReplay(PaidReplay):
    def __init__(self, monkeypatch, view, *, repeated_id=False, changing_gold=False, **kwargs):
        super().__init__(monkeypatch, view, **kwargs)
        self.home['frame'] = 'd' * 64  # The recovery read is simulated independently of the original R30 journal.
        self.repeated_id = repeated_id
        self.changing_gold = changing_gold
        self.reads = []
        self.now = 0.0
        monkeypatch.setattr(native, 'active_now', lambda: self.now)
        monkeypatch.setattr(screen_account, 'monotonic', lambda: self.now)
        monkeypatch.setattr(screen_account, 'sleep', self.sleep)

    def sleep(self, seconds):
        self.now += seconds

    def observe(self):
        page = super().observe()
        if self.page != 'opening':
            return page
        page['map_read_id'] = 701 if self.repeated_id else 701 + len(self.reads)
        if self.changing_gold:
            page['gold'] = page['map']['gold'] = 2000 + len(self.reads)
        return self.guard(page)

    def guard(self, page):
        readback = screen_opening_invite.guard_map_after_grant(self, page)
        self.reads.append((self.now, page['map_read_id'], readback.get('opening_grant_map_stable') is True))
        return dict(readback, frame=page['frame'])

    def reconcile(self, action, before, after):
        return screen_guild_entry.reconcile(action, before, after)

    def choose_action(self, observed, progress, decision):
        self.next_plans.append(observed['scene'])
        raise BatchStopped('inspected_first_map_after_grant')


def run(tmp_path, row, game):
    path = tmp_path / 'current.json'
    path.write_text(json.dumps(row), encoding='utf-8')
    settings = Settings.parse(row['settings'])
    game.settings = settings
    uid = screen_account.read_account_id(game)
    binding = dict(BINDING, account_id=uid)
    store = ScreenRunStore(tmp_path, binding, row['settings'])
    recovered = screen_account.restore_after_identity(game, store.state, store.pending)
    assert recovered['grant_home'] == game.home
    game.reads_at_handoff = len(game.reads)
    run_screen_batch(game, None, store, settings, account_id=uid, checkpoint=lambda: None,
                     restored_grant_home=game.home, current_binding=binding,
                     clock=lambda: game.now, sleep=game.sleep)


def check_return(tmp_path, row, game):
    with pytest.raises(BatchStopped, match='inspected_first_map_after_grant'):
        run(tmp_path, row, game)
    saved = json.loads((tmp_path / 'current.json').read_text(encoding='utf-8'))
    assert saved['pending'] is None and saved['completed'] == {'5': 0} and not saved['finished']
    state = saved['state']
    proof = state['opening_grant_receipt']
    assert proof['operation_id'] == row['pending']['id'] and (proof['guild_id'], proof['difficulty']) == (5, 3)
    assert (proof['home_tickets'], proof['region'], proof['gold'], proof['relic_count']) == (42, 1, 2000, 1)
    assert proof['home_frame'] == game.home['frame'] and proof['map_frame'] == game.after['frame']
    assert sorted(proof['unit_ids']) == sorted(ROSTER) and len(proof['unit_ids']) == 4
    assert sorted(state['owned_unit_ids']) == sorted(ROSTER)
    assert game.profile_reads == 1 and game.inputs == ['open_labyrinth', 'continue_labyrinth']
    assert game.next_plans == ['map']
    accepted = [(time, uid) for time, uid, stable in game.reads if stable]
    assert accepted and accepted[0][0] - game.reads[0][0] >= 12
    assert accepted[0][1] != game.reads[0][1]
    return proof


def test_admitted_grant_reaches_four_member_stable_start_without_repeating_a_game_action(tmp_path, monkeypatch):
    check_return(tmp_path, checkpoint(), GrantReplay(monkeypatch, first_map()))


@pytest.mark.parametrize('case', ['other_uid', 'other_device', 'tickets_43', 'tickets_41', 'idle_game',
                                  'no_actual_guild', 'wrong_grant', 'wrong_three', 'changed_receipt',
                                  'map_has_three', 'same_map_read', 'unreadable_gold', 'unreadable_relic',
                                  'not_on_start', 'other_leader', 'unstable_gold'])
def test_missing_identity_reward_or_first_map_evidence_keeps_the_original_pending_grant(
        tmp_path, monkeypatch, case):
    row = checkpoint()
    view = first_map()
    if case == 'other_device':
        row['binding']['device'] = 'different-device'
    elif case == 'no_actual_guild':
        del row['state']['actual_guild_id']
    elif case == 'wrong_grant':
        row['pending']['before']['joined_ids'] = [101301]
    elif case == 'wrong_three':
        row['state']['last_before']['joined_ids'] = [101101, 109101, 102501]
    elif case == 'changed_receipt':
        row['state']['known_unit_ids'] = [*THREE, 102501]
    elif case == 'map_has_three':
        view['unit_count'] = view['map']['unit_count'] = 3
    elif case == 'unreadable_gold':
        view['gold'] = view['map']['gold'] = None
    elif case == 'unreadable_relic':
        view['relic_count'] = view['map']['relic_count'] = None
    elif case == 'not_on_start':
        view['map']['survey']['start'] = 3
    elif case == 'other_leader':
        view['map']['actor_template'] = 'saren'
    game = GrantReplay(monkeypatch, view, repeated_id=case == 'same_map_read', changing_gold=case == 'unstable_gold',
                       active=case != 'idle_game',
                       uid=UID + 1 if case == 'other_uid' else UID,
                       tickets={'tickets_43': 43, 'tickets_41': 41}.get(case, 42))
    with pytest.raises(BatchStopped) as stopped:
        run(tmp_path, row, game)
    assert str(stopped.value) != 'inspected_first_map_after_grant'
    assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row
    assert not game.next_plans and not set(game.inputs).difference({'open_labyrinth', 'continue_labyrinth'})
    if case in {'other_uid', 'other_device', 'tickets_43', 'tickets_41', 'idle_game'}:
        assert 'continue_labyrinth' not in game.inputs


@pytest.mark.private_replay
def test_private_r30_keeps_its_real_three_records_and_separate_grant_before_first_map(tmp_path, monkeypatch):
    if not (EVIDENCE / 'sources.json').is_file():
        pytest.skip('November 28 private R30 reward journal unavailable')
    source = json.loads((EVIDENCE / 'sources.json').read_text(encoding='utf-8'))
    data = (EVIDENCE / 'redacted-checkpoint.json').read_bytes()
    assert sha256(data).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(data)
    assert row['revision'] == 30 and row['state']['last_before']['frame'] == GROUP_FRAME
    assert row['pending']['before']['frame'] == GRANT_FRAME and row['state']['known_unit_ids'] == ROSTER
    captures = source['capture_frames']
    assert len(captures) == 2 and captures[0]['raw_sha256'] != captures[1]['raw_sha256']
    for capture in captures:
        assert sha256((ROOT / capture['file']).read_bytes()).hexdigest() == capture['png_sha256']
    check_return(tmp_path, row, GrantReplay(monkeypatch, first_map()))


class ReturnToGrantMap(GrantReplay):
    def __init__(self, monkeypatch, pages, elapsed):
        super().__init__(monkeypatch, pages[0])
        self.pages = pages
        self.elapsed = elapsed

    def observe(self):
        if self.page != 'opening':
            return PaidReplay.observe(self)
        index = min(len(self.reads), len(self.pages) - 1)
        if len(self.reads) < len(self.pages):
            self.now = max(self.now, self.elapsed[index])
        else:
            self.now += 2
        page = deepcopy(self.pages[index])
        self.after = page
        return self.guard(page)


def sequence():
    pages = []
    for index, (uid, start) in enumerate(zip((200000208, 200000258, 200000308, 200000358), (0, None, 0, None))):
        view = first_map()
        frame = str(index + 1) * 64
        view.update(frame=frame, map_read_id=uid)
        graph = view['map']
        graph.update(frame_sha256=frame)
        graph['rails']['frame_sha256'] = frame
        graph['survey'].update(start=start, frame_sha256=frame)
        pages.append(view)
    return pages


def verify_recentered(tmp_path, row, game):
    with pytest.raises(BatchStopped, match='inspected_first_map_after_grant'):
        run(tmp_path, row, game)
    assert game.reads_at_handoff == 1
    saved = json.loads((tmp_path / 'current.json').read_text(encoding='utf-8'))
    assert saved['pending'] is None and saved['completed'] == {'5': 0} and not saved['finished']
    receipt = saved['state']['opening_grant_receipt']
    assert receipt['operation_id'] == row['pending']['id']
    assert receipt['map_reads'] == [200000208, 200000308] and receipt['stable_seconds'] == pytest.approx(12.669, abs=.005)
    assert receipt['map_frame'] == game.pages[2]['frame'] and receipt['map_read_id'] == 200000308
    assert (receipt['home_tickets'], receipt['gold'], receipt['relic_count']) == (42, 2000, 1)
    assert sorted(receipt['unit_ids']) == sorted(saved['state']['owned_unit_ids']) == sorted(ROSTER)
    assert game.inputs == ['open_labyrinth', 'continue_labyrinth'] and game.profile_reads == 1
    assert game.next_plans == ['map']


def test_returning_to_same_map_hands_off_before_the_stable_start_acknowledgement(tmp_path, monkeypatch):
    game = ReturnToGrantMap(monkeypatch, sequence(), [11.901, 18., 24.570, 31.321])
    verify_recentered(tmp_path, checkpoint(), game)


@pytest.mark.parametrize('contradiction', ['leader', 'current', 'different_start', 'topology', 'overlay', 'coins'])
def test_one_missing_start_label_cannot_hide_a_contradictory_map_or_dialog(tmp_path, monkeypatch, contradiction):
    pages = sequence()
    weak = pages[1]
    if contradiction == 'leader':
        weak['map']['actor_template'] = 'saren'
    elif contradiction == 'current':
        weak['map']['current'] = weak['position']['current'] = 1
    elif contradiction == 'different_start':
        weak['map']['survey']['start'] = 2
    elif contradiction == 'topology':
        weak['map']['edges'] = weak['position']['edges'] = [[0, 5]]
        weak['map']['nodes'][1]['kind'] = 'boss'
    elif contradiction == 'overlay':
        weak.update(scene='shop', handler='shop', shop_state='confirm')
    elif contradiction == 'coins':
        weak['gold'] = weak['map']['gold'] = 2770
    game = ReturnToGrantMap(monkeypatch, pages, [11.901, 18., 24.570, 31.321])
    row = checkpoint()
    with pytest.raises(BatchStopped) as stopped:
        run(tmp_path, row, game)
    assert str(stopped.value) != 'inspected_first_map_after_grant'
    assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row
    assert not game.next_plans and game.inputs == ['open_labyrinth', 'continue_labyrinth']


@pytest.mark.private_replay
def test_actual_four_native_reads_from_the_reentered_map_account_for_the_grant(tmp_path, monkeypatch):
    record_path = EVIDENCE / 'restarted-7d-maps.json'
    if not record_path.is_file():
        pytest.skip('November 28 private four-observation native sequence unavailable')
    rows = json.loads(record_path.read_text(encoding='utf-8'))['maps']
    history = json.loads((EVIDENCE / 'restarted-7d.json').read_text(encoding='utf-8'))
    row = json.loads((EVIDENCE / 'redacted-checkpoint.json').read_text(encoding='utf-8'))
    assert [r['graph']['survey']['start'] for r in rows] == [0, None, 0, None]
    pages = []
    for entry in rows:
        graph = entry['graph']
        position = {k: graph[k] for k in ('region', 'current', 'edges', 'nodes')}
        hud = {k: graph[k] for k in ('gold', 'region', 'unit_count', 'relic_count', 'total_areas')}
        choices = [end for start, end in graph['edges'] if start == graph['current']]
        pages.append(dict(scene='map', handler='map', frame=graph['frame_sha256'], map_read_id=entry['task_id'],
                          map=graph, position=position, choices=choices, **hud))
    elapsed = [r['elapsed_from_continue_click_completion_s'] for r in rows]
    game = ReturnToGrantMap(monkeypatch, pages, elapsed)
    game.home = history['home']
    assert all(read['reading']['run_active'] and read['reading']['ticket_count'] == 42 for read in history['home_checks'])
    verify_recentered(tmp_path, row, game)
