from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_boss_area_transfer as transfer


def frame(n):
    return sha256(str(n).encode()).hexdigest()


def map_page(region, n):
    start = region == 4
    x = 215 if start else 565
    graph = dict(region=region, total_areas=5, current=0, actor_template='labyrista', edges=[[0, 1]],
                 frame_sha256=frame(n), unit_count=12 if start else 10, relic_count=2 if start else 1,
                 gold=5800 if start else 4400,
                 nodes=[dict(id=0, box=[x, 262, 149, 166], kind=None, active=False),
                        dict(id=1, box=[x + (350 if start else 323), 257 if start else 366,
                                        149 if start else 203, 141], kind='event' if start else 'boss', active=True)],
                 survey=dict(start=0 if start else None, end=None if start else 1, columns=[[1]],
                             frame_sha256=frame(n), expected_columns=8 if start else 7,
                             map_layout_version='202611131613'),
                 rails=dict(frame_sha256=frame(n), pairs=[dict(source=0, target=1, state='connected',
                                                               evidence='bright_ribbon')]))
    return dict(scene='map', handler='map', map=graph, choices=[1], frame=frame(n), map_read_id=n,
                **{k: graph[k] for k in ('region', 'total_areas', 'gold', 'unit_count', 'relic_count')})


def reward_sequence(units, relic):
    def page(scene, i, actions, **kw):
        return dict(scene=scene, handler='encounters', frame=frame(i), candidate_actions=actions, **kw)

    select = dict(type='select_relic', choice_num=1, name='本格遗物', remaining=1, relic_id=relic)
    close = dict(select, type='close_relic')
    cards = page('relic_choice', 5, [select], remaining=1)
    won = dict(scene='battle_victory', handler='battle', frame=frame(4), boss_victory_verified=True,
               can_advance=True, battle_result_stage='win')
    yield dict(type='battle_next', stage='win'), won, cards
    obtained = page('relic_obtained', 6, [close], quantity=1, added_relic_ids=[relic], relic_id=relic)
    yield select, cards, obtained
    left, right = [dict(type='select_unit', choice_num=i+1, unit_id=unit) for i, unit in enumerate(units)]
    first, second = page('unit_choice', 9, [left], remaining=2), page('unit_choice', 10, [right], remaining=1)
    yield close, dict(obtained, frame=frame(8)), first
    yield left, first, second
    advancing = dict(type='advance_join_animation')
    animated = page('character_animation', 11, [advancing])
    yield right, second, animated
    action = dict(type='close_joined', unit_ids=list(units))
    joined = page('joined', 12, [action], added_unit_ids=list(units), awaiting_join_ids=[])
    yield advancing, animated, joined
    yield action, dict(joined, frame=frame(13)), map_page(4, 14)


def before_boss_rewards():
    move = dict(kind='boss', target=1, map=map_page(3, 1)['map'],
                encounter=dict(kind='boss', scene='boss_challenge', frame=frame(2)))
    return dict(run_id='1' * 32, actual_guild_id=5, target_guild_id=5, move_target=move,
                battle_started=True, challenge_kind='boss_challenge', challenge_region=3, challenge_total_areas=5)


def replay(units, relic):
    state = dict(before_boss_rewards(), last_boss_victory=True, owned_relic_ids=[40005, relic])
    *steps, closing = reward_sequence(units, relic)
    for action, before, after in steps:
        updated = dict(state, last_action=action, last_before=before, last_after=after)
        transfer.track_boss_rewards(state, action, before, after, updated)
        state.update(updated)
    pending = dict(id='5' * 32, action=closing[0], before=closing[1])
    return state, pending, map_page(4, 14), map_page(4, 15)


@pytest.mark.parametrize('units', [(116801, 127601), (117501, 131801)])
def test_two_area_three_rewards_are_bound_to_one_join_notice(units):
    # Actual documented pairs from CN enters 269 and 539; screen frames here
    # are fixtures, not purported archived images of those two notices.
    state, pending, first, second = replay(units, 33001)
    assert transfer.boss_joined_units(state, pending) == list(units)
    receipt = transfer.boss_area_landing(state, pending, first, second)
    assert receipt['map_reads'] == [14, 15] and receipt['unit_ids'] == list(units)
    assert receipt['from_region'] == 3 and receipt['to_region'] == 4
    assert receipt['relic_id'] == 33001 and receipt['win_frame'] == frame(4)


def test_end_scenery_or_the_only_reachable_boss_and_its_verified_challenge():
    state, pending, first, second = replay((116801, 127601), 33001)
    graph = state['move_target']['map']
    graph['survey']['end'] = None
    assert transfer.boss_area_landing(state, pending, first, second)['boundary'] == 'clipped_end_scenery'
    # A moving Boss can hide the end texture on the frame used to move.
    graph['survey']['columns'] = []
    assert transfer.boss_area_landing(state, pending, first, second)['boundary'] == 'reachable_boss_challenge'
    graph['survey']['end'] = 0
    assert transfer.boss_area_landing(state, pending, first, second) is None
    graph['survey']['end'] = None
    state['move_target']['encounter']['scene'] = 'team'
    assert transfer.boss_area_landing(state, pending, first, second) is None
    state['move_target']['encounter']['scene'] = 'boss_challenge'
    graph['nodes'].append(dict(id=2, box=[888, 180, 150, 141], kind='normal', active=True))
    graph['edges'].append([0, 2])
    graph['rails']['pairs'].append(dict(source=0, target=2, state='connected', evidence='bright_ribbon'))
    assert transfer.boss_area_landing(state, pending, first, second) is None


def test_changed_actor_notice_or_reward_source_is_not_an_attested_pair():
    state, pending, *_ = replay((116801, 127601), 33001)
    assert transfer.boss_joined_units(state, pending) == [116801, 127601]
    state['move_target']['encounter']['frame'] = frame('neighbour')
    assert transfer.boss_joined_units(state, pending) is None
    state['move_target']['encounter']['frame'] = frame(2)
    state['last_after']['added_unit_ids'] = [104001, 127601]
    assert transfer.boss_joined_units(state, pending) is None


def test_accounted_boss_recruits_can_return_to_playable_map_with_covered_gate():
    state, pending, first, second = replay((180801, 105701), 35003)
    for view in (first, second):
        view['map']['survey']['start'] = None
    receipt = transfer.boss_area_landing(state, pending, first, second)
    assert receipt['from_region'] == 3 and receipt['map_anchor']['region'] == receipt['to_region'] == 4
    second['map']['edges'] = []
    assert transfer.boss_area_landing(state, pending, first, second) is None


def test_duplicate_recruit_and_partial_relic_bag_use_the_original_counts():
    units = [117501, 131801]
    state, pending, first, second = replay(units, 33001)
    original = state['move_target']
    original['source_known_unit_ids'] = [units[0]]
    original['map'].update(unit_count=25, relic_count=8, gold=420)
    state.pop('owned_relic_ids')
    state['known_relic_ids'] = [33001]
    for page in (first, second):
        for fields in (page, page['map']):
            fields.update(unit_count=26, relic_count=9)
    assert transfer.boss_area_landing(state, pending, first, second)['relic_id'] == 33001
    original['source_known_unit_ids'] = []
    assert transfer.boss_area_landing(state, pending, first, second) is None
    original['source_known_unit_ids'] = [units[0]]
    state['known_relic_ids'] = [999]
    assert transfer.boss_area_landing(state, pending, first, second) is None
    state.update(known_relic_ids=[33001], owned_relic_ids=[40005])
    assert transfer.boss_area_landing(state, pending, first, second) is None


def test_joined_owner_reconciles_same_account_entire_roster_and_crossed_area():
    from pcr_maa.labyrinth.screen_joined_resume import joined_map_receipt

    units = (117501, 131801)
    state, pending, first, second = replay(units, 33001)
    store = SimpleNamespace(binding=dict(account_id='same', device='mumu', server='cn'), run_id=state['run_id'])
    roster = list(range(100001, 100011)) + list(units)
    state.update(owned_unit_ids=roster, entry_tickets=43, gold=4400)
    second['owned_unit_ids'] = roster[:]
    home = dict(scene='labyrinth_home', handler='entry', run_active=True, ticket_count=42, frame=frame(20))
    def read(ident, observed):
        return joined_map_receipt(state, pending, observed, store, ident, home, previous_map=first)

    receipt = read(store.binding, second)
    assert receipt['unit_ids'] == list(units) and receipt['owned_unit_ids'] == roster
    assert receipt['landing']['map_reads'] == [14, 15] and receipt['home_frame'] == home['frame']
    assert read(dict(store.binding, account_id='other'), second) is None
    assert read(store.binding, map_page(3, 16)) is None
    assert read(store.binding, dict(second, owned_unit_ids=[*roster[:-1], 120101])) is None
    home.update(ticket_count=41)
    assert read(store.binding, second) is None


def test_run_screen_batch_settles_both_boss_recruits_at_the_next_start(tmp_path, monkeypatch):
    from pcr_maa.labyrinth import screen_encounters
    from pcr_maa.labyrinth.batch import BatchStopped
    from pcr_maa.labyrinth.config import Goal, Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort, _handler
    from pcr_maa.labyrinth.screen_run import run_screen_batch
    from pcr_maa.labyrinth.screen_run_store import ScreenRunStore

    units = [117501, 131801]
    old_roster = list(range(100001, 100011))
    settings = Settings((Goal(5, 1),), difficulty=3)
    binding = dict(account_id=123, device='offline', server='cn')
    store = ScreenRunStore(tmp_path, binding, settings.payload())
    initial = before_boss_rewards()
    store.update(dict(initial, run_id=store.run_id, owned_unit_ids=old_roster,
                      owned_relic_ids=[40005], region=3, gold=4400, entry_tickets=43))
    steps = list(reward_sequence(units, 33001))
    # Only the screen observations and physical input are replaced. The GUI
    # owner reconciles each action and persists its intent and result normally.
    class Replay:
        _prepare = staticmethod(_handler)
        reconcile = ScreenGamePort.reconcile

        def __init__(self):
            self.sent = []
            self.map_reads = []

        def set_progress(self, saved):
            self.progress = saved

        def observe(self):
            n = len(self.sent)
            if n == len(steps):
                number = 14 + len(self.map_reads)
                self.map_reads.append(number)
                assert number <= 15, 'owner did not settle after both next-area reads'
                return map_page(4, number)
            if self.progress.get('pending_action'):
                seen = deepcopy(steps[n-1][2])
            else:
                seen = deepcopy(steps[n][1])
            if seen['handler'] == 'encounters':
                return screen_encounters.observe(self, seen)
            return seen

        def choose_action(self, seen, progress, decision):
            expected, before, _ = steps[len(self.sent)]
            assert seen['frame'] == before['frame']
            return expected

        def dispatch(self, action, before):
            assert store.pending['action'] == action and store.pending['before'] == before
            self.sent.append(action['type'])

    monkeypatch.setattr(screen_encounters, '_observe_page', lambda port, parsed: parsed)
    replay_port = Replay()
    def checkpoint():
        if store.state.get('joined_receipt'):
            raise BatchStopped('inspected_fourth_area')

    with pytest.raises(BatchStopped, match='inspected_fourth_area'):
        run_screen_batch(replay_port, None, store, settings, account_id=123, current_binding=binding,
                         checkpoint=checkpoint, sleep=lambda _: None)
    saved = ScreenRunStore(tmp_path, binding, settings.payload())
    assert saved.completed == {'5': 0} and not saved.finished and saved.pending is None
    state = saved.state
    assert 'move_target' not in state and state['map_anchor']['region'] == 4
    receipt = state['joined_receipt']
    history = json.loads((tmp_path / 'current.json').read_text(encoding='utf-8'))['joined_receipts']
    assert set(history) == {receipt['operation_id']}
    assert history[receipt['operation_id']]['original']['action'] == steps[-1][0]
    assert history[receipt['operation_id']]['evidence'] == receipt
    assert receipt['unit_ids'] == units and receipt['owned_unit_ids'] == [*old_roster, *units]
    assert receipt['landing']['map_reads'] == replay_port.map_reads == [14, 15]
    assert receipt['landing']['win_frame'] == frame(4) and receipt['landing']['relic_id'] == 33001
    assert state['owned_relic_ids'] == [40005, 33001]
    assert replay_port.sent == [s[0]['type'] for s in steps]


@pytest.mark.parametrize('change', [
    lambda s, p, a, b: s.update(last_boss_victory=False),
    lambda s, p, a, b: s.update(final_boss_victory=True),
    lambda s, p, a, b: s.update(actual_guild_id=3),
    lambda s, p, a, b: s.update(challenge_region=5),
    lambda s, p, a, b: s['move_target']['encounter'].update(kind='event'),
    lambda s, p, a, b: s['move_target']['map']['rails']['pairs'][0].update(evidence='missing'),
    lambda s, p, a, b: s['move_target']['boss_awards'].pop('relic_close'),
    lambda s, p, a, b: s['move_target']['boss_awards']['picks'][0].update(unit_id=108401),
    lambda s, p, a, b: s['last_after'].update(added_unit_ids=[116801]),
    lambda s, p, a, b: p['before'].update(awaiting_join_ids=[106801]),
    lambda s, p, a, b: s.update(owned_relic_ids=[40005, 29001]),
    lambda s, p, a, b: a.update(map_read_id=b['map_read_id']),
    lambda s, p, a, b: b['map']['survey'].update(start=1),
    lambda s, p, a, b: b.update(region=5),
    lambda s, p, a, b: b['map'].update(actor_template='other'),
    lambda s, p, a, b: b.update(gold=4400),
    lambda s, p, a, b: s['move_target']['map'].update(unit_count=9),
])
def test_wrong_battle_cards_or_next_map_cannot_confirm_join(change):
    args = replay((116801, 127601), 33001)
    change(*args)
    before = deepcopy(args)
    assert transfer.boss_area_landing(*args) is None
    assert args == before
