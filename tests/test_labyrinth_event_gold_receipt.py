"""Exercise the handoff between independently verified join, coin and map pages."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth.screen_event_recovery import capture_event_join, direct_event_join, event_map_receipt, validate_event_home


def _platform(index, x, y, kind):
    return dict(id=index, kind=kind, box=[x, y, 100, 120])


@pytest.fixture
def case():
    roster = [101101, 131701]
    unit = roster[-1]
    origin = dict(region=1, current=0, unit_count=1, relic_count=1, frame_sha256='0' * 64, nodes=[
        _platform(0, 100, 300, None), _platform(1, 420, 140, 'event'),
        _platform(2, 420, 400, 'link'), _platform(3, 770, 200, 'shop')])
    move = dict(kind='event', target=1, map=origin, encounter=dict(kind='event', scene='event', frame='1' * 64))
    selected = dict(type='select_unit', unit_id=unit)
    admitted = dict(scene='joined', handler='encounters', added_unit_ids=[unit], frame='5' * 64)
    record = dict(id='2' * 32, action=dict(type='close_joined', unit_ids=[unit]), before=admitted)
    state = dict(run_id='7' * 32, actual_guild_id=5, actual_difficulty=3, entry_tickets=43,
                 move_target=move, challenge_kind='normal_challenge', challenge_region=1, battle_started=True,
                 owned_unit_ids=roster, last_action=selected, last_after=admitted, last_before=dict(
                     scene='unit_choice', frame='6' * 64, candidate_actions=[selected]))
    battle = dict(origin_frame=origin['frame_sha256'], encounter_frame=move['encounter']['frame'],
                  region=1, target=1, challenge_kind='normal_challenge', event_id=1105, choice_id=11051, amount=200,
                  offer_description='向战斗格子（普通难度）的敌人发起挑战＋阿尔法金币×200',
                  offer_frame='a' * 64, start_frame='b' * 64, win_frame='c' * 64, challenge_frame='d' * 64)
    button = dict(type='close_event_gold', amount=200)
    award = dict(scene='event_gold_obtained', handler='encounters', amount=200, gold=4580, frame='3' * 64,
                 result_read_id=11, result_frame='3' * 64, signature='alpha coin 200', candidate_actions=[button],
                 items=[dict(name='阿尔法金币', quantity=200)],
                 event_source=dict(type='event_select', event_id=1105, choice_id=11051))
    def map_page(read, digest):
        graph = dict(deepcopy(origin), current=1, frame_sha256=digest * 64)
        graph['nodes'][0]['kind'] = 'normal'
        graph['nodes'][1]['kind'] = None
        return dict(scene='map', handler='map', region=1, unit_count=2, relic_count=1, gold=4580,
                    map_read_id=read, frame=digest * 64, map=graph)
    return state, record, award, battle, map_page(41, '4'), map_page(42, '8')


def _receipt(case):
    state = case[0]
    binding = dict(account_id=12345, server='cn', device='test')
    return event_map_receipt(*case, store=SimpleNamespace(binding=binding, run_id=state['run_id']),
                             current_binding=binding)


def test_recruit_and_extra_gold_have_separate_receipts(case):
    state, pending, award, battle, first, second = case
    home = dict(scene='labyrinth_home', handler='entry', run_active=True, ticket_count=42, frame='e' * 64)
    assert validate_event_home(state, pending, home)
    receipt = _receipt(case)
    assert receipt['gold_before'] is None and receipt['gold_after'] == 4580 and receipt['map_reads'] == [41, 42]
    state['move_target']['event_join'] = capture_event_join(state, pending)
    pending = dict(id='9' * 32, action=award['candidate_actions'][0], before=award)
    state.update(last_action=dict(type='close_joined'), last_after=award)
    assert validate_event_home(state, pending, home)
    assert not validate_event_home(state, pending, dict(home, ticket_count=41))
    assert _receipt((state, pending, award, battle, first, second))['operation_id'] == receipt['operation_id']


def test_event_receipt_keeps_the_named_reward_when_the_old_party_is_partial(recruits):
    state, pending, award, first, second = recruits
    state.pop('owned_unit_ids')
    state['known_unit_ids'] = [100001, *pending['action']['unit_ids']]
    proof = _recruit_offer(state, pending)
    result = _receipt((state, pending, award, proof, first, second))
    assert (result['unit_count_before'], result['unit_count']) == (15, 17)
    assert result['known_unit_ids'] == [100001, 104701, 133101] and not result.get('owned_unit_ids')
    assert 'owned_unit_ids' not in state
    assert _receipt((state, pending, award, proof, dict(first, unit_count=16), dict(second, unit_count=16))) is None
    assert _receipt((state, pending, award, proof, first, dict(second, gold=6180))) is None


@pytest.mark.parametrize('failure', ('wrong_name', 'other_choice', 'missing_win', 'missing_native_frame',
                         'wrong_coin_item', 'mixed_quote', 'wrong_balance', 'wrong_tile', 'wrong_roster',
                         'same_task', 'wrong_prior_balance', 'expected_receipt_without_frame'))
def test_reward_is_unresolved_without_join_choice_and_two_correct_map_observations(case, failure):
    state, pending, award, battle, first, second = case
    if failure == 'wrong_name':
        pending['action']['unit_ids'] = [130101]
    elif failure == 'other_choice':
        award['event_source']['choice_id'] = 11052
    elif failure == 'missing_win':
        battle.pop('win_frame')
    elif failure == 'missing_native_frame':
        award.pop('result_frame')
    elif failure == 'wrong_coin_item':
        award['items'][0]['name'] = '随机印记'
    elif failure == 'mixed_quote':
        award['amount'] = 300
    elif failure == 'wrong_balance':
        second['gold'] -= 1
    elif failure == 'wrong_tile':
        second['map']['current'] = 2
    elif failure == 'wrong_roster':
        first['owned_unit_ids'] = [130101, 131701]
    elif failure == 'same_task':
        second['map_read_id'] = first['map_read_id']
    elif failure == 'wrong_prior_balance':
        battle.update(gold_before_bonus=3500, gold_before_bonus_frame='c' * 64)
    else:
        battle.update(gold_before_bonus=4380)
    assert _receipt(case) is None


@pytest.fixture
def recruits(case):
    state, pending, award, _, first, second = case
    origin = state['move_target']['map']
    origin.update(unit_count=15, gold=6180)
    units = [104701, 133101]
    roster = [*range(100001, 100016), *units]
    button = dict(type='event_select', event_id=1101, choice_id=11011)
    close = dict(type='close_joined', unit_ids=units)
    arrival = dict(scene='joined', handler='encounters', added_unit_ids=units,
                   candidate_actions=[close], frame='e' * 64)
    state.update(owned_unit_ids=roster, battle_started=False, gold=6180, target_guild_id=5,
                 last_action=button, last_before=dict(scene='event', event_id=1101, handler='encounters',
                     frame='1' * 64, candidate_actions=[button]), last_after=deepcopy(arrival))
    pending.update(action=close, before=dict(arrival, frame='f' * 64))
    award.update(gold=6380, event_source=button)
    for page in (first, second):
        page.update(gold=6380, unit_count=17)
    return state, pending, award, first, second


def test_direct_event_links_two_admitted_people_to_one_original_choice(recruits):
    state, pending, award, _, _ = recruits
    members = pending['action']['unit_ids']
    home = dict(scene='labyrinth_home', handler='entry', run_active=True, frame='4' * 64, ticket_count=42)
    assert direct_event_join(state, pending) == members
    record = capture_event_join(state, pending)
    assert record['event_kind'] == 'direct_recruit' and record['owned_unit_ids'][-2:] == members
    assert record['choice_id'] == 11011 and validate_event_home(state, pending, home)
    # The event evidence and admission survive a subsequent restart on the coin popup.
    state['move_target']['event_join'] = record
    state.update(last_action=pending['action'], last_after=award)
    due = dict(id='9' * 32, before=award, action=award['candidate_actions'][0])
    assert validate_event_home(state, due, home)
    assert not validate_event_home(state, due, dict(home, ticket_count=41))
    assert not validate_event_home(state, due, dict(home, run_active=False))


def _recruit_offer(state, pending):
    move = state['move_target']
    return dict(event_kind='direct_recruit', event_id=1101, choice_id=11011,
                region=move['map']['region'], target=move['target'], origin_frame=move['map']['frame_sha256'],
                encounter_frame=move['encounter']['frame'], offer_frame=state['last_before']['frame'],
                role_type='坦克型', imprint_count=2, amount=200,
                offer_description='坦克型职能的 随机印记×2 +阿尔法金币×200',
                joined_frame=state['last_after']['frame'], unit_ids=list(pending['action']['unit_ids']))


@pytest.mark.parametrize('variant', ('valid', 'wrong_origin_gold', 'wrong_selection', 'wrong_number_of_recruits'))
def test_free_guild_offer_accounts_for_roster_and_balance_on_two_map_reads(recruits, variant):
    state, pending, award, first, second = recruits
    move = state['move_target']
    record = _recruit_offer(state, pending)
    if variant == 'wrong_origin_gold':
        move['map']['gold'] += 1
    elif variant == 'wrong_selection':
        record['choice_id'] = 11012
    elif variant == 'wrong_number_of_recruits':
        second['unit_count'] -= 1
    receipt = _receipt((state, pending, award, record, first, second))
    if variant != 'valid':
        assert receipt is None
        return
    assert (receipt['gold_before'], receipt['amount'], receipt['gold_after']) == (6180, 200, 6380)
    assert receipt['unit_ids'] == [104701, 133101] and receipt['unit_count'] == 17
    assert receipt['map_reads'] == [41, 42] and 'win_frame' not in receipt['event_battle']
    move['event_join'] = capture_event_join(state, pending)
    state.update(last_action=pending['action'], last_before=pending['before'], last_after=award)
    popup = dict(id='8' * 32, action=award['candidate_actions'][0], before=award)
    assert _receipt((state, popup, award, record, first, second)) == receipt


@pytest.mark.parametrize('wrong', ('unlisted', 'other_event', 'battle', 'single_member', 'different_member',
                                  'no_opening', 'wrong_target', 'stale_roster', 'omitted_close', 'other_choice'))
def test_direct_event_cannot_bind_the_wrong_offer_or_roster(recruits, wrong):
    state, pending, _, _, _ = recruits
    if wrong == 'unlisted':
        state['last_before']['candidate_actions'] = []
    elif wrong == 'other_event':
        state['last_before']['event_id'] = 1105
    elif wrong == 'battle':
        state['battle_started'] = True
    elif wrong == 'single_member':
        state['last_after']['added_unit_ids'] = [104701]
    elif wrong == 'different_member':
        pending['before']['added_unit_ids'] = [104701, 133201]
    elif wrong == 'no_opening':
        state['last_after']['frame'] = None
    elif wrong == 'wrong_target':
        state['move_target']['kind'] = 'link'
    elif wrong == 'stale_roster':
        state['owned_unit_ids'][-1] = 133201
    elif wrong == 'omitted_close':
        state['last_after']['candidate_actions'] = []
    else:
        state['last_action'] = dict(state['last_action'], choice_id=11012)
    assert capture_event_join(state, pending) is None
