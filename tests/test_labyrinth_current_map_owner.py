"""Resume the account-bound area-four map after all four previous input guards proved no click."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth import screen_account
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_port import ScreenGamePort
from test_labyrinth_boss_joined_owner import FourthArea
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_link_resume import EVIDENCE
from test_labyrinth_relic_area_owner import open_owner


class EventRoute(FourthArea):
    choose_action = ScreenGamePort.choose_action

    def _checkpoint(self):
        pass

    def observe(self):
        seen = super().observe()
        self._latest = deepcopy(seen)
        return seen

    def dispatch(self, action, observed):
        self.inputs.append((deepcopy(action), observed['map_read_id']))
        raise BatchStopped('inspected_fresh_map_intent')


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['current_tile', 'different_tile', 'changed_cash', 'changed_roster',
                                  'shop_settlement_due', 'purchase_pending', 'wrong_account'])
def test_normal_owner_resumes_only_a_settled_map_and_plans_an_independent_event(tmp_path, monkeypatch, case):
    path = EVIDENCE.parent / 'map-wait-r448/redacted-checkpoint.json'
    if not path.is_file():
        pytest.skip('private R448 settled map and four no-input receipts unavailable')
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == '7c2c0746235859558b88d7126d80a8ffa78d69fad91036c798e55f8898edfe2f'
    row = json.loads(raw)
    state = row['state']
    assert row['revision'] == 448 and row['binding'] == BINDING and row['pending'] is None
    assert state['last_action'] == dict(type='close_joined', unit_ids=[110401])
    assert state['map_anchor']['current'] == state['last_after']['map']['current'] == 1
    assert 'move_target' not in state and len(state['known_unit_ids']) == 30 and len(state['known_relic_ids']) == 2
    receipts = [entry for entry in row['guard_miss_receipts'].values()
                if entry['original']['before'].get('map_read_id') in {200000903, 200000954, 200001005, 200001056}]
    receipts.sort(key=lambda entry: entry['original']['before']['map_read_id'])
    views = []
    event = dict(type='move', target=4, kind='event')
    for entry in receipts:
        assert entry['original']['action'] == event
        before, native = entry['original']['before'], entry['evidence']['native']
        assert native['native_ok'] is False and native['task_id'] == before['map_read_id'] + 9
        assert native['native_evidence']['recognition_failed'] and not native['native_evidence']['action_started']
        assert (before['region'], before['unit_count'], before['relic_count'], before['gold']) == (4, 31, 10, 3950)
        assert before['choices'] == [4, 5] and before['map']['edges'] == [[1, 4], [1, 5]]
        views.append(deepcopy(before))
    assert len(views) == 4 and len({v['frame'] for v in views}) == 4
    # The first map was the credited close_joined destination; replay independent
    # later reads at that same tile, including frame changes from game animation.
    views = views[1:]
    if case == 'shop_settlement_due':
        state['shop_balance_due'] = dict(before=3950, price=100, kind='relic')
    if case == 'purchase_pending':
        row['pending'] = dict(id='d' * 32, before={'scene': 'shop', 'handler': 'shop', 'frame': 'e'*64},
                              action={'type': 'shop_buy_confirm'})
    for v in views:
        if case == 'different_tile':
            v['map']['current'] = v['position']['current'] = 2
        if case == 'changed_cash':
            v['map']['gold'] = v['gold'] = 3949
        if case == 'changed_roster':
            v['map']['unit_count'] = v['unit_count'] = 30

    game = EventRoute(views)
    owner, area, checkpoint = open_owner(tmp_path, monkeypatch, row, game)
    if case == 'wrong_account':
        owner.request.account_id = BINDING['account_id'] + 1
    game.page = 'unknown'
    monkeypatch.setattr(screen_account, '_install', lambda _: None)
    monkeypatch.setattr(screen_account, '_click', lambda *_: pytest.fail('left the settled map'))
    game.restore_after_identity = lambda *_: pytest.fail('navigating to home during a settled-map continuation')
    def check():
        assert owner.stop.now() < 100
    monkeypatch.setattr(owner, '_checkpoint', check)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(checkpoint.read_bytes())
    if case != 'current_tile':
        assert saved == row and not game.inputs and str(stopped.value) != 'inspected_fresh_map_intent'
        return
    assert str(stopped.value) == 'inspected_fresh_map_intent'
    assert len(game.inputs) == 1 and game.inputs[0][0] == event
    pending = saved['pending']
    assert pending['id'] not in row['guard_miss_receipts'] and pending['action'] == event
    assert game.observations == [views[0]['map_read_id']]
    assert pending['before']['map_read_id'] == game.inputs[0][1] == views[0]['map_read_id']
    assert saved['guard_miss_receipts'] == row['guard_miss_receipts'] and saved['joined_receipts'] == row['joined_receipts']
    assert saved['state']['known_unit_ids'] == state['known_unit_ids'] and saved['state']['known_relic_ids'] == state['known_relic_ids']
    assert saved['state']['gold'] == state['gold'] and saved['completed'] == row['completed']
