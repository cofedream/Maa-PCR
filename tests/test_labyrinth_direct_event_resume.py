"""Recover a direct event choice that added two partners and granted a separate coin reward."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth import screen_account, screen_event_choice, screen_event_navigation, screen_run
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_joined_resume import map_view, owner_with_replay
from test_labyrinth_link_resume import EVIDENCE, LinkReplay


DUMP = EVIDENCE.parent / 'direct-event-r190'
JOINED = [104701, 133101]
OFFER = dict(type='event_select', event_id=1101, choice_id=11011)
RELICS = [40005, 21001, 21004]


@pytest.fixture
def direct_event():
    if not (DUMP / 'sources.json').is_file() or not (DUMP / 'trace-app/.runtime').is_dir():
        pytest.skip('November 28 direct-recruit event original journal and GUI trace unavailable')
    source = json.loads((DUMP / 'sources.json').read_text(encoding='utf-8'))
    raw = (DUMP / 'redacted-checkpoint.json').read_bytes()
    assert sha256(raw).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(raw)
    assert row['revision'] == 190 and row['binding'] == BINDING
    state = row['state']
    assert state['last_action'] == OFFER and row['pending']['action'] == dict(type='close_joined', unit_ids=JOINED)
    assert state['last_after']['added_unit_ids'] == row['pending']['before']['added_unit_ids'] == JOINED
    roster = state['owned_unit_ids']
    assert len(roster) == len(set(roster)) == 17 and list(roster[-2:]) == JOINED and not set(JOINED) & set(roster[:-2])
    assert state['owned_relic_ids'] == RELICS and not state.get('battle_started')
    move = state['move_target']
    assert (move['map']['unit_count'], move['map']['relic_count'], move['map']['gold']) == (15, 3, 6180)
    assert move['target'] == 3 and move['kind'] == 'event'
    return row, source


def after_event(row, read, case):
    # A controlled destination: retain every original landmark, advance to the upper EVENT and expose its relic edge.
    graph = deepcopy(row['state']['move_target']['map'])
    origin = graph['current']
    dest = 4 if case == 'other_event' else 3
    frame = sha256(f'controlled-post-R190-{read}'.encode()).hexdigest()
    for node in graph['nodes']:
        node['box'][0] -= 150
        node['active'] = node['id'] == 6
        if node['id'] == origin:
            node['kind'] = 'ex'
        elif node['id'] == dest:
            node['kind'] = None
    graph.update(frame_sha256=frame, current=dest, edges=[[dest, 6]], gold=6380,
                 unit_count=16 if case == 'missing_person' else 17)
    graph['survey']['frame_sha256'] = frame
    graph['rails'] = dict(frame_sha256=frame, pairs=[dict(source=dest, target=6, state='connected', evidence='bright_ribbon')])
    seen = map_view(graph, 51 if case == 'same_read' else read)
    if case == 'substituted_roster':
        seen['owned_unit_ids'] = [150101, *row['state']['owned_unit_ids'][1:]]
    return seen


class DirectReward(LinkReplay):
    def __init__(self, patch, row, case):
        super().__init__(patch, [after_event(row, i, case) for i in range(51, 58)],
                         start='award', uid=UID + (case == 'another_account'))
        self.case, self.reward_reads = case, 0
        self.stop = lambda: False

    def observe(self):
        if self.page != 'award':
            return super().observe()
        self.reward_reads += 1
        amount = 300 if self.case == 'wrong_gold_amount' else 200
        frame = sha256(f'replayed-R190-award-{self.reward_reads}'.encode()).hexdigest()
        return dict(scene='event_gold_obtained', handler='encounters', frame=frame, result_frame=frame,
                    result_read_id=500 + self.reward_reads, event_source=OFFER, amount=amount,
                    gold=6381 if self.case == 'wrong_gold_balance' else 6380,
                    signature=f'获得道具 阿尔法金币×{amount}', items=[dict(name='阿尔法金币', quantity=amount)],
                    candidate_actions=[dict(type='close_event_gold', amount=amount)])


def open_run(tmp_path, patch, row, game):
    owner, area, path = owner_with_replay(tmp_path, patch, row, game, row['settings'])
    owner.root = DUMP / 'trace-app'
    side = path.parent / 'event-navigation' / row['run_id'] / (row['pending']['id'] + '.json')
    now = [0.0]
    def pause(secs):
        now[0] += secs
    owner.stop.now = lambda: now[0]
    for module in (screen_event_navigation, screen_account):
        patch.setattr(module, 'monotonic', owner.stop.now)
        patch.setattr(module, 'sleep', pause)
    patch.setattr(screen_account, '_page', lambda _: 'unknown' if game.page == 'award' else game.page)
    batch = getattr(screen_run.run_screen_batch, '__wrapped__', screen_run.run_screen_batch)
    def with_clock(*args, **kwargs):
        return batch(*args, **dict(kwargs, sleep=pause))
    with_clock.__wrapped__ = batch
    patch.setattr(screen_run, 'run_screen_batch', with_clock)
    def close(screen, signature, *, read_gold, amount, gold):
        prepared = json.loads(side.read_text(encoding='utf-8'))
        assert prepared['status'] == 'prepared' and prepared['operation_id'] == row['pending']['id']
        assert read_gold and (amount, gold) == (200, 6380) and screen is game
        assert game.page == 'award' and game.profile_reads == game.close_count == 0
        game.inputs.append('close_event_gold')
        game.close_count += 1
        if game.case == 'delivery_unknown':
            raise BatchStopped('test_unknown_direct_reward_close')
        game.page = 'map'
        return {}, {'success': True}
    patch.setattr(screen_event_choice, '_result_receipt', close)
    def inspect():
        saved = json.loads(path.read_text(encoding='utf-8'))
        if saved['revision'] == 191 and saved['pending'] is None:
            raise BatchStopped('inspected_direct_reward')
        assert now[0] < 100
    patch.setattr(owner, '_checkpoint', inspect)
    return owner, area, path, side


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['confirmed', 'wrong_choice', 'wrong_gold_amount', 'wrong_gold_balance',
                                  'another_account', 'missing_person', 'substituted_roster', 'other_event',
                                  'same_read', 'delivery_unknown'])
def test_direct_event_joins_and_coin_award_share_the_original_choice_and_landing(
        tmp_path, monkeypatch, direct_event, case):
    row, source = direct_event
    if case == 'wrong_choice':
        row['state']['last_action'] = dict(OFFER, choice_id=11012)
    game = DirectReward(monkeypatch, row, case)
    game.home = deepcopy(source['home'])
    owner, area, path, side = open_run(tmp_path, monkeypatch, row, game)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_text(encoding='utf-8'))
    if case != 'confirmed':
        assert saved == row and not game.next_plans
        assert game.close_count == (0 if case in ('wrong_choice', 'wrong_gold_amount', 'wrong_gold_balance') else 1)
        if case == 'delivery_unknown':
            second = DirectReward(monkeypatch, row, case)
            owner, area, _, _ = open_run(tmp_path, monkeypatch, row, second)
            with pytest.raises(BatchStopped, match='screen_reward_close_pending'):
                owner._run_screen(BINDING['server'], area)
            assert not second.inputs and second.close_count == 0 and json.loads(path.read_text(encoding='utf-8')) == row
        return
    assert str(stopped.value) == 'inspected_direct_reward' and game.close_count == game.profile_reads == 1
    assert game.inputs == ['close_event_gold', 'open_labyrinth', 'continue_labyrinth']
    receipt = saved['event_reward_receipts'][row['pending']['id']]
    assert receipt['original'] == row['pending'] and receipt['joined'] == saved['state']['event_reward_receipt']
    proof = receipt['joined']
    event = proof['event_battle']
    assert event['event_kind'] == 'direct_recruit' and (event['event_id'], event['choice_id']) == (1101, 11011)
    assert event['role_type'] == '坦克型' and event['imprint_count'] == 2
    assert event['amount'] == 200 and event['unit_ids'] == JOINED
    assert all(field not in event for field in ('start_frame', 'win_frame', 'challenge_frame'))
    assert proof['unit_ids'] == JOINED and proof['owned_unit_ids'] == row['state']['owned_unit_ids']
    assert (proof['gold_before'], proof['amount'], proof['gold_after']) == (6180, 200, 6380)
    assert (proof['unit_count'], proof['relic_count'], proof['home_tickets']) == (17, 3, 42)
    assert len(set(proof['map_reads'])) == 2 and proof['map_anchor']['current'] == 3
    assert saved['state']['owned_relic_ids'] == RELICS and not saved['finished'] and saved['completed'] == row['completed']
