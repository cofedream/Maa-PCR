"""Recover an already obtained ordinary relic from the real R230 award and a modeled return map."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from labyrinth_selected_relic_maps import make_arrivals
from pcr_maa.labyrinth import screen_account, screen_relic_choice, screen_run
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_joined_resume import owner_with_replay
from test_labyrinth_link_resume import EVIDENCE, LinkReplay


DUMP = EVIDENCE.parent / 'selected-relic-r230'
ORIGINAL_RELICS = [40005, 21001, 21004, 24005]
SELECTED = dict(type='select_relic', choice_num=3, relic_id=21002, name='星泪辉盾', remaining=1)


def read_evidence():
    required = [DUMP / name for name in ('redacted-checkpoint.json', 'sources.json', 'obtained-views.json')]
    if not all(p.is_file() for p in required):
        pytest.skip('original R230 checkpoint and independent saved images of the obtained relic unavailable')
    encoded = required[0].read_bytes()
    source = json.loads(required[1].read_bytes())
    assert sha256(encoded).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(encoded)
    assert row['revision'] == 230 and row['binding'] == BINDING
    assert row['pending']['action'] == SELECTED and SELECTED in row['pending']['before']['candidate_actions']
    assert row['state']['owned_relic_ids'] == ORIGINAL_RELICS and len(row['state']['owned_unit_ids']) == 18
    photos = json.loads(required[2].read_bytes())
    assert photos['producer'] == 'ScreenGamePort/SavedImages'
    awards = photos['views']
    assert len(awards) >= 2 and len(set(v['result_read_id'] for v in awards[:2])) == 2
    assert [v['frame'] for v in awards] == [c['raw_sha256'] for c in photos['captures']]
    for v in awards[:2]:
        assert v['inventory_added'] and v['quantity'] == 1 and v['added_relic_ids'] == [21002]
        assert v['relic_name'] == '星泪辉盾' and v['relic_id'] == 21002 and v['result_frame'] == v['frame']
    return row, source, awards[:2]


class SelectedRelicReplay(LinkReplay):
    def __init__(self, patch, maps, awards, case, page):
        super().__init__(patch, maps, start=page, uid=UID + int(case == 'wrong_account'))
        self.awards = deepcopy(awards)
        self.award_reads = 0
        self.stop = lambda: False
        for v in self.awards:
            if case == 'wrong_item':
                v.update(relic_name='绯红太刀', relic_id=23002, added_relic_ids=[23002])
                v['candidate_actions'][0].update(name='绯红太刀', relic_id=23002)
            if case == 'same_name_other_id':
                v.update(relic_id=23002, added_relic_ids=[23002])
                v['candidate_actions'][0]['relic_id'] = 23002
            if case == 'wrong_amount':
                v['quantity'] = 2
            if case == 'missing_frame':
                v['frame'] = v['result_frame'] = None
            if case == 'same_award_read':
                v['result_read_id'] = self.awards[0]['result_read_id']

    def observe(self):
        if self.page != 'award':
            return super().observe()
        idx = min(self.award_reads, len(self.awards) - 1)
        self.award_reads += 1
        return deepcopy(self.awards[idx])


def run_owner(tmp_path, patch, row, source, awards, case, page='award'):
    from pcr_maa.labyrinth import screen_relic_reward_navigation

    maps = make_arrivals(row, tile=4 if case == 'wrong_tile' else None)
    for view in maps:
        if case == 'wrong_gold':
            view['gold'] = view['map']['gold'] = 7159
        if case == 'relic_count_unchanged':
            view['relic_count'] = view['map']['relic_count'] = 4
        if case == 'same_map_read':
            view['map_read_id'] = maps[0]['map_read_id']
    game = SelectedRelicReplay(patch, maps, awards, case, page)
    game.home = deepcopy(source['home'])
    assert game.home['run_active'] and game.home['ticket_count'] == 42
    owner, area, path = owner_with_replay(tmp_path, patch, row, game, row['settings'])
    journal = path.parent / 'relic-navigation' / row['run_id'] / (row['pending']['id'] + '.json')
    now = [0.]

    def sleep(seconds):
        now[0] += seconds

    owner.stop.now = lambda: now[0]
    for module in (screen_relic_reward_navigation, screen_account):
        patch.setattr(module, 'sleep', sleep)
        patch.setattr(module, 'monotonic', owner.stop.now)
    patch.setattr(screen_account, '_page', lambda _: 'unknown' if game.page == 'award' else game.page)
    original_batch = screen_run.run_screen_batch
    patch.setattr(screen_run, 'run_screen_batch', lambda *a, **k: original_batch(*a, **dict(k, sleep=sleep)))

    def close(screen, action, before):
        record = json.loads(journal.read_bytes())
        assert record['status'] == 'prepared' and record['operation_id'] == row['pending']['id']
        assert screen is game and game.page == 'award' and action == dict(SELECTED, type='close_relic')
        assert before['result_read_id'] == awards[1]['result_read_id'] and before['frame'] == awards[1]['frame']
        assert json.loads(path.read_bytes()) == row and game.close_count == 0
        game.close_count += 1
        game.inputs.append('close_relic')
        if case == 'unknown_delivery':
            raise BatchStopped('injected_unknown_delivery')
        game.page = 'map'

    patch.setattr(screen_relic_choice, 'dispatch', close)
    def inspect():
        saved = json.loads(path.read_bytes())
        if saved['revision'] == 231 and saved['pending'] is None:
            raise BatchStopped('inspected_obtained_relic')
        assert now[0] < 100
    patch.setattr(owner, '_checkpoint', inspect)
    with pytest.raises(BatchStopped) as stop:
        owner._run_screen(BINDING['server'], area)
    return str(stop.value), json.loads(path.read_bytes()), game, journal


@pytest.mark.private_replay
@pytest.mark.parametrize('case', [
    'confirmed', 'wrong_item', 'same_name_other_id', 'wrong_amount', 'missing_frame', 'same_award_read',
    'wrong_account', 'wrong_tile', 'wrong_gold', 'relic_count_unchanged', 'same_map_read', 'unknown_delivery',
])
def test_selected_relic_does_not_repeat_the_choice_or_acknowledgment(tmp_path, monkeypatch, case):
    row, source, awards = read_evidence()
    with monkeypatch.context() as patch:
        status, saved, game, journal = run_owner(tmp_path, patch, row, source, awards, case)
    assert 'select_relic' not in game.inputs
    if case == 'confirmed':
        assert status == 'inspected_obtained_relic' and saved['pending'] is None and saved['revision'] == 231
        assert game.inputs == ['close_relic', 'open_labyrinth', 'continue_labyrinth'] and game.profile_reads == 1
        assert game.close_count == 1 and json.loads(journal.read_bytes())['status'] == 'closed'
        assert saved['state']['owned_relic_ids'] == ORIGINAL_RELICS + [21002]
        assert saved['state']['owned_unit_ids'] == row['state']['owned_unit_ids'] and saved['completed'] == row['completed']
        proof = saved['relic_reward_receipts'][row['pending']['id']]['selected']
        assert proof['relic_id'] == 21002 and proof['quantity'] == 1
        assert (proof['unit_count'], proof['relic_count'], proof['gold']) == (18, 5, 7160)
        assert len(set(proof['map_reads'])) == 2
        return

    assert status != 'inspected_obtained_relic' and saved == row
    if case in ('wrong_item', 'same_name_other_id', 'wrong_amount', 'missing_frame', 'same_award_read'):
        assert game.close_count == 0 and not journal.exists()
        return
    assert game.close_count == 1
    if case in ('unknown_delivery', 'wrong_account'):
        previous = journal.read_bytes()
        with monkeypatch.context() as patch:
            _, second_save, second, _ = run_owner(tmp_path, patch, row, source, awards, case,
                'award' if case == 'unknown_delivery' else 'map')
        assert second_save == row and second.close_count == 0 and journal.read_bytes() == previous
