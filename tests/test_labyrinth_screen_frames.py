import hashlib
import json
from types import SimpleNamespace

import cv2
import numpy as np

from pcr_maa.labyrinth.screen_frames import ScreenFrames


def test_unlocated_map_saves_matching_cache_once_and_keeps_other_unknowns_out(tmp_path):
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    image[77, 101] = [42, 98, 151]
    digest = hashlib.sha256(image.tobytes()).hexdigest()
    frames = ScreenFrames(tmp_path, SimpleNamespace(cached_image=image), lambda message: None)
    for raw in ('unknown', 'team'):
        frames.observe(dict(scene='unknown', raw_scene=raw, frame=digest))
    frames.observe(dict(scene='unknown', raw_scene='map', frame='mismatched'))
    assert list(tmp_path.iterdir()) == []

    unlocated = dict(scene='unknown', raw_scene='map', frame=digest)
    frames.observe(unlocated)
    frames.observe(unlocated)
    records = [json.loads(line) for line in (tmp_path / 'frames.jsonl').read_text('utf-8').splitlines()]
    assert len(records) == 1
    record = records[0]
    path = tmp_path / record['file']
    assert path.name == f'01-map-unlocated-{digest[:12]}.png'
    assert record['scene'] == 'map-unlocated' and record['raw_sha256'] == digest
    assert record['png_sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert np.array_equal(cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR), image)

    image[77, 101] = 0
    changed = hashlib.sha256(image.tobytes()).hexdigest()
    frames.observe(dict(unlocated, frame=changed))
    frames.observe(dict(scene='map', region=1, frame=changed))
    names = sorted(path.name for path in tmp_path.glob('*.png'))
    assert names == [record['file'], f'02-map-unlocated-{changed[:12]}.png', f'03-map-{changed[:12]}.png']
