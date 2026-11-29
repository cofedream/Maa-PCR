"""Replay complete inventory counters and exercise synthetic three-digit layouts."""
from pathlib import Path

import cv2
import numpy as np
from maa.custom_recognition import CustomRecognition

from pcr_maa import native
from pcr_maa.labyrinth import screen_inventory_gold as hud
from pcr_maa.replay import SavedImages


DATA = Path(__file__).with_name('data')
ROI = hud._FIELDS['unit_count'][2]


def _glyphs(file, text):
    im = native.read_image(DATA / file)
    _, labels, pieces = hud._badge_digits(im, ROI)
    assert len(pieces) == len(text)
    return {digit: np.uint8(labels[:, left:right] == label)
            for digit, (left, right, label) in zip(text, pieces)}


def _draw_count(frame, text, samples):
    result = frame.copy()
    roi = result[653:677, 64:106]
    roi[:] = (116, 64, 26)
    foreground = np.zeros(roi.shape[:2], np.uint8)
    right = 36
    for digit in reversed(text):
        sample = samples[digit]
        left = right - sample.shape[1]
        foreground[:, left:right] |= sample
        right = left - 2
    border = cv2.dilate(foreground, np.ones((5, 5), np.uint8))
    roi[border > 0] = (58, 51, 45)
    roi[foreground > 0] = (244, 244, 244)
    return result


class Probe(CustomRecognition):
    def analyze(self, context, argv):
        self.seen = hud._read_counter(context, argv.image, 'unit_count')
        return self.AnalyzeResult(box=[0, 0, 1, 1], detail={'count': self.seen})


def test_stored_real_badges_and_synthetic_zero_hundreds_or_clipped_digits():
    base = native.read_image(DATA / 'labyrinth-map-inventory-r190.png')
    samples = _glyphs('labyrinth-map-inventory-r190.png', '17')
    samples.update(_glyphs('labyrinth-map-gold-r104.png', '10'))
    samples.update(_glyphs('labyrinth-map-portal-20261102.png', '31'))
    # The purple map mark on the same saved portal frame visibly has five stacks.
    # Borrow only its printed 5 to construct a two-digit character count.
    mark = native.read_image(DATA / 'labyrinth-map-portal-20261102.png')[654:668, 314:323]
    five = np.zeros((24, 9), np.uint8)
    five[5:19] = (mark.min(axis=2) >= 145) & (np.ptp(mark.astype('int16'), axis=2) < 46)
    samples['5'] = five
    images = [(file, native.read_image(DATA / file), count) for file, count in (
        ('labyrinth-map-ex-20261022-target.png', 14), ('labyrinth-map-inventory-r190.png', 17),
        ('labyrinth-boss-active-20261104.png', 24), ('labyrinth-map-portal-20261102.png', 31),
        ('labyrinth-boss-dragon-20261104-1.png', 37), ('labyrinth-boss-locked-20261104.png', 39))]
    for number in ('0', '15', '101', '170', '370'):
        images.append(('constructed ' + number, _draw_count(base, number, samples), int(number)))
    no_count = base.copy()
    no_count[653:677, 78:106] = (116, 64, 26)
    clipped = base.copy()
    clipped[653:677, 96:106] = (116, 64, 26)
    letter = np.zeros((24, 7), np.uint8)
    letter[6:19, :2] = 1
    letter[17:19, :] = 1
    images.extend([('icon without badge', no_count, None), ('clipped suffix', clipped, None),
                   ('letter L', _draw_count(base, 'L', {'L': letter}), None)])
    replay = SavedImages([[image] for _, image, _ in images])
    resource = native.load_resource(cpu_only=True)
    hud.install(resource)
    probe = Probe()
    assert resource.register_custom_recognition('WholeBadge', probe)
    assert resource.override_pipeline({'ReadWholeBadge': dict(recognition='Custom',
        custom_recognition='WholeBadge', action='DoNothing', next=[], timeout=0)})
    tasker = native.bind(resource, replay)
    try:
        read = {}
        for index, (label, _, _) in enumerate(images):
            replay.stage = index
            assert native.run(tasker, 'ReadWholeBadge')['native_ok']
            read[label] = probe.seen
        assert read == {label: expected for label, _, expected in images}
        assert not replay.clicks and not replay.swipes
    finally:
        native.stop_tasker(tasker)
