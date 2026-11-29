"""Recover an already credited map event, then plan the newly reachable ordinary encounter."""
from hashlib import sha256
import json

import pytest

from pcr_maa.labyrinth import screen_account
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_current_map_owner import EventRoute
from test_labyrinth_direct_event_real_maps import original_map
from test_labyrinth_guild_browse_recovery import BINDING
from test_labyrinth_link_resume import EVIDENCE
from test_labyrinth_relic_area_owner import open_owner


DUMP = EVIDENCE.parent / 'event-return-r457'


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['upper_event', 'sparse_source', 'other_lit_event', 'unlit_event',
                                  'missing_encounter', 'different_choice', 'different_amount', 'shop_charge_due'])
def test_owner_registers_the_paid_event_and_plans_only_the_next_ordinary_tile(tmp_path, monkeypatch, case):
    ledger, sources = DUMP / 'redacted-checkpoint.json', DUMP / 'sources.json'
    if not ledger.is_file() or not sources.is_file():
        pytest.skip('private R457 event payout or its original map readbacks unavailable')
    raw = ledger.read_bytes()
    assert sha256(raw).hexdigest() == '82e9e2737594efb52bd973d67fa6a5e2817d40f5d4090ccdb993799fdb86d198'
    row = json.loads(raw)
    state = row['state']
    assert row['revision'] == 457 and row['binding'] == BINDING and row['pending'] is None
    move = state['move_target']
    assert move['target'] == 4 and move['kind'] == 'event' and move['map']['edges'] == [[1, 4], [1, 5]]
    assert move['encounter']['scene'] == 'event' and state['map_anchor']['current'] == 1
    action = state['last_action']
    assert action['type'] == 'close_event_result' and action['event_source'] == state['last_before']['event_source']
    assert state['last_before']['items'] == [{'name': '阿尔法金币', 'quantity': 500}]
    assert move['map']['gold'] == 3950 and state['gold'] == 4450
    all_views = [original_map(x) for x in json.loads(sources.read_bytes())['native_maps']]
    assert [v['map_read_id'] for v in all_views] == [200000542, 200000591, 200000640, 200000689,
                                                      200000738, 200000787, 200000836]
    assert all_views[0]['frame'] == state['last_after']['frame']
    assert all(v['map']['current'] == 0 and v['choices'] == [3] and
               (v['region'], v['gold'], v['unit_count'], v['relic_count']) == (4, 4450, 31, 10) for v in all_views)
    # The first map already belongs to the acknowledged close. Use later, independent
    # original SDK observations on the remaining viewport for the cold owner.
    views = all_views[1:]
    if case == 'sparse_source':
        # Older observations sometimes retained the source and the two live
        # exits without recording the distant columns now visible after arrival.
        from pcr_maa.labyrinth.screen_map_registration import landed
        old = move['map']
        nearby = {old['current'], *(b for a, b in old['edges'] if a == old['current'])}
        old['nodes'] = [node for node in old['nodes'] if node['id'] in nearby]
        old.pop('survey', None)
        assert not landed(old, views[0]['map'], move['target'])
    elif case == 'other_lit_event':
        move['target'] = 5
    elif case == 'unlit_event':
        move['target'] = 6
    elif case == 'missing_encounter':
        del move['encounter']
    elif case == 'different_choice':
        action['event_source']['choice_id'] += 1
    elif case == 'different_amount':
        for view in views:
            view['gold'] = view['map']['gold'] = 4449
    elif case == 'shop_charge_due':
        state['shop_balance_due'] = dict(before=4450, price=600, kind='relic')

    game = EventRoute(views)
    owner, area, path = open_owner(tmp_path, monkeypatch, row, game)
    game.page = 'unknown'
    monkeypatch.setattr(screen_account, '_install', lambda _: None)
    monkeypatch.setattr(screen_account, '_click', lambda *_: pytest.fail('left the current event destination'))
    game.restore_after_identity = lambda *_: pytest.fail('reopening the already-closed event reward')
    def check():
        assert owner.stop.now() < 100
    monkeypatch.setattr(owner, '_checkpoint', check)
    with pytest.raises(BatchStopped) as stopped:
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_bytes())
    if case not in ('upper_event', 'sparse_source'):
        assert saved == row and not game.inputs and str(stopped.value) != 'inspected_fresh_map_intent'
        return
    assert str(stopped.value) == 'inspected_fresh_map_intent'
    normal = dict(type='move', target=3, kind='normal')
    assert game.observations == [views[0]['map_read_id']] and game.inputs == [(normal, views[0]['map_read_id'])]
    final = saved['state']
    assert 'move_target' not in final and final['map_anchor']['current'] == 0 and final['region'] == 4
    landing = final['last_landing']['registration']
    assert landing['method'] == 'completed_encounter_return' and landing['completion_frame'] == state['last_before']['frame']
    assert (landing['target'], landing['current'], landing['exits']) == (move['target'], 0, [3])
    assert final['gold'] == 4450 and final['last_action'] == state['last_action']
    assert final['known_unit_ids'] == state['known_unit_ids'] and final['known_relic_ids'] == state['known_relic_ids']
    assert saved['pending']['action'] == normal and saved['pending']['before']['map_read_id'] == views[0]['map_read_id']
    assert saved['guard_miss_receipts'] == row['guard_miss_receipts'] and saved['completed'] == row['completed']
