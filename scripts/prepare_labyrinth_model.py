"""Check or transactionally update the local LimingjieNN battle model.

Use --verify --check-database to check the model and local character data
without contacting the game or updating the database. --update checks the
upstream desktop default and requires a local database.
--download only restores the pinned R3 when both installations are absent.
Bundled assets are read-only. Older private installations remain supported.
"""
import argparse
import hashlib
from http.client import HTTPException
import json
import math
import os
import re
from pathlib import Path
import sqlite3
import sys
import tempfile
from time import monotonic
import urllib.request
from uuid import uuid4
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from pcr_maa import player_maintenance as paths
from pcr_maa.labyrinth.battle_estimator import EstimationError, RELEASE, _JSON_DIGESTS
from pcr_maa.labyrinth.battle_inference import CANDIDATE_DB, CANDIDATE_SHA256, model_location
from pcr_maa.labyrinth import battle_update as updates

REVISION = updates.BASE_REVISION
ORIGIN = f'https://raw.githubusercontent.com/Flysky701/LimingjieNN/{REVISION}/models/{RELEASE}'
CATALOG = 'local-v2.json'
MAX_FILE_SIZE = 8 * 1024 * 1024
_CHECK_HINTS = {
    'model_update_index_invalid': '无法读取更新记录。请使用原 Windows 用户，或将完整程序包解压到新目录。',
    'bundled_model_invalid': '内置战斗模型不完整或无法读取，请重新完整解压 Maa-PCR 程序包。',
    'model_files_unreadable': '请用运行 Maa-PCR 的 Windows 用户检查模型文件是否可读，并重新核验。',
    'local_database_unavailable': '请先在 Maa-PCR 初始化本机角色资料，完成后再试。',
    'catalog_unavailable': '未能读取完整的本机角色资料。请确认资料初始化已完成。',
    'catalog_database_mismatch': '本次读取的资料与已核验的数据库不一致。请等待更新结束后重试。',
    'catalog_incompatible': '当前游戏数据超出此模型的支持范围。可先按原规则选队。',
}


class _ModelError(ValueError):
    """Bounded code without a server response, account data or local paths."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        raise _ModelError('model_download_redirect_refused')


def _read_file(path, name):
    try:
        paths._plain(path)
        with path.open('rb') as stream:
            return stream.read(MAX_FILE_SIZE + 1)
    except OSError as exc:
        raise _ModelError(f'model_file_unreadable:{name}') from exc


def _download(name):
    url = f'{ORIGIN}/{name}'
    with urllib.request.build_opener(_NoRedirect()).open(url, timeout=45) as response:
        if response.status != 200 or response.geturl() != url:
            raise _ModelError('unexpected_download_response')
        return response.read(MAX_FILE_SIZE + 1)


def _verified(name, data, expected):
    if len(data) > MAX_FILE_SIZE or hashlib.sha256(data).hexdigest() != expected:
        raise _ModelError(f'model_digest_mismatch:{name}')
    return data


def _files(fetch, catalog, *, pin=None):
    digests = pin.digests if pin else _JSON_DIGESTS
    # Validate the local input before any download, then trust only the
    # two fixed ONNX digests in the already authenticated manifest.
    if catalog is not None:
        yield CATALOG, _verified(CATALOG, _read_file(catalog, CATALOG), CANDIDATE_SHA256)
    manifest = _verified('manifest.json', fetch('manifest.json'), digests['manifest.json'])
    yield 'manifest.json', manifest
    weights = json.loads(manifest)['files']
    for name in ('feature_pack.json', 'golden_io.json'):
        yield name, _verified(name, fetch(name), digests[name])
    for name in ('tower_a.onnx', 'tower_b.onnx'):
        yield name, _verified(name, fetch(name), weights[name])


def _local_database():
    try:
        from pcr_data.settings import default_data_dir
        from pcr_maa.database import current_snapshot
        # DataSettings.load creates its cache root. A read-only verification
        # may only pass it an existing, local directory.
        snapshot = current_snapshot(paths._root(default_data_dir()))
    except (ImportError, OSError, ValueError, sqlite3.Error) as exc:
        raise _ModelError('local_database_unavailable') from exc
    if not (snapshot.version and snapshot.sha256 and snapshot.path and snapshot.facts):
        raise _ModelError('local_database_unavailable')
    return snapshot


def _selection_checks(pair, snapshot):
    # Golden rows only exercise one team at a time. Check dynamic batch axes,
    # both CN views, new characters, and the selector's independent readback.
    from pcr_maa.labyrinth.battle_search import Unavailable

    additions = set(pair.checks['static_only_ids'])
    roster = sorted(pair.catalog.rows['units'], key=lambda uid: (uid not in additions, uid))[:9]
    deadline = monotonic() + 12
    try:
        for difficulty in range(1, 6):
            context = dict(db_version=snapshot.version, difficulty=difficulty, area=1, quest_id=770120101,
                           owned_unit_ids=roster, relic_ids=[], mark_stacks=[0] * 5,
                           alpha_rupee=0, revive_available=False)
            _, result = pair.search(context, (), (), 64, deadline)
            if result['candidates'] != 64 or result['roster_covered'] != 9:
                raise _ModelError('model_update_incompatible')
    except Unavailable as exc:
        if str(exc) == 'model_timeout':
            raise _ModelError('model_runtime_check_failed:model_timeout') from exc
        raise _ModelError('model_update_incompatible') from exc


def _runtime_checks(folder, legacy, snapshot, pin=None):
    from pcr_maa.labyrinth.battle_estimator import BattleEstimator
    from pcr_maa.labyrinth.battle_search import ModelPair, _safe_error

    if snapshot is not None or legacy:
        options = {'pin': pin} if pin else {}
        pair = ModelPair(folder, snapshot=snapshot, **options) if snapshot is not None else ModelPair(folder)
        if pair.problem:
            raise _ModelError(f'model_runtime_check_failed:{pair.problem}')
        checks = pair.checks
    else:
        # The five-file runtime check requires neither a database nor a legacy
        # catalog. The seven golden cases use the original training features.
        try:
            checks = (BattleEstimator(folder, pin=pin) if pin else BattleEstimator(folder)).checks
        except EstimationError as exc:
            raise _ModelError(f'model_runtime_check_failed:{_safe_error(exc)}') from exc
    if checks.get('inference_verified') is not True or checks.get('golden_cases') != 7:
        raise _ModelError('model_runtime_check_failed:model_unverified')
    result = dict(golden_cases=checks['golden_cases'])
    if snapshot is not None:
        if checks.get('catalog_source') != 'database' or checks.get('db_version') != snapshot.version:
            raise _ModelError('model_runtime_check_failed:catalog_database_mismatch')
        if pin:
            _selection_checks(pair, snapshot)
        result.update(database_verified=True, db_version=snapshot.version,
                      units=len(pair.catalog.rows['units']), static_only_units=len(checks['static_only_ids']))
    return result


def _verify(folder, check_runtime, *, snapshot=None, check_database=False, bundled=False, pin=None):
    catalog = None
    try:
        paths._plain_directory_chain(folder)
        if not bundled and not pin:
            catalog = folder / CATALOG
            try:
                catalog.lstat()  # A dangling link must fail the normal path checks.
            except FileNotFoundError:
                catalog = None
        count = sum(1 for _ in _files(lambda name: _read_file(folder / name, name), catalog, pin=pin))
    except (OSError, ValueError) as exc:
        if bundled:
            raise _ModelError('bundled_model_invalid') from exc
        raise
    result = dict(model_source='bundled' if bundled else 'private',
                  files=count, golden_cases=None, database_verified=False, db_version=None,
                  legacy_catalog_version=CANDIDATE_DB if catalog is not None else None)
    if pin:
        result.update(model_source='updated', release=pin.release, revision=pin.revision)
    if check_database:
        snapshot = _local_database()
    if check_runtime or snapshot is not None:
        result.update(_runtime_checks(folder, catalog is not None, snapshot, pin))
    return result


def _location(root):
    try:
        return model_location(root)
    except EstimationError as exc:
        raise _ModelError('bundled_model_invalid') from exc


def prepare(root, *, source=None, catalog=None, download=False, check_runtime=False, check_database=False):
    root = paths._root(root)
    pins = updates.read_index(root)
    if pins is None:
        raise _ModelError('model_update_index_invalid')
    if pins:
        pin = pins[0]
        return 'verified', _verify(pin.folder(root), check_runtime, check_database=check_database, pin=pin)
    folder, location = _location(root)
    if location:
        return 'verified', _verify(folder, check_runtime, check_database=check_database,
                                   bundled=location == 'bundled')
    if not (source or download):
        raise _ModelError('model_not_installed')
    if root.is_relative_to(ROOT / 'assets') or any(
            p.match('assets/labyrinth/model') for p in (root, *root.parents)):
        raise _ModelError('invalid_installation_root')
    snapshot = _local_database() if check_database else None

    if download:
        fetch = _download
    else:
        upstream = paths._root(source)

        def fetch(name):
            return _read_file(upstream / name, name)

    if catalog is not None:
        catalog = paths._root(catalog.parent) / catalog.name
    files = dict(_files(fetch, catalog))
    for path in (folder.parent.parent, folder.parent):
        path.mkdir(exist_ok=True)
        paths._plain(path, directory=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        stage = Path(temp) / RELEASE
        stage.mkdir()
        for name, data in files.items():
            with (stage / name).open('xb') as output:
                output.write(data)
        checks = _verify(stage, check_runtime, snapshot=snapshot)
        if checks['files'] != len(files) or {p.name for p in stage.iterdir()} != files.keys():
            raise _ModelError('model_staging_changed')
        if _location(root)[1] is not None:
            raise _ModelError('model_destination_appeared')
        stage.rename(folder)
    return 'installed', checks


# The repository publishes multiple rounds, including experiments. Only the
# explicitly designated desktop default at one immutable commit is eligible.
_API = 'https://api.github.com/repos/Flysky701/LimingjieNN'
_RAW = 'https://raw.githubusercontent.com/Flysky701/LimingjieNN'
_PROTOCOL = 'limingjie_twotower_onnx_v3'


def _get(url, limit):
    try:
        request = urllib.request.Request(url, headers={'User-Agent': 'Maa-PCR-model-update'})
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=20) as response:
            if response.status != 200 or response.geturl() != url:
                raise _ModelError('model_update_unavailable')
            raw = response.read(limit + 1)
    except (OSError, HTTPException) as exc:
        raise _ModelError('model_update_unavailable') from exc
    if not raw or len(raw) > limit:
        raise _ModelError('model_update_catalog_invalid')
    return raw


def _default_release(readme):
    rows = [line.split('|') for line in readme.splitlines()
            if line.startswith('|') and '桌面默认内置' in line]
    if len(rows) != 1 or len(rows[0]) < 5 or rows[0][3].strip().strip('*') != '桌面默认内置':
        raise _ModelError('model_update_catalog_invalid')
    name = re.match(r'^\s*\*{0,2}\x60([a-z0-9_]{1,64})\x60', rows[0][1])
    if not name or not updates.RELEASE_NAME.fullmatch(name[1]) or rows[0][2].strip(' \x60') != _PROTOCOL:
        raise _ModelError('model_update_incompatible')
    return name[1]


def _remote():
    # The common no-change path must not depend on anonymous API quota.
    feed = _get('https://github.com/Flysky701/LimingjieNN/commits/main.atom', 524288)
    try:
        tree = ElementTree.fromstring(feed.decode('utf-8'))
        entry = tree.findtext('{http://www.w3.org/2005/Atom}entry/{http://www.w3.org/2005/Atom}id', '')
    except ElementTree.ParseError as exc:
        raise _ModelError('model_update_catalog_invalid') from exc
    commit = re.fullmatch('tag:github.com,2008:Grit::Commit/([a-f0-9]{40})', entry)
    if not commit:
        raise _ModelError('model_update_catalog_invalid')
    revision = commit[1]
    release = _default_release(_get(f'{_RAW}/{revision}/README.md', 524288).decode('utf-8'))
    origin = f'{_RAW}/{revision}/models/{release}'
    manifest = _get(f'{origin}/manifest.json', 524288)
    return release, revision, manifest


def _check_contract(manifest, baseline):
    # Names, shapes, types, outcome order and training vocabulary form one
    # contract. A future protocol requires a client-side adapter first.
    for key in ('format', 'opset_version', 'catalog_sha256', 'dimensions', 'outcome_names'):
        if manifest[key] != baseline[key]:
            raise _ModelError('model_update_incompatible')
    files = manifest['files']
    if set(files) != {'golden_io.json', 'tower_a.onnx', 'tower_b.onnx'} or not all(
            re.fullmatch('[a-f0-9]{64}', h) for h in files.values()):
        raise _ModelError('model_update_catalog_invalid')
    for tower in ('tower_a', 'tower_b'):
        row = manifest[tower]
        if (any(row[key] != baseline[tower][key] for key in
                ('file', 'input_names', 'output_names', 'inputs', 'outputs'))
                or row['sha256'] != files[tower + '.onnx']):
            raise _ModelError('model_update_incompatible')
    calibration = manifest['tower_b']['bucket_calibration']
    if calibration['buckets'].keys() != baseline['tower_b']['bucket_calibration']['buckets'].keys():
        raise _ModelError('model_update_incompatible')
    for fit in [calibration['global'], *calibration['buckets'].values()]:
        if (any(type(fit[k]) not in (float, int) or not math.isfinite(fit[k])
                for k in ('temperature', 'bias')) or fit['temperature'] <= 0):
            raise _ModelError('model_update_incompatible')
    if any(type(fit['count']) is not int or fit['count'] < 0 for fit in calibration['buckets'].values()):
        raise _ModelError('model_update_incompatible')


def _confirmed_snapshot(snapshot):
    fresh = _local_database()
    if (fresh.version, fresh.sha256, fresh.path) != (snapshot.version, snapshot.sha256, snapshot.path):
        raise _ModelError('model_update_conflict')


def _promote(root, pins, snapshot, pin, raw):
    origin = f'{_RAW}/{pin.revision}/models/{pin.release}'

    def fetch(name):
        return raw if name == 'manifest.json' else _get(f'{origin}/{name}', MAX_FILE_SIZE)

    files = dict(_files(fetch, None, pin=pin))
    # Bound the suite before handing off to the native inference worker.
    if len(paths._json(files['golden_io.json'])['cases']) != 7:
        raise _ModelError('model_update_incompatible')
    with updates._writer(root) as directory:
        if updates.read_index(root) != pins:
            raise _ModelError('model_update_conflict')
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        stage = Path(temp) / pin.slot
        stage.mkdir()
        for name, data in files.items():
            with (stage / name).open('xb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        checked = _verify(stage, True, snapshot=snapshot, pin=pin)
        if set(files) != {p.name for p in stage.iterdir()}:
            raise _ModelError('model_staging_changed')
        stage.rename(directory / pin.slot)
    # Check the actual final path before the single commit point. Interruption
    # or failed validation can at worst leave an unreferenced slot.
    installed = _verify(pin.folder(root), False, pin=pin)
    if installed['files'] != checked['files']:
        raise _ModelError('model_staging_changed')
    _confirmed_snapshot(snapshot)
    updates.publish(root, pins, (pin, *pins[:1]))
    return 'updated', checked


def _update(root):
    if root.is_relative_to(ROOT / 'assets') or any(
            p.match('assets/labyrinth/model') for p in (root, *root.parents)):
        raise _ModelError('invalid_installation_root')
    pins = updates.read_index(root)
    if pins is None:
        raise _ModelError('model_update_index_invalid')
    base, source = _location(root)
    if not source and not pins:
        return prepare(root, download=True, check_database=True)
    snapshot = _local_database()
    current = None
    for index, pin in enumerate(pins):
        try:
            current = _verify(pin.folder(root), True, pin=pin, snapshot=snapshot)
        except (OSError, ValueError) as exc:
            if str(exc).endswith(('model_timeout', 'catalog_database_mismatch', 'catalog_unavailable')):
                raise
            continue
        if index:
            _confirmed_snapshot(snapshot)
            updates.publish(root, pins, pins[index:])
            return 'restored', current
        break
    if current is None:
        if not source:
            raise _ModelError('model_update_rollback')
        current = _verify(base, True, snapshot=snapshot, bundled=source == 'bundled')
        if pins:
            _confirmed_snapshot(snapshot)
            updates.publish(root, pins, ())
            return 'restored', current
    name, revision, raw = _remote()
    digest = hashlib.sha256(raw).hexdigest()
    old_digest = pins[0].manifest if pins else _JSON_DIGESTS['manifest.json']
    if digest == old_digest:
        _confirmed_snapshot(snapshot)
        if updates.read_index(root) != pins:
            raise _ModelError('model_update_conflict')
        return 'current', current
    old_name, old_sha = (pins[0].release, pins[0].revision) if pins else (RELEASE, REVISION)
    if (revision == old_sha or digest == _JSON_DIGESTS['manifest.json']
            or int(updates.RELEASE_NAME.fullmatch(name)[1]) < int(updates.RELEASE_NAME.fullmatch(old_name)[1])):
        raise _ModelError('model_update_incompatible')
    comparison = paths._json(_get(f'{_API}/compare/{old_sha}...{revision}?per_page=1', MAX_FILE_SIZE))
    if comparison['status'] != 'ahead' or comparison['merge_base_commit']['sha'] != old_sha:
        raise _ModelError('model_update_incompatible')
    baseline = _verified('manifest.json', _read_file(base / 'manifest.json', 'manifest.json'),
                         _JSON_DIGESTS['manifest.json'])
    manifest = paths._json(raw)
    _check_contract(manifest, paths._json(baseline))
    pin = updates.Pin(name, revision, digest, manifest['files']['golden_io.json'], uuid4().hex)
    return _promote(root, pins, snapshot, pin, raw)


def update(root):
    try:
        return _update(paths._root(root))
    except _ModelError:
        raise
    except (LookupError, TypeError, ValueError, AttributeError, OverflowError, RecursionError) as exc:
        if str(exc) == 'model_update_conflict':
            raise _ModelError('model_update_conflict') from exc
        raise _ModelError('model_update_catalog_invalid') from exc
    except (OSError, HTTPException) as exc:
        raise _ModelError('model_update_failed') from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--update', action='store_true', help='check and activate a compatible upstream model')
    action.add_argument('--verify', action='store_true', help='check the existing installation, offline and read-only')
    action.add_argument('--source', type=Path, help='local upstream R3 model directory')
    action.add_argument('--download', action='store_true', help='obtain the five upstream files from the pinned commit')
    parser.add_argument('--catalog', type=Path, help='optional legacy CN 202612111840 schema-v2 feature catalog')
    parser.add_argument('--root', type=Path, default=ROOT, help='existing player or checkout root')
    parser.add_argument('--check-runtime', action='store_true', help='also load the CPU model and check its golden cases')
    parser.add_argument('--check-database', action='store_true',
                        help='include the runtime check and validate features from the verified local database')
    args = parser.parse_args(argv)
    if (args.verify or args.update) and args.catalog is not None:
        parser.error('verification and update do not take a catalog')
    try:
        if args.update:
            status, checks = update(args.root)
        else:
            status, checks = prepare(args.root, source=args.source, catalog=args.catalog, download=args.download,
                                     check_runtime=args.check_runtime, check_database=args.check_database)
    except (OSError, HTTPException, ValueError) as exc:
        # Do not echo local paths, proxy settings or arbitrary server error bodies.
        reason = str(exc) if isinstance(exc, _ModelError) else type(exc).__name__
        error = dict(status='failed', reason=reason)
        code = reason.removeprefix('model_runtime_check_failed:')
        if isinstance(exc, PermissionError) or code.startswith('model_file_unreadable:'):
            code = 'model_files_unreadable'
        if hint := _CHECK_HINTS.get(code):
            error['hint'] = hint
        print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(dict(status=status, release=RELEASE, revision=REVISION) | checks))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
