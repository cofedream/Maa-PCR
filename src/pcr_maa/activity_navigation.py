"""Known adventure entry absence is a normal, non-consuming route."""
from contextlib import contextmanager
import re
import traceback
from maa.custom_recognition import CustomRecognition
from .frame_recognition import frame_pixel_sha256, same_frame_context
from . import native, player_log


EVENT_LABELS = {'current': '剧情活动', 'revival': '复刻'}


class ActivityEventEntry(CustomRecognition):
    def __init__(self, target=None, *, absence=None):
        super().__init__()
        self.label = EVENT_LABELS[target] if target is not None else None
        self.absence = absence

    def analyze(self, context, argv):
        try:
            if self.absence is not None:
                self.absence.pending_screen = None
            context = same_frame_context(context, argv.image, request_debug_images=True)
            guard = context.run_recognition('ActivityAdventureGuard', argv.image)
            if not guard or not guard.hit:
                return None
            screen = context.run_recognition('ScreenOCR', argv.image)
            words = (screen.raw_detail or {}).get('all', []) if screen and screen.hit else []
            candidates = {}
            for word in words:
                text = re.sub(r'\s+', '', word.get('text', ''))
                x, y, w, h = word['box']
                # Exclude the title and persistent bottom navigation, not moving tiles.
                if ((text == self.label if self.label else text in EVENT_LABELS.values()) and w > 0 and h > 0
                        and 0 <= x < x + w <= 1280 and 80 <= y < y + h <= 660):
                    candidates[(text, x, y, w, h)] = word
            if not candidates and self.label:
                node = 'EventRevivalLabel' if self.label == '复刻' else 'EventStoryActivityLabel'
                local = context.run_recognition(node, argv.image)
                if local and local.hit:
                    for word in (local.raw_detail or {}).get('filtered', []):
                        if word.get('text') == self.label:
                            candidates[(self.label, *word['box'])] = word
            if not candidates and words and self.absence is not None:
                self.absence.pending_screen = (_frame_key(argv.image), words)
            if len(candidates) != 1:
                return None
            word = next(iter(candidates.values()))
            if not .9 <= word.get('score', 0) <= 1:
                return None
            return self.AnalyzeResult(word['box'], dict(entry=re.sub(r'\s+', '', word['text']),
                score=word['score'], layout='adventure_content'))
        except Exception:
            traceback.print_exc()
            return None


class ConsecutiveAbsence:
    """One entry search only. Unknown frames break the sequence."""
    required = 3

    def __init__(self):
        self.last = None
        self.count = 0

    def observe(self, evidence):
        self.count = self.count + 1 if evidence and evidence == self.last else int(bool(evidence))
        self.last = evidence
        return self.count >= self.required


def _frame_key(image):
    return image.shape, image.dtype.str, frame_pixel_sha256(image)


def _same_tile_fragment(part, whole):
    # A second crop can truncate the very same label (e.g. 驾车游 -> 驾车).
    # Never merge a neighbour, an unrelated OCR guess or two partial readings.
    if part['text'] == whole['text'] or part['text'] not in whole['text']:
        return False
    x, y, w, h = part['box']
    left, top, width, height = whole['box']
    return left <= x and top <= y and x + w <= left + width and y + h <= top + height


def _missing_adventure_entry(context, image, target, *, words=None):
    if words is None:
        screen = context.run_recognition('ScreenOCR', image)
        words = (screen.raw_detail or {}).get('all', []) if screen and screen.hit else []
    anchors = {'主线关卡', '深域关卡', '公主竞技场', '探险', '团队战', '追忆的战场', '竞技场'}
    if len({w['text'] for w in words if .9 <= w['score'] <= 1} & anchors) < 3:
        return None
    # Read the whole strip separately: full-screen OCR can split or lose a tile.
    strips = []
    for roi in ([0, 550, 615, 68], [350, 557, 260, 55]):
        strip = context.run_recognition('ScreenOCR', image, {'ScreenOCR': {'roi': roi}})
        if not strip or not strip.hit:
            return None
        if not strip.raw_detail['all']:
            return None
        strips.append(strip.raw_detail['all'])
    cue = {'current': r'活动|情活', 'revival': r'复刻|^复$|^刻$', 'abyss': r'深渊|讨伐|深淵'}[target]
    # Check even faint cues in both raw crops before suppressing duplicate labels.
    for word in [*words, *strips[0], *strips[1]]:
        text = re.sub(r'\s+', '', word['text'])
        if (re.search(cue, text) or re.search('确认|确定|取消|关闭|网络错误|通信错误|重试|连接中', text)
                or target == 'current' and '剧情' in text and word['box'][1] < 655):
            return None

    # Require a readable strip without prescribing which tile occupies each slot.
    def readable(word):
        x, y, width, height = word['box']
        return (0 <= x < x + width <= 615 and 550 <= y < y + height <= 618
                and .9 <= word['score'] <= 1 and re.fullmatch(r'[一-龥]{2,}', word['text']))

    crops = [[word for word in strip if readable(word)] for strip in strips]
    labels = {word['text'] for i, crop in enumerate(crops) for word in crop
              if not any(_same_tile_fragment(word, other) for other in crops[1 - i])}
    return tuple(sorted(labels)) or None


class ActivityEntryAbsent(CustomRecognition):
    def __init__(self, module, target=None):
        super().__init__()
        self.module = module
        self.target = target
        self.absence = ConsecutiveAbsence()
        self.pending_screen = None
        self.checks = self.best_streak = 0
        self.announced = False

    def analyze(self, context, argv):
        # The two recognition nodes run consecutively on one screenshot. Reuse
        # only its plain OCR words once. Guards and both crops are always fresh.
        pending, self.pending_screen = self.pending_screen, None
        self.checks += 1
        try:
            context = same_frame_context(context, argv.image, request_debug_images=True)
            guard = context.run_recognition('ActivityAdventureGuard', argv.image)
            if not guard or not guard.hit:
                self.absence.observe(None)
                return None
            if self.module == 'event' and self.target is None:
                closed = context.run_recognition('ClosedAdventurePageGuard', argv.image)
                if not closed or not closed.hit:
                    return None
                return self.AnalyzeResult(guard.box, dict(module=self.module,
                    availability='closed', closed_verified=True, layout='ordinary_adventure'))
            if self.module == 'event' and not self.announced:
                self.announced = True
                player_log.text(f'正在核对冒险页的活动入口。连续 {self.absence.required} 次确认未开放后，将跳过该项。')
            words = pending[1] if pending and pending[0] == _frame_key(argv.image) else None
            evidence = _missing_adventure_entry(context, argv.image, self.target or self.module, words=words)
            verified = self.absence.observe(evidence)
            self.best_streak = max(self.best_streak, self.absence.count)
            if not verified:
                return None
            return self.AnalyzeResult(guard.box, dict(module=self.module, target=self.target,
                availability='closed', closed_verified=True, layout='verified_adventure',
                observations=self.absence.count))
        except Exception:
            self.absence.observe(None)
            traceback.print_exc()
            return None


class ActivityHomePage(CustomRecognition):
    def analyze(self, context, argv):
        try:
            # Keep the existing home OCR isolated from adventure's overlapping ROIs.
            context = same_frame_context(context, argv.image, request_debug_images=True)
            result = context.run_recognition('ObserveHome', argv.image)
            if result and result.hit:
                return self.AnalyzeResult(result.box, dict(page='home'))
            return None
        except Exception:
            traceback.print_exc()
            return None


@contextmanager
def absent_entry(tasker, module, target=None):
    with native.callback_scope(tasker) as callbacks:
        absence = ActivityEntryAbsent(module, target)
        callbacks.register_custom_recognition('ActivityEntryAbsent', absence)
        if module == 'event':
            from .event_native import ClosedAdventurePage, StoryEventNavigation
            callbacks.register_custom_recognition('ClosedAdventurePage', ClosedAdventurePage())
            callbacks.register_custom_recognition('ActivityEventEntry', ActivityEventEntry(
                target, absence=absence if target is not None else None))
            callbacks.register_custom_recognition('StoryEventNavigation', StoryEventNavigation())
        yield absence


def prepare_home(tasker):
    with native.callback_scope(tasker) as callbacks:
        callbacks.register_custom_recognition('ActivityHomePage', ActivityHomePage())
        return native.run(tasker, 'ActivityPrepareHome', reset_hits=('ActivityAdventureHome',))


def return_home(tasker):
    return native.run(tasker, 'ActivityAdventureHome', reset_hits=('ActivityAdventureHome',))
