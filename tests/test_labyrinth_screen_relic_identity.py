from copy import deepcopy
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.labyrinth import screen_account, screen_entry
from pcr_maa.labyrinth.batch import BatchStopped


def relic_selection():
    relics = [(21001, '流烈耳饰'), (12004, '破守帽退散'), (24004, '炎王巨剑')]
    offers = [dict(type='select_relic', choice_num=slot, relic_id=rid, name=name, remaining=1)
              for slot, (rid, name) in enumerate(relics, 1)]
    close = dict(offers[0], type='close_relic')
    choices = [dict(choice_num=a['choice_num'], relic_id=a['relic_id'], count=1) for a in offers]
    before = dict(scene='relic_choice', handler='encounters', candidate_actions=offers, choices=choices,
                  remaining=1, frame='a' * 64)
    obtained = dict(scene='relic_obtained', handler='encounters', relic_id=21001, quantity=1, remaining=1,
                    added_relic_ids=[21001], candidate_actions=[close], frame='b' * 64)
    origin = dict(region=1, total_areas=5, current=2, relic_count=1, unit_count=10, gold=4580,
                  actor_template='labyrista', frame_sha256='c' * 64, edges=[[2, 5]],
                  survey=dict(frame_sha256='c' * 64, map_layout_version='202611131613',
                              expected_columns=6, end=None, columns=[[2], [5]]),
                  rails=dict(frame_sha256='c' * 64, pairs=[dict(source=2, target=5, evidence='bright_ribbon',
                                                                state='connected')]), nodes=[
                      dict(id=2, kind=None, box=[565, 87, 149, 166]),
                      dict(id=5, kind='relic', box=[915, 257, 150, 174], block_id=10004, active=True)])
    move = dict(kind='relic', target=5, map=origin, encounter=dict(kind='relic', scene='relic_choice', frame='d' * 64))
    state = dict(run_id='1' * 32, target_guild_id=5, actual_guild_id=5, difficulty=3, actual_difficulty=3, entry_tickets=43,
                 region=1, total_areas=5, gold=4580, opening_active=False, owned_relic_ids=[40005, 21001],
                 owned_unit_ids=[101101, 109101, 117101, 106801, 130101, 181001, 101701, 109401, 133201, 131701],
                 move_target=move, last_action=deepcopy(offers[0]), last_before=before, last_after=obtained)
    return state, dict(id='2' * 32, action=deepcopy(close), before=deepcopy(obtained))


@pytest.mark.parametrize('terminal', [True, False], ids=['terminal', 'ordinary'])
def test_resume_confirmed_last_relic_from_active_home(monkeypatch, terminal):
    state, pending = relic_selection()
    if not terminal:
        state['move_target']['map']['survey'].pop('map_layout_version')
    home = dict(scene='labyrinth_home', handler='entry', run_active=True, ticket_count=42, tickets=42, frame='e' * 64)
    pages = iter([home, dict(scene='map', handler='map', region=2 if terminal else 1)])
    original = deepcopy((state, pending))
    clicks = []
    port = SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False, set_progress=lambda value: None,
                           observe=lambda: next(pages))
    monkeypatch.setattr(screen_entry, 'dispatch', lambda port, action, before: clicks.append(action['type']))
    assert screen_account.restore_after_identity(port, state, pending) == {'relic_home': home}
    assert clicks == ['continue_labyrinth'] and (state, pending) == original


@pytest.mark.parametrize('fault', ['idle', 'wrong_tickets', 'different_pick', 'external_run', 'other_guild',
                                   'wrong_acquisition'])
def test_other_relic_or_unverified_home_stops_before_continuing(monkeypatch, fault):
    state, pending = relic_selection()
    home = dict(scene='labyrinth_home', handler='entry', run_active=True, ticket_count=42, tickets=42, frame='e' * 64)
    if fault == 'idle':
        home['run_active'] = False
    elif fault == 'wrong_tickets':
        home['ticket_count'] = home['tickets'] = 41
    elif fault == 'different_pick':
        state['last_action'] = deepcopy(state['last_before']['candidate_actions'][1])
    elif fault == 'external_run':
        state['external_run'] = True
    elif fault == 'other_guild':
        state['opening_grant_receipt'] = dict(guild_id=3, home_tickets=42)
    else:
        state['last_after']['quantity'] = 2
    port = SimpleNamespace(tasker=SimpleNamespace(), stop=lambda: False, set_progress=lambda value: None,
                           observe=lambda: deepcopy(home))
    monkeypatch.setattr(screen_entry, 'dispatch', lambda *_: pytest.fail('unverified run was continued'))
    with pytest.raises(BatchStopped):
        screen_account.restore_after_identity(port, state, pending)


@pytest.mark.private_replay
def test_r112_region_two_map_pauses_at_active_42_ticket_home():
    from pcr_maa import native
    from pcr_maa.labyrinth.scene import Scene
    from pcr_maa.replay import SavedImages

    location = os.environ.get('PCR_LABYRINTH_ACCOUNT_RECOVERY_FRAMES')
    names = ('guild5-r112-region2-pause-before.png', 'guild5-r112-region2-pause.png')
    if not location or not all((Path(location) / name).is_file() for name in names):
        pytest.skip('R112 private before and after map pause frames are unavailable')
    images = SavedImages([[native.read_image(Path(location) / name)] for name in names])
    resource = native.load_resource(cpu_only=True)
    tasker = native.bind(resource, images)
    tasker._resource_holder = resource
    port = SimpleNamespace(tasker=tasker, stop=lambda: False, progress={})
    try:
        screen_account._install(tasker)
        assert screen_account._page(port) == 'map'
        assert screen_account._leave_opening_or_map(port, 'map') == 'labyrinth_home'
        (x, y), = images.clicks
        assert 5 <= x < 78 and 12 <= y < 72 and not images.swipes
        screen_entry.prepare(port)
        home = screen_entry.observe(port, Scene('home', {}, {}))
        assert home['run_active'] is True and home['ticket_count'] == 42
    finally:
        stopped = native.stop_tasker(tasker)
        assert stopped['idle'] and stopped['stop_completed']
