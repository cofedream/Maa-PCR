"""Install and supervise the optional, separately licensed Windows decision service."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import zipfile
from uuid import uuid4

from ..process_lifetime import kill_on_parent_exit


REVISION = '199453f649827867c3750dc76b5c174dd8bb4237'
RELEASE_URL = ('https://github.com/Lanly109/PCR_Labyrinth_Decision_System/'
               'releases/download/v1.1/labyrinth-windows-x64.zip')
ARCHIVE_SHA256 = 'fd6b75f005540f28da7fc73baec0eb16e6e20b828c7aae4f8501cd5c69254bcd'
PAYLOAD_SHA256 = 'ccd5273346c7268b347b42c87dd1e9f484d4307f386df826fc67fabc9d9b0612'
V10_REVISION = '3e6c31121b79d78ada5a68dd269254df30c1efce'
V10_PAYLOAD_SHA256 = '833f6768de6d575f4a63e3142e6fd05686ca04657e21e6b6dbb61e98cd8f7d6c'
# Server, model, Windows runtime and corresponding licence notices in the pinned ZIP.
_COMMON_FILES = (
    'DirectML-LICENSE', 'DirectML.dll', 'LICENSE', 'MICROSOFT-RUNTIME-SOURCE.txt',
    'ONNXRUNTIME-LICENSE', 'ONNXRUNTIME-THIRD-PARTY-NOTICES', 'THIRD_PARTY_NOTICES.txt',
    'concrt140.dll', 'config/labyrinth.json', 'data/game_catalog.json', 'labyrinth_server.exe',
    'models/critic.onnx', 'models/export_verification.json', 'models/manifest.json', 'models/metadata.json',
    'msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll', 'msvcp140_atomic_wait.dll',
    'msvcp140_codecvt_ids.dll', 'onnxruntime.dll', 'onnxruntime_providers_shared.dll',
    'third_party/THIRD_PARTY_NOTICES.txt', 'vccorlib140.dll', 'vcruntime140.dll',
    'vcruntime140_1.dll', 'vcruntime140_threads.dll',
)
PAYLOAD_FILES = tuple(sorted(_COMMON_FILES + ('models/transformer.onnx',)))
V10_PAYLOAD_FILES = tuple(sorted(_COMMON_FILES + ('models/context.onnx', 'models/decoder.onnx')))


class DecisionComponentError(RuntimeError):
    pass


def install_directory(repository):
    base = Path(repository).resolve() / '.runtime' / 'components' / 'labyrinth-decision'
    return base / 'releases' / REVISION


def component_directory(repository):
    destination = install_directory(repository)
    # Prefer the new release. A broken installation must fail verification
    # instead of silently running a different model.
    for revision in (REVISION, V10_REVISION):
        for parent in (destination.parent, destination.parent.parent):
            candidate = parent / revision
            if candidate.exists():
                return candidate
    return destination


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_payload(directory):
    # The native DLL loader searches beside the executable. Reject foreign files there.
    if directory.name == V10_REVISION:
        files, expected = V10_PAYLOAD_FILES, V10_PAYLOAD_SHA256
    else:
        files, expected = PAYLOAD_FILES, PAYLOAD_SHA256
    try:
        names = {p.name for p in directory.iterdir() if p.is_file()}
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise DecisionComponentError('labyrinth_decision_component_not_installed') from exc
    except PermissionError as exc:
        raise DecisionComponentError('decision_payload_access_denied') from exc
    if names != {name for name in files if '/' not in name}:
        raise DecisionComponentError('labyrinth_decision_component_file_set_changed')
    checksum = hashlib.sha256()
    for name in files:
        try:
            digest = _digest(directory / name)
        except PermissionError as exc:
            raise DecisionComponentError('decision_payload_access_denied') from exc
        except OSError as exc:
            raise DecisionComponentError('labyrinth_decision_component_file_missing:' + name) from exc
        checksum.update(f'{name} {digest}\n'.encode('ascii'))
    if checksum.hexdigest() != expected:
        raise DecisionComponentError('labyrinth_decision_component_revision_mismatch')


def install_archive(repository, archive):
    """Install only the pinned decision service from an official ZIP, atomically."""
    archive = Path(archive)
    destination = install_directory(repository)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        verify_payload(destination)
        return destination
    with archive.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != ARCHIVE_SHA256:
            raise DecisionComponentError('labyrinth_decision_archive_checksum_mismatch')
        # Python 3.13 creates TemporaryDirectory with an installer-only ACL on
        # Windows. A published executable must inherit the install root's ACL.
        staging = destination.parent / ('.install-' + uuid4().hex)
        staging.mkdir(mode=0o755)
        try:
            with zipfile.ZipFile(stream) as package:
                for name in PAYLOAD_FILES:
                    target = staging / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with package.open('windows-x64/' + name) as source, target.open('xb') as output:
                        shutil.copyfileobj(source, output)
            verify_payload(staging)
            try:
                staging.rename(destination)
            except OSError:
                if not destination.exists():
                    raise
                verify_payload(destination)
        finally:
            if staging.exists() and staging.resolve().parent == destination.parent.resolve():
                shutil.rmtree(staging)
    return destination


def natural_run_config(directory):
    config = json.loads((directory / 'config/labyrinth.json').read_text(encoding='utf-8-sig'))
    policies = config['policies']
    # Upstream path planning also reads opening filters even when reroll is disabled.
    policies['opening'].update(enabled=False, regions={}, boss_unit_ids={})
    policies['score_farm']['enabled'] = False
    policies['team']['battle_retry']['on_limit'] = 'manual'
    policies['team']['simulator'] = {'enabled': False, 'url': 'http://127.0.0.1:8080/simulate'}
    config['model']['use_gpu'] = False
    return config


class DecisionComponent:
    """Own one private loopback listener for the lifetime of a GUI run."""
    def __init__(self, repository, run_directory, *, startup_timeout=30):
        self.directory = component_directory(repository)
        self.run_directory = Path(run_directory).resolve()
        self.startup_timeout = startup_timeout
        self.port = None
        self._process = None
        self._lifetime = ExitStack()

    def __enter__(self):
        if self._process is not None:
            raise DecisionComponentError('labyrinth_decision_component_already_running')
        verify_payload(self.directory)
        permission_code = 'decision_payload_access_denied'
        try:
            config = natural_run_config(self.directory)
            permission_code = 'decision_work_directory_access_denied'
            self.run_directory.mkdir(parents=True, exist_ok=True)
            work = Path(tempfile.mkdtemp(prefix='decision-', dir=self.run_directory))
            config_file = work / 'labyrinth.json'
            config_file.write_text(json.dumps(config), encoding='utf-8')
            permission_code = 'decision_listener_access_denied'
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserve:
                reserve.bind(('127.0.0.1', 0))
                port = reserve.getsockname()[1]
            log = work / 'server.log'
            command = [str(self.directory / 'labyrinth_server.exe'), '--host', '127.0.0.1',
                       '--port', str(port), '--config', str(config_file)]
            # A decision child needs the Windows runtime and temp paths, never a login environment.
            environment = {k: v for k, v in os.environ.items() if k.upper() in
                           {'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'NUMBER_OF_PROCESSORS'}}
            permission_code = 'decision_work_directory_access_denied'
            with log.open('xb') as output:
                permission_code = 'decision_execute_access_denied'
                self._process = subprocess.Popen(command, cwd=work, stdout=output, stderr=subprocess.STDOUT,
                                                 stdin=subprocess.DEVNULL, env=environment,
                                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            permission_code = 'decision_job_access_denied'
            self._lifetime.enter_context(kill_on_parent_exit(self._process))
            marker = f'Listening on 127.0.0.1:{port}/labyrinth/decision'.encode()
            deadline = time.monotonic() + self.startup_timeout
            permission_code = 'decision_work_directory_access_denied'
            with log.open('rb') as reader:
                tail = b''
                while time.monotonic() < deadline:
                    if self._process.poll() is not None:
                        raise DecisionComponentError(f'labyrinth_decision_component_launch_failed: {log}')
                    tail += reader.read(65536)
                    if marker in tail:
                        self.port = port
                        return self
                    tail = tail[-len(marker):]
                    time.sleep(.1)
            raise DecisionComponentError(f'labyrinth_decision_component_start_timeout: {log}')
        except BaseException as exc:
            self.close()
            if isinstance(exc, PermissionError):
                raise DecisionComponentError(permission_code) from exc
            raise

    def close(self):
        try:
            if self._process is not None and self._process.poll() is None:
                self._process.terminate()
                try:
                    self._process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait(timeout=5)
        finally:
            self._lifetime.close()
            self._process = None
            self.port = None

    def __exit__(self, *_):
        self.close()
