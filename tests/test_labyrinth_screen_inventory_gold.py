from pathlib import Path
import re
from time import perf_counter
from types import SimpleNamespace

from maa.custom_recognition import CustomRecognition

from pcr_maa import native
from pcr_maa.labyrinth import screen_inventory_gold as hud
from pcr_maa.replay import SavedImages


DATA = Path(__file__).parent / 'data'


class MapCounterProbe(CustomRecognition):
    def __init__(self):
        super().__init__()
        self.result = None

    def analyze(self, context, argv):
        started = perf_counter()
        self.result = hud.read_map_status(context, argv.image)
        print('map counters', self.result, f'{perf_counter() - started:.3f}s', flush=True)
        return self.AnalyzeResult(box=[0, 0, 1, 1], detail=self.result)


def test_map_counters_on_game_frames():
    starting = {'unit_count': 3, 'relic_count': 1, 'gold': 2000}
    after_arena = {'unit_count': 10, 'relic_count': 1, 'gold': 4580}
    frames = {
        DATA / 'labyrinth-map-portal-20261102.png': {'unit_count': 31, 'relic_count': 14, 'gold': 4220},
        DATA / 'labyrinth-map-ex-20261022-target.png': {'unit_count': 14, 'relic_count': 3, 'gold': 4290},
        DATA / 'labyrinth-shop-relics-20261108.png': {},
        DATA / 'labyrinth-shop-relics-confirm-20261108.png': {},
        # Unchanged HUD pixels from the first complete map after cancelling the R29 move preview.
        DATA / 'labyrinth-map-hud-20261128.png': starting,
        DATA / 'labyrinth-map-gold-r104.png': after_arena,
        DATA / 'labyrinth-map-inventory-r190.png': dict(gold=6380, unit_count=17, relic_count=3),
        DATA / 'labyrinth-map-inventory-r511.png': dict(gold=5960, unit_count=36, relic_count=11),
    }
    local = DATA.parents[1] / '.runtime/clan-nov28/lab-onsite/frames/normalized'
    for path in local.glob('guild5-region5-natural-start-*.png'):
        frames[path] = dict(gold=5960, unit_count=36, relic_count=11)
    for name in ('guild3-map-cancel-preview.png', 'guild3-active-map-to-labhome-before.png'):
        if (local / name).is_file():
            frames[local / name] = starting
    gui = DATA.parents[1] / '.runtime/clan-nov28/integration/lab/app/.runtime/labyrinth-work/runs'
    for path in (gui / '3e1474cef1464377a438936ae867f012/screen-frames/01-map-86290c394a97.png',
                 local / 'guild3-after-physical-inventory.png'):
        if path.is_file():
            frames[path] = starting
    for name, gold, units in (('guild3-first-win-map-live.png', 2770, 4),
                              ('guild5-second-battle-reward.png', 3570, 9),
                              ('guild5-r86-return-centered.png', 3570, 9),
                              ('guild5-event-200-recovered-map.png', 4580, 10)):
        if (local / name).is_file():
            frames[local / name] = dict(gold=gold, unit_count=units, relic_count=1)
    for path in local.glob('guild5-r104-gold-stable-*.png'):
        frames[path] = after_arena
    for path in (*local.glob('guild5-r190-map-count17-*.png'),
                 local / 'guild5-r190-centered-source.png', local / 'guild5-r190-event-map-initial.png'):
        if path.is_file():
            frames[path] = dict(gold=6380, unit_count=17, relic_count=3)
    replay = SavedImages([[native.read_image(path)] for path in frames])
    holder = MapCounterProbe()
    resource = native.load_resource(cpu_only=True)
    hud.install(resource)
    assert resource.register_custom_recognition('ScreenCountProbe', holder)
    assert resource.override_pipeline({'CountProbe': dict(recognition='Custom',
        custom_recognition='ScreenCountProbe', action='DoNothing', next=[], timeout=0)})
    tasker = native.bind(resource, replay)
    try:
        actual = {}
        for index, name in enumerate(frames):
            replay.stage = index
            assert native.run(tasker, 'CountProbe')['native_ok']
            actual[name] = holder.result
        assert actual == frames
        assert replay.clicks == [] and replay.swipes == []
    finally:
        native.stop_tasker(tasker)


def test_map_gold_is_an_integer_with_consistent_three_digit_groups():
    assert all(re.fullmatch(hud._AMOUNT, s) for s in ('0', '2000', '2.000', '4,290', '12.345.000'))
    assert not any(re.fullmatch(hud._AMOUNT, s) for s in ('2.00', '2.000,123', '0.200', '.000', '2.'))


def test_coin_ink_uses_whole_label_and_excludes_the_neighboring_chest_count():
    image = native.read_image(DATA / 'labyrinth-map-gold-r104.png')
    roi = hud._FIELDS['gold'][2]
    tight, layout = hud._coin_ink_layout(image, roi)
    assert tight == [1103, 22, 56, 23] and layout == '#,###'
    image[18:46, 1020:1164] = 255
    assert image[20:44, 910:961].any()  # The neighboring chest still shows 2.
    assert hud._coin_ink_layout(image, roi) is None


def test_weak_digit_requires_a_single_matching_glyph_and_exact_native_box():
    roi = hud._FIELDS['relic_count'][2]
    one = native.read_image(DATA / 'labyrinth-map-hud-20261128.png')
    fourteen = native.read_image(DATA / 'labyrinth-map-portal-20261102.png')
    word = dict(box=roi, score=.232282, text='1')
    def observation(candidate):
        return SimpleNamespace(raw_detail={'all': [candidate], 'filtered': []})
    assert hud._corroborated_badge(observation(word), one, roi) == word
    assert hud._corroborated_badge(observation(dict(word, text='2')), one, roi) is None
    assert hud._corroborated_badge(observation(dict(word, box=[173, 654, 25, 22])), one, roi) is None
    assert hud._corroborated_badge(observation(word), fourteen, roi) is None
