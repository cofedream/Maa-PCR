from copy import deepcopy
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_account, screen_entry, screen_event_choice, screen_event_navigation
from pcr_maa.labyrinth import screen_event_navigation_store as journal
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_screen_event_navigation import DEVICE, SERVER, Screen


EVENT = dict(type='event_select', event_id=1101, choice_id=11011)
RECRUITS = [104701, 133101]
ROSTER = [101101, 109101, 117101, 106801, 130101, 181001, 101701, 109401, 133201, 131701, 125701,
          133801, 133901, 134601, 105301, *RECRUITS]


def direct_case():
    other = dict(EVENT, choice_id=11012)
    controls = [dict(choice_id=a['choice_id'], slot=i, enabled_confidence=.59, button_confidence=.79,
                     label=label, box=box) for i, (a, label, box) in enumerate((
                         (EVENT, '想要坦克型 成为伙伴！', [353, 540, 214, 115]),
                         (other, '想要治疗型 成为伙伴！', [712, 540, 214, 115])))]
    selection = dict(scene='event', handler='encounters', event_id=1101, controls=controls,
                     frame='a' * 64, candidate_actions=[deepcopy(EVENT), other], options=[
                         dict(choice_num=i + 1, choice_id=c['choice_id'], condition_type=0, condition_value=0,
                              unit_id=192801) for i, c in enumerate(controls)])
    action = dict(type='close_joined', unit_ids=list(RECRUITS))
    joined = dict(scene='joined', handler='encounters', added_unit_ids=list(RECRUITS), frame='b' * 64,
                  candidate_actions=[deepcopy(action)])
    origin = dict(current=0, region=2, block_id=20001, total_areas=5, relic_count=3, unit_count=15, gold=6180,
                  frame_sha256='c' * 64, nodes=[dict(id=0, kind=None), dict(id=3, kind='event')], edges=[[0, 3]])
    state = dict(run_id='2' * 32, target_guild_id=5, actual_guild_id=5, difficulty=3, actual_difficulty=3,
                 region=2, total_areas=5, gold=6180, entry_tickets=43, owned_unit_ids=list(ROSTER),
                 owned_relic_ids=[40005, 21001, 21004], last_action=deepcopy(EVENT), last_before=selection,
                 last_after=joined, move_target=dict(kind='event', target=3, map=origin,
                                                     encounter=dict(kind='event', scene='event', frame='d' * 64)))
    pending = dict(id='3' * 32, action=action, before=dict(deepcopy(joined), frame='e' * 64))
    return state, pending


def award(read_id, frame):
    return dict(scene='event_gold_obtained', handler='encounters', frame=frame, result_frame=frame,
                result_read_id=read_id, event_source=deepcopy(EVENT), amount=200, gold=6380,
                signature=['获得道具', '阿尔法金币×200'], items=[dict(name='阿尔法金币', quantity=200)],
                candidate_actions=[dict(type='close_event_gold', amount=200)])


def after_map():
    hud = dict(gold=6380, unit_count=17, relic_count=3, region=2)
    return dict(scene='map', handler='map', frame='f' * 64, map_read_id=81, **hud,
                map=dict(**hud, frame_sha256='f' * 64, current=3, nodes=[dict(id=0), dict(id=3)], edges=[[0, 3]]))


def store_case(path, state, pending):
    store = ScreenRunStore(path, dict(server=SERVER, device=DEVICE, account_id=123), dict(goals=[dict(guild_id=5, clears=1)]))
    store.update(dict(state, run_id=store.run_id))
    store.begin(pending['action'], pending['before'])
    return store


def direct_proof(state):
    move = state['move_target']
    return dict(event_kind='direct_recruit', event_id=1101, choice_id=11011, unit_ids=list(RECRUITS),
                amount=200, role_type='坦克型', imprint_count=2, region=2, target=3,
                offer_description='坦克型职能的 随机印记×2 +阿尔法金币×200', offer_frame='6' * 64,
                joined_frame=state['last_after']['frame'], origin_frame=move['map']['frame_sha256'],
                encounter_frame=move['encounter']['frame'], gold_before_bonus=6180,
                gold_before_bonus_frame=move['map']['frame_sha256'])


def run(screen, directory, *, app_root=None):
    return screen_event_navigation.prepare_event_identity_navigation(screen, directory, SERVER, DEVICE, lambda: None,
                                                                    app_root=app_root)


@pytest.mark.parametrize('legacy', [False, True], ids=['saved-offer', 'older-checkpoint'])
def test_direct_reward_two_reads_durable_close_and_restart_without_reissuing(tmp_path, monkeypatch, legacy):
    from pcr_maa.labyrinth import screen_event_battle_trace

    state, pending = direct_case()
    proof = direct_proof(state)
    if not legacy:
        state['move_target']['event_battle'] = proof
    store = store_case(tmp_path, state, pending)
    context = journal.event_context(tmp_path, SERVER, DEVICE)
    assert context and context['state'].get('battle_started') is None
    original = store.path.read_bytes()
    first, second = award(20, '1' * 64), award(21, '2' * 64)
    screen = Screen([first, second])
    clicks, traces = [], []

    def read_trace(root, saved, binding, *, checkpoint):
        assert root == tmp_path and saved.pending == store.pending and binding == store.binding
        traces.append(saved.run_id)
        return deepcopy(proof)

    def close(port, action, before):
        saved = journal.read_event_close(tmp_path, context)
        assert saved['status'] == 'prepared' and saved['source_join_id'] == store.pending['id']
        assert saved['first_read'] == first and saved['award'] == before == second
        assert saved['event_battle'] == proof
        assert screen.observations == [first, second]
        assert store.path.read_bytes() == original
        clicks.append(action)
        raise BatchStopped('input_outcome_unknown')

    monkeypatch.setattr(screen_event_battle_trace, 'read_event_battle', read_trace)
    monkeypatch.setattr(screen_event_choice, 'dispatch', close)
    with pytest.raises(BatchStopped, match='input_outcome_unknown'):
        run(screen, tmp_path, app_root=tmp_path)
    screen = Screen([after_map()])
    saved = run(screen, tmp_path)
    assert saved['status'] == 'closed' and saved['after']['gold'] == 6380
    assert saved['after']['unit_count'] == 17 and saved['after']['relic_count'] == 3
    assert run(Screen([first]), tmp_path) == saved
    assert store.path.read_bytes() == original and clicks == [dict(type='close_event_gold', amount=200)]
    assert traces == ([store.run_id] if legacy else [])


@pytest.mark.parametrize('fault', ['different_recruits', 'r104_battle', 'invented_battle', 'no_offer'])
def test_unverified_recruits_or_combat_do_not_authorize_direct_reward(tmp_path, monkeypatch, fault):
    state, pending = direct_case()
    proof = direct_proof(state)
    if fault == 'different_recruits':
        proof['unit_ids'].reverse()
    elif fault == 'r104_battle':
        from test_labyrinth_screen_event_navigation import event_context

        proof = event_context()['state']['move_target']['event_battle']
    elif fault == 'invented_battle':
        state.update(battle_started=True, challenge_kind='normal_challenge', challenge_region=2)
        proof.update(challenge_kind='normal_challenge', challenge_frame='3' * 64,
                     start_frame='4' * 64, win_frame='5' * 64)
    else:
        proof = None
    if proof is not None:
        state['move_target']['event_battle'] = proof
    store = store_case(tmp_path, state, pending)
    original = store.path.read_bytes()
    monkeypatch.setattr(screen_event_choice, 'dispatch', lambda *_: pytest.fail('unverified direct reward clicked'))
    screen = Screen([award(20, '1' * 64)])
    assert run(screen, tmp_path) is None
    assert not screen.observations and not (tmp_path / 'event-navigation').exists()
    assert store.path.read_bytes() == original


@pytest.mark.parametrize(('tickets', 'active'), [(42, True), (41, True), (42, False)])
def test_same_account_can_resume_the_direct_event_only_from_the_original_ticket_card(monkeypatch, tickets, active):
    state, pending = direct_case()
    home = dict(scene='labyrinth_home', handler='entry', tickets=tickets, ticket_count=tickets,
                run_active=active, frame='1' * 64)
    pages = iter([home, after_map()])
    port = SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False, set_progress=lambda progress: None,
                           observe=lambda: next(pages))
    clicks = []
    monkeypatch.setattr(screen_entry, 'dispatch', lambda port, action, before: clicks.append(action['type']))
    if tickets == 42 and active:
        assert screen_account.restore_after_identity(port, state, pending) == {'event_home': home}
        assert clicks == ['continue_labyrinth']
    else:
        with pytest.raises(BatchStopped, match='screen_old_run_resume_unknown'):
            screen_account.restore_after_identity(port, state, pending)
        assert not clicks
