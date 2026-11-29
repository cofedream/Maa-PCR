"""Resume the real R104 event receipt with a controlled post-reward destination."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth import screen_account, screen_event_choice, screen_event_navigation, screen_run
from pcr_maa.labyrinth import screen_event_navigation_store as event_journal
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_joined_resume import map_view, owner_with_replay
from test_labyrinth_link_resume import EVIDENCE, LinkReplay


DUMP = EVIDENCE.parent / 'joined-resume-r104'


@pytest.fixture
def event_case():
    source = DUMP / 'redacted-checkpoint.json'
    if not source.is_file() or not (DUMP / 'trace-app/.runtime').is_dir():
        pytest.skip('private November 28 R104 account-redacted journal and original GUI/Maa trace unavailable')
    row = json.loads(source.read_text(encoding='utf-8'))
    assert row['revision'] == 104 and row['binding'] == BINDING
    assert row['pending']['action'] == {'type': 'close_joined', 'unit_ids': [131701]}
    assert row['state']['move_target']['target'] == 5 and len(row['state']['owned_unit_ids']) == 10
    assert row['state']['owned_relic_ids'] == [40005]
    return row


def return_to_event(row, read, *, sibling=False, cash=4580):
    # Future geometry uses actual R104 source platforms; the two bright EVENTs remain distinguishable.
    move = row['state']['move_target']
    graph = deepcopy(move['map'])
    dest = 6 if sibling else move['target']
    frame = sha256(f'controlled-post-R104-{read}'.encode()).hexdigest()
    for node in graph['nodes']:
        node['box'][0] -= 165
        node['active'] = False
        if node['id'] == graph['current']:
            node['kind'] = 'normal'
        if node['id'] == dest:
            node['kind'] = None
    graph['nodes'].append(dict(id=8, kind='relic', box=[1080, 175, 145, 161], active=True))
    graph.update(current=dest, gold=cash, unit_count=10, relic_count=1, frame_sha256=frame, edges=[[dest, 8]])
    graph['rails'] = dict(frame_sha256=frame, pairs=[dict(source=dest, target=8, state='connected', evidence='bright_ribbon')])
    graph['survey']['frame_sha256'] = frame
    return map_view(graph, read)


class EventReplay(LinkReplay):
    def __init__(self, patch, row, case):
        views = [return_to_event(row, i, sibling=case == 'wrong_tile', cash=4579 if case == 'wrong_map_gold' else 4580)
                 for i in range(51, 58)]
        super().__init__(patch, views, start='award', uid=UID + (case == 'wrong_account'))
        self.case, self.reward_reads = case, 0
        self.stop = lambda: False

    def observe(self):
        if self.page != 'award':
            return super().observe()
        self.reward_reads += 1
        amount = 300 if self.case == 'wrong_amount' else 200
        frame = sha256(f'R104-observed-award-{self.reward_reads}'.encode()).hexdigest()
        return dict(scene='event_gold_obtained', handler='encounters', amount=amount, gold=4580,
                    items=[dict(name='阿尔法金币', quantity=amount)], signature='arena-gold-200',
                    frame=frame, result_frame=frame, result_read_id=500 + self.reward_reads,
                    candidate_actions=[dict(type='close_event_gold', amount=amount)],
                    event_source=dict(type='event_select', event_id=1105, choice_id=11051))


def cold(tmp_path, patch, row, game):
    owner, area, path = owner_with_replay(tmp_path, patch, row, game, row['settings'])
    owner.root = DUMP / 'trace-app'
    side = path.parent / 'event-navigation' / row['run_id'] / (row['pending']['id'] + '.json')
    now = [0.0]
    def pause(dt):
        now[0] += dt
    owner.stop.now = lambda: now[0]
    for module in (screen_event_navigation, screen_account):
        patch.setattr(module, 'sleep', pause)
        patch.setattr(module, 'monotonic', owner.stop.now)
    patch.setattr(screen_account, '_page', lambda _: 'unknown' if game.page == 'award' else game.page)
    batch = getattr(screen_run.run_screen_batch, '__wrapped__', screen_run.run_screen_batch)
    def with_clock(*args, **kwargs):
        return batch(*args, **dict(kwargs, sleep=pause))
    with_clock.__wrapped__ = batch
    patch.setattr(screen_run, 'run_screen_batch', with_clock)

    def close(screen, signature, *, read_gold, amount, gold):
        prepared = json.loads(side.read_text(encoding='utf-8'))
        assert prepared['status'] == 'prepared' and prepared['operation_id'] == row['pending']['id']
        assert screen is game and game.page == 'award' and read_gold and amount == 200 and gold == 4580
        assert json.loads(path.read_text(encoding='utf-8')) == row
        game.inputs.append('close_event_gold')
        game.close_count += 1
        assert game.close_count == 1
        if game.case == 'unknown_delivery':
            raise BatchStopped('test_uncertain_gold_close')
        game.page = 'map'
        return {}, {'success': True}

    patch.setattr(screen_event_choice, '_result_receipt', close)
    def checkpoint():
        journal = json.loads(path.read_text(encoding='utf-8'))
        if journal['revision'] == 105 and journal['pending'] is None:
            raise BatchStopped('inspected_event_receipt')
        assert now[0] < 100
    patch.setattr(owner, '_checkpoint', checkpoint)
    return owner, area, path, side


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['confirmed', 'wrong_account', 'wrong_amount', 'wrong_map_gold', 'wrong_tile', 'unknown_delivery'])
def test_event_gold_cold_owner_preserves_the_join_and_actual_selected_offer(tmp_path, monkeypatch, event_case, case):
    row = event_case
    game = EventReplay(monkeypatch, row, case)
    owner, area, path, side = cold(tmp_path, monkeypatch, row, game)
    with pytest.raises(BatchStopped) as stop:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_text(encoding='utf-8'))
    if case == 'confirmed':
        assert str(stop.value) == 'inspected_event_receipt'
        receipt = saved['state']['event_reward_receipt']
        assert receipt['event_battle']['source']['select_task'] == 200000574
        assert (receipt['event_battle']['choice_id'], receipt['amount'], receipt['gold_after']) == (11051, 200, 4580)
        assert receipt['gold_before'] is None and receipt['owned_unit_ids'] == row['state']['owned_unit_ids']
        assert (receipt['unit_ids'], receipt['unit_count'], receipt['relic_count'], receipt['home_tickets']) == ([131701], 10, 1, 42)
        assert len(set(receipt['map_reads'])) == 2 and receipt['map_anchor']['current'] == 5
        assert game.inputs == ['close_event_gold', 'open_labyrinth', 'continue_labyrinth'] and game.profile_reads == 1
    else:
        assert saved == row and game.close_count == (0 if case == 'wrong_amount' else 1)
        assert 'close_joined' not in game.inputs and 'event_select' not in game.inputs
        if case in ('wrong_account', 'unknown_delivery'):
            stage = 'map' if case == 'wrong_account' else 'award'
            second = EventReplay(monkeypatch, row, case)
            second.page = stage
            owner, area, _, _ = cold(tmp_path, monkeypatch, row, second)
            with pytest.raises(BatchStopped):
                owner._run_screen(BINDING['server'], area)
            assert not second.close_count and json.loads(path.read_text(encoding='utf-8')) == row


@pytest.mark.private_replay
@pytest.mark.parametrize('next_balance', [4580, 4579, None])
def test_prepared_gold_close_starts_on_the_real_map_with_a_missing_gold_read(
        tmp_path, monkeypatch, event_case, next_balance):
    row = event_case
    evidence_path = DUMP / 'cold-resume-7i.json'
    if not evidence_path.is_file():
        pytest.skip('original prepared event close and subsequent missing map HUD unavailable')
    first_attempt, second_attempt = json.loads(evidence_path.read_text(encoding='utf-8'))['attempts'][:2]
    record = first_attempt['popup_sidecar_after_attempt']
    reading = next(r for r in second_attempt['native_observations'] if r['node'] == 'LabyScreenMapRead')
    assert reading['task_id'] == 200000042 and 'gold' not in reading['graph']
    assert record['status'] == 'prepared' and record['award']['gold'] == 4580
    full = dict(reading['graph'], gold=next_balance)
    missing = map_view(full, reading['task_id'])
    del missing['gold']
    del missing['map']['gold']
    assert missing['frame'] == second_attempt['cache_image']['raw_sha256']
    game = EventReplay(monkeypatch, row, 'confirmed')
    game.page = 'map'
    # Only the first native map existed at the 7I failure. Simulate the later reads of this HUD.
    reread = deepcopy(missing)
    reread['map_read_id'] += 49
    if next_balance is not None:
        reread['gold'] = reread['map']['gold'] = next_balance
    game.maps = [missing, reread, *game.maps] if next_balance is not None else [missing, reread]
    owner, area, path, side = cold(tmp_path, monkeypatch, row, game)
    context = event_journal.event_context(path.parent, BINDING['server'], BINDING['device'])
    # Sign the original two observed rewards under the journal's synthetic, account-redacted binding.
    event_journal.prepare_event_close(path.parent, context, dict(record['award'],
        first_read=record['first_read'], event_battle=record['event_battle']))
    prepared = side.read_bytes()
    with pytest.raises(BatchStopped) as stop:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert game.close_count == 0 and game.reads[:2] == [reading['task_id'], reread['map_read_id']]
    if next_balance == 4580:
        assert str(stop.value) == 'inspected_event_receipt' and saved['revision'] == 105
        assert saved['state']['event_reward_receipt']['gold_after'] == next_balance
        assert saved['state']['event_reward_receipt']['home_tickets'] == 42
        assert game.inputs == ['open_labyrinth', 'continue_labyrinth']
    else:
        assert saved == row and prepared == side.read_bytes() and not game.inputs
        if next_balance is None:
            assert 30 <= owner.stop.now() < 31


@pytest.mark.private_replay
def test_actual_four_maps_after_the_original_gold_notice_settle_same_event_without_a_second_close(
        tmp_path, monkeypatch, event_case):
    row = event_case
    evidence = DUMP / 'cold-resume-7j.json'
    if not evidence.is_file():
        pytest.skip('original November 28 successful event-gold cold-restart receipts unavailable')
    actual = json.loads(evidence.read_text(encoding='utf-8'))
    earlier = json.loads((DUMP / 'cold-resume-7i.json').read_text(encoding='utf-8'))
    previous = earlier['attempts'][0]['popup_sidecar_after_attempt']
    assert actual['source_revision'] == 104 and actual['result_revision'] == 105
    assert actual['same_binding_and_run'] and actual['same_sidecar_navigation']
    assert actual['event_popup_closes_this_attempt'] == 0
    game = EventReplay(monkeypatch, row, 'confirmed')
    game.page = 'map'
    game.home = deepcopy(actual['home'])
    game.maps = [map_view(m['graph'], m['task_id']) for m in actual['maps']]
    ids = [200000042, 200000256, 200000305, 200000354]
    assert [m['map_read_id'] for m in game.maps] == ids and all(m['gold'] == 4580 for m in game.maps)
    owner, area, path, side = cold(tmp_path, monkeypatch, row, game)
    context = event_journal.event_context(path.parent, BINDING['server'], BINDING['device'])
    event_journal.prepare_event_close(path.parent, context, dict(previous['award'],
        first_read=previous['first_read'], event_battle=previous['event_battle']))
    with pytest.raises(BatchStopped, match='inspected_event_receipt'):
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved['revision'] == 105 and saved['pending'] is None and game.reads == ids
    assert game.close_count == 0 and game.inputs == ['open_labyrinth', 'continue_labyrinth']
    result = saved['event_reward_receipts'][row['pending']['id']]['joined']
    for field in ('unit_ids', 'owned_unit_ids', 'gold_before', 'gold_after', 'amount', 'map_reads', 'map_frame',
                  'home_frame', 'home_tickets', 'unit_count', 'relic_count', 'joined_frame', 'landing', 'map_anchor'):
        assert result[field] == actual['receipt'][field]
    assert result['map_reads'] == ids[-2:] and result['map_anchor']['current'] == 2
