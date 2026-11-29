"""Private captured SDK events for a paid arena event followed by recruitment."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth.screen_event_battle_trace import read_event_battle


SITE = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28'
APP = SITE / 'integration/lab/app'


def _original():
    path = SITE / 'lab-onsite/audit/guild5-close_joined-r104-private.json'
    if not path.is_file() or not (APP / '.runtime/player-logs/labyrinth/63a41a7f775f4225ab5d30ff8ad636fa').is_dir():
        pytest.skip('Private R104 checkpoint and its original GUI/owner logs unavailable')
    return json.loads(path.read_text(encoding='utf-8'))


@pytest.mark.private_replay
def test_r104_original_input_won_then_received_the_same_role():
    row = _original()
    store = SimpleNamespace(**row)
    result = read_event_battle(APP, store, store.binding, checkpoint=lambda: None)
    assert result['event_id'] == 1105 and result['choice_id'] == 11051
    assert result['amount'] == 200 and result['challenge_kind'] == 'normal_challenge'
    assert '普通难度' in result['offer_description'] and '阿尔法金币×200' in result['offer_description']
    assert result['offer_frame'] == '6c8588d212315bb3e0fb2e566f60b487676d092bd4b9ddbadce4cdb8850bd095'
    assert result['start_frame'] == '220e2f7ba6a5ccb8dea43d72b3fdc0018ca14f123533a3b7718eb40d06b1ccd8'
    assert result['source']['move_task'] == 200000362
    assert result['source']['close_task'] == 200001781
    assert result['source']['operation_id'] == row['pending']['id']
    assert store.state == _original()['state']
    assert 'gold_before_bonus' not in result


@pytest.mark.private_replay
@pytest.mark.parametrize('changed', ['other_account', 'sibling_event', 'other_role', 'stale_encounter', 'wrong_challenge'])
def test_a_different_account_event_fork_or_recruitment_cannot_claim_the_same_reward(changed):
    row = _original()
    store = SimpleNamespace(**deepcopy(row))
    binding = dict(store.binding)
    if changed == 'other_account':
        binding['account_id'] += 1
    elif changed == 'sibling_event':
        store.state['move_target']['target'] = 6
    elif changed == 'other_role':
        store.state['last_action']['unit_id'] = 121201
        store.state['last_after']['added_unit_ids'] = [121201]
        store.pending['before']['added_unit_ids'] = [121201]
        store.pending['action']['unit_ids'] = [121201]
    elif changed == 'stale_encounter':
        store.state['move_target']['encounter']['frame'] = '4' * 64
    elif changed == 'wrong_challenge':
        store.state['challenge_kind'] = 'ex_challenge'
    assert read_event_battle(APP, store, binding, checkpoint=lambda: None) is None


def _recruitment():
    path = SITE / 'lab-onsite/audit/guild5-close_joined-r190-private.json'
    if not path.is_file() or not (APP / '.runtime/player-logs/labyrinth/c9c3878ded0f42e899aaeeebbd15bf91').is_dir():
        pytest.skip('Private R190 direct recruitment checkpoint or GUI log unavailable')
    return SimpleNamespace(**json.loads(path.read_text(encoding='utf-8')))


@pytest.mark.private_replay
def test_guild_association_event_directly_recruited_two_characters_before_gold():
    store = _recruitment()
    previous = deepcopy(store.state)
    result = read_event_battle(APP, store, store.binding, checkpoint=lambda: None)
    assert result['event_kind'] == 'direct_recruit' and result['event_id'] == 1101
    assert result['choice_id'] == 11011 and result['amount'] == 200 and result['imprint_count'] == 2
    assert '坦克型' in result['offer_description'] and result['unit_ids'] == [104701, 133101]
    assert result['joined_frame'] == store.state['last_after']['frame']
    assert result['source']['join_task'] in (200005292, 200005340, 200005347)
    assert result['source']['close_task'] == 200005354 and result['source']['move_task'] == 200004950
    assert result['gold_before_bonus'] == 6180 and result['gold_before_bonus_frame'] == result['origin_frame']
    assert not {'challenge_kind', 'challenge_frame', 'start_frame', 'win_frame'}.intersection(result)
    assert previous == store.state


@pytest.mark.private_replay
@pytest.mark.parametrize('changed', ['card', 'wrong_member', 'wrong_offer_frame', 'older_battle', 'wrong_event'])
def test_a_different_choice_or_pair_cannot_settle_direct_recruitment(changed):
    store = _recruitment()
    if changed == 'card':
        store.state['last_action']['choice_id'] = 11012
    elif changed == 'wrong_member':
        for page in (store.state['last_after'], store.pending['before']):
            page['added_unit_ids'][1] = 120101
            page['candidate_actions'][0]['unit_ids'][1] = 120101
        store.pending['action']['unit_ids'][1] = 120101
    elif changed == 'wrong_offer_frame':
        store.state['last_before']['frame'] = 'f' * 64
    elif changed == 'older_battle':
        store.state['battle_started'] = True
    elif changed == 'wrong_event':
        store.state['move_target']['encounter']['frame'] = '1' * 64
    assert read_event_battle(APP, store, store.binding, checkpoint=lambda: None) is None
