from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from pcr_maa.labyrinth import scene, screen_entry
from pcr_maa.labyrinth.screen_port import _expect_settlement_home
from test_labyrinth_recognition_perf_r50 import SceneContext


def final_item_close():
    action = dict(type='advance_clear_screen', page='item_reward', control='ITEM_CLOSE', guild_id=5)
    before = dict(scene='item_reward', handler='settlement', settlement_control='ITEM_CLOSE')
    return dict(final_boss_victory=True, clear_seen=True, actual_guild_id=5, guild_id=5,
                pending_action=action, pending=dict(action=action, before=before))


def test_home_probe_follows_only_verified_final_item_close_or_its_settlement():
    progress = final_item_close()
    assert _expect_settlement_home(progress)
    for override in ({'clear_seen': False}, {'final_boss_victory': False}, {'actual_guild_id': 2},
                     {'pending': {}}, {'pending_action': {'type': 'shop_buy_close'}}):
        assert not _expect_settlement_home(dict(progress, **override))
    wrong = deepcopy(progress)
    wrong['pending']['before']['handler'] = 'encounters'
    assert not _expect_settlement_home(wrong)
    before, action = progress['pending']['before'], progress['pending_action']
    home = dict(scene='labyrinth_home', ticket_count=68, run_active=False)
    settled = dict(progress, pending=None, pending_action=None, last_before=before, last_action=action, last_after=home)
    assert _expect_settlement_home(settled)
    debt = dict(type='settle_clear', guild_id=5, ticket_count=68)
    assert _expect_settlement_home(dict(settled, pending=dict(before=home, action=debt), pending_action=debt))
    assert not _expect_settlement_home(dict(settled, last_after=dict(home, run_active=True)))
    assert not _expect_settlement_home(dict(settled, pending=dict(before=home, action=dict(debt, ticket_count=42))))


def classify(monkeypatch, *, active=False, count='68/99', dim=False, interrupt=None, home=True):
    keys = set(scene._RULES['home'][1])
    if interrupt:
        keys.add(interrupt)
    context = SceneContext(keys)
    native_read = context.run_recognition
    def read(name, image, override=None):
        if name not in ('LabyHomeObserved', 'LabyScreenEntryTicketCount', 'LabyClientActiveRunBadge',
                        'LabyScreenEntryIdleCard'):
            return native_read(name, image, override)
        context.calls.append(name)
        if name == 'LabyScreenEntryTicketCount':
            return SimpleNamespace(hit=True, reco_id=7, raw_detail=dict(filtered=[
                dict(text=count, box=[843, 440, 52, 16], score=.95)]))
        hit = {'LabyHomeObserved': home, 'LabyClientActiveRunBadge': active,
               'LabyScreenEntryIdleCard': not active}[name]
        return SimpleNamespace(hit=hit)
    monkeypatch.setattr(context, 'run_recognition', read)
    frame = np.full((720, 1280, 3), 110 if dim else 230, np.uint8)
    args = SimpleNamespace(image=frame, custom_recognition_param=dict(probe_kinds=list(scene._RULES), expect_idle_home=True))
    return context.observer.analyze(context, args).detail, context.calls


def test_idle_home_anchors_read_tickets_on_same_frame_without_scanning_battle(monkeypatch):
    result, calls = classify(monkeypatch)
    assert result['kind'] == 'home'
    payload = result['payload']
    assert payload['recognition_scope'] == 'settlement_idle_home' and not payload['global_scene_complete']
    assert 'LabySceneWord_REST' not in calls
    port = SimpleNamespace(_digest=lambda: payload['frame_pixel_sha256'])
    assert screen_entry.observe(port, scene.Scene('home', {}, payload)) == dict(
        scene='labyrinth_home', ticket_count=68, tickets=68, run_active=False)


@pytest.mark.parametrize('changes,kind', [({'active': True}, 'home'), ({'count': '99/68'}, 'home'),
    ({'dim': True}, 'home'), ({'home': False}, 'home'), ({'interrupt': 'DISCONNECT'}, 'disconnected'),
    ({'interrupt': 'DATE'}, 'date_changed')])
def test_incomplete_home_evidence_uses_full_classifier(monkeypatch, changes, kind):
    result, calls = classify(monkeypatch, **changes)
    assert result['kind'] == kind
    assert result['payload']['global_scene_complete']
    assert 'settlement_home' not in result['payload']
    assert 'LabySceneWord_REST' in calls


@pytest.mark.parametrize('dim_panel', ['title', 'tasks', None])
def test_complete_fallback_does_not_settle_a_dim_idle_card(monkeypatch, dim_panel):
    frame = np.full((720, 1280, 3), 238, np.uint8)
    if dim_panel == 'tasks':
        frame[290:385, 1000:1230] = 123
    elif dim_panel == 'title':
        frame[:80, 70:320] = 87
    view = dict(scene='labyrinth_home', run_active=False, ticket_count=68, tickets=68)
    node = dict(name=screen_entry._READ, completed=True, recognition=view)
    receipt = dict(task_id=1, tasker_inited=True, native_ok=True, nodes=[node])
    monkeypatch.setattr(screen_entry.native, 'run', lambda *_: receipt)
    port = SimpleNamespace(tasker=SimpleNamespace(controller=SimpleNamespace(cached_image=frame)))
    fallback = scene.Scene('home', {}, dict(check_home_foreground=True))
    reading = screen_entry.observe(port, fallback)
    assert reading['ticket_count'] == 68
    assert reading['run_active'] is (False if dim_panel is None else None)
