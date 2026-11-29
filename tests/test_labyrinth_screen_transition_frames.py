"""A real reward popup closes between the two independent Maa recognition tasks."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa import native
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.screen_port import ScreenGamePort
from pcr_maa.replay import SavedImages


def test_real_item_reward_changes_to_three_joined_characters_during_readback(tmp_path, monkeypatch):
    base = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28'
    journal = base / 'lab-onsite/audit/guild5-close_ticket-r67-private.json'
    frames = {
        base / 'lab-onsite/frames/normalized/guild5-link-ticket-first.png':
            'eab36931abfebac75181b2a549dde6f20c963ce7c29bae2c280548944634a803',
        base / ('integration/lab/app/.runtime/player-logs/labyrinth/a439c6f84edd4ea59ee22443106b1a33/'
                'image-ed441908e4f745e183baf73b3a40da15.png'):
            'ebc0c6d47299789105e9ef7e1d71a41919ea456086abb8207e2996ad9b821826',
    }
    if not all(path.is_file() for path in (*frames, journal)):
        pytest.skip('private R67 original journal or reward/party frame unavailable')
    for path, digest in frames.items():
        assert sha256(path.read_bytes()).hexdigest() == digest
    row = json.loads(journal.read_text(encoding='utf-8-sig'))
    pending = row['pending']
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(cpu_only=True)
    images = [native.read_image(path) for path in frames]
    controller = SavedImages([[image] for image in images])
    tasker = native.bind(resource, controller)
    try:
        port = ScreenGamePort(tasker, Settings.parse(row['settings']), 'cn-bilibili', lambda: False)
        port.set_progress(dict(row['state'], pending=pending, pending_action=pending['action']))
        classify = port.runtime.observe
        pages = []

        def change_image_after_first_classification(**kwargs):
            seen = classify(**kwargs)
            pages.append(seen.kind)
            if len(pages) == 1:
                controller.stage = 1
            return seen

        monkeypatch.setattr(port.runtime, 'observe', change_image_after_first_classification)
        changed = port.observe()
        assert pages == ['item_reward', 'joined']
        assert (changed['scene'], changed['previous_scene'], changed['raw_scene']) == (
            'unknown', 'item_reward', 'joined')
        assert port.choose_action(changed, port.progress, None) is None
        assert not port.reconcile(pending['action'], pending['before'], changed)
        observed = port.observe()
        assert observed['scene'] == 'joined'
        assert set(observed['added_unit_ids']) == {181001, 101701, 109401}
        assert observed['frame'] == changed['frame'] == sha256(images[1].tobytes()).hexdigest()
        assert port.reconcile(pending['action'], pending['before'], observed)
        assert not controller.clicks and not controller.swipes
    finally:
        assert native.stop_tasker(tasker)['idle']


def test_real_post_close_gold_read_waits_for_the_map_without_sending_another_input(tmp_path, monkeypatch):
    from pcr_maa.labyrinth.screen_event_battle_trace import read_event_battle
    from pcr_maa.labyrinth.timing import NativeTimings, Timings

    base = Path(__file__).resolve().parents[1] / '.runtime/clan-nov28'
    app = base / 'integration/lab/app'
    journal = base / 'lab-onsite/audit/guild5-close_joined-r104-private.json'
    frames = {
        base / 'lab-onsite/frames/normalized/guild5-first-event-map-or-grant.png':
            '4c3ca1f45b9bfb47bfd12a4a69ac6cec2d42ce21033debc72aa47a161f634bfe',
        app / ('.runtime/player-logs/labyrinth/c83cb86401ae4cf58c63fd97db7448cc/'
               'image-ccb381d60d3042118a009fb9ab3a51d4.png'):
            '226727068c3cea0eee29bbba9c682878eae380a5543aab973260675d8cba0e8c',
    }
    if not all(path.is_file() for path in (*frames, journal)):
        pytest.skip('private R104 award and original failed map readback unavailable')
    for path, digest in frames.items():
        assert sha256(path.read_bytes()).hexdigest() == digest
    row = json.loads(journal.read_text(encoding='utf-8-sig'))
    event = read_event_battle(app, SimpleNamespace(**row), row['binding'], checkpoint=lambda: None)
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(cpu_only=True)
    images = [native.read_image(path) for path in frames]
    controller = SavedImages([[image] for image in images])
    tasker = native.bind(resource, controller)
    timings = Timings()
    monitor = NativeTimings(tasker, tasker.controller, timings)
    try:
        port = ScreenGamePort(tasker, Settings.parse(row['settings']), 'cn-bilibili', lambda: False, timings=timings)
        state = dict(row['state'], move_target=dict(row['state']['move_target'], event_battle=event))
        port.set_progress(dict(state, pending=row['pending'], pending_action=row['pending']['action']))
        awarded = port.observe()
        assert (awarded['scene'], awarded['amount'], awarded['gold']) == ('event_gold_obtained', 200, 4580)
        close = awarded['candidate_actions'][0]
        port.set_progress(dict(state, pending={'action': close, 'before': awarded}, pending_action=close))
        classify = port.runtime.observe
        reads = []

        def change_to_actual_failure_image(**kwargs):
            seen = classify(**kwargs)
            reads.append(seen.kind)
            controller.stage = 1
            return seen

        monkeypatch.setattr(port.runtime, 'observe', change_to_actual_failure_image)
        transition = port.observe()
        assert reads == ['item_reward', 'map']
        assert transition['scene'] == 'unknown' and transition['raw_scene'] == 'map'
        assert port.choose_action(transition, port.progress, None) is None
        following = port.observe()
        assert (following['scene'], following['unit_count'], following['gold']) == ('map', 10, 4580)
        assert port.reconcile(close, awarded, following)
        assert not controller.clicks and not controller.swipes
    finally:
        assert native.stop_tasker(tasker)['idle']
        monitor.close()
