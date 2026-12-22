"""Replay only character recognition on selected PNGs in a player ZIP, without a device."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
from uuid import uuid4
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PAGES = ('battle', 'boss', 'opening', 'roster')


def read_bundle(path, page=None):
    """Do not unpack the archive, execute its content or forward arbitrary recognition parameters."""
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError('archive_too_large')
    with ZipFile(path) as z:
        names = z.namelist()
        if len(names) > 32 or len(names) != len(set(names)) or 'manifest.json' not in names:
            raise ValueError('invalid_archive')
        if z.getinfo('manifest.json').file_size > 128 * 1024:
            raise ValueError('manifest_too_large')
        manifest = json.loads(z.read('manifest.json').decode('utf-8-sig'))
        if manifest.get('schema') != 'pcr-player-log-v1' or manifest.get('function') != 'labyrinth':
            raise ValueError('expected_labyrinth_log')
        diag = manifest.get('diagnostic') or {}
        page = page or diag.get('source_page')
        if page not in PAGES:
            raise ValueError('character_page_required')
        options = dict(mode='read', page=page)
        for key in ('roster', 'expected_roster'):
            roles = diag.get(key)
            if roles is None:
                continue
            if (not isinstance(roles, list) or len(roles) > (40 if key == 'expected_roster' else 128)
                    or any(not isinstance(r, str) or not re.fullmatch('[0-9]{4,6}', r) for r in roles)
                    or len(set(roles)) != len(roles)):
                raise ValueError('invalid_roster')
            if roles:
                options[key] = roles
        images = manifest.get('exported_images') or []
        if not 1 <= len(images) <= 6:
            raise ValueError('no_or_excess_images')
        frames = []
        seen = set()
        for item in images:
            name = item['name']
            if (not re.fullmatch(r'image-[a-f0-9]{32}\.png', name) or name in seen
                    or z.getinfo(name).file_size > 8 * 1024 * 1024):
                raise ValueError('invalid_image_entry')
            seen.add(name)
            if diag.get('operation_id') and item.get('operation_id') != diag['operation_id']:
                raise ValueError('unrelated_operation')
            data = z.read(name)
            if item.get('sha256') and hashlib.sha256(data).hexdigest() != item['sha256']:
                raise ValueError('image_hash_mismatch')
            if (len(data) < 33 or data[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
                    or struct.unpack('>II', data[16:24]) != (1280, 720)):
                raise ValueError('expected_1280x720_png')
            frames.append((item, data))
        return manifest, options, frames


def replay(path, page=None, members_only=False):
    manifest, options, frames = read_bundle(path, page)
    import cv2
    import numpy as np
    from pcr_maa import native
    from pcr_maa.replay import SavedImages
    from pcr_maa.labyrinth.character_recognition import MaaCharacters, BatchStopped

    native.RUNTIME = ROOT / '.runtime' / 'feedback-replay' / uuid4().hex
    diag = manifest.get('diagnostic') or {}
    results = []
    for item, data in sorted(frames, key=lambda pair: pair[0].get('at_ms', 0)):
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.shape != (720, 1280, 3):
            raise ValueError('invalid_png')
        controller = SavedImages([[image]])
        # A Resource owns its callback and its previous selection. Isolate each
        # frame so an earlier picture cannot supply the next picture's identity.
        owner = native.bind(native.load_resource(cpu_only=True), controller)
        try:
            reader = MaaCharacters(owner)
            params = dict(options)
            before = item.get('role') == 'before'
            if members_only or (not before and diag.get('members_only') is True):
                params['members_only'] = True
            row = dict(name=item['name'], role=item.get('role'), task_id=item.get('task_id'),
                       at_ms=item.get('at_ms'))
            try:
                # Single-frame observations only. A repeated PNG cannot prove temporal stability.
                with native.bounded(12):
                    view, _ = reader.run('Read', params)
                row.update(read=True, selected=view.get('selected'), filter=view.get('filter'),
                           tab=view.get('boss_tab'), card_count=len(view.get('cards', [])),
                           empty_verified=view.get('empty_effective_verified'))
                if not before and item.get('role') != 'reference':
                    if diag.get('target_filter'):
                        row['filter_matches'] = view.get('filter') == diag['target_filter']
                    if diag.get('expected_selected') is not None:
                        row['members_match'] = (view.get('selected') == diag['expected_selected']
                            and view.get('boss_tab') == diag.get('team')
                            and all(c.get('trusted') for c in view.get('members', ())))
            except BatchStopped as error:
                row.update(read=False, error=str(error), issue=getattr(reader.callback, 'last_sample', (None, {}))[1].get('issue'))
            results.append(row)
        finally:
            if not native.wait_job(owner.post_stop(), seconds=10).succeeded or controller.clicks or controller.swipes:
                raise RuntimeError('offline_controller_check_failed')
    return dict(version=manifest.get('version'), page=options['page'], mode='single_frame',
                roster_supplied='roster' in options, images=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--page', choices=PAGES, help='Page for older logs without source_page')
    parser.add_argument('--members-only', action='store_true', help='Replay just the selected member strip')
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / 'src'))
    print(json.dumps(replay(args.archive, args.page, args.members_only), ensure_ascii=False, indent=2))
