"""Unique event text may move within adventure content; ambiguity never clicks."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcr_maa.activity_navigation import ActivityEventEntry, ActivityEntryAbsent, absent_entry
from pcr_maa.event_native import ClosedAdventurePage


def word(text='剧情活动', box=None, score=.99):
    return dict(text=text, box=box or [377, 573, 96, 29], score=score)


class Context:
    def __init__(self, words, *, adventure=True, closed=False):
        self.words, self.adventure, self.closed = words, adventure, closed
        self.calls = []

    def run_recognition(self, name, image):
        self.calls.append(name)
        hit = self.adventure if name == 'ActivityAdventureGuard' else (
            self.closed if name == 'ClosedAdventurePageGuard' else bool(self.words))
        return SimpleNamespace(hit=hit, box=[75, 13, 94, 49], raw_detail={'all': self.words})


@pytest.mark.parametrize('text', ['剧情活动', '剧情 活动', '复刻'])
@pytest.mark.parametrize('box', [[10, 100, 100, 30], [377, 573, 100, 30],
                                 [750, 150, 100, 30], [1150, 620, 100, 30]])
def test_unique_supported_text_is_located_outside_the_old_fixed_roi(text, box):
    result = ActivityEventEntry().analyze(Context([word(text, box)]), SimpleNamespace(image=None))
    assert result is not None and result.box == box


@pytest.mark.parametrize('words,adventure', [
    ([word()], False), ([], True), ([word('联动讨伐')], True),
    ([word('剧情活动即将举办')], True), ([word(score=.89)], True),
    ([word(box=[100, 20, 100, 30])], True),
    ([word(box=[100, 680, 100, 30])], True),
    ([word(box=[1250, 500, 100, 30])], True),
    ([word(), word(box=[700, 300, 100, 30])], True),
    ([word(), word('复刻')], True),
    ([word(), word(box=[700, 300, 100, 30], score=.1)], True),
])
def test_unknown_ambiguous_or_wrong_page_has_no_click_target(words, adventure):
    context = Context(words, adventure=adventure)
    assert ActivityEventEntry().analyze(context, SimpleNamespace(image=None)) is None
    if not adventure:
        assert context.calls == ['ActivityAdventureGuard']


def test_exact_duplicate_ocr_box_is_one_target():
    entry = word()
    assert ActivityEventEntry().analyze(Context([entry, dict(entry)]), SimpleNamespace(image=None)) is not None


@pytest.mark.parametrize('target,x', [('current', 500), ('revival', 400)])
def test_selected_event_uses_only_its_label(target, x):
    marks = [word('剧情活动', [500, 580, 90, 27]), word('复刻', [400, 580, 55, 27])]
    result = ActivityEventEntry(target).analyze(Context(marks), SimpleNamespace(image=None))
    assert result.box[0] == x
    other = [m for m in marks if m['box'][0] != x]
    assert ActivityEventEntry(target).analyze(Context(other), SimpleNamespace(image=None)) is None


@pytest.mark.private_replay
@pytest.mark.parametrize('frame_name,target,xrange', [
    ('daily-adventure-title-20261115.png', 'current', (495, 607)),
    ('daily-adventure-title-20261115.png', 'revival', (385, 475)),
    ('activity-scope-adventure.png', 'current', None),
    ('activity-scope-adventure.png', 'revival', (495, 607)),
])
def test_explicit_entry_on_original_adventure_frames(frame_name, target, xrange):
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from test_player_feedback_navigation import PROJECT, frame
    path = PROJECT / '.runtime/private-fixtures/hermes-pcr/live' / frame_name
    resource = native.load_resource()
    # Absence needs three independent passes through the gate, even on a slow CPU.
    timeout = 8000 if xrange is None else 1400
    assert resource.override_pipeline({'EventEnter': {'next': []}, 'EventEnterGate': {'timeout': timeout, 'on_error': []}})
    controller = SavedImages([[frame(path)]])
    tasker = native.bind(resource, controller)
    with absent_entry(tasker, 'event', target):
        receipt = native.run(tasker, 'EventEnterGate')
    names = [n['name'] for n in receipt['nodes'] if n['completed']]
    if xrange is None:
        assert 'EventUnavailable' in names and not controller.clicks, names
    else:
        assert 'EventEnter' in names and len(controller.clicks) == 1, names
        x, y = controller.clicks[0]
        scale = frame(path).shape[1] / 1280
        assert xrange[0] <= x / scale <= xrange[1] and 557 <= y / scale < 612


@pytest.mark.parametrize('closed', [False, True])
def test_missing_entry_needs_positive_closed_layout_evidence(closed):
    result = ActivityEntryAbsent('event').analyze(Context([], closed=closed), SimpleNamespace(image=None))
    assert (result is not None) is closed


class AdventureContext(Context):
    def __init__(self, tiles, extra=()):
        super().__init__([word(t) for t in ('主线关卡', '团队战', '探险')] + list(extra))
        self.tiles = tiles

    def run_recognition(self, name, image, override=None):
        if name == 'ScreenOCR' and override:
            return SimpleNamespace(hit=bool(self.tiles), raw_detail={'all': self.tiles})
        return super().run_recognition(name, image)


@pytest.mark.parametrize('module,target,neighbour,cue', [
    ('event', 'revival', '剧情活动', '复 刻'),
    ('event', 'current', '复刻', '剧 情活动'),
    ('abyss', None, '剧情活动', '深 渊讨伐战'),
])
@pytest.mark.parametrize('other', ['次元断层', '深渊讨伐战', '未知限时入口'])
def test_absence_needs_three_clear_frames_and_resets(module, target, neighbour, cue, other):
    if module == 'abyss' and other == '深渊讨伐战':
        other = '复刻'
    tiles = [word('驾车游', [253, 580, 70, 22]), word(other), word(neighbour, [500, 580, 95, 27])]
    good = AdventureContext(tiles)
    check = ActivityEntryAbsent(module, target)

    def read(ctx):
        return check.analyze(ctx, SimpleNamespace(image=None))

    for bad in (AdventureContext(tiles, [word(cue, [60, 110, 80, 28], .2)]),
                AdventureContext(tiles + [word(cue, score=.2)]),
                AdventureContext(tiles, [word('确认')]), AdventureContext([]),
                Context([], adventure=False), Context([word()])):
        assert read(good) is None and read(good) is None
        assert read(bad) is None
    assert read(good) is None and read(good) is None
    assert read(good) is not None


class SplitStripContext(AdventureContext):
    def __init__(self, wide, narrow, extra=()):
        super().__init__(wide, extra)
        self.narrow = narrow
        self.full_reads = 0

    def run_recognition(self, name, image, override=None):
        if name == 'ScreenOCR':
            if not override:
                self.full_reads += 1
            elif override[name]['roi'][0] == 350:
                return SimpleNamespace(hit=bool(self.narrow), raw_detail={'all': self.narrow})
        return super().run_recognition(name, image, override)


@pytest.mark.parametrize('source', ['full', 'wide', 'narrow'])
@pytest.mark.parametrize('cue', ['剧情活动', '剧情', '情活', '活动'])
def test_split_story_letters_cannot_confirm_absence(source, cue):
    tile = word('驾车游', [517, 581, 63, 27])
    fragment = word('驾车', [524, 590, 44, 13])
    letters = [word(c, [359 + i * 28, 580 + i % 2, 23, 18], .59)
               for i, c in reversed(list(enumerate(cue)))]
    check = ActivityEntryAbsent('event', 'current')
    for narrow in (tile, fragment, tile):
        ctx = SplitStripContext([tile] + (letters if source == 'wide' else []),
                                [narrow] + (letters if source == 'narrow' else []),
                                letters if source == 'full' else [])
        assert check.analyze(ctx, SimpleNamespace(image=None)) is None
    assert check.absence.count == 0


def test_letters_in_navigation_different_rows_tiles_or_crops_do_not_block_absence():
    tile = word('驾车游', [517, 581, 63, 27])
    full = [word('剧', [538, 689, 23, 25]), word('情', [563, 689, 23, 25]),
            word('剧', [359, 580, 23, 18]), word('情', [387, 604, 23, 18]),
            word('情', [491, 580, 23, 18])]
    ctx = SplitStripContext([tile, word('活', [359, 580, 23, 18])],
                            [tile, word('动', [387, 580, 23, 18])], full)
    check = ActivityEntryAbsent('event', 'current')
    for i in range(3):
        assert (check.analyze(ctx, SimpleNamespace(image=None)) is not None) == (i == 2)


@pytest.mark.parametrize('target', ['current', 'revival'])
def test_unreadable_narrow_crop_needs_a_readable_label_at_the_same_position(target):
    check = ActivityEntryAbsent('event', target)
    wide = word('驾车游', [517, 581, 64, 27])
    for _ in range(3):
        ctx = SplitStripContext([wide], [word('口', [390, 590, 16, 13], .11)])
        assert check.analyze(ctx, SimpleNamespace(image=None)) is None
    assert check.absence.count == 0
    # Lower-resolution or recompressed frames can misread the same tile only in the narrow crop.
    for i, guess in enumerate(('驾车源', '驾车沪', '驾车游')):
        ctx = SplitStripContext([wide], [word(guess, [524, 590, 44, 13], .82)])
        assert (check.analyze(ctx, SimpleNamespace(image=None)) is not None) == (i == 2)


@pytest.mark.parametrize('target', ['current', 'revival'])
@pytest.mark.parametrize('partial', ['驾车', '车游'])
def test_same_tile_truncated_in_one_crop_still_proves_three_observations(target, partial):
    # The two overlapping ROIs can read the same glyphs twice, one missing a character.
    tile = word('驾车游', [517, 581, 63, 27])
    fragment = word(partial, [524, 590, 44, 13] if partial == '驾车' else [534, 589, 43, 13])
    check = ActivityEntryAbsent('event', target)
    for i, (wide, narrow) in enumerate([(tile, tile), (tile, fragment), (fragment, tile)], 1):
        ctx = SplitStripContext([wide], [narrow])
        result = check.analyze(ctx, SimpleNamespace(image=None))
        assert check.absence.count == i
        assert (result is not None) == (i == 3)


@pytest.mark.parametrize('target,cue', [('current', '剧 情'), ('current', '情活'), ('revival', '复')])
def test_partial_duplicate_never_hides_cues_or_a_different_tile(target, cue):
    tile = word('驾车游', [517, 581, 63, 27])
    good = SplitStripContext([tile], [tile])
    check = ActivityEntryAbsent('event', target)

    def read(ctx):
        return check.analyze(ctx, SimpleNamespace(image=None))

    for extra in (word('驾车', [387, 580, 45, 20]), word('驾车', [490, 570, 57, 20]),
                  word('剧情' if target == 'current' else '复刻', score=.1),
                  word(cue, [524, 590, 44, 13], .2), word('关闭', score=.1)):
        assert read(good) is None and read(good) is None
        assert read(SplitStripContext([tile], [tile, extra])) is None
        assert read(good) is None
        assert check.absence.count == 1
        assert read(SplitStripContext([tile], [])) is None
        assert check.absence.count == 0


@pytest.mark.parametrize('target', ['current', 'revival'])
def test_entry_and_absence_share_only_one_identical_full_frame(target, monkeypatch):
    import numpy as np
    from pcr_maa import player_log

    logs = []
    monkeypatch.setattr(player_log, 'text', logs.append)
    tile = word('驾车游', [517, 581, 63, 27])
    check = ActivityEntryAbsent('event', target)
    entry = ActivityEventEntry(target, absence=check)
    image = np.zeros((4, 4, 3), dtype=np.uint8)
    for i in range(3):
        ctx = SplitStripContext([tile], [tile])
        assert entry.analyze(ctx, SimpleNamespace(image=image)) is None
        result = check.analyze(ctx, SimpleNamespace(image=image.copy()))
        assert ctx.full_reads == 1 and check.pending_screen is None
        assert (result is not None) == (i == 2)
        assert check.absence.count == i + 1
    assert check.checks == check.best_streak == 3
    assert len(logs) == 1 and '连续 3 次' in logs[0]

    # A second callback without a new entry pass must read again, even with identical pixels.
    warning = SplitStripContext([tile], [tile], [word('确认')])
    assert check.analyze(warning, SimpleNamespace(image=image)) is None
    assert warning.full_reads == 1 and check.absence.count == 0
    for different in (image + 1, image.reshape(8, 2, 3)):
        ctx = SplitStripContext([tile], [tile])
        assert entry.analyze(ctx, SimpleNamespace(image=image)) is None
        assert check.analyze(warning, SimpleNamespace(image=different)) is None
        assert check.absence.count == 0 and check.pending_screen is None
    assert warning.full_reads == 3


@pytest.mark.parametrize('has_guard', [True, False])
def test_absence_does_not_reuse_a_guard_or_ignore_a_new_overlay(has_guard):
    import numpy as np
    image = np.zeros((4, 4, 3), dtype=np.uint8)
    tile = word('驾车游')
    ctx = SplitStripContext([tile], [tile])
    check = ActivityEntryAbsent('event', 'current')
    entry = ActivityEventEntry('current', absence=check)
    for _ in range(4):
        assert entry.analyze(ctx, SimpleNamespace(image=image)) is None
        next_ctx = SplitStripContext([tile], [tile, word('取消', score=.2)])
        next_ctx.adventure = has_guard
        assert check.analyze(next_ctx, SimpleNamespace(image=image)) is None
        assert check.absence.count == 0 and check.pending_screen is None


@pytest.mark.parametrize('started,expected', [(False, True), (True, False)])
def test_activity_failure_distinguishes_unconfirmed_entrance_from_a_later_stop(monkeypatch, started, expected):
    from contextlib import nullcontext
    from pcr_maa import activity_navigation, gui_contract, native, player_log
    from pcr_maa.event_native import NativeEvent

    checks = ActivityEntryAbsent('event', 'current')
    checks.checks, checks.best_streak = 8, 2
    monkeypatch.setattr(activity_navigation, 'prepare_home', lambda _: dict(
        native_ok=True, nodes=[dict(name='ObserveHome', completed=True)]))
    monkeypatch.setattr(activity_navigation, 'absent_entry', lambda *args: nullcontext(checks))
    nodes = [dict(name='EventAdventure', completed=True)]
    if started:
        nodes.append(dict(name='EventEnter', completed=True))
    monkeypatch.setattr(native, 'run', lambda *args, **kwargs: dict(native_ok=False, nodes=nodes))
    logs = []
    monkeypatch.setattr(player_log, 'text', logs.append)
    reading = NativeEvent(None, start='home', target='current').read()
    assert not reading['native_ok'] and ('entry_check' in reading) == expected
    if expected:
        assert reading['entry_check'] == dict(checks=8, best_streak=2, required=3)
        assert len(logs) == 1 and '8 次' in logs[0] and '连续 2 次' in logs[0]
    else:
        assert not logs
    report = dict(outcome='stopped', steps=[dict(name='event_current', status='stopped',
        result=dict(outcome='reading_unknown', consumption_sent=False, reading=reading))])
    text = gui_contract.result_text(report)
    assert ('冒险页截图' in text) == expected
    assert '已安全跳过' not in text and '本步未发送消费操作' in text


@pytest.mark.parametrize('cue', ['复', '复 刻', '刻', '复刻活动即将举办'])
def test_faint_revival_on_narrow_crop_prevents_skip(cue):
    class GlowingLabel(AdventureContext):
        def run_recognition(self, name, image, override=None):
            if override and override[name]['roi'][0] == 350:
                return SimpleNamespace(hit=True, raw_detail={'all': [word(cue, score=.1)]})
            return super().run_recognition(name, image, override)
    ctx = GlowingLabel([word('驾车游')])
    check = ActivityEntryAbsent('event', 'revival')
    for _ in range(4):
        assert check.analyze(ctx, SimpleNamespace(image=None)) is None


@pytest.mark.parametrize('cue', ['', '剧情活动', '复刻', '联动讨伐'])
def test_closed_layout_checks_event_cues_across_the_whole_frame_even_at_low_confidence(cue):
    words = [word(text, [left + 1, top + 1, 10, 10])
             for text, left, top, right, bottom in ClosedAdventurePage.ANCHORS]
    if cue:
        words.append(word(cue, [50, 150, 100, 30], score=.1))
    result = ClosedAdventurePage().analyze(Context(words), SimpleNamespace(image=None))
    assert (result is not None) is (not cue)


@pytest.mark.parametrize('failure', [RuntimeError, KeyError])
def test_dynamic_entry_fault_is_a_miss_with_traceback(failure, capsys):
    class Broken:
        def run_recognition(self, *args):
            raise failure('dynamic_entry_fault')
    assert ActivityEventEntry().analyze(Broken(), SimpleNamespace(image=None)) is None
    assert 'dynamic_entry_fault' in capsys.readouterr().err


@pytest.mark.parametrize('rejected', ['ActivityEventEntry', 'StoryEventNavigation'])
def test_partial_callback_registration_releases_already_registered_owners(rejected):
    class Resource:
        def __init__(self):
            self.callbacks = {}
        def register_custom_recognition(self, name, callback):
            if name == rejected:
                return False
            self.callbacks[name] = callback
            return True
        def unregister_custom_recognition(self, name):
            del self.callbacks[name]
            return True
    resource = Resource()
    with pytest.raises(RuntimeError, match='Cannot register'):
        with absent_entry(SimpleNamespace(resource=resource), 'event'):
            pytest.fail('A rejected callback must not be used')
    assert resource.callbacks == {}


@pytest.mark.private_replay
@pytest.mark.parametrize('borrow_context', [False, True])
def test_current_story_entry_is_clicked_instead_of_collaboration_raid(borrow_context):
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from test_activity_expiry import borrowed
    path = Path(__file__).resolve().parents[1] / '.runtime/event-entry-layout-20261101/adventure-current.png'
    if not path.is_file():
        pytest.skip('Private current adventure frame missing; no live fallback')
    resource = native.load_resource()
    assert resource.override_pipeline({'EventEnter': {'next': []},
                                       'EventEnterGate': {'timeout': 1000}})
    controller = SavedImages([[native.read_image(path)]])
    tasker = native.bind(resource, controller)
    def read(owner):
        with absent_entry(owner, 'event'):
            receipt = native.run(owner, 'EventEnterGate')
        assert receipt['native_ok'], receipt
        assert any(n['name'] == 'EventEnter' and n['completed'] for n in receipt['nodes'])
        assert not any(n['name'] == 'EventUnavailable' and n['completed'] for n in receipt['nodes'])
    if borrow_context:
        borrowed(tasker, read)
    else:
        read(tasker)
    assert len(controller.clicks) == 1 and not controller.swipes
    x, y = controller.clicks[0]
    assert 350 <= x < 480 and 557 <= y < 612
