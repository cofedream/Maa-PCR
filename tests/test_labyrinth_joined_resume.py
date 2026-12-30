"""Evidence required to settle the closed joined dialog after a normal battle."""
from copy import deepcopy
from contextlib import nullcontext
from hashlib import sha256
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_account, screen_encounters, screen_map
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.screen_run import run_screen_batch
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_move_resume import fork, original
from test_labyrinth_paid_departure_resume import PaidReplay


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / '.runtime/clan-nov28/lab-screen-run/joined-resume-r56'
STARTERS = [102501, 114501, 130801]
ADDED = 130901
JOIN_FRAME = 'cf2f78338c83b40adcca16a65d298de521d9faed3bb3064c84c15bc0dbff32d5'


def checkpoint():
    row = original()
    old = row['pending']['before']
    action = dict(type='close_joined', unit_ids=[ADDED])
    joined = dict(scene='joined', handler='encounters', frame=JOIN_FRAME,
                  added_unit_ids=[ADDED], candidate_actions=[action])
    offers = [135301, ADDED, 117001]
    choices = [dict(choice_num=i, unit_id=u) for i, u in enumerate(offers, start=1)]
    select = [dict(type='select_unit', **item) for item in choices]
    row.update(revision=56, pending=dict(id='5' * 32, action=action, before=joined))
    row['state'].update(
        last_action=select[1],
        last_before=dict(scene='unit_choice', handler='encounters', frame='6' * 64,
                         remaining=1, choices=choices, candidate_actions=select),
        last_after=dict(joined, frame='7' * 64, awaiting_join_ids=[]),
        owned_unit_ids=[*STARTERS, ADDED], known_unit_ids=STARTERS, owned_relic_ids=[40003],
        gold=2000, opening_selected=['1025', '1145', '1308'], battle_started=True, challenge_kind='normal_challenge',
        challenge_region=1, challenge_total_areas=5, move_target=dict(map=old['map'], target=1, kind='normal'))
    row['state']['move_target']['map'].update(gold=2000, unit_count=3, relic_count=1)
    return row


def arrival(actor=1):
    view = fork('a' * 64, read_id=71, current=actor)
    graph = view['map']
    graph.update(gold=2770, unit_count=4, relic_count=1, edges=[[actor, 3]])
    for n in graph['nodes']:
        n['active'] = n['id'] == 3
    graph['rails']['pairs'] = [dict(source=actor, target=3, evidence='bright_ribbon', state='connected')]
    view.update(gold=2770, unit_count=4, relic_count=1, choices=[3])
    return view


class JoinedReplay(PaidReplay):
    def reconcile(self, action, before, after):
        return screen_encounters.reconcile(action, before, after)

    def choose_action(self, seen, progress, decision):
        if (progress.get('resume_map_inventory') and
                ((progress.get('pending') or {}).get('action') or {}).get('type') == 'close_joined'):
            # This port can only read the map HUD. No inventory control was observed.
            return None
        self.next_plans.append(screen_map.choose(self, seen, progress, decision))
        raise BatchStopped('inspected_next_event')


def recover(tmp_path, row, game, *, read_only=True):
    path = tmp_path / 'current.json'
    path.write_text(json.dumps(row), encoding='utf-8')
    game.settings = Settings.parse(row['settings'])
    uid = screen_account.read_account_id(game)
    binding = dict(BINDING, account_id=uid)
    store = ScreenRunStore(tmp_path, binding, row['settings'])
    recovery = screen_account.restore_after_identity(game, store.state, store.pending)
    assert recovery['joined_home'] == game.home
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    return run_screen_batch(game, None, store, game.settings, account_id=uid, checkpoint=lambda: None,
                            clock=lambda: now[0], sleep=sleep, restored_joined_home=recovery['joined_home'],
                            current_binding=binding, reconcile_only=read_only)


def verify_settlement(path, row, game):
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved['pending'] is None and saved['completed'] == row['completed'] and not saved['finished']
    assert saved['paid_departures'] == row['paid_departures']
    record = saved['joined_receipts'][row['pending']['id']]
    assert record['original'] == row['pending']
    receipt = record['evidence']
    assert saved['state']['joined_receipt'] == receipt and receipt['unit_ids'] == [ADDED]
    assert receipt['owned_unit_ids'] == [*STARTERS, ADDED] and saved['state']['owned_unit_ids'] == [*STARTERS, ADDED]
    assert (receipt['gold_before'], receipt['gold_after']) == (2000, 2770)
    assert game.inputs == ['open_labyrinth', 'continue_labyrinth'] and game.profile_reads == 1
    return saved


def test_accounted_join_returns_reconcile_only_without_starting_another_battle(tmp_path, monkeypatch):
    row = checkpoint()
    game = JoinedReplay(monkeypatch, arrival())
    result = recover(tmp_path, row, game)
    assert result['outcome'] == 'screen_previous_step_settled' and not game.next_plans
    verify_settlement(tmp_path / 'current.json', row, game)


def test_normal_run_can_plan_the_reachable_event_after_settlement(tmp_path, monkeypatch):
    row = checkpoint()
    game = JoinedReplay(monkeypatch, arrival())
    with pytest.raises(BatchStopped, match='inspected_next_event'):
        recover(tmp_path, row, game, read_only=False)
    verify_settlement(tmp_path / 'current.json', row, game)
    assert len(game.next_plans) == 1 and game.next_plans[0]['kind'] == 'event'


def owner_with_replay(tmp_path, monkeypatch, row, game, configuration):
    from pcr_maa.labyrinth import screen_port
    from pcr_maa.labyrinth.decision_client import ScreenDecisionClient
    from pcr_maa.labyrinth.owned_runtime import OwnedRequest, OwnedRuntime, StopSignal
    from pcr_maa.labyrinth.screen_run import store_directory

    area = tmp_path / 'work'
    directory = store_directory(area, BINDING['server'], BINDING['device'])
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / 'current.json'
    if path.exists():
        assert json.loads(path.read_text(encoding='utf-8')) == row
    else:
        path.write_text(json.dumps(row), encoding='utf-8')
    request = OwnedRequest(Settings.parse(configuration), None, dict(serial=BINDING['device']), '', '',
                           keep_old_run=True, access_mode='screen')
    from legacy_screen_replay import Replay
    owner = Replay(request, StopSignal(io.StringIO()), lambda _: None, root=tmp_path)
    owner.replay_game = game
    owner.database = SimpleNamespace(directory=tmp_path)
    game.read_account_id = lambda: screen_account.read_account_id(game)
    game.restore_after_identity = lambda state, pending: screen_account.restore_after_identity(game, state, pending)

    def screen_for(tasker, settings, server, stop, *, timings):
        game.settings = settings
        return game

    monkeypatch.setattr(screen_port, 'ScreenGamePort', screen_for)
    monkeypatch.delenv('PCR_LABYRINTH_SCREEN_FRAMES', raising=False)
    monkeypatch.setattr(ScreenDecisionClient, 'for_repository', lambda *args, **kwargs: nullcontext(None))
    return owner, area, path


def test_gui_owner_reconciles_old_game_without_planning_when_new_configuration_targets_another_guild(tmp_path, monkeypatch):
    row = checkpoint()
    game = JoinedReplay(monkeypatch, arrival())
    new_config = dict(row['settings'], difficulty=3, goals=[dict(guild_id=5, clears=1, mode='attempts')])
    owner, area, path = owner_with_replay(tmp_path, monkeypatch, row, game, new_config)
    result = owner._run_screen(BINDING['server'], area)
    assert result['outcome'] == 'screen_previous_step_settled' and game.next_plans == []
    saved = verify_settlement(path, row, game)
    assert saved['settings'] == row['settings'] and saved['completed'] == {'3': 0}
    assert owner.request.settings.difficulty == 3 and owner.request.settings.goals[0].guild_id == 5


@pytest.mark.parametrize('case', [
    'other_uid', 'other_device', 'tickets_changed', 'idle_game', 'wrong_joined', 'wrong_offer',
    'other_tile', 'four_other_ids', 'unknown_roster', 'unreadable_count', 'original_count'])
def test_inconsistent_or_missing_join_readback_preserves_the_original_intent(tmp_path, monkeypatch, case):
    row = checkpoint()
    view = arrival()
    if case == 'wrong_joined':
        row['pending']['before']['added_unit_ids'] = [135301]
    elif case == 'wrong_offer':
        row['state']['last_action']['unit_id'] = 135301
    elif case == 'other_device':
        row['binding']['device'] = 'different-device'
    elif case == 'other_tile':
        view = arrival(actor=2)
    elif case == 'four_other_ids':
        view['owned_unit_ids'] = [*STARTERS, 135301]
    elif case == 'unknown_roster':
        for key in ('owned_unit_ids', 'known_unit_ids', 'opening_selected'):
            row['state'].pop(key)
    elif case == 'unreadable_count':
        del view['unit_count'], view['map']['unit_count']
    elif case == 'original_count':
        view['unit_count'] = view['map']['unit_count'] = 3
    game = JoinedReplay(monkeypatch, view, uid=UID + 1 if case == 'other_uid' else UID,
                        tickets=41 if case == 'tickets_changed' else 42, active=case != 'idle_game')
    expected = '^screen_inventory_incomplete$' if case == 'unknown_roster' else None
    with pytest.raises(BatchStopped, match=expected):
        recover(tmp_path, row, game)
    assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row
    assert not game.next_plans and not set(game.inputs).difference({'open_labyrinth', 'continue_labyrinth'})
    if case in ('other_uid', 'other_device', 'tickets_changed', 'idle_game'):
        assert 'continue_labyrinth' not in game.inputs


@pytest.mark.private_replay
def test_frozen_r56_and_two_actual_post_battle_maps_reconcile_once(tmp_path, monkeypatch, record_property):
    from pcr_maa import native
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.replay import SavedImages

    path = EVIDENCE / 'sources.json'
    if not path.is_file():
        pytest.skip('November 28 private R56 ledger and original post-battle screenshots unavailable')
    sources = json.loads(path.read_text(encoding='utf-8'))
    path = EVIDENCE / 'redacted-checkpoint.json'
    assert sha256(path.read_bytes()).hexdigest() == sources['redacted_checkpoint_sha256']
    row = json.loads(path.read_text(encoding='utf-8'))
    assert row['revision'] == 56 and row['pending']['before']['frame'] == JOIN_FRAME
    snapshots = sources['capture_frames']
    assert len(snapshots) == 2
    images = []
    for frame in snapshots:
        frame_path, = ROOT.glob(frame['file'])
        assert sha256(frame_path.read_bytes()).hexdigest() == frame['png_sha256']
        image = native.read_image(frame_path)
        assert sha256(image.tobytes()).hexdigest() == frame['raw_sha256']
        images.append(image)
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    tasker = native.bind(native.load_resource(ROOT / 'assets/resource', cpu_only=True),
                         controller := SavedImages([[img] for img in images]))
    try:
        port = ScreenGamePort(tasker, Settings.parse(row['settings']), 'cn-bilibili', lambda: False)
        port.set_progress(dict(row['state'], pending=row['pending'], pending_action=row['pending']['action']))
        views = []
        for index, capture in enumerate(snapshots):
            controller.stage = index
            seen = port.observe()
            assert seen['scene'] == 'map' and seen['frame'] == capture['raw_sha256']
            assert (seen['unit_count'], seen['relic_count'], seen['gold']) == (4, 1, 2770)
            views.append(seen)
        assert views[0]['map_read_id'] != views[1]['map_read_id']
        record_property('actual_map_read_ids', ','.join(str(v['map_read_id']) for v in views))
        assert not controller.clicks and not controller.swipes
    finally:
        native.wait_job(tasker.post_stop(), seconds=10)

    for index, seen in enumerate(views):
        trial = tmp_path / str(index)
        trial.mkdir()
        game = JoinedReplay(monkeypatch, seen)
        game.home = sources['home']
        result = recover(trial, row, game)
        assert result['outcome'] == 'screen_previous_step_settled' and not game.next_plans
        saved = verify_settlement(trial / 'current.json', row, game)
        next_event = screen_map.choose(game, seen, saved['state'], None)
        assert next_event['type'] == 'move' and next_event['kind'] == 'event'


R59_DIR = EVIDENCE.parent / 'joined-resume-r59'
GUILD_FIVE_START = [101101, 109101, 117101, 106801]
WAKANA = 130101


def map_view(graph, task_id):
    position = {k: graph[k] for k in ('region', 'current', 'edges', 'nodes')}
    choices = [end for start, end in graph['edges'] if start == graph['current']]
    hud = {k: graph[k] for k in ('region', 'unit_count', 'relic_count', 'gold', 'total_areas')}
    return dict(scene='map', handler='map', map=graph, frame=graph['frame_sha256'], choices=choices,
                position=position, map_read_id=task_id, **hud)


class JoinAfterFirstBattle(JoinedReplay):
    def __init__(self, monkeypatch, views, **kwargs):
        super().__init__(monkeypatch, views[0], **kwargs)
        self.views = views
        self.observed = []
        self.home['frame'] = '4' * 64

    def observe(self):
        if self.page != 'opening':
            return super().observe()
        index = min(len(self.observed), len(self.views) - 1)
        seen = deepcopy(self.views[index])
        self.observed.append(seen.get('map_read_id'))
        return seen


@pytest.fixture
def r59_journal_and_maps():
    if not (R59_DIR / 'sources.json').is_file():
        pytest.skip('November 28 guild-five first-battle journal and original five native map reads unavailable')
    source = json.loads((R59_DIR / 'sources.json').read_text(encoding='utf-8'))
    data = (R59_DIR / 'redacted-checkpoint.json').read_bytes()
    assert sha256(data).hexdigest() == source['redacted_checkpoint_sha256']
    row = json.loads(data)
    assert row['revision'] == 59 and row['pending']['action'] == {'type': 'close_joined', 'unit_ids': [WAKANA]}
    assert row['state']['opening_grant_receipt']['unit_ids'] == GUILD_FIVE_START
    assert row['state']['move_target']['target'] == 1 and 'move_source_receipt' not in row['state']
    maps = [map_view(raw['graph'], raw['task_id']) for raw in source['native_maps']]
    assert [v['map_read_id'] for v in maps] == [200002483, 200002532, 200002623, 200002714, 200002763]
    for view in maps:
        assert (view['gold'], view['unit_count'], view['relic_count'], view['choices']) == (2760, 5, 1, [2, 3, 4])
    assert source['home']['run_active'] is True and source['home']['ticket_count'] == 42
    return row, maps, source['home']


@pytest.mark.private_replay
def test_r59_owner_resumes_first_battle_to_revision_sixty_before_planning_a_new_move(
        tmp_path, monkeypatch, r59_journal_and_maps):
    row, maps, home = r59_journal_and_maps
    game = JoinAfterFirstBattle(monkeypatch, maps)
    game.home = home  # The same game's pre-battle read, replayed for the cold owner's navigation.
    owner, area, path = owner_with_replay(tmp_path, monkeypatch, row, game, row['settings'])

    def stop_at_verified_step():
        saved = json.loads(path.read_text(encoding='utf-8'))
        if saved['revision'] == 60:
            raise BatchStopped('inspected_first_battle_settlement')
        assert len(game.observed) <= 7, 'cold GUI owner never confirmed the selected ordinary tile'

    monkeypatch.setattr(owner, '_checkpoint', stop_at_verified_step)
    with pytest.raises(BatchStopped, match='inspected_first_battle_settlement'):
        owner._run_screen(BINDING['server'], area)
    saved = json.loads(path.read_text(encoding='utf-8'))
    original = row['pending']
    item = saved['joined_receipts'][original['id']]
    proof = item['evidence']
    assert item['original'] == original and saved['state']['joined_receipt'] == proof
    assert saved['pending'] is None and not saved['finished'] and saved['completed'] == {'5': 0}
    assert proof['landing']['method'] == 'encounter_column' and proof['original_target'] == 1
    assert proof['landing']['registration'] == 'one_encounter_horizontal_fork'
    first_read, second_read = proof['landing']['arrival_reads']
    assert first_read != second_read and first_read in game.observed[1:] and second_read == proof['map_read_id']
    assert proof['landing']['first_arrival_frame'] == next(v['frame'] for v in maps if v['map_read_id'] == first_read)
    assert proof['landing']['source_frame'] == row['state']['move_target']['map']['frame_sha256']
    assert proof['observed_current'] == 0 and proof['unit_ids'] == [WAKANA]
    assert proof['home_frame'] == game.home['frame'] and proof['gold_before'] == 2000 and proof['gold_after'] == 2760
    assert proof['owned_unit_ids'] == [*GUILD_FIVE_START, WAKANA] == saved['state']['owned_unit_ids']
    assert saved['state']['owned_relic_ids'] == row['state']['owned_relic_ids'] == [40005]
    assert saved['state']['opening_grant_receipt'] == row['state']['opening_grant_receipt']
    assert len(set(game.observed[1:])) >= 2 and not game.next_plans
    assert game.profile_reads == 1 and game.inputs == ['open_labyrinth', 'continue_labyrinth']
    checked = next(view for view in maps if view['map_read_id'] == proof['map_read_id'])
    choice = screen_map.choose(game, checked, saved['state'], None)
    assert choice['type'] == 'move' and choice['target'] in checked['choices']


@pytest.mark.private_replay
@pytest.mark.parametrize('case', ['original_target_is_lower', 'actor_on_lower', 'different_live_roster',
                                  'different_first_battle_roster', 'same_native_read', 'different_hud', 'wrong_uid'])
def test_r59_conflicting_landing_or_roster_keeps_the_exact_pending_battle_reward(
        tmp_path, monkeypatch, r59_journal_and_maps, case):
    row, maps, _ = r59_journal_and_maps
    if case == 'original_target_is_lower':
        row['state']['move_target']['target'] = 2
    elif case == 'different_first_battle_roster':
        row['state']['owned_unit_ids'][0] = 102501
    for i, seen in enumerate(maps):
        if case == 'actor_on_lower':
            seen['map']['current'] = seen['position']['current'] = 1
        elif case == 'different_live_roster':
            seen['owned_unit_ids'] = [102501, *GUILD_FIVE_START[1:], WAKANA]
        elif case == 'same_native_read':
            seen['map_read_id'] = maps[0]['map_read_id']
        elif case == 'different_hud':
            seen['gold'] = seen['map']['gold'] = 2760 + i
    game = JoinAfterFirstBattle(monkeypatch, maps, uid=UID + 1 if case == 'wrong_uid' else UID)
    with pytest.raises(BatchStopped):
        recover(tmp_path, row, game)
    assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row
    assert not game.next_plans
    assert game.inputs == ([] if case == 'wrong_uid' else ['open_labyrinth', 'continue_labyrinth'])


@pytest.mark.private_replay
@pytest.mark.parametrize('intermediate', ['unlocated_map', 'other_page'])
def test_r59_two_strong_maps_across_an_intermediate_read(tmp_path, monkeypatch, r59_journal_and_maps, intermediate):
    row, maps, home = r59_journal_and_maps
    # The first page acknowledges "continue". Only the second and fourth
    # observations have complete landing evidence for the pending close.
    missing = dict(scene='unknown', raw_scene='map', frame='c' * 64)
    intervening = missing if intermediate == 'unlocated_map' else dict(
        scene='shop', handler='shop', shop_state='shop', frame='d' * 64)
    game = JoinAfterFirstBattle(monkeypatch, [maps[0], maps[1], intervening, maps[3], missing])
    game.home = home
    if intermediate == 'unlocated_map':
        result = recover(tmp_path, row, game)
        assert result['outcome'] == 'screen_previous_step_settled'
        saved = json.loads((tmp_path / 'current.json').read_text(encoding='utf-8'))
        receipt = saved['state']['joined_receipt']
        assert receipt['landing']['arrival_reads'] == [maps[1]['map_read_id'], maps[3]['map_read_id']]
        assert saved['pending'] is None and saved['revision'] == 60
        assert game.observed == [maps[0]['map_read_id'], maps[1]['map_read_id'], None, maps[3]['map_read_id']]
    else:
        with pytest.raises(BatchStopped, match='screen_pending_readback_unknown'):
            recover(tmp_path, row, game)
        assert json.loads((tmp_path / 'current.json').read_text(encoding='utf-8')) == row
    assert game.inputs == ['open_labyrinth', 'continue_labyrinth'] and not game.next_plans
