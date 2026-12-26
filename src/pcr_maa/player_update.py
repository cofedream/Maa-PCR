"""Stable Maa-PCR Release updates; stdout is one JSON result, never game input."""
import argparse
from base64 import b64encode
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import BaseHandler, ProxyHandler, Request, build_opener, urlopen
from uuid import uuid4
import zipfile

from . import player_maintenance as maintenance

REPOSITORY = 'shiwandehongbai/Maa-PCR'
INDEX_NAME = 'update-index.json'
INDEX_URL = 'https://github.com/' + REPOSITORY + '/releases/latest/download/' + INDEX_NAME
MAX_METADATA = 1024 * 1024
TRANSIENT_CONNECTION_ERRORS = (ssl.SSLEOFError, ConnectionResetError, ConnectionAbortedError, TimeoutError)
BOOTSTRAP = ('scripts/player-update.py', 'scripts/player-maintenance.py',
    'scripts/recover-player-update.ps1',
    'src/pcr_maa/__init__.py', 'src/pcr_maa/player_update.py',
    'src/pcr_maa/player_maintenance.py')

# Load even older verified workers before acknowledging the GUI handoff.
WORKER_BOOTSTRAP = '''
import runpy, sys
from pathlib import Path
script, ready_name, *arguments = sys.argv[1:]
sys.argv = [script, *arguments]
main = runpy.run_path(script, run_name='pcr_update_worker')['main']
if not callable(main):
    raise TypeError('invalid_worker_entry')
ready = Path(ready_name)
pending = ready.with_suffix('.tmp')
with pending.open('x', encoding='ascii') as stream:
    stream.write('ready')
pending.replace(ready)
raise SystemExit(main())
'''


def _require(condition, error):
    maintenance._require(condition, error)


def _digest(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}', value) is not None


def _installed(player):
    player = maintenance._root(player)
    data = maintenance._path(player, maintenance.MANIFEST).read_bytes()
    manifest = maintenance._json(data)
    maintenance._rows(manifest)
    maintenance._version(manifest)
    return player, data, manifest


def _asset_url(url, tag, name):
    _require(type(url) is str, 'invalid_release_asset_url')
    parsed = urlsplit(url)
    _require(parsed.scheme == 'https' and parsed.netloc == 'github.com'
        and not parsed.query and not parsed.fragment
        and unquote(parsed.path) == '/' + REPOSITORY + '/releases/download/' + tag + '/' + name,
        'invalid_release_asset_url')
    return url


def validate_index(index, old_manifest_bytes):
    """Bind every selected file to this stable Release and the exact installed base."""
    _require(type(index) is dict and set(index) == {'schema_version', 'product', 'platform',
        'tag', 'version', 'revision', 'target_manifest_sha256', 'full', 'patches'}
        and type(index.get('schema_version')) is int and index['schema_version'] == 1
        and index.get('product') == maintenance.PRODUCT and index.get('platform') == 'win-x64'
        and type(index.get('tag')) is str and len(index['tag']) <= 96
        and re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', index['tag'])
        and index.get('version') == index['tag']
        and maintenance.valid_version_pair(index['version'], index['revision'])
        and _digest(index.get('target_manifest_sha256'))
        and type(index.get('patches')) is list and len(index['patches']) <= 1000,
        'invalid_update_index')
    seen, bases = set(), set()

    def asset(record, *, delta=False):
        keys = {'name', 'size', 'sha256'} | ({'base_revision', 'base_manifest_sha256'} if delta else set())
        _require(type(record) is dict and set(record) == keys and type(record.get('name')) is str
            and record['name'].lower().endswith('.zip') and '/' not in record['name']
            and type(record.get('size')) is int and 0 < record['size'] <= maintenance.MAX_PAYLOAD
            and _digest(record.get('sha256')), 'invalid_update_asset')
        maintenance._name(record['name'])
        _require(record['name'] not in seen, 'duplicate_update_asset')
        seen.add(record['name'])
        if delta:
            _require(type(record.get('base_revision')) is int
                and 0 < record['base_revision'] < index['revision']
                and _digest(record.get('base_manifest_sha256')), 'invalid_patch_base')
            base = (record['base_revision'], record['base_manifest_sha256'])
            _require(base not in bases, 'duplicate_patch_base')
            bases.add(base)
        url = 'https://github.com/' + REPOSITORY + '/releases/download/' + index['tag'] + '/' + quote(record['name'], safe='')
        return {**record, 'url': _asset_url(url, index['tag'], record['name']),
            'kind': 'delta' if delta else 'full'}

    full = asset(index['full'])
    patches = [asset(row, delta=True) for row in index['patches']]
    old = maintenance._json(old_manifest_bytes)
    maintenance._rows(old)
    installed = maintenance._version(old)
    base_hash = hashlib.sha256(old_manifest_bytes).hexdigest()
    selected = next((row for row in patches if row['base_revision'] == installed['revision']
        and row['base_manifest_sha256'] == base_hash), full)
    returning = maintenance.shop_preview_return(old, index['revision'])
    if returning:
        selected = full
    return {**({'preview_channel': maintenance.SHOP_PREVIEW} if maintenance.is_shop_preview(old) else {}),
        'status': 'update_available' if returning or index['revision'] > installed['revision'] else 'up_to_date',
        'current_revision': installed['revision'], 'current_version': installed['version'],
        'revision': index['revision'], 'version': index['version'], 'tag': index['tag'],
        'target_manifest_sha256': index['target_manifest_sha256'], 'asset': selected,
        'recovery_required': False}


class _SystemUpdateProxy(BaseHandler):
    """Resolve each HTTPS request through the GUI, including GitHub redirects."""

    def https_request(self, request):
        print('PCR_UPDATE_PROXY ' + request.full_url, file=sys.stderr, flush=True)
        reply = sys.stdin.readline(8192).strip()
        if reply == 'DIRECT':
            return request
        proxy = urlsplit(reply)
        _require(proxy.scheme in ('http', 'https') and proxy.hostname and not proxy.query
                 and not proxy.fragment and proxy.path in ('', '/'), 'system_update_proxy_failed')
        if proxy.username is not None:
            credentials = unquote(proxy.username) + ':' + unquote(proxy.password or '')
            request.add_unredirected_header('Proxy-Authorization', 'Basic ' + b64encode(
                credentials.encode('utf-8')).decode('ascii'))
        request.set_proxy(proxy.netloc.rsplit('@', 1)[-1], proxy.scheme)
        return request

    def http_request(self, request):
        raise ValueError('unsafe_update_redirect')


def _open(url, opener=None):
    for attempt in range(3):
        # Proxy resolution mutates the request. Start from the original URL on every attempt.
        request = Request(url, headers={'Accept': 'application/octet-stream',
            'User-Agent': 'Maa-PCR-player-updater/1'})
        try:
            response = (opener or urlopen)(request, timeout=30)
            break
        except HTTPError:
            raise
        except OSError as error:
            reason = error.reason if isinstance(error, URLError) else error
            if attempt == 2 or not isinstance(reason, TRANSIENT_CONNECTION_ERRORS):
                raise
            time.sleep(attempt + 1)
    final = urlsplit(response.geturl())
    allowed = {'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}
    if (final.scheme != 'https' or final.hostname not in allowed or final.username or final.password
        or final.netloc not in (final.hostname, str(final.hostname) + ':443')
        or (final.hostname == 'github.com' and not unquote(final.path).startswith('/' + REPOSITORY + '/releases/'))):
        response.close()
        raise ValueError('unsafe_update_redirect')
    return response


def _metadata(url, *, opener=None):
    with _open(url, opener) as response:
        data = response.read(MAX_METADATA + 1)
    _require(len(data) <= MAX_METADATA, 'update_metadata_too_large')
    return maintenance._json(data)


def check_update(player, *, opener=None):
    player, old_bytes, old = _installed(player)
    installed = maintenance._version(old)
    marker = maintenance._path(player, '.runtime/player-maintenance/update-in-progress.json', optional=True)
    if marker.exists():
        return {'status': 'recovery_required', 'current_revision': installed['revision'],
            'current_version': installed['version'], 'recovery_required': True}
    index = _metadata(INDEX_URL, opener=opener)
    return validate_index(index, old_bytes)


def validate_archive(player, archive, *, expected=None):
    """Validate before handoff and again outside the installation before committing."""
    player, old_bytes, old = _installed(player)
    old_rows = maintenance._rows(old)
    maintenance._verify(player, old_rows)
    archive = Path(archive).absolute()
    maintenance._root(archive.parent)
    _require(maintenance._plain(archive).st_size <= maintenance.MAX_ARCHIVE, 'archive_too_large')
    archive_sha256 = maintenance._sha(archive)
    with zipfile.ZipFile(archive) as source:
        names = {}
        folded = set()
        for info in source.infolist():
            name = info.filename
            if name not in (maintenance.MANIFEST, maintenance.PATCH):
                maintenance._name(name)
            _require(not info.is_dir() and not info.flag_bits & 1 and name.casefold() not in folded
                and maintenance.stat.S_IFMT(info.external_attr >> 16) in (0, maintenance.stat.S_IFREG),
                'invalid_archive_entry')
            names[name] = info
            folded.add(name.casefold())
        _require(0 < len(names) <= 50002 and maintenance.MANIFEST in names
            and names[maintenance.MANIFEST].file_size <= maintenance.MAX_JSON, 'archive_manifest_missing')
        new_bytes = source.read(maintenance.MANIFEST)
        new = maintenance._json(new_bytes)
        new_rows = maintenance._rows(new)
        version = maintenance._version(new)
        returning = maintenance.PATCH not in names and maintenance._preview_to_release(old, new)
        _require(returning or version['revision'] > maintenance._version(old)['revision'], 'update_not_newer')
        _require(old['layout'] == new['layout'], 'update_layout_mismatch')
        if expected is not None:
            _require(version['revision'] == expected['revision'] and version['version'] == expected['version']
                and hashlib.sha256(new_bytes).hexdigest() == expected['target_manifest_sha256'],
                'download_target_mismatch')
        delta = maintenance.PATCH in names
        changed = {name: row for name, row in new_rows.items() if old_rows.get(name) != row}
        if delta:
            _require(names[maintenance.PATCH].file_size <= maintenance.MAX_JSON, 'json_too_large')
            maintenance._patch(maintenance._json(source.read(maintenance.PATCH)), old, old_bytes, new, new_bytes)
        rows = changed if delta else new_rows
        _require(set(names) == set(rows) | {maintenance.MANIFEST}
            | ({maintenance.PATCH} if delta else set()), 'archive_inventory_mismatch')
        if expected is not None:
            _require(('delta' if delta else 'full') == expected['asset']['kind'], 'download_kind_mismatch')
        for name, row in new_rows.items():
            maintenance._path(player, name, optional=True)
            _require(name in old_rows or not (player / name).exists(), 'unowned_file_conflict')
            if name in rows:
                _require(names[name].file_size == row['size'], 'archive_size_mismatch')
                maintenance._verify_member(source, name, row)
        _require({'MFAAvalonia.exe', 'pcr-repository.txt', 'scripts/player-maintenance.py',
            'src/pcr_maa/player_maintenance.py'}.issubset(new_rows), 'update_payload_incomplete')
        binding = source.read('pcr-repository.txt') if 'pcr-repository.txt' in rows else (
            maintenance._path(player, 'pcr-repository.txt').read_bytes())
        _require(binding == maintenance._path(player, 'pcr-repository.txt').read_bytes(),
            'repository_binding_changed')
    current = maintenance._version(old)
    return {**({'preview_channel': maintenance.SHOP_PREVIEW} if returning else {}),
        'current_revision': current['revision'], 'current_version': current['version'],
        'revision': version['revision'], 'version': version['version'],
        'archive_kind': 'delta' if delta else 'full',
        'archive_sha256': archive_sha256,
        'manifest_sha256': hashlib.sha256(new_bytes).hexdigest()}


def download_update(player, *, opener=None):
    result = check_update(player, opener=opener)
    _require(result['status'] == 'update_available', 'no_update_available')
    player = maintenance._root(player)
    maintenance._path(player, '.runtime/player-maintenance/downloads/placeholder', optional=True)
    directory = player / '.runtime/player-maintenance/downloads' / ('download-' + uuid4().hex)
    directory.mkdir(parents=True)
    maintenance._root(directory)
    asset = result['asset']
    partial = directory / (asset['name'] + '.part')
    archive = directory / asset['name']
    count, digest = 0, hashlib.sha256()
    try:
        with _open(asset['url'], opener) as reader, partial.open('xb') as writer:
            while block := reader.read(1024 * 1024):
                count += len(block)
                _require(count <= asset['size'], 'download_size_mismatch')
                writer.write(block)
                digest.update(block)
                print(json.dumps({'phase': 'download', 'progress': int(count * 100 / asset['size']),
                    'bytes': count, 'total': asset['size']}), file=sys.stderr, flush=True)
        _require(count == asset['size'], 'download_size_mismatch')
        _require(digest.hexdigest() == asset['sha256'], 'download_hash_mismatch')
        validate_archive(player, partial, expected=result)
        os.replace(partial, archive)
    except BaseException:
        if partial.exists():
            partial.unlink()
        raise
    return {'status': 'downloaded', 'archive': str(archive), 'revision': result['revision'],
        'version': result['version'], 'tag': result['tag'], 'sha256': asset['sha256']}


def prepare_worker(player, archive=None, *, recover=False, parent_pid=None, temp_root=None,
        archive_sha256=None):
    _require(not recover or archive is None and archive_sha256 is None, 'conflicting_update_arguments')
    player = maintenance._root(player)
    sources = {}
    if not recover:
        _, manifest_bytes, manifest = _installed(player)
        rows = maintenance._rows(manifest)
        _require(archive is not None, 'update_archive_required')
        inspection = validate_archive(player, archive)
        _require(archive_sha256 is None or _digest(archive_sha256)
            and archive_sha256 == inspection['archive_sha256'], 'update_archive_changed')
    else:
        material = maintenance._recovery_material(player)
        _require(material is not None, 'no_recovery_needed')
        _, _, _, before, manifest_bytes, _, old, _ = material
        manifest = old
        rows = maintenance._rows(old)
        # Assemble one coherent old runtime, not a mix of partially upgraded DLLs.
        for name in rows:
            saved = maintenance._path(before, name, optional=True)
            sources[name] = saved if saved.exists() else maintenance._path(player, name)
    # Copy only inventory-verified program bytes, never private account state.
    copied = {name: row for name, row in rows.items()
        if name.startswith('runtime/python/') or name in BOOTSTRAP}
    _require(set(BOOTSTRAP).issubset(copied) and 'runtime/python/python.exe' in copied,
        'updater_bootstrap_missing')
    for name, row in copied.items():
        source = sources.get(name) or maintenance._path(player, name)
        _require(source.stat().st_size == row['size'] and maintenance._sha(source) == row['sha256'],
            'payload_hash_mismatch')
    temporary = Path(temp_root).absolute() if temp_root else Path(tempfile.gettempdir())
    try:
        temporary = maintenance._root(temporary)
    except FileNotFoundError:
        parent = maintenance._root(temporary.parent)
        _require(not parent.is_relative_to(player), 'updater_requires_external_workspace')
        temporary = parent / temporary.name
        temporary.mkdir(exist_ok=True)
        temporary = maintenance._root(temporary)
    _require(not temporary.is_relative_to(player), 'updater_requires_external_workspace')
    base = temporary / 'Maa-PCR-update'
    base.mkdir(exist_ok=True)
    maintenance._root(base)
    work = base / ('update-' + uuid4().hex)
    work.mkdir()
    for name in copied:
        destination = work / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sources.get(name) or maintenance._path(player, name), destination)
        maintenance._sync_file(destination)
    maintenance._verify(work, copied)
    packet, sha = None, None
    if archive is not None:
        packet = work / 'update.zip'
        _require(maintenance._plain(Path(archive).absolute()).st_size <= maintenance.MAX_ARCHIVE,
            'archive_too_large')
        shutil.copy2(Path(archive).absolute(), packet)
        maintenance._sync_file(packet)
        sha = maintenance._sha(packet)
        _require(sha == inspection['archive_sha256'], 'update_archive_changed')
    receipt = {'schema_version': 1, 'player': str(player), 'workspace': str(work),
        'python': 'runtime/python/python.exe', 'script': 'scripts/player-update.py',
        'files': list(copied.values()), 'base_manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest(),
        'base_revision': maintenance._version(manifest)['revision']}
    maintenance._path(player, '.runtime/player-maintenance/placeholder', optional=True)
    receipt_root = player / '.runtime/player-maintenance'
    receipt_root.mkdir(parents=True, exist_ok=True)
    recovery_script = receipt_root / 'recover-update.ps1'
    shutil.copy2(work / 'scripts/recover-player-update.ps1', recovery_script)
    maintenance._sync_file(recovery_script)
    recovery_launcher = receipt_root / 'recover-update.bat'
    recovery_launcher.write_text('@echo off\n'
        'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0recover-update.ps1" '
        '-Player "%~dp0..\\.."\n'
        'pause\n', encoding='ascii', newline='\r\n')
    maintenance._sync_file(recovery_launcher)
    temporary_receipt = receipt_root / ('external-updater-' + uuid4().hex + '.json')
    maintenance._save(temporary_receipt, receipt, durable=True)
    receipt_path = maintenance._path(player, '.runtime/player-maintenance/external-updater.json', optional=True)
    os.replace(temporary_receipt, receipt_path)
    return {'workspace': str(work), 'python': str(work / 'runtime/python/python.exe'),
        'script': str(work / 'scripts/player-update.py'), 'archive': str(packet) if packet else None,
        'archive_sha256': sha, 'recover': recover, 'parent_pid': parent_pid}


def validate_external_worker(player):
    """Verify the pre-update worker even if the installed interpreter cannot start."""
    player = maintenance._root(player)
    receipt = maintenance._read_json(maintenance._path(player,
        '.runtime/player-maintenance/external-updater.json'))
    _require(set(receipt) == {'schema_version', 'player', 'workspace', 'python', 'script', 'files',
        'base_manifest_sha256', 'base_revision'}
        and type(receipt['schema_version']) is int and receipt['schema_version'] == 1
        and receipt['player'] == str(player) and type(receipt['workspace']) is str
        and receipt['python'] == 'runtime/python/python.exe'
        and receipt['script'] == 'scripts/player-update.py'
        and _digest(receipt['base_manifest_sha256']) and type(receipt['base_revision']) is int
        and receipt['base_revision'] > 0, 'invalid_external_updater_receipt')
    material = maintenance._recovery_material(player)
    if material is not None:
        _, intent, _, _, _, _, old, _ = material
        _require(receipt['base_manifest_sha256'] == intent['old_manifest_sha256']
            and receipt['base_revision'] == maintenance._version(old)['revision'],
            'external_updater_base_mismatch')
    work = maintenance._root(receipt['workspace'])
    _require(not work.is_relative_to(player) and work.parent.name == 'Maa-PCR-update'
        and re.fullmatch('update-[0-9a-f]{32}', work.name), 'invalid_external_updater_workspace')
    rows = maintenance._rows({'layout': 'portable-offline-validation',
        'personal_settings_or_ledgers_included': False, 'files': receipt['files']})
    _require(set(BOOTSTRAP).issubset(rows) and 'runtime/python/python.exe' in rows
        and all(name.startswith('runtime/python/') or name in BOOTSTRAP for name in rows),
        'invalid_external_updater_inventory')
    maintenance._verify(work, rows)
    return {'workspace': str(work), 'python': str(work / receipt['python']),
        'script': str(work / receipt['script'])}


def launch_update(player, archive=None, *, recover=False, parent_pid=None, popen=None,
        archive_sha256=None):
    _require(parent_pid is None or type(parent_pid) is int and parent_pid > 0, 'invalid_parent_pid')
    parent_pid = os.getpid() if parent_pid is None else parent_pid
    _require(not recover or archive is None and archive_sha256 is None, 'conflicting_update_arguments')
    player = maintenance._root(player)
    if recover:
        _require(maintenance._path(player, '.runtime/player-maintenance/update-in-progress.json',
            optional=True).exists(), 'no_recovery_needed')
    external = maintenance._path(player, '.runtime/player-maintenance/external-updater.json', optional=True)
    bootstrap = (validate_external_worker(player) if recover and external.exists()
        else prepare_worker(player, archive, recover=recover, parent_pid=parent_pid,
            archive_sha256=archive_sha256))
    log_path = Path(bootstrap['workspace']) / ('worker-' + uuid4().hex + '.log')
    ready = log_path.with_suffix('.ready')
    command = [bootstrap['python'], '-X', 'utf8', '-B', '-c', WORKER_BOOTSTRAP,
        bootstrap['script'], str(ready), 'worker',
        '--player', str(maintenance._root(player))]
    if recover:
        command.append('--recover')
    else:
        command.extend(['--archive', bootstrap['archive'], '--archive-sha256', bootstrap['archive_sha256']])
    command.extend(['--parent-pid', str(parent_pid)])
    with log_path.open('xb') as log:
        process = (popen or subprocess.Popen)(command, cwd=bootstrap['workspace'], stdin=subprocess.DEVNULL,
            stdout=log, stderr=log, close_fds=True,
            creationflags=0x08000000 if os.name == 'nt' else 0)
    try:
        deadline = time.monotonic() + 30
        while not ready.exists():
            _require(process.poll() is None, 'installer_startup_failed')
            _require(time.monotonic() < deadline, 'installer_startup_timeout')
            time.sleep(0.05)
        _require(maintenance._plain(ready).st_size == 5
            and ready.read_bytes() == b'ready', 'invalid_installer_readiness')
    except Exception:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)
        raise
    return {'status': 'installer_started', 'worker_pid': process.pid,
        'log_path': str(log_path), 'gui_started': False}


def _parent_running(pid):
    if pid is None:
        return False
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            _require(ctypes.get_last_error() == 87, 'parent_process_inspection_failed')
            return False
        try:
            code = ctypes.c_ulong()
            _require(kernel.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code)),
                'parent_process_inspection_failed')
            return code.value == 259
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@contextmanager
def _worker_lock(player):
    player = maintenance._root(player)
    path = maintenance._path(player, '.runtime/player-maintenance/worker.lock', optional=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        if stream.seek(0, 2) == 0:
            stream.write(b'1')
            stream.flush()
        stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError('updater_worker_running') from error
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def run_worker(player, archive=None, *, recover=False, parent_pid=None, archive_sha256=None,
        process_probe=None, sleep=None, popen=None, wait_seconds=120):
    with _worker_lock(player):
        return _run_worker(player, archive, recover=recover, parent_pid=parent_pid,
            archive_sha256=archive_sha256, process_probe=process_probe, sleep=sleep,
            popen=popen, wait_seconds=wait_seconds)


def _suppress_restart_tasks(player):
    # Older GUI versions also consume this one-time flag after rollback.
    name = 'pcr-alpha-v1/appsettings.json'
    path = maintenance._path(player, name, optional=True)
    before = None
    if path.exists():
        _require(maintenance._plain(path).st_size <= maintenance.MAX_JSON, 'json_too_large')
        before = path.read_bytes()
    settings = maintenance._json(before) if before is not None else {}
    _require(all(value is None or type(value) is str for value in settings.values()),
        'invalid_global_configuration')
    if settings.get('NoAutoStart') == 'True':
        return
    settings['NoAutoStart'] = 'True'
    path.parent.mkdir(parents=True, exist_ok=True)
    maintenance._path(player, name, optional=True)
    temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write((json.dumps(settings, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
        maintenance._sync_file(temporary)
        current = maintenance._path(player, name, optional=True)
        _require((current.read_bytes() if current.exists() else None) == before,
            'restart_configuration_changed')
        maintenance._replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _run_worker(player, archive=None, *, recover=False, parent_pid=None, archive_sha256=None,
        process_probe=None, sleep=None, popen=None, wait_seconds=120):
    player = maintenance._root(player)
    probe, pause = process_probe or maintenance._processes, sleep or time.sleep
    _require(type(wait_seconds) is int and 0 <= wait_seconds <= 600, 'invalid_wait_seconds')
    deadline = time.monotonic() + wait_seconds
    while _parent_running(parent_pid) or probe(player):
        _require(time.monotonic() < deadline, 'player_exit_timeout')
        pause(0.5)
    if recover:
        result = maintenance.recover_update(player, process_probe=probe)
    else:
        _require(archive is not None and _digest(archive_sha256)
            and maintenance._sha(Path(archive)) == archive_sha256, 'update_archive_changed')
        validate_archive(player, archive)
        result = maintenance.apply_update(player, archive, process_probe=probe)
    _require(not probe(player), 'player_reopened_before_restart')
    _suppress_restart_tasks(player)
    _require(not probe(player), 'player_reopened_before_restart')
    executable = player / 'MFAAvalonia.exe'
    try:
        maintenance._plain(executable)
        (popen or subprocess.Popen)([str(executable)],
            cwd=str(player), stdin=subprocess.DEVNULL, close_fds=True,
            creationflags=0x08000000 if os.name == 'nt' else 0)
    except FileNotFoundError as error:
        error.update_stage = 'restart'
        raise
    return {**result, 'gui_started': True, 'game_tasks_started': False}


def _save_update_error(player, stage):
    try:
        player = maintenance._root(player)
        directory = maintenance._path(player, '.runtime/player-maintenance/placeholder',
                                      optional=True).parent
        directory.mkdir(parents=True, exist_ok=True)
        log = directory / ('updater-error-' + uuid4().hex + '.log')
        with log.open('x', encoding='utf-8') as stream:
            print('stage=' + stage, file=stream)
            traceback.print_exc(file=stream)
        return str(log)
    except (OSError, ValueError):
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('check', 'download', 'inspect', 'launch', 'worker', 'recover'):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument('--player', type=Path, required=True)
        if name in ('check', 'download'):
            command.add_argument('--system-proxy', action='store_true', help=argparse.SUPPRESS)
        if name == 'inspect':
            command.add_argument('--archive', type=Path, required=True)
        if name in ('launch', 'worker'):
            command.add_argument('--archive', type=Path)
            command.add_argument('--recover', action='store_true')
            command.add_argument('--parent-pid', type=int)
            command.add_argument('--archive-sha256')
        if name == 'worker':
            command.add_argument('--wait-seconds', type=int, default=120)
    args = parser.parse_args(argv)
    try:
        if args.command in ('check', 'download'):
            action = check_update if args.command == 'check' else download_update
            opener = build_opener(ProxyHandler({}), _SystemUpdateProxy()).open if args.system_proxy else None
            result = action(args.player, opener=opener)
        elif args.command == 'inspect':
            result = {'status': 'validated', **validate_archive(args.player, args.archive)}
        elif args.command == 'recover':
            result = launch_update(args.player, recover=True, parent_pid=os.getpid())
        elif args.command == 'launch':
            result = launch_update(args.player, args.archive, recover=args.recover, parent_pid=args.parent_pid,
                archive_sha256=args.archive_sha256)
        else:
            result = run_worker(args.player, args.archive, recover=args.recover,
                parent_pid=args.parent_pid, archive_sha256=args.archive_sha256, wait_seconds=args.wait_seconds)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    except HTTPError as error:
        if error.code == 429 or (error.code == 403 and error.headers.get('X-RateLimit-Remaining') == '0'):
            message = 'GitHub 暂时限流，请稍后重试'
            reset = error.headers.get('X-RateLimit-Reset', '')
            if re.fullmatch('[0-9]{1,10}', reset):
                retry = datetime.fromtimestamp(int(reset), timezone.utc).astimezone()
                message += '（可重试时间：' + retry.strftime('%Y-%m-%d %H:%M:%S %z') + '）'
        elif error.code == 404:
            message = 'GitHub 更新清单或更新包不存在，请稍后重试或导入离线更新包'
        else:
            message = 'GitHub 返回 HTTP ' + str(error.code) + '，请稍后重试或导入离线更新包'
        print(json.dumps({'status': 'failed', 'error': message}, ensure_ascii=False))
        return 1
    except (URLError, *TRANSIENT_CONNECTION_ERRORS):
        print(json.dumps({'status': 'failed', 'error': '无法连接 GitHub，请检查网络或导入离线更新包'}, ensure_ascii=False))
        return 1
    except Exception as error:
        code = str(error) if re.fullmatch('[a-z][a-z0-9_]{2,127}', str(error)) else type(error).__name__
        stage = getattr(error, 'update_stage', args.command)
        failure = {'status': 'failed', 'error': code}
        if isinstance(error, FileNotFoundError) or code in (
                'payload_missing', 'payload_hash_mismatch', 'installer_startup_failed'):
            failure['stage'] = stage
            if log_path := _save_update_error(args.player, stage):
                failure['log_path'] = log_path
        print(json.dumps(failure, ensure_ascii=False), flush=True)
        if args.command == 'worker':
            traceback.print_exc()
            sys.stderr.flush()
            if os.name == 'nt':
                import ctypes
                step = '重启客户端' if stage == 'restart' else '安装更新'
                log = ('更新记录：' + failure['log_path'] if 'log_path' in failure
                       else '更新记录目录：' + str(Path.cwd()))
                ctypes.windll.user32.MessageBoxW(None,
                    '更新未完成，请保留原程序目录。重新打开软件后查看版本；如提示更新中断，请先恢复更新。\n\n'
                    + '失败步骤：' + step + '\n错误：' + code + '\n' + log,
                    'Maa-PCR 更新失败', 0x00010010)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
