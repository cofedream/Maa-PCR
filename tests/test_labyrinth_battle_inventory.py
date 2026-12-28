"""Offline MAP -> held relics -> MAP. No account, live controller or model needed."""
from itertools import count
import json
from types import SimpleNamespace as NS
import weakref

import cv2
import numpy as np
import pytest

from pcr_maa import native
from pcr_maa.frame_recognition import frame_pixel_sha256
from pcr_maa.labyrinth import battle_inventory as inv, battle_relics as relics
from pcr_maa.labyrinth.batch import Batch, BatchStopped, Binding
from pcr_maa.labyrinth.config import Settings
from pcr_maa.labyrinth.relic_recognition import PACK, load_catalog
from pcr_maa.labyrinth.routes import Node, Route
from pcr_maa.preset_execution import Journal


_IDS = (11004, 12001, 13002, 14005, 15002, 21001, 23002, 25003, 31005, 32002, 35005, 40005, 50005)


def _model():
    return NS(catalog=NS(rows={'relics': {
        row.id: dict(relic_id=row.id, name=row.name, rarity=row.rarity, relic_mark_count=row.bonus,
                     relic_mark_id=relics._MARKS.index(row.mark)) for row in load_catalog().facts}}))


def test_relic_scan_matches_the_observed_long_swipe_without_accepting_a_repeated_page():
    # On MuMu the normalized 636px body shifted by 482px, leaving 154px in common.
    frames = np.random.default_rng(20261228).integers(0, 256, (1118, 480), dtype=np.uint8)
    assert relics._overlap(frames[:636], frames[482:]) == 482
    with pytest.raises(relics.IncompleteRelics):
        relics._overlap(frames[:636], frames[:636])
    with pytest.raises(relics.IncompleteRelics):
        relics._overlap(frames[:636], np.flipud(frames[482:]))


def test_guild_coverage_checks_pack_and_model_without_granting_items(monkeypatch):
    model = _model()
    icons = load_catalog().by_id
    assert all(relics.can_scan_guild(model, guild) for guild in range(1, 6))
    for guild in (True, 0, 11, None):
        assert not relics.can_scan_guild(model, guild)
    # Simulate an older client, then a changed model row and a matching pair.
    pack = NS(by_id={k: v for k, v in icons.items() if k <= 40005})
    monkeypatch.setattr(relics, 'load_catalog', lambda: pack)
    assert not relics.can_scan_guild(model, 6)
    pack.by_id[40006] = NS(id=40006, name='光耀慈乐之音', mark='强化', bonus=1, rarity=3)
    model.catalog.rows['relics'][40006] = dict(
        relic_id=40006, name='光耀慈乐之音', relic_mark_count=1, rarity=3)
    assert not relics.can_scan_guild(model, 6)
    model.catalog.rows['relics'][40006]['relic_mark_id'] = 4
    assert relics.can_scan_guild(model, 6)


def _pages(ids):
    # Composite synthetic status cards from the same public pack as normal reward recognition.
    height = (len(ids) + 2) // 3 * 378
    canvas = np.full((height + 650, 1920, 3), 255, np.uint8)
    for i, uid in enumerate(ids):
        x, y = relics._COLS[i % 3], 318 + i // 3 * 378
        fact = load_catalog().by_id[uid]
        canvas[y - 22:y - 18, x + 20:x + 450] = (245, 172, 120)
        art = cv2.imdecode(np.fromfile(PACK / 'icons' / f'{uid}.png', np.uint8), cv2.IMREAD_COLOR)
        canvas[y + 14:y + 142, x + 14:x + 142] = art
        for j in range(3):
            color = (38, 206, 255) if j < fact.rarity else (172, 140, 80)
            k = x + 20 + 21 * j
            canvas[y + 8:y + 30, k - 9:k + 9] = color
        badge = (relics._HUES[fact.mark], 201, 216)
        canvas[y + 112:y + 148, x + 7:x + 43] = cv2.cvtColor(
            np.uint8([[badge]]), cv2.COLOR_HSV2BGR)[0, 0]
        # Distinctive body text supplies independent inter-page alignment evidence.
        canvas[y:y + 200, x + 185:x + 419] = np.random.default_rng(uid).integers(
            0, 256, (200, 234, 3), np.uint8)
    extent = max(0, height - 378 - 270)
    for dy in [*range(0, extent, 354), extent]:
        frame = np.full((1080, 1920, 3), 255, np.uint8)
        frame[220:868] = canvas[220 + dy:868 + dy]
        frame[151:190, 660:780] = (232, 140, 73)
        if extent:
            y = 239 + round(450 * dy / extent)
            frame[y:y + 160, 1820:1833] = (251, 190, 110)
        yield cv2.resize(frame, (1280, 720), interpolation=cv2.INTER_AREA)


@pytest.mark.parametrize('size', [1, 2, 3, 4, 6, 8, 13])
def test_held_list_requires_independent_total_and_all_icons(size):
    ids = _IDS[:size]
    frames = list(_pages(ids))
    assert relics.read_relic_frames(frames, _model(), expected_count=size) == ids


def test_refuse_insufficient_extent_duplicate_or_conflicting_evidence():
    pages = list(_pages(_IDS[:8]))
    # The 8-card first and last frames share 150px and show all eight icons.
    # Skipping a page of the 13-card fixture leaves an actual unobserved row.
    assert relics.read_relic_frames(pages[::2], _model(), expected_count=8) == _IDS[:8]
    gap = list(_pages(_IDS))[::2]
    assert relics.read_relic_frames(gap, _model(), expected_count=len(_IDS)) is None
    for incomplete in (pages[:-1], pages[1:], pages[::-1], [pages[0], *pages]):
        assert relics.read_relic_frames(incomplete, _model(), expected_count=8) is None
    for count_value in (0, True, None, 2, 7, 9, 33):
        assert relics.read_relic_frames(pages, _model(), expected_count=count_value) is None
    assert relics.read_relic_frames(_pages((_IDS[0], _IDS[0])), _model(), expected_count=2) is None
    conflict = _model()
    conflict.catalog.rows['relics'][_IDS[0]]['name'] = 'other'
    assert relics.read_relic_frames(pages, conflict, expected_count=8) is None
    pages[1][98:131, 470:680] = 0
    assert relics.read_relic_frames(pages, _model(), expected_count=8) is None


def test_nonblank_tail_changed_badge_or_star_does_not_match():
    for box in ((210, 316, 480, 812), (289, 312, 80, 110), (218, 233, 82, 100)):
        page, = _pages(_IDS[:1])
        a, b, x, y = box
        page[a:b, x:y] = 0
        assert relics.read_relic_frames([page], _model(), expected_count=1) is None


def _run(tmp_path, monkeypatch, frames, *, reject=None, missed=None, proof_override=None):
    # Keep production transaction handling, including unknown and rejected inputs.
    reader = NS(request=None, frame=None)
    monkeypatch.setattr(inv, '_prepare', lambda tasker: reader)
    journal = Journal(tmp_path / 'journal')
    settings = Settings.parse(dict(version=1, goals=[dict(guild_id=5, clears=1)], difficulty=5))
    batch = Batch(settings, NS(), journal, Binding(123, 'offline'))
    current = Node(50301, 5, 3, 1, 6, (50401,))
    route = Route(7, (current,), (current,), 'protocol')
    sequence, tasks, pages = count(1), count(1), iter(frames)
    calls = []

    def stamp(**fields):
        return dict(verified=True, frame=next(sequence), binding=batch.binding.payload(), **fields)

    def run(tasker, entry, *, reset_hits, require_input):
        assert reader.request[:3] == (entry, 5, 8)
        assert require_input is (entry in inv._INPUTS)
        if require_input:
            assert reset_hits == (entry,) and journal.last_event()['state'] == 'in_flight'
        calls.append(entry)
        if missed == entry:
            proof = dict(entry=entry, source='native_task_events', complete=True, task_id=71, started=True,
                         finished=True, recognition_failed=True, action_started=False)
            proof.update(proof_override or {})
            raise native.NativeInputNotSent(dict(input_execution='not_sent', task_id=71, native_evidence=proof,
                                                tasker_inited=True, nodes=[]))
        if reject == entry or reject == 'return' and entry == inv._MAP and len(calls) > 1:
            return dict(native_ok=False)
        if entry == inv._PANEL:
            reader.frame = next(pages)
            detail = dict(relic_tab=True, pixels=frame_pixel_sha256(reader.frame))
        else:
            detail = dict(area=5, relic_count=8)
        node = dict(name=entry, completed=True, action=dict(name=entry, success=True),
                    recognition=dict(best=dict(detail=detail)))
        return dict(native_ok=True, tasker_inited=True, task_id=next(tasks), nodes=[node])

    monkeypatch.setattr(native, 'run', run)
    actions = NS(batch=batch, tasker=object(), stamp=stamp)
    with journal.locked():
        try:
            result = inv.read_relics(actions, route, current, _model(), expected_count=8,
                                     check_owner=batch.checkpoint)
        finally:
            assert reader.request is reader.frame is None
    return result, calls


def test_full_scan_and_return_are_required(tmp_path, monkeypatch):
    result, calls = _run(tmp_path, monkeypatch, _pages(_IDS[:8]))
    assert result == _IDS[:8]
    assert calls == [inv._MAP, inv._OPEN, inv._PANEL, inv._SCROLL, inv._PANEL, inv._SCROLL,
                     inv._PANEL, inv._CLOSE, inv._MAP]
    rows = [json.loads(line) for line in Journal(tmp_path / 'journal').path.read_bytes().splitlines()]
    assert [row['state'] for row in rows] == ['in_flight', 'settled'] * 4
    assert [row['operation'] for row in rows[::2]] == [
        'model_relic_open', 'model_relic_scroll', 'model_relic_scroll', 'model_relic_close']


def test_incomplete_scan_closes_once_and_skips_model(tmp_path, monkeypatch):
    first = next(_pages(_IDS[:8]))
    result, calls = _run(tmp_path, monkeypatch, [first, first])
    assert result is None
    assert calls == [inv._MAP, inv._OPEN, inv._PANEL, inv._SCROLL, inv._PANEL, inv._CLOSE, inv._MAP]


@pytest.mark.parametrize('reject', [inv._OPEN, inv._PANEL, inv._SCROLL, inv._CLOSE, 'return'])
def test_unknown_transition_does_not_retry_or_continue(tmp_path, monkeypatch, reject):
    with pytest.raises(BatchStopped, match='model_inventory_'):
        _run(tmp_path, monkeypatch, _pages(_IDS[:8]), reject=reject)
    rows = [json.loads(line) for line in Journal(tmp_path / 'journal').path.read_bytes().splitlines()]
    if reject in inv._INPUTS:
        assert rows[-1]['state'] == 'in_flight' and rows[-1]['operation'] == inv._INPUTS[reject]
    else:
        assert rows[-1]['state'] == 'settled'
        assert rows[-1]['operation'] == ('model_relic_open' if reject == inv._PANEL else 'model_relic_close')


def test_unconfirmed_map_causes_no_action_or_journal_write(tmp_path, monkeypatch):
    assert _run(tmp_path, monkeypatch, [], reject=inv._MAP) == (None, [inv._MAP])
    assert not Journal(tmp_path / 'journal').path.exists()


def test_click_nodes_are_never_invoked_as_ocr_labels():
    nodes = inv._nodes()
    assert all(nodes[inv._NAME + 'Label' + key]['recognition'] == 'OCR' for key in inv._LABELS)
    assert all(nodes[entry]['max_hit'] == 1 for entry in inv._INPUTS)


@pytest.mark.parametrize('success', [True, False])
def test_callback_belongs_to_resource_and_failed_registration_is_disabled(monkeypatch, success):
    registrations = []

    def register(name, reader):
        assert name == inv._NAME
        registrations.append(weakref.ref(reader))
        return success

    monkeypatch.setattr(inv.score_assets, 'install', lambda resource: True)
    resource = NS(get_node_data=lambda name: True, override_pipeline=lambda nodes: True,
                  register_custom_recognition=register)
    tasker = NS(_resource_holder=resource)
    assert bool(inv._prepare(tasker)) is success
    assert bool(inv._prepare(tasker)) is success
    callback, = registrations
    if success:
        assert callback() is resource._labyrinth_model_relics
        assert callback().request is None


def test_scroll_requires_stable_content_without_accepting_old_or_transitional_frames(monkeypatch):
    clock = [0.]
    monkeypatch.setattr(inv, 'monotonic', lambda: clock[0])
    reader = inv._Reader()
    old, moved, final = _pages(_IDS[:8])
    assert not reader._stable(old, None)
    assert reader._stable(old.copy(), None)
    reader.reference = None
    assert not reader._stable(old, old)
    clock[0] += .2
    assert not reader._stable(old, old)
    assert not reader._stable(moved, old)
    assert not reader._stable(final, old)
    assert reader._stable(final.copy(), old)
    # A completely stationary list after an acknowledged swipe can be
    # identified for closing, but is rejected as progress by the scanner.
    reader.reference = None
    assert not reader._stable(old, old)
    clock[0] += 1
    assert reader._stable(old, old)


@pytest.mark.parametrize('entry', [inv._OPEN, inv._SCROLL])
def test_proven_no_input_skips_without_retrying(tmp_path, monkeypatch, entry):
    result, calls = _run(tmp_path, monkeypatch, _pages(_IDS[:8]), missed=entry)
    assert result is None and calls.count(entry) == 1
    if entry == inv._OPEN:
        assert calls == [inv._MAP, inv._OPEN]
    else:
        assert calls == [inv._MAP, inv._OPEN, inv._PANEL, inv._SCROLL, inv._PANEL, inv._CLOSE, inv._MAP]
    rows = [json.loads(line) for line in Journal(tmp_path / 'journal').path.read_bytes().splitlines()]
    event, = [r for r in rows if r['operation'] == inv._INPUTS[entry] and r['state'] == 'settled']
    assert event['result']['input_execution'] == 'not_sent'


@pytest.mark.parametrize('override', [
    dict(entry=inv._OPEN), dict(complete=False), dict(task_id=72), dict(action_started=True),
])
def test_unrelated_or_incomplete_proof_cannot_authorize_recovery(tmp_path, monkeypatch, override):
    with pytest.raises(BatchStopped, match='native_input_not_sent'):
        _run(tmp_path, monkeypatch, _pages(_IDS[:8]), missed=inv._SCROLL, proof_override=override)
    assert Journal(tmp_path / 'journal').last_event()['operation'] == 'model_relic_scroll'


def test_missing_close_cannot_be_treated_as_a_confirmed_map(tmp_path, monkeypatch):
    with pytest.raises(BatchStopped, match='native_input_not_sent'):
        _run(tmp_path, monkeypatch, _pages(_IDS[:8]), missed=inv._CLOSE)
