"""Replay screen-only relic selection and acquisition through the public port handlers."""
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa import native
from pcr_maa.labyrinth import screen_relic_choice as screen
from pcr_maa.labyrinth.batch import BatchStopped
from pcr_maa.labyrinth.screen_run import _advance, _observe
from pcr_maa.replay import SavedImages


DATA = Path(__file__).with_name('data')


def test_selection_and_separate_close_on_saved_frames(tmp_path, monkeypatch):
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    offer = native.read_image(DATA / 'labyrinth-relic-offer-20261108.png')
    obtained = native.read_image(DATA / 'labyrinth-relic-obtained-20261108.png')
    controller = SavedImages([[offer], [obtained], [offer]])
    resource = native.load_resource()
    tasker = native.bind(resource, controller)
    port = SimpleNamespace(tasker=tasker, progress={}, settings=SimpleNamespace(strategy={}),
                           suggest=lambda *args: dict(action='select', choice_num=2))
    try:
        before = screen.observe(port, SimpleNamespace(kind='relic_reward'))
        assert [choice['relic_id'] for choice in before['choices']] == [25002, 35003, 15005]
        assert 'added_relic_ids' not in before
        action = screen.choose(port, before, {}, object())
        assert action['relic_id'] == 35003
        screen.dispatch(port, action, before)
        assert len(controller.clicks) == 1
        assert screen.observe(port, SimpleNamespace(kind='item_reward')) is None

        # Just the persisted intent is needed after a process restart.
        port.set_progress = lambda value: setattr(port, 'progress', value)
        port.observe = lambda: dict(screen.observe(port, SimpleNamespace(kind='item_reward')), frame='saved-result')
        saved = dict(owned_relic_ids=[])
        after = _observe(port, saved, dict(action=action, before=before), 123)
        assert after['added_relic_ids'] == [35003]
        assert screen.reconcile(action, before, after)
        assert not screen.reconcile(action, before, dict(after, quantity=2))
        saved = _advance(saved, action, before, after)
        assert saved['owned_relic_ids'] == [35003]
        assert _observe(port, saved, None, 123)['relic_id'] == 35003
        close = screen.choose(port, after, port.progress, None)
        screen.dispatch(port, close, after)
        assert len(controller.clicks) == 2
        assert not screen.reconcile(close, after, dict(scene='unknown'))
        assert screen.reconcile(close, after, dict(scene='map'))
        assert _advance(saved, close, after, dict(scene='map'))['owned_relic_ids'] == [35003]
        port.progress = dict(last_action=close, last_after=dict(scene='map'))
        assert screen.observe(port, SimpleNamespace(kind='item_reward')) is None
    finally:
        native.stop_tasker(tasker)


def test_relic_action_rejects_invalid_remote_selection():
    port = SimpleNamespace(suggest=lambda *args: dict(action='select', choice_num=True))
    before = dict(scene='relic_choice', choices=[], candidate_actions=[])
    assert screen.choose(port, before, {}, object()) is None
    with pytest.raises(BatchStopped, match='relic_input_unknown'):
        screen.dispatch(port, dict(type='select_relic'), before)


def test_close_requires_a_recognized_following_page_or_exact_next_offer_count():
    action = dict(type='close_relic', remaining=1)
    before = dict(scene='relic_obtained', candidate_actions=[action])
    assert not screen.reconcile(action, before, dict(scene='disconnect'))
    assert not screen.reconcile(action, before, dict(scene='labyrinth_home'))
    assert screen.reconcile(action, before, dict(scene='ticket_choice'))
    action['remaining'] = 3
    assert screen.reconcile(action, before, dict(scene='relic_choice', remaining=2))
    assert not screen.reconcile(action, before, dict(scene='relic_choice', remaining=1))


def test_visible_relic_policy_uses_only_printed_stacks_and_preserves_player_priority():
    from pcr_maa.labyrinth.strategies import Relic, choose_relic

    offers = [Relic('hat', '弱体', 1), Relic('ring', '守备', 1), Relic('armor', '强化', 2)]
    counts = {'弱体': 1, '守备': 0, '强化': 0}
    assert choose_relic(counts, offers, area=2, visible_only=True).choice == offers[1]
    assert choose_relic(counts, offers, area=2, priority=['强化'], visible_only=True).choice == offers[2]
    assert choose_relic({'守备': 0, '强化': 0}, offers, area=2, visible_only=True) is None


def test_r230_selected_card_changes_to_exact_relic_award_without_resending_selection(tmp_path, monkeypatch):
    from pcr_maa.labyrinth.config import Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.labyrinth.timing import NativeTimings, Timings

    base = DATA.parents[1] / '.runtime/clan-nov28'
    journal = base / 'lab-onsite/audit/guild5-select_relic-r230-private.json'
    root = base / 'integration/lab/app/.runtime'
    cards = root / 'labyrinth-work/runs/69281f0ce328422a970f96004fc35e0b/screen-frames/09-relic_choice-f749e7822787.png'
    failed = root / 'player-logs/labyrinth/f33bab9b5bb846b18d9cafdff5e57c41/image-826387c3a5d04798a82d2a2689104908.png'
    frames = base / 'lab-onsite/frames/normalized'
    awards = [frames / f'guild5-r230-region3-relic-{name}.png' for name in ('selected', 'award-independent')]
    paths = [cards, failed, *awards, DATA / 'labyrinth-relic-obtained-20261108.png']
    if not all(path.is_file() for path in [journal, *paths]):
        pytest.skip('private R230 original journal or reward frames unavailable')
    digests = [sha256(path.read_bytes()).hexdigest() for path in paths]
    assert digests[:4] == [
        '24283948e2eafd7ff9a28c8838819527d9c45e29734d92eb8efbc1a08b44c981',
        'c30bca7c7269025290f940dd9cf9fecb996fb2b43b40f546326f146829e6c824',
        '74080985357a2e1bd1a6aa57ae3626a8b7005dc146c06658135886d4ef1f9ad5',
        '6ce2598f62d4b67cfea6febe53309ff02cc69c870e3fad051e34d0ce7ce4a7de',
    ]
    row = json.loads(journal.read_text(encoding='utf-8-sig'))
    pending = row['pending']
    assert (pending['action']['choice_num'], pending['action']['relic_id']) == (3, 21002)
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(cpu_only=True)
    images = [native.read_image(path) for path in paths]
    controller = SavedImages([[image] for image in images])
    tasker = native.bind(resource, controller)
    timings = Timings()
    monitor = NativeTimings(tasker, tasker.controller, timings)
    try:
        port = ScreenGamePort(tasker, Settings.parse(row['settings']), 'cn-bilibili', lambda: False, timings=timings)
        port.set_progress(dict(row['state'], pending=pending, pending_action=pending['action']))
        classify = port.runtime.observe
        pages = []

        def transition_after_classification(**kwargs):
            seen = classify(**kwargs)
            pages.append(seen.kind)
            if len(pages) == 1:
                controller.stage = 1
            return seen

        monkeypatch.setattr(port.runtime, 'observe', transition_after_classification)
        transit = port.observe()
        assert pages == ['relic_reward', 'item_reward']
        assert transit['scene'] == 'unknown' and port.choose_action(transit, port.progress, None) is None
        assert not port.reconcile(pending['action'], pending['before'], transit)
        assert port.observe()['relic_id'] == 21002  # the exact SDK failure frame now reads the acquired relic
        views = []
        captures = []
        for i, path in enumerate(awards, 2):
            controller.stage = i
            seen = port.observe()
            assert (seen['scene'], seen['relic_id'], seen['quantity']) == ('relic_obtained', 21002, 1)
            assert seen['inventory_added'] is True and seen['identity_method'] == 'static_icon'
            assert seen['relic_name'] == '星泪辉盾' and seen['observed_result_text'].endswith('×1')
            assert seen['frame'] == seen['result_frame'] == sha256(images[i].tobytes()).hexdigest()
            assert port.reconcile(pending['action'], pending['before'], seen)
            assert not port.reconcile(pending['action'], pending['before'], dict(seen, quantity=2))
            views.append(seen)
            captures.append(dict(name=path.name, png_sha256=digests[i], raw_sha256=seen['frame']))
        assert views[0]['result_read_id'] != views[1]['result_read_id'] and captures[0]['raw_sha256'] != captures[1]['raw_sha256']
        assert not controller.clicks and not controller.swipes
        controller.stage = 4
        with pytest.raises(BatchStopped, match='screen_detail_readback_unknown|relic_result_mismatch'):
            port.observe()
        close = views[-1]['candidate_actions'][0]
        with pytest.raises((BatchStopped, native.NativeInputNotSent)):
            screen.dispatch(port, close, views[-1])
        assert not controller.clicks
        controller.stage = 3
        screen.dispatch(port, close, views[-1])
        assert len(controller.clicks) == 1 and not controller.swipes
        output = os.environ.get('PCR_R230_RELIC_VIEWS')
        if output:
            target = Path(output)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(dict(producer='ScreenGamePort/SavedImages', captures=captures, views=views),
                                         ensure_ascii=False, indent=2), encoding='utf-8')
    finally:
        assert native.stop_tasker(tasker)['idle']
        monitor.close()


def test_r112_relic_detail_miss_reclassifies_before_observing_the_next_region(tmp_path, monkeypatch):
    from pcr_maa.labyrinth.config import Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort
    from pcr_maa.labyrinth.timing import NativeTimings, Timings

    base = DATA.parents[1] / '.runtime/clan-nov28'
    saved = base / 'lab-onsite/audit/guild5-close_relic-r112-private.json'
    # The public reward popup supplies only the coarse label. The two map frames are from R112.
    popup = DATA / 'labyrinth-relic-obtained-20261108.png'
    failed = base / ('integration/lab/app/.runtime/player-logs/labyrinth/ac46c76980e34673a55397f106985121/'
                     'image-08f2ed2e3a2143bfa1ff119ac9d164b8.png')
    settled = base / 'lab-onsite/frames/normalized/guild5-first-relic-after-close-actual.png'
    if not all(path.is_file() for path in (saved, failed, settled)):
        pytest.skip('private R112 original journal or map frames unavailable')
    assert sha256(failed.read_bytes()).hexdigest() == '64261f0e21141915eff15461a2e21cc75bec999f4b75915db00e11a84e49cc3d'
    assert sha256(settled.read_bytes()).hexdigest() == 'c31fe980379e2c2f67f4848379f8006c971101f127b482d2b795290188c5a96b'
    row = json.loads(saved.read_text(encoding='utf-8-sig'))
    pending = row['pending']
    assert (pending['action']['type'], pending['action']['relic_id']) == ('close_relic', 21001)

    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    resource = native.load_resource(cpu_only=True)
    images = [native.read_image(path) for path in (popup, failed, settled)]
    controller = SavedImages([[image] for image in images])
    tasker = native.bind(resource, controller)
    timings = Timings()
    monitor = NativeTimings(tasker, tasker.controller, timings)
    try:
        port = ScreenGamePort(tasker, Settings.parse(row['settings']), 'cn-bilibili', lambda: False, timings=timings)
        port.set_progress(dict(row['state'], pending=pending, pending_action=pending['action']))
        classify = port.runtime.observe
        pages = []

        def change_after_reward_classification(**kwargs):
            observed = classify(**kwargs)
            pages.append(observed.kind)
            if len(pages) == 1:
                controller.stage = 1
            return observed

        monkeypatch.setattr(port.runtime, 'observe', change_after_reward_classification)
        transition = port.observe()
        assert pages[0] == 'item_reward' and len(pages) == 2 and pages[1] != 'item_reward'
        assert (transition['scene'], transition['previous_scene'], transition['raw_scene']) == (
            'unknown', 'item_reward', pages[1])
        assert transition['frame'] == sha256(images[1].tobytes()).hexdigest()
        assert port.choose_action(transition, port.progress, None) is None
        assert not port.reconcile(pending['action'], pending['before'], transition)

        controller.stage = 2
        landed = port.observe()
        assert (landed['scene'], landed['region'], landed['unit_count'], landed['relic_count'], landed['gold']) == (
            'map', 2, 10, 2, 4580)
        assert port.reconcile(pending['action'], pending['before'], landed)
        # A different relic in a stationary popup still fails, even with native proof of a read miss.
        controller.stage = 0
        with pytest.raises(BatchStopped, match='^screen_detail_readback_unknown$'):
            port.observe()
        assert pages[-2:] == ['item_reward', 'item_reward']
        assert not controller.clicks and not controller.swipes
    finally:
        assert native.stop_tasker(tasker)['idle']
        monitor.close()


def test_r195_three_verified_offers_resume_with_map_counts_or_visible_card_scores(tmp_path, monkeypatch):
    from dataclasses import replace
    from pcr_maa import player_log
    from pcr_maa.labyrinth import relics, screen_relic_preview
    from pcr_maa.labyrinth.config import Settings
    from pcr_maa.labyrinth.screen_port import ScreenGamePort

    base = DATA.parents[1] / '.runtime/clan-nov28'
    saved = base / 'lab-onsite/audit/guild5-none-r195-private.json'
    frame = base / ('integration/lab/app/.runtime/player-logs/labyrinth/aee8b1f4ed5a47fb85adf37918e165cf/'
                    'image-eabf8fb6a14a4ace9c06e2c9c559e2e0.png')
    if not all(path.is_file() for path in (saved, frame)):
        pytest.skip('private R195 original journal or card frame unavailable')
    assert sha256(frame.read_bytes()).hexdigest() == '9d99c54859ac62f12b6e2161f8773ef91dcf67de9617a97fe08ecffcee5ddc00'
    row = json.loads(saved.read_text(encoding='utf-8-sig'))
    state, previous = row['state'], row['state']['last_after']
    assert row['pending'] is None and len(state['owned_unit_ids']) == 17 and len(state['owned_relic_ids']) == 3
    monkeypatch.setattr(native, 'RUNTIME', tmp_path / 'native')
    controller = SavedImages([[native.read_image(frame)]])
    resource = native.load_resource(cpu_only=True)
    tasker = native.bind(resource, controller)
    messages = []
    monkeypatch.setattr(player_log, 'text', messages.append)
    try:
        port = ScreenGamePort(tasker, Settings.parse(row['settings']), 'cn-bilibili', lambda: False)
        port.set_progress(state)
        seen = port.observe()
        assert seen['scene'] == 'relic_choice' and seen['choices'] == previous['choices']
        ids = [12004, 15002, 24005]
        offers = port._screen_relic_offers
        assert [(o.identity['id'], o.mark, o.current) for o in offers] == [
            (12004, '弱体', 1), (15002, '守备', 0), (24005, '强化', 0)]
        assert relics.choose_offer(offers, area=2) is None
        # With the old journal and no preview available, only the printed evidence counts.
        assert port.choose_action(seen, state, None)['relic_id'] == 15002
        assert any('按当前可见卡面选择第2张' in line for line in messages)
        assert relics.choose_visible_offer(offers, area=2, priority=['强化']).identity['id'] == 24005
        incomplete = [replace(offers[0], identity=None), *offers[1:]]
        assert relics.choose_visible_offer(incomplete, area=2, priority=[]) is None
        with pytest.raises(BatchStopped, match='relic_identity_unknown'):
            screen._offers(SimpleNamespace(read_offers=lambda: incomplete))
        # The preview carries only positive observations. Even without a visible critical
        # mark, every remaining completion agrees on the second card.
        messages.clear()
        monkeypatch.setattr(screen_relic_preview, 'observed_stacks', lambda *args: {'加速': 4, '弱体': 1})
        assert port.choose_action(seen, state, None)['relic_id'] == 15002
        assert not any('按当前可见卡面选择' in line for line in messages)
        for slot, uid in enumerate(ids, 1):
            monkeypatch.setattr(port, 'suggest', lambda *args, slot=slot: dict(action='select', choice_num=slot))
            assert port.choose_action(seen, state, object())['relic_id'] == uid
        assert not controller.clicks and not controller.swipes
    finally:
        assert native.stop_tasker(tasker)['idle']
