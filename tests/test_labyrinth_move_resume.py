"""Re-read a selectable map fork after its preview was interrupted; keep confirmed moves pending."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_account, screen_entry, screen_map
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.screen_run import run_screen_batch
from pcr_maa.labyrinth.screen_run_store import ScreenRunStore
from test_labyrinth_guild_browse_recovery import BINDING, UID
from test_labyrinth_paid_departure_resume import PaidReplay, paid_checkpoint


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / '.runtime/clan-nov28/lab-screen-run/move-resume-r29'
ORIGINAL_ID = '4' * 32
BEFORE_FRAME = 'fdba348fadf286ce03b7e3c7b979004391e9634ff6165f07586a923f03d7b072'


def fork(frame, *, read_id=1, offset=0, current=0):
    boxes = [[215, 262, 149, 166], [564, 158, 150, 187], [564, 358, 150, 187],
             [914, 88, 149, 161], [915, 254, 149, 179], [914, 438, 149, 161]]
    kinds = [None, 'normal', 'normal', 'event', 'link', 'event']
    choices = [1, 2] if current == 0 else [3, 4]
    nodes = [dict(id=i + offset, box=box, kind=kinds[i], block_id=10001 + i, active=i in choices)
             for i, box in enumerate(boxes)]
    edges = [[current + offset, i + offset] for i in choices]
    pairs = [dict(source=a, target=b, state='connected', evidence='bright_ribbon') for a, b in edges]
    graph = dict(current=current + offset, region=1, block_id=10001 + current, nodes=nodes, edges=edges,
                 unit_count=3, relic_count=1,
                 frame_sha256=frame, rails=dict(frame_sha256=frame, pairs=pairs), complete=False, total_areas=5)
    return dict(scene='map', handler='map', frame=frame, map_read_id=read_id, region=1, block_id=10001 + current,
                choices=[i + offset for i in choices], unit_count=3, relic_count=1, total_areas=5, map=graph,
                position={k: graph[k] for k in ('region', 'current', 'nodes', 'edges')})


def original():
    row = paid_checkpoint()
    previous = row['pending']
    departure = dict(operation_id=previous['id'], guild_id=3, entry_tickets=43, home_tickets=42, ticket_price=1,
                     quote_frame=previous['before']['frame'], home_frame='7' * 64, opening_frame='8' * 64)
    prior = fork(BEFORE_FRAME)
    # The stored R29 predates the per-observation native task number.
    del prior['map_read_id']
    anchor = dict(region=1, current=0, nodes=[{k: n[k] for k in ('id', 'kind', 'box')} for n in prior['map']['nodes']])
    row.update(revision=29, pending=dict(id=ORIGINAL_ID, action=dict(type='move', target=1, kind='normal'), before=prior),
               paid_departures={previous['id']: dict(original=previous, evidence=departure)})
    row['state'].update(actual_guild_id=3, departure_receipt=departure, map_anchor=anchor, region=1, block_id=10001,
                        position=prior['position'], last_action={'type': 'opening_joined_close'}, last_after=prior,
                        opening_active=False)
    return row


def home(*, tickets=42, active=True):
    return dict(scene='labyrinth_home', handler='entry', frame='5' * 64,
                tickets=tickets, ticket_count=tickets, run_active=active)


def proof(row, first, second, *, on_home=None, current_binding=None):
    from pcr_maa.labyrinth.screen_move_resume import move_source_receipt
    return move_source_receipt(row['state'], row['pending'], on_home if on_home is not None else home(), first, second,
                               saved_binding=row['binding'], current_binding=current_binding or BINDING)


def test_recovery_registers_source_despite_renumbered_node_ids():
    row = original()
    first, second = fork('a' * 64, read_id=23, offset=10), fork('b' * 64, read_id=24, offset=20)
    assert proof(row, first, second)


def test_centered_two_branch_start_tracks_the_upper_destination_even_when_local_ids_swap():
    row = original()
    source = row['pending']['before']['map']
    source.update(survey=dict(start=0, frame_sha256=BEFORE_FRAME), actor_template='saren')
    views = [fork('a' * 64, read_id=71), fork('b' * 64, read_id=72)]
    for view in views:
        graph = view['map']
        graph['nodes'] = graph['nodes'][:3]
        for node in graph['nodes']:
            node['box'][0] += 350
        graph.update(survey=dict(start=0, frame_sha256=view['frame']), actor_template='saren')
    later = views[1]['map']
    for node in later['nodes'][1:]:
        node['id'] = 3 - node['id']
    for edge in later['edges']:
        edge[1] = 3 - edge[1]
    for pair in later['rails']['pairs']:
        pair['target'] = 3 - pair['target']
    views[1]['choices'] = [2, 1]
    receipt = proof(row, *views)
    assert [read['target'] for read in receipt['readings']] == [1, 2]
    assert all(read['registration'] == 'start_pillars_actor_fork' for read in receipt['readings'])
    later['nodes'][1]['box'][1] += 10
    assert proof(row, *views) is None


@pytest.mark.parametrize(('uid', 'tickets', 'active', 'expected'), [
    (UID, 42, True, ['open_labyrinth', 'continue_labyrinth']),
    (UID, 41, True, ['open_labyrinth']), (UID, 42, False, ['open_labyrinth']), (UID + 1, 42, True, [])])
def test_profile_and_active_ticket_readback_precede_resume_click(tmp_path, monkeypatch, uid, tickets, active, expected):
    row = original()
    path = tmp_path / 'current.json'
    path.write_text(json.dumps(row), encoding='utf-8')
    game = PaidReplay(monkeypatch, fork('a' * 64), uid=uid, tickets=tickets, active=active)
    observed = screen_account.read_account_id(game)

    def recover():
        store = ScreenRunStore(tmp_path, dict(BINDING, account_id=observed), row['settings'])
        return screen_account.restore_after_identity(game, store.state, store.pending)

    if len(expected) == 2:
        assert recover() == dict(restored_move_home=game.home)
    else:
        with pytest.raises(BatchStopped):
            recover()
    assert game.inputs == expected and game.profile_reads == 1
    assert json.loads(path.read_text(encoding='utf-8')) == row


@pytest.mark.parametrize('defect', ['same_native_read', 'different_account', 'different_device', 'inactive',
                                    'changed_ticket_count', 'another_region', 'different_fork', 'other_tile',
                                    'ambiguous_geometry', 'confirmed_move', 'paid_departure'])
def test_selectable_source_evidence_cannot_resolve_a_different_operation_or_position(defect):
    row = original()
    first, second = fork('a' * 64, read_id=23), fork('b' * 64, read_id=24)
    on_home = home()
    binding = dict(BINDING)
    if defect == 'same_native_read':
        second['map_read_id'] = first['map_read_id']
    elif defect == 'different_account':
        binding['account_id'] += 1
    elif defect == 'different_device':
        binding['device'] = 'other-replay-display'
    elif defect == 'inactive':
        on_home['run_active'] = False
    elif defect == 'changed_ticket_count':
        on_home.update(ticket_count=41, tickets=41)
    elif defect == 'another_region':
        second['map']['region'] = second['region'] = 2
    elif defect == 'different_fork':
        second['choices'] = [1]
        second['map']['nodes'][2]['active'] = False
        second['map']['edges'] = [[0, 1]]
        second['map']['rails']['pairs'] = second['map']['rails']['pairs'][:1]
    elif defect == 'other_tile':
        second = fork('b' * 64, read_id=24, current=1)
    elif defect == 'ambiguous_geometry':
        second['map']['nodes'] = second['map']['nodes'][:2]
    else:
        row['pending']['action']['type'] = 'confirm_move' if defect == 'confirmed_move' else 'confirm_departure'
    assert not proof(row, first, second, on_home=on_home, current_binding=binding)


class MapReplay:
    def __init__(self, frames, *, stop_on_plan=True):
        self.frames = frames
        self.reads = self.plans = 0
        self.clicks = []
        self.stop_on_plan = stop_on_plan

    def set_progress(self, progress):
        self.progress = progress

    def observe(self):
        idx = min(self.reads, len(self.frames) - 1)
        self.reads += 1
        return deepcopy(self.frames[idx])

    def reconcile(self, action, before, after):
        return screen_map.reconcile(action, before, after)

    def choose_action(self, observed, progress, decision):
        self.plans += 1
        if self.stop_on_plan:
            raise BatchStopped('inspected_next_plan')
        return dict(type='move', target=observed['choices'][-1], kind='normal')

    def dispatch(self, action, before):
        self.clicks.append((action, before))
        raise BatchStopped('inspected_fresh_intent')


def batch(tmp_path, row, frames, *, stop_on_plan=True, active_home=None):
    path = tmp_path / 'current.json'
    path.write_text(json.dumps(row), encoding='utf-8')
    store = ScreenRunStore(tmp_path, row['binding'], row['settings'])
    game = MapReplay(frames, stop_on_plan=stop_on_plan)
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    with pytest.raises(BatchStopped) as stopped:
        run_screen_batch(game, None, store, Settings.parse(row['settings']), account_id=BINDING['account_id'],
                         checkpoint=lambda: None, clock=lambda: now[0], sleep=sleep,
                         restored_move_home=home() if active_home is None else active_home, current_binding=BINDING)
    return json.loads(path.read_text(encoding='utf-8')), game, str(stopped.value)


def assert_returned_to_source(tmp_path, row, views, active_home=None):
    saved, game, reason = batch(tmp_path, row, views, stop_on_plan=False, active_home=active_home)
    assert reason == 'inspected_fresh_intent'
    recovery = saved['move_source_recoveries'][row['pending']['id']]
    assert recovery['original'] == row['pending']
    assert recovery['evidence'] == saved['state']['move_source_receipt']
    receipt = recovery['evidence']
    assert receipt['resolution'] == 'move_source_reobserved' and receipt['home_tickets'] == 42
    if active_home is not None:
        assert receipt['home_frame'] == active_home['frame']
    assert receipt['operation_id'] == row['pending']['id'] and receipt['original_branches'] == [1, 2]
    assert [read['map_read_id'] for read in receipt['readings']] == [views[0]['map_read_id'], views[-1]['map_read_id']]
    assert saved['paid_departures'] == row['paid_departures'] and saved['completed'] == {'3': 0}
    assert saved['state']['last_action'] == row['state']['last_action']
    assert saved['state']['block_id'] == 10001 and len(game.clicks) == 1
    assert saved['pending']['id'] != row['pending']['id'] and saved['pending']['action']['type'] == 'move'
    assert saved['pending']['action']['target'] == game.clicks[0][1]['choices'][-1]


def test_confirmed_source_is_settled_and_replanning_gets_a_new_intent(tmp_path):
    first, second = fork('a' * 64, read_id=31), fork('b' * 64, read_id=32)
    assert_returned_to_source(tmp_path, original(), [first, first, second, second])


def test_registered_landing_uses_normal_settlement(tmp_path):
    row = original()
    landed = fork('c' * 64, read_id=41, current=1)
    saved, game, reason = batch(tmp_path, row, [landed])
    assert reason == 'inspected_next_plan' and game.plans == 1 and not game.clicks
    assert saved['pending'] is None and saved['state']['last_action'] == row['pending']['action']
    assert saved['state']['block_id'] == 10002 and not saved.get('move_source_recoveries')


def test_recovered_fork_can_move_without_reading_the_players_relic_bag(tmp_path):
    row = original()
    first, second = fork('a' * 64, read_id=31), fork('b' * 64, read_id=32)
    for view in (row['pending']['before'], first, second):
        view.pop('relic_count')
        view['map'].pop('relic_count')
    saved, game, reason = batch(tmp_path, row, [first, first, second, second], stop_on_plan=False)
    assert ORIGINAL_ID in saved['move_source_recoveries'] and saved['pending']['id'] != ORIGINAL_ID
    assert saved['pending']['action']['type'] == 'move' and len(game.clicks) == 1
    assert reason == 'inspected_fresh_intent'
    assert 'owned_relic_ids' not in saved['state']


@pytest.mark.private_replay
def test_r29_independent_saved_map_frames_with_the_original_fork(monkeypatch, tmp_path):
    from pcr_maa import native
    from pcr_maa.labyrinth import screen_inventory_gold
    from pcr_maa.replay import SavedImages

    manifest_path = EVIDENCE / 'sources.json'
    if not manifest_path.is_file():
        pytest.skip('November 28 R29 checkpoint and original independently captured source-map frames unavailable')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    checkpoint_path = EVIDENCE / 'redacted-checkpoint.json'
    assert sha256(checkpoint_path.read_bytes()).hexdigest() == manifest['redacted_checkpoint_sha256']
    row = json.loads(checkpoint_path.read_text(encoding='utf-8'))
    assert row['revision'] == 29 and row['pending']['before']['frame'] == BEFORE_FRAME
    files = [manifest['frames'][key] for key in ('active42', 'cancelled', 'cancelled_stable')]
    assert files[1]['raw_sha256'] != files[2]['raw_sha256']
    images = []
    for evidence in files:
        path = ROOT / evidence['file']
        assert sha256(path.read_bytes()).hexdigest() == evidence['png_sha256']
        image = native.read_image(path)
        assert sha256(image.tobytes()).hexdigest() == evidence['raw_sha256']
        images.append(image)
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(ROOT / 'assets/resource', cpu_only=True)
    screen_inventory_gold.install(resource)
    controller = SavedImages([[image] for image in images])
    tasker = native.bind(resource, controller)
    frames = []
    try:
        port = SimpleNamespace(tasker=tasker, progress=row['state'], stop=lambda: False)
        screen_entry.prepare(port)
        active = screen_entry.observe(port, SimpleNamespace(kind='home'))
        assert active['ticket_count'] == 42 and active['run_active'] is True and active['frame'] == files[0]['raw_sha256']
        active['handler'] = 'entry'
        for index, source in enumerate(files[1:], start=1):
            controller.stage = index
            frame = screen_map.observe(port, SimpleNamespace(kind='map'))
            assert frame['block_id'] == 10001 and len(frame['choices']) == 2
            frames.append(dict(frame, frame=source['raw_sha256'], handler='map'))
        assert frames[0]['map_read_id'] != frames[1]['map_read_id'] and not controller.clicks and not controller.swipes
    finally:
        native.wait_job(tasker.post_stop(), seconds=10)
    assert_returned_to_source(tmp_path, row, [frames[0], frames[0], frames[1], frames[1]], active_home=active)


@pytest.mark.private_replay
def test_r29_real_reentered_centered_start_settles_without_game_input(tmp_path, monkeypatch, record_property):
    from pcr_maa import native
    from pcr_maa.labyrinth import screen_inventory_gold
    from pcr_maa.replay import SavedImages

    path = EVIDENCE / 'reentry-sources.json'
    if not path.is_file():
        pytest.skip('November 28 R29 actual post-restart maps are unavailable')
    evidence = json.loads(path.read_text(encoding='utf-8'))
    baseline = json.loads((EVIDENCE / 'sources.json').read_text(encoding='utf-8'))
    portable = EVIDENCE / 'redacted-checkpoint.json'
    assert sha256(portable.read_bytes()).hexdigest() == baseline['redacted_checkpoint_sha256']
    row = json.loads(portable.read_text(encoding='utf-8'))
    active = evidence['home']
    assert active['run_active'] is True and active['ticket_count'] == 42
    captures = evidence['capture_frames']
    assert len(captures) == 2 and captures[0]['raw_sha256'] != captures[1]['raw_sha256']
    images = []
    for capture in captures:
        archived = EVIDENCE / 'captures' / Path(capture['file']).name
        candidates = [archived] if archived.is_file() else list(ROOT.glob(capture['file']))
        path, = [p for p in candidates if sha256(p.read_bytes()).hexdigest() == capture['png_sha256']]
        image = native.read_image(path)
        assert sha256(image.tobytes()).hexdigest() == capture['raw_sha256']
        images.append(image)
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(ROOT / 'assets/resource', cpu_only=True)
    screen_inventory_gold.install(resource)
    controller = SavedImages([[img] for img in images])
    tasker = native.bind(resource, controller)
    frames = []
    try:
        port = SimpleNamespace(tasker=tasker, progress=row['state'], stop=lambda: False)
        for index, source in enumerate(captures):
            controller.stage = index
            seen = screen_map.observe(port, SimpleNamespace(kind='map'))
            assert seen and seen['map']['frame_sha256'] == source['raw_sha256']
            frames.append(dict(seen, frame=source['raw_sha256'], handler='map'))
        assert not controller.clicks and not controller.swipes
    finally:
        native.wait_job(tasker.post_stop(), seconds=10)

    # Keep native task numbers, observed nodes, illuminated edges and HUD counts for each real capture.
    (EVIDENCE / 'reentered-graphs.json').write_text(json.dumps(frames, ensure_ascii=False, indent=2) + '\n',
                                                   encoding='utf-8')
    first, second = frames
    assert first['map_read_id'] != second['map_read_id']
    assert all(len(v['map']['nodes']) == 3 and len(v['choices']) == 2 for v in frames)
    assert all((v['gold'], v['unit_count'], v['relic_count']) == (2000, 3, 1) for v in frames)
    assert len(row['pending']['before']['map']['nodes']) == 6
    receipt = proof(row, first, second, on_home=active)
    assert receipt, 'two genuine re-entry frames must recover the paid game at its starting fork'
    for view, reading in zip(frames, receipt['readings'], strict=True):
        graph = view['map']
        by_id = {n['id']: n for n in graph['nodes']}
        top, bottom = sorted(view['choices'], key=lambda i: by_id[i]['box'][1])
        assert graph['survey']['start'] == graph['current'] and reading['target'] == top
        assert set(reading['branches']) == {top, bottom}
    record_property('replay_map_read_ids', ','.join(str(v['map_read_id']) for v in frames))
    saved, game, reason = batch(tmp_path, row, [first, first, second, second], active_home=active)
    assert reason == 'inspected_next_plan' and game.plans == 1 and game.clicks == []
    recovery = saved['move_source_recoveries'][row['pending']['id']]
    assert recovery == dict(original=row['pending'], evidence=receipt)
    assert saved['pending'] is None and saved['state']['last_action'] == row['state']['last_action']
    assert saved['paid_departures'] == row['paid_departures'] and saved['completed'] == row['completed']

    # Local node IDs may change. Challenge physical evidence independently of those IDs.
    for defect in ('without_start', 'wrong_actor', 'different_current', 'one_branch', 'disconnected_rail',
                   'displaced_target', 'ambiguous_target'):
        changed = deepcopy(second)
        graph = changed['map']
        by_id = {n['id']: n for n in graph['nodes']}
        top, bottom = sorted(changed['choices'], key=lambda i: by_id[i]['box'][1])
        if defect == 'without_start':
            graph['survey']['start'] = None
        elif defect == 'wrong_actor':
            graph['actor_template'] = 'pecorine'
        elif defect == 'different_current':
            graph['current'] = top
        elif defect == 'one_branch':
            changed['choices'] = [top]
            graph['edges'] = [[graph['current'], top]]
            by_id[bottom]['active'] = False
        elif defect == 'disconnected_rail':
            pair = next(p for p in graph['rails']['pairs'] if p['source'] == graph['current'] and p['target'] == top)
            pair['state'] = 'disconnected'
        elif defect == 'displaced_target':
            by_id[top]['box'][1] += 10
        else:
            by_id[bottom]['box'] = list(by_id[top]['box'])
        assert proof(row, first, changed, on_home=active) is None, defect
