"""Recovery for a link reward whose three-character acknowledgement is still on screen."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from pcr_maa.labyrinth import screen_account, screen_encounters, screen_link_navigation, screen_opening_invite, screen_run
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_joined_resume import GUILD_FIVE_START, WAKANA, map_view, owner_with_replay
from test_labyrinth_paid_departure_resume import PaidReplay


EVIDENCE = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-screen-run/link-r67'
ORIGINAL = [*GUILD_FIVE_START, WAKANA]
RECRUITS = [181001, 101701, 109401]
TICKET = 31100000


@pytest.fixture
def r67():
    if not (EVIDENCE / 'sources.json').is_file():
        pytest.skip('November 28 private three-character link reward journal unavailable')
    source = json.loads((EVIDENCE / 'sources.json').read_text(encoding='utf-8'))
    original = (EVIDENCE / 'redacted-checkpoint.json').read_bytes()
    assert sha256(original).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(original)
    assert row['revision'] == 67 and row['state']['owned_unit_ids'] == ORIGINAL
    assert row['pending']['action'] == dict(type='close_ticket', choice_num=3, element='火',
                                            ticket_id=TICKET, count=3, remaining=1)
    assert set(source['observed_join_ids']) == set(RECRUITS)
    return row, source


def arrived(row, read_id, *, target=None):
    """A controlled future map for runs where the real journal stops on the joined popup."""
    move = row['state']['move_target']
    graph = deepcopy(move['map'])
    current = move['target'] if target is None else target
    frame = sha256(str(read_id).encode()).hexdigest()
    graph.update(current=current, frame_sha256=frame, unit_count=8, edges=[[current, 5]], block_id=10001 + current)
    graph['rails'] = dict(frame_sha256=frame, pairs=[dict(source=current, target=5,
                                                          state='connected', evidence='bright_ribbon')])
    graph['survey']['frame_sha256'] = frame
    for node in graph['nodes']:
        node['box'][0] -= 345
        node['active'] = False
        if node['id'] == current:
            node['kind'] = None
        elif node['id'] == move['map']['current']:
            node['kind'] = 'normal'
    graph['nodes'].append(dict(id=5, kind='normal', active=True, box=[916, 78, 148, 172], block_id=10006))
    return map_view(graph, read_id)


class LinkReplay(PaidReplay):
    def __init__(self, monkeypatch, maps, *, recruits=RECRUITS, start='joined', interrupt_close=False, **kwargs):
        super().__init__(monkeypatch, maps[0], **kwargs)
        self.page = start
        self.progress = {}
        self.maps = maps
        self.reads = []
        self.close_count = 0
        self.interrupt_close = interrupt_close
        self.recruits = list(recruits)
        self.popup = dict(scene='joined', handler='encounters', added_unit_ids=self.recruits,
                          frame='a' * 64, candidate_actions=[dict(type='close_joined', unit_ids=self.recruits)])

    def profile_click(self, port, node):
        if node == screen_account._MAP_BACK:
            assert self.page == 'map'
            self.page = 'labyrinth_home'
        elif node == screen_account._HOME_BACK:
            assert self.page == 'labyrinth_home'
            self.page = 'adventure'
        else:
            super().profile_click(port, node)

    def observe(self):
        if self.page == 'joined':
            return deepcopy(self.popup)
        if self.page in ('map', 'opening'):
            index = min(len(self.reads), len(self.maps) - 1)
            seen = deepcopy(self.maps[index])
            self.reads.append(seen['map_read_id'])
            return seen
        return super().observe()

    def dispatch(self, action, observation):
        assert self.page == 'joined' and action.get('type') == 'close_joined'
        assert action['unit_ids'] == self.recruits and observation['frame'] == self.popup['frame']
        self.close_count += 1
        assert self.close_count == 1, 'the joined popup was acknowledged a second time'
        self.inputs.append('close_joined')
        if self.interrupt_close == 'unknown_delivery':
            raise BatchStopped('injected_unknown_information_click')
        self.page = 'map'
        if self.interrupt_close:
            raise BatchStopped('injected_crash_after_information_popup')

    def reconcile(self, action, before, after):
        return screen_encounters.reconcile(action, before, after)

    def choose_action(self, before, progress, decision):
        pytest.fail(f'planning before inspection of the link-reward journal: {before["scene"]}')


def sidecar(path, row):
    return path.parent / 'reward-navigation' / row['run_id'] / (row['pending']['id'] + '.json')


def make_owner(tmp_path, monkeypatch, row, source, game):
    owner, area, path = owner_with_replay(tmp_path, monkeypatch, row, game, row['settings'])
    picture = next(frame for frame in source['capture_frames'] if frame['role'] == 'gui_joined')
    if game.recruits == RECRUITS:
        game.popup['frame'] = picture['raw_sha256']
    if game.home['ticket_count'] == 42 and game.home['run_active']:
        game.home = deepcopy(source['home'])
    elapsed = [0.0]

    def advance(seconds):
        elapsed[0] += seconds

    owner.stop.now = lambda: elapsed[0]
    monkeypatch.setattr(screen_account, 'sleep', advance)
    monkeypatch.setattr(screen_account, 'monotonic', owner.stop.now)
    monkeypatch.setattr(screen_link_navigation, 'sleep', advance)
    monkeypatch.setattr(screen_link_navigation, 'monotonic', owner.stop.now)
    monkeypatch.setattr(screen_account, '_page', lambda _: 'unknown' if game.page == 'joined' else game.page)
    original_run = getattr(screen_run.run_screen_batch, '__wrapped__', screen_run.run_screen_batch)

    def run_with_clock(*args, **kwargs):
        kwargs['sleep'] = advance
        return original_run(*args, **kwargs)

    run_with_clock.__wrapped__ = original_run
    monkeypatch.setattr(screen_run, 'run_screen_batch', run_with_clock)

    def close_information(screen, members):
        assert screen is game and game.profile_reads == 0
        prepared = json.loads(sidecar(path, row).read_text(encoding='utf-8'))
        assert prepared['status'] == 'prepared' and prepared['operation_id'] == row['pending']['id']
        assert prepared['joined']['frame'] == game.popup['frame'] and prepared['joined']['added_unit_ids'] == members
        assert json.loads(path.read_text(encoding='utf-8')) == row
        return game.dispatch(dict(type='close_joined', unit_ids=members), game.popup)

    monkeypatch.setattr(screen_opening_invite, 'close_joined_once', close_information)

    def stop_before_next_business_action():
        value = json.loads(path.read_text(encoding='utf-8'))
        if value['revision'] == 68 and value.get('pending') is None:
            raise BatchStopped('inspected_link_after_original_was_settled')
        assert elapsed[0] <= 100

    monkeypatch.setattr(owner, '_checkpoint', stop_before_next_business_action)
    return owner, area, path


def check_receipt(path, row, game):
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved['revision'] == 68 and saved['pending'] is None and not saved['finished']
    assert saved['completed'] == row['completed'] and saved['joined_receipts'] == row['joined_receipts']
    receipt = saved['link_reward_receipts'][row['pending']['id']]
    assert receipt['original'] == row['pending']
    ticket = receipt['ticket']
    assert saved['state']['link_reward_receipt'] == ticket and ticket['unit_ids'] == game.recruits
    expected = set(ORIGINAL + game.recruits)
    assert set(ticket['owned_unit_ids']) == set(saved['state']['owned_unit_ids']) == expected
    assert len(ticket['owned_unit_ids']) == len(expected) and ticket['home_tickets'] == 42 and ticket['gold_after'] == 2760
    assert len(set(ticket['map_reads'])) == 2 and set(ticket['map_reads']).issubset(game.reads)
    assert saved['state']['owned_relic_ids'] == [40005] and game.profile_reads == 1
    return ticket


def maps_for(row, *, target=None):
    return [arrived(row, uid, target=target) for uid in range(140, 146)]


@pytest.mark.private_replay
def test_cold_owner_records_all_three_before_closing_their_notice_then_accounts_the_link(tmp_path, monkeypatch, r67):
    row, source = r67
    game = LinkReplay(monkeypatch, maps_for(row))
    owner, area, path = make_owner(tmp_path, monkeypatch, row, source, game)
    with pytest.raises(BatchStopped, match='inspected_link_after_original_was_settled'):
        owner._run_screen(BINDING['server'], area)
    check_receipt(path, row, game)
    assert game.inputs == ['close_joined', 'open_labyrinth', 'continue_labyrinth'] and game.close_count == 1


@pytest.mark.private_replay
def test_real_account_home_and_four_native_maps_reproduce_the_eight_person_link_receipt(tmp_path, monkeypatch, r67):
    evidence = EVIDENCE / 'cold-resume-7g.json'
    if not evidence.is_file():
        pytest.skip('November 28 real post-ticket GUI restart not available')
    cold = json.loads(evidence.read_text(encoding='utf-8'))
    row, source = r67
    assert cold['result_revision'] == 68 and cold['added_unit_ids'] == RECRUITS
    actual = cold['receipt']
    maps = [map_view(read['graph'], read['task_id']) for read in cold['maps']]
    assert [s['map_read_id'] for s in maps] == [200000190, 200000401, 200000450, 200000499]
    game = LinkReplay(monkeypatch, maps)
    owner, area, path = make_owner(tmp_path, monkeypatch, row, source, game)
    game.home = cold['home']
    game.popup['frame'] = actual['joined_frame']
    with pytest.raises(BatchStopped, match='inspected_link_after_original_was_settled'):
        owner._run_screen(BINDING['server'], area)
    ticket = check_receipt(path, row, game)
    for name in ('map_reads', 'joined_frame', 'home_frame', 'map_frame', 'owned_unit_ids',
                 'gold_after', 'region', 'relic_count', 'unit_count', 'home_tickets'):
        assert ticket[name] == actual[name]
    assert ticket['map_reads'] == [200000450, 200000499] and ticket['map_anchor']['current'] == 1
    assert game.inputs == ['close_joined', 'open_labyrinth', 'continue_labyrinth']


@pytest.mark.private_replay
def test_random_fire_ticket_may_include_one_existing_partner_if_seven_distinct_people_are_read(
        tmp_path, monkeypatch, r67):
    row, source = r67
    members = [101101, RECRUITS[1], RECRUITS[2]]  # Rino is already present and has the fire attribute.
    pages = maps_for(row)
    for page in pages:
        page['unit_count'] = page['map']['unit_count'] = 7
    game = LinkReplay(monkeypatch, pages, recruits=members)
    owner, area, path = make_owner(tmp_path, monkeypatch, row, source, game)
    with pytest.raises(BatchStopped, match='inspected_link_after_original_was_settled'):
        owner._run_screen(BINDING['server'], area)
    receipt = check_receipt(path, row, game)
    assert receipt['owned_unit_ids'].count(101101) == 1 and len(receipt['owned_unit_ids']) == 7


@pytest.mark.private_replay
def test_crash_immediately_after_information_click_cannot_release_the_ticket_or_click_again(
        tmp_path, monkeypatch, r67):
    row, source = r67
    first = LinkReplay(monkeypatch, maps_for(row), interrupt_close=True)
    owner, area, path = make_owner(tmp_path, monkeypatch, row, source, first)
    with pytest.raises(BatchStopped, match='injected_crash_after_information_popup'):
        owner._run_screen(BINDING['server'], area)
    assert first.inputs == ['close_joined'] and first.profile_reads == 0
    assert json.loads(path.read_text(encoding='utf-8')) == row
    assert json.loads(sidecar(path, row).read_text(encoding='utf-8'))['status'] == 'prepared'
    second = LinkReplay(monkeypatch, maps_for(row), start='map')
    owner, area, path = make_owner(tmp_path, monkeypatch, row, source, second)
    with pytest.raises(BatchStopped, match='inspected_link_after_original_was_settled'):
        owner._run_screen(BINDING['server'], area)
    check_receipt(path, row, second)
    assert second.inputs == ['open_labyrinth', 'continue_labyrinth'] and second.close_count == 0


@pytest.mark.private_replay
@pytest.mark.parametrize(('screen', 'uid', 'reason'), [
    ('joined', UID, 'screen_reward_close_pending'),
    ('map', UID + 1, 'screen_checkpoint_binding_changed'),
])
def test_prepared_information_click_cannot_be_reissued_or_settled_against_another_account(
        tmp_path, monkeypatch, r67, screen, uid, reason):
    row, source = r67
    first = LinkReplay(monkeypatch, maps_for(row), interrupt_close='unknown_delivery')
    owner, area, path = make_owner(tmp_path, monkeypatch, row, source, first)
    with pytest.raises(BatchStopped, match='injected_unknown_information_click'):
        owner._run_screen(BINDING['server'], area)
    prepared = json.loads(sidecar(path, row).read_text(encoding='utf-8'))
    assert first.inputs == ['close_joined'] and prepared['status'] == 'prepared'
    second = LinkReplay(monkeypatch, maps_for(row), start=screen, uid=uid)
    owner, area, path = make_owner(tmp_path, monkeypatch, row, source, second)
    with pytest.raises(BatchStopped, match=reason):
        owner._run_screen(BINDING['server'], area)
    recovered = json.loads(sidecar(path, row).read_text(encoding='utf-8'))
    assert recovered['navigation_id'] == prepared['navigation_id'] and second.close_count == 0 and not second.inputs
    assert second.profile_reads == (1 if screen == 'map' else 0)
    assert json.loads(path.read_text(encoding='utf-8')) == row


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['wrong_uid', 'spent_ticket', 'idle_game', 'wrong_source', 'wrong_offer',
                                  'duplicate_names', 'wrong_element', 'two_names', 'unknown_claim',
                                  'seven_on_map', 'wrong_tile', 'repeated_read'])
def test_link_reward_stays_pending_when_the_popup_binding_or_map_is_incomplete(tmp_path, monkeypatch, r67, case):
    row, source = r67
    if case == 'wrong_source':
        row['pending']['before']['ticket_id'] = 31200000
    elif case == 'wrong_offer':
        row['state']['last_action']['element'] = '水'
    maps = maps_for(row, target=3 if case == 'wrong_tile' else None)
    for seen in maps:
        if case == 'seven_on_map':
            seen['unit_count'] = seen['map']['unit_count'] = 7
        elif case == 'repeated_read':
            seen['map_read_id'] = maps[0]['map_read_id']
    names = {'duplicate_names': [RECRUITS[0], RECRUITS[1], RECRUITS[1]], 'two_names': RECRUITS[:2],
             'wrong_element': [RECRUITS[0], RECRUITS[1], 103601]}  # Kyoka is water.
    game = LinkReplay(monkeypatch, maps, recruits=names.get(case, RECRUITS),
                      start='map' if case == 'unknown_claim' else 'joined',
                      uid=UID + 1 if case == 'wrong_uid' else UID, active=case != 'idle_game',
                      tickets=41 if case == 'spent_ticket' else 42)
    owner, area, path = make_owner(tmp_path, monkeypatch, row, source, game)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    assert str(stopped.value) != 'inspected_link_after_original_was_settled'
    assert json.loads(path.read_text(encoding='utf-8')) == row
    if case in ('wrong_source', 'wrong_offer', 'duplicate_names', 'wrong_element', 'two_names', 'unknown_claim'):
        assert not game.close_count
    if case == 'wrong_uid':
        assert game.close_count == 1 and game.profile_reads == 1 and game.inputs == ['close_joined']
    assert set(game.inputs).issubset({'close_joined', 'open_labyrinth', 'continue_labyrinth'})
