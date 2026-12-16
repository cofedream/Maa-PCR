"""Compare complete, read-only Maa-PCR endpoints on identical saved frames.

Run this script for BOTH revisions. A clean subprocess imports only the selected
source tree. The parent publishes a report only after the worker exits cleanly.
No game, ADB, player settings, credentials or private replay directory is needed.
Use --trace to summarize a completed native log family instead of running OCR.
"""
import argparse
from collections import defaultdict
from contextlib import nullcontext
import hashlib
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
CALIBRATION = 'assets/resource/clan-battle-calibrations/cn-bilibili-202610141448/'
SCENES = {
    'map': 'labyrinth-map-area3-start-20261126.png',
    'shop': 'labyrinth-shop-relics-20261108.png',
    'move_confirmation': 'labyrinth-map-move-confirm-20261205.png',
    'joined': 'labyrinth-cooking-joined-20261210.png',
    'item_reward': 'labyrinth-opening-item-reward-20261115.png',
}
FRAMES = {key: 'tests/data/' + value for key, value in dict(
    SCENES, home='home-entry-ui.png', opening='labyrinth-free-role-diagnostic-20261209.png').items()}
FRAMES['clan'] = CALIBRATION + 'samples/nav-20261026-lobby-boss1234-alive.png'


def digest_files(root, paths):
    digest = hashlib.sha256()
    for name in sorted(paths):
        digest.update(name.encode('utf-8') + b'\0')
        digest.update(hashlib.sha256((root / name).read_bytes()).digest())
    return digest.hexdigest()


def summary(values):
    ordered = sorted(values)
    return dict(n=len(values), median_ms=round(statistics.median(values), 3),
                p95_ms=round(ordered[math.ceil(.95 * len(values)) - 1], 3),
                mean_ms=round(statistics.mean(values), 3))


def compare(before, after):
    if before['environment'] != after['environment']:
        raise ValueError('Different benchmark, assets, fixtures, runtime, inference or sample counts')
    if before['observations'] != after['observations']:
        raise ValueError('Recognition results changed')
    a, b = before['metrics'], after['metrics']
    if a.keys() != b.keys() or any(a[k]['n'] != b[k]['n'] for k in a):
        raise ValueError('Metric coverage changed')
    return {key: dict(before_ms=a[key]['median_ms'], after_ms=b[key]['median_ms'],
                      change_pct=round((b[key]['median_ms'] / a[key]['median_ms'] - 1) * 100, 2)
                      if a[key]['median_ms'] else None) for key in sorted(a)}


def measure(args):
    # The OCR harness also supplies the project's offline I/O guard.
    from ocr_benchmark import deny_external_io, memory_bytes
    root = args.root.resolve(strict=True)
    sys.path.insert(0, str(root / 'src'))
    from pcr_maa import native, frame_recognition, ocr_diagnostics
    from pcr_maa.activity_navigation import ActivityHomePage
    from pcr_maa.clan_battle_native import ClanPageFields, simulation_navigation_pipeline
    from pcr_maa.labyrinth import scene
    from pcr_maa.labyrinth.autoplay import _detail
    from pcr_maa.labyrinth.character_recognition import MaaCharacters
    from pcr_maa.labyrinth.node_pixels import NodePixels
    from pcr_maa.labyrinth.owned_runtime import _selected_inference_backend
    from pcr_maa.replay import SavedImages
    from maa.custom_recognition import CustomRecognition
    from maa.library import Library
    import cv2
    import numpy as np

    deny_external_io()
    if native.ROOT.resolve() != root:
        raise RuntimeError('Selected source tree was not loaded')
    native.RUNTIME = args.output / 'native'
    rows, answers, memory = defaultdict(list), {}, defaultdict(list)
    resources = [p.relative_to(root).as_posix() for p in (root / 'assets').rglob('*') if p.is_file()]
    # Pipeline nodes are executable task definitions. The images, calibration
    # profiles and model weights must still be byte-identical in both roots.
    pipeline = {p for p in resources if p.startswith('assets/resource/pipeline/') and p.endswith('.json')}
    assets = set(resources) - pipeline
    source = [p.relative_to(root).as_posix() for p in (root / 'src/pcr_maa').rglob('*.py')]
    source.extend(pipeline)
    env = dict(benchmark=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               fixtures=digest_files(root, FRAMES.values()), assets=digest_files(root, assets),
               python=sys.version, platform=sys.platform, sdk=Library.version(), cv2=cv2.__version__,
               numpy=np.__version__, cpu_only=args.cpu, rounds=args.rounds, warmups=args.warmups)
    images = {key: native.read_image(root / name) for key, name in FRAMES.items()}

    def timed(key, fn, *values, **kwargs):
        start, cpu = time.perf_counter_ns(), time.process_time_ns()
        result = fn(*values, **kwargs)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        if key:
            rows[key].append(elapsed)
            rows[key + '.cpu'].append((time.process_time_ns() - cpu) / 1e6)
        return result

    def verify(key, result, expected=None):
        if expected is not None and result != expected:
            raise RuntimeError(f'{key} expected {expected!r}, got {result!r}')
        if answers.setdefault(key, result) != result:
            raise RuntimeError(f'Unstable output for {key}')

    class Frames(SavedImages):
        def screencap(self):
            image = super().screencap()
            self.copied = time.perf_counter_ns()
            return image

        def select(self, key):
            self.stages, self.stage, self.frame = [[images[key]]], 0, 0

    class Slots(CustomRecognition):
        def analyze(self, context, argv):
            reader = frame_recognition.same_frame_context(context, argv.image)
            fields = ClanPageFields()
            bosses = [fields.visible_boss_slot(reader, argv.image, n) for n in range(1, 5)]
            return self.AnalyzeResult([0, 0, 1, 1], dict(bosses=bosses))

    resource = timed('init.resource', native.load_resource, cpu_only=args.cpu)
    controller = Frames([[images['home']]])
    tasker = timed('init.bind', native.bind, resource, controller)
    tasker._resource_holder = resource
    diagnostics = None
    try:
        profile = json.loads((root / CALIBRATION / 'profile.json').read_bytes())
        nodes = {k: v for k, v in simulation_navigation_pipeline(profile).items()
                 if k.startswith(('CBNavRound', 'CBNavDefeated'))}
        for name, reader in [('BenchDaily', ActivityHomePage()), ('BenchClan', Slots())]:
            if not resource.register_custom_recognition(name, reader):
                raise RuntimeError(f'Cannot register {name}')
            nodes[name] = dict(recognition='Custom', custom_recognition=name, action='DoNothing',
                               timeout=0, pre_delay=0, post_delay=0, next=[])
        if not resource.override_pipeline(nodes):
            raise RuntimeError('Cannot configure offline recognizers')

        def endpoint(name):
            result = native.run_bounded(tasker, name, seconds=40)
            if not result['native_ok']:
                raise RuntimeError(f'Failed offline recognition {name}')
            return _detail(result['nodes'][-1]['recognition'])

        verify('home', timed('init.first_home', endpoint, 'BenchDaily'), {'page': 'home'})
        env['inference'] = _selected_inference_backend(native.RUNTIME / 'maa/maafw.log')
        for i in range(-args.warmups, args.rounds):
            controller.select('home')
            started = time.perf_counter_ns()
            job = native.wait_job(controller.post_screencap())
            finished = time.perf_counter_ns()
            if (not job.succeeded or not started <= controller.copied <= finished
                    or not np.array_equal(job.get(), images['home'])):
                raise RuntimeError('Invalid saved-image capture')
            if i >= 0:
                rows['capture.saved'].append((finished - started) / 1e6)
                # Includes SDK conversion and polling after Python copied the frame.
                # This is part of capture.saved and must never be added to it.
                rows['wait.after_frame_copy'].append((finished - controller.copied) / 1e6)
            home = timed('daily.home' if i >= 0 else None, endpoint, 'BenchDaily')
            verify('home', home, {'page': 'home'})
            controller.select('clan')
            result = timed('clan.slots' if i >= 0 else None, endpoint, 'BenchClan')
            slots = result['bosses']
            verify('clan', slots, [dict(boss=n, available=True, round=r)
                                   for n, r in enumerate((18, 19, 18, 19), 1)])
            if i >= 0:
                memory['daily_clan'].append(memory_bytes()[0])

        runtime = timed('init.scene', scene.MaaSceneRuntime, tasker)
        chars = timed('init.characters', MaaCharacters, tasker)
        pixels = timed('init.map_templates', NodePixels)
        diagnostics = ocr_diagnostics.FailureDiagnostics(args.output / 'failures', '0' * 32, 'labyrinth',
            ocr_diagnostics.fingerprints(native.RESOURCE)).attach(tasker)
        if diagnostics.error:
            raise RuntimeError(diagnostics.error)
        exclusive = getattr(frame_recognition, 'outer_frame_diagnostics', None)
        with exclusive(tasker) if exclusive else nullcontext():
            for i in range(-args.warmups, args.rounds):
                for key in SCENES:
                    controller.select(key)
                    result = timed('scene.' + key if i >= 0 else None, runtime.observe, probe_kinds=tuple(scene._RULES))
                    verify(key, result.kind, key)
                    if not np.array_equal(diagnostics.pending[-1][1], images[key]):
                        raise RuntimeError(f'Outer diagnostic frame changed for {key}')
                controller.select('opening')
                opening, _ = timed('labyrinth.opening' if i >= 0 else None, chars.run, 'Read',
                                   dict(mode='read', page='opening'))
                verify('opening', opening['page'], 'opening')
                cards = [r.get('character_id') for r in opening['cards'] if r['trusted']]
                if not cards:
                    raise RuntimeError('Opening roster not recognized')
                verify('cards', cards)
                groups = timed('labyrinth.nodes' if i >= 0 else None, pixels.collect, images['map'])
                facts = [[{k: row[k] for k in ('box', 'block_type', 'active', 'template')} for row in group]
                         for group in groups]
                if not facts:
                    raise RuntimeError('No nodes detected')
                verify('nodes', facts)
                if i >= 0:
                    memory['labyrinth'].append(memory_bytes()[0])
                print('round', i + 1, flush=True)
        if controller.clicks or controller.swipes:
            raise RuntimeError('Unexpected input in recognition benchmark')
        working, peak = memory_bytes()
    finally:
        if diagnostics is not None:
            diagnostics.finish(False)
        if not native.stop_tasker(tasker)['idle']:
            raise RuntimeError('Offline tasker failed to stop')
    return dict(environment=env, source_sha256=digest_files(root, source), observations=answers,
                metrics={k: summary(v) for k, v in rows.items()}, samples_ms=rows,
                working_bytes=working, peak_working_bytes=peak, working_samples_bytes=memory, clicks=0, swipes=0)


def summarize_trace(path):
    """Read only a closed log and its timestamped rotations, including startup."""
    if path.name != 'maafw.log' or not path.is_file():
        raise ValueError('Expected a completed maafw.log')
    sys.path.insert(0, str(ROOT / 'src'))
    from pcr_maa.labyrinth.timing import NativeTimingTrace, Timings
    # A live collector starts after existing bytes. Offline input starts at 0.
    reader = NativeTimingTrace(Timings(), None)
    reader.trace_path = path
    reader.finish_native_trace()
    return reader.performance_summary(from_log=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT, help='Trusted source checkout to import')
    parser.add_argument('--output', type=Path, required=True, help='New directory for logs and report')
    parser.add_argument('--compare', type=Path, help='Earlier report.json from this same script')
    parser.add_argument('--rounds', type=int, default=5)
    parser.add_argument('--warmups', type=int, default=1)
    parser.add_argument('--timeout', type=int, default=600)
    parser.add_argument('--cpu', action='store_true')
    parser.add_argument('--trace', type=Path, help='Read an existing maafw.log and its rotations, no replay')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.trace and (args.compare or args.root != ROOT or args.cpu):
        parser.error('--trace is independent of --root, --cpu and --compare')
    if not (1 <= args.rounds <= 100 and 0 <= args.warmups <= 10 and 1 <= args.timeout <= 7200):
        parser.error('Invalid rounds, warmups or timeout')
    pending = args.output / 'worker.json'
    if args.worker:
        report = summarize_trace(args.trace) if args.trace else measure(args)
        pending.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
        return
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / 'worker.log').open('wb') as log:
        child = subprocess.run([sys.executable, '-X', 'utf8', '-X', 'faulthandler', '-B', __file__,
                                *sys.argv[1:], '--worker'], stdout=log, stderr=subprocess.STDOUT,
                               timeout=args.timeout, check=False)
    if child.returncode:
        raise SystemExit(f'Worker exit {child.returncode}. See {log.name}')
    result = json.loads(pending.read_bytes())
    if args.compare:
        result['comparison'] = compare(json.loads(args.compare.read_bytes()), result)
    report = args.output / 'report.json'
    report.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(report)


if __name__ == '__main__':
    main()
