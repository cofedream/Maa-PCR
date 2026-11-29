"""R230's selected shield must survive the profile round trip and an interrupted close."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from pcr_maa.labyrinth import screen_relic_choice, screen_relic_navigation_store as journal
from pcr_maa.labyrinth import screen_relic_reward_navigation as navigation
from pcr_maa.labyrinth.batch import BatchStopped
from test_labyrinth_screen_event_navigation import Screen


_R230 = (Path(__file__).resolve().parents[1] / '.runtime/clan-nov28/lab-onsite/audit'
         / 'guild5-select_relic-r230-private.json')
_PICK = dict(type='select_relic', choice_num=3, relic_id=21002, name='星泪辉盾', remaining=1)
_CLOSE = dict(_PICK, type='close_relic')


@pytest.fixture
def original(tmp_path):
    if not _R230.is_file():
        pytest.skip('private R230 selected-relic checkpoint unavailable')
    payload = _R230.read_bytes()
    row = json.loads(payload)
    assert row['pending']['action'] == _PICK and row['state']['owned_relic_ids'] == [40005, 21001, 21004, 24005]
    (tmp_path / 'current.json').write_bytes(payload)
    binding = row['binding']
    ctx = journal.relic_context(tmp_path, binding['server'], binding['device'])
    assert ctx is not None
    yield ctx
    assert (tmp_path / 'current.json').read_bytes() == payload


def award(read_id):
    # Two independent SDK jobs can read the same static pixels.
    return dict(scene='relic_obtained', handler='encounters', frame='e' * 64, result_frame='e' * 64,
                result_read_id=read_id, relic_id=21002, relic_name='星泪辉盾', quantity=1, remaining=1,
                inventory_added=True, added_relic_ids=[21002], candidate_actions=[dict(_CLOSE)])


def landing(context):
    state = context['state']
    move = state['move_target']
    graph = deepcopy(move['map'])
    graph.update(current=move['target'], frame_sha256='f' * 64, unit_count=18, region=3, gold=7160, relic_count=5)
    graph['survey']['frame_sha256'] = graph['frame_sha256']
    targets = [node['id'] for node in graph['nodes'] if node['kind'] == 'event' and node['box'][0] > 900][:1]
    graph['edges'] = [[graph['current'], target] for target in targets]
    graph['rails'] = dict(frame_sha256=graph['frame_sha256'], pairs=[
        dict(source=graph['current'], target=target, state='connected', evidence='bright_ribbon')
        for target in targets])
    for node in graph['nodes']:
        node['active'] = node['id'] in targets
    return dict(scene='map', handler='map', frame=graph['frame_sha256'], map_read_id=734, region=3,
                total_areas=5, unit_count=18, gold=7160, relic_count=5, choices=targets, map=graph)


def run(screen, directory, context, checkpoint=lambda: None):
    binding = context['binding']
    return navigation.prepare_relic_identity_navigation(screen, directory, binding['server'], binding['device'], checkpoint)


def forbid_dispatch(*_):
    pytest.fail('unexpected relic input')


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(navigation, 'monotonic', lambda: now[0])
    monkeypatch.setattr(navigation, 'sleep', lambda seconds: now.__setitem__(0, now[0] + seconds))


def test_pre_sign_then_close_only_once_and_read_landing(tmp_path, original, monkeypatch):
    first, second, target = award(731), award(732), landing(original)
    screen = Screen([first, second, target])
    clicks = []

    def dispatch(actual_screen, action, observed):
        record = journal.read_relic_close(tmp_path, original)
        assert record['status'] == 'prepared' and record['operation_id'] == original['pending']['id']
        assert record['first_read'] == first and record['award'] == second
        assert action == _CLOSE and observed == second and actual_screen is screen
        clicks.append(action)

    monkeypatch.setattr(screen_relic_choice, 'dispatch', dispatch)
    complete = run(screen, tmp_path, original)
    assert complete['status'] == 'closed' and complete['after'] == target
    assert run(screen, tmp_path, original) == complete
    assert screen.observations == [first, second, target] and clicks == [_CLOSE]
    assert screen.progress == {'previous': True}


def test_unknown_dispatch_and_restart_on_same_result_never_resend(tmp_path, original, monkeypatch, clock):
    screen = Screen([award(731), award(732)])
    clicks = []

    def interrupted(port, action, seen):
        assert journal.read_relic_close(tmp_path, original)['status'] == 'prepared'
        clicks.append(action)
        raise BatchStopped('input_outcome_unknown')

    monkeypatch.setattr(screen_relic_choice, 'dispatch', interrupted)
    with pytest.raises(BatchStopped, match='input_outcome_unknown'):
        run(screen, tmp_path, original)
    prepared = journal.read_relic_close(tmp_path, original)
    with pytest.raises(BatchStopped, match='screen_reward_close_pending'):
        run(screen, tmp_path, original)
    assert journal.read_relic_close(tmp_path, original) == prepared
    screen.pages = [landing(original)]
    assert run(screen, tmp_path, original)['status'] == 'closed'
    assert clicks == [_CLOSE] and screen.progress == {'previous': True}


@pytest.mark.parametrize('change', [
    {'relic_id': 12004}, {'relic_name': '破守帽退散'}, {'quantity': 2}, {'result_read_id': 731},
    {'scene': 'joined'}, {'added_relic_ids': []}, {'inventory_added': False}, {'result_frame': 'b' * 64},
])
def test_second_observation_must_confirm_the_same_selected_relic(tmp_path, original, monkeypatch, change):
    screen = Screen([award(731), dict(award(732), **change)])
    monkeypatch.setattr(screen_relic_choice, 'dispatch', forbid_dispatch)
    with pytest.raises(BatchStopped):
        run(screen, tmp_path, original)
    assert journal.read_relic_close(tmp_path, original) is None and screen.progress == {'previous': True}


@pytest.mark.parametrize('field,value', [('relic_count', 4), ('gold', 7159), ('region', 2), ('unit_count', 17)])
def test_pending_close_cannot_settle_a_different_map(tmp_path, original, monkeypatch, clock, field, value):
    prepared = journal.prepare_relic_close(tmp_path, original, dict(award(732), first_read=award(731)))
    wrong = landing(original)
    wrong[field] = wrong['map'][field] = value
    screen = Screen([wrong])
    monkeypatch.setattr(screen_relic_choice, 'dispatch', forbid_dispatch)
    with pytest.raises(BatchStopped):
        run(screen, tmp_path, original)
    assert journal.read_relic_close(tmp_path, original) == prepared and screen.progress == {'previous': True}


@pytest.mark.parametrize('after_prepare', [False, True])
def test_cancel_around_preparation_preserves_input_boundary(tmp_path, original, monkeypatch, after_prepare):
    screen = Screen([award(731), award(732)])
    monkeypatch.setattr(screen_relic_choice, 'dispatch', forbid_dispatch)

    def cancel():
        if len(screen.observations) == 2 and (journal.read_relic_close(tmp_path, original) is not None) == after_prepare:
            raise BatchStopped('stopped')

    with pytest.raises(BatchStopped, match='stopped'):
        run(screen, tmp_path, original, cancel)
    retained = journal.read_relic_close(tmp_path, original)
    assert (retained is not None) == after_prepare
    assert screen.progress == {'previous': True}


def test_unrelated_scene_or_missing_checkpoint_has_no_input(tmp_path, original, monkeypatch):
    screen = Screen([{'scene': 'relic_choice', 'handler': 'encounters'}])
    monkeypatch.setattr(screen_relic_choice, 'dispatch', forbid_dispatch)
    assert run(screen, tmp_path, original) is None and len(screen.observations) == 1
    assert run(screen, tmp_path / 'empty', original) is None and len(screen.observations) == 1
    assert screen.progress == {'previous': True}
