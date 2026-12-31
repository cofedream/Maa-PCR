"""Run the separately installed PCRCalculator 2.11.0 CN server on loopback."""
import hashlib
import http.client
import json
import math
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import subprocess
import tempfile
import threading
import time

from .ocr_diagnostics import _quota_lock
from .process_lifetime import kill_on_parent_exit


_SERVER = 'PCRCalculatorServer.exe'
_SERVER_HASH = 'ea42b58b951cb53fdf54174dd79423d6fb75a81f93dc3c7e9aa1f633bc312324'
_DICTIONARY = Path('Data/StreamingAssets/Datas/rainbow.json')
_DICTIONARY_HASH = '39a576fe1e034997e7f7cb47ae6fff12de7beb102065a8108ff02828a1f16771'
# SHA-256 of sorted "relative-path sha256\n" records for the release's Data,
# Models and classdata.tpk files, excluding Unity editor metadata.
_DATA_HASH = '93307afc2b5755b6f4ee8a3de084fe5095d0536edf54bae6d9d07855db672c81'
_DATA_SIZE = 8_227_888
_REQUEST_LIMIT = 2 * 1024 * 1024
_RESPONSE_LIMIT = 16 * 1024 * 1024
MAX_BATCH = 32
_LISTENING = re.compile(rb'Now listening on: http://127\.0\.0\.1:(\d{1,5})\s')
_BATTLE_FIELDS = frozenset('PlayerList GuildEnemyList WaveGroupId IsGuildBattle ToMaxUnitAttr BattleTime '
                           'IsAutoMode IsSetMode SetToggles IsSkipping CalcStats NeedOnceResult Settings '
                           'TalentSkillLevels TalentSkillNodeLevels MasterSkillNodeLevels RoleMastery'.split())
_UNIT_FIELDS = frozenset('unitId level rarity rank equipLevel skillLevel uniqueEqLv uniqueEq2Lv '
                         'exEquip exEquipLevel exEquipSubs playLoveDic'.split())
_RANDOM_FIELDS = frozenset('UseFixedRandomSeed RandomSeed ForceCritical_player ForceNoCritical_player '
                           'ForceNoCritical_enemy ForceIgnoreDodge_player ForceIgnoreDodge_enemy randomSpecialDatas'.split())


class CalculatorError(RuntimeError):
    pass


class CacheBusy(CalculatorError):
    pass


def _sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _installation_files(executable):
    exe = Path(executable).resolve(strict=True)
    if exe.name.casefold() != _SERVER.casefold() or exe.stat().st_size != 148_014_712:
        raise CalculatorError('请选择官方 v2.11.0 Windows 包中 server/PCRCalculatorServer.exe。')
    root = exe.parent
    dictionary = root / _DICTIONARY
    if not dictionary.is_file():
        dictionary = root.parent / 'PCRGuildCalculator_Data/StreamingAssets/Datas/rainbow.json'
    if not dictionary.is_file() or dictionary.stat().st_size != 20_472_511:
        raise CalculatorError('缺少官方 rainbow.json。请完整解压 v2.11.0 Windows 包，保留与 server 同级的 PCRGuildCalculator_Data。')
    files = [root / 'classdata.tpk']
    for folder in ('Data', 'Models'):
        files.extend(path for path in (root / folder).rglob('*')
                     if path.is_file() and path.suffix != '.meta' and path != root / _DICTIONARY)
    if len(files) != 37 or sum(path.stat().st_size for path in files) != _DATA_SIZE:
        raise CalculatorError('计算器数据文件与官方 v2.11.0 不符，请重新完整解压。')
    return exe, dictionary, sorted(files, key=lambda path: path.relative_to(root).as_posix())


def _check_install(executable, stage=None):
    try:
        exe, dictionary, files = _installation_files(executable)

        def checked_path(source, relative):
            if stage is None:
                return source
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            return target

        # Only launch the private copy whose digest we have actually read.
        if _sha256(checked_path(exe, _SERVER)) != _SERVER_HASH:
            raise CalculatorError('计算器程序的 SHA-256 与官方 v2.11.0 不符。')
        if _sha256(checked_path(dictionary, _DICTIONARY)) != _DICTIONARY_HASH:
            raise CalculatorError('rainbow.json 与官方 v2.11.0 客户端字典不符。')
        manifest = hashlib.sha256()
        for source in files:
            relative = source.relative_to(exe.parent).as_posix()
            digest = _sha256(checked_path(source, relative))
            manifest.update(f'{relative} {digest}\n'.encode())
        if manifest.hexdigest() != _DATA_HASH:
            raise CalculatorError('计算器资源校验失败，请重新完整解压官方 v2.11.0。')
    except OSError as exc:
        raise CalculatorError(f'无法读取或暂存计算器文件：{exc}') from exc


def verify_install(executable: Path) -> None:
    """Validate the executable, official client dictionary and server resources."""
    _check_install(executable)


def _version_settings(version):
    if not isinstance(version, str) or not re.fullmatch(r'[0-9]{12}', version):
        raise CalculatorError('请提供国服主库的 12 位资源版本。')
    return json.dumps(dict(CharacterVersionJP=10067700, BossVersionJP=10066500,
                           BossVersionCN=int(version), useJP=False, useQA=False,
                           useLatestProd=False, newAB=False))


def _numeric_values(value):
    """Only calculated numbers, numeric mappings and switches cross the wire."""
    if type(value) in (int, bool):
        return True
    if isinstance(value, list):
        return all(_numeric_values(item) for item in value)
    if isinstance(value, dict):
        return all((str(k).isascii() and str(k).isdecimal()
                    or k in ('slotLevel', 'enhanceLevel', 'Item1', 'Item2'))
                   and _numeric_values(item) for k, item in value.items())
    return False


def _valid_battle(row):
    players, settings = row.get('PlayerList'), row.get('Settings', {})
    return (not row.keys() - _BATTLE_FIELDS and row.get('IsGuildBattle') is True
            and isinstance(players, list) and len(players) == 5
            and all(isinstance(player, dict) and 'unitId' in player and not player.keys() - _UNIT_FIELDS
                    and all(_numeric_values(v) for v in player.values()) for player in players)
            and isinstance(settings, dict) and not settings.keys() - _RANDOM_FIELDS
            and all(_numeric_values(v) for v in settings.values())
            and all(_numeric_values(v) for k, v in row.items() if k not in ('PlayerList', 'Settings')))


def _launch(stage, cache, version_settings):
    if os.name != 'nt':
        raise CalculatorError('官方 v2.11.0 Windows 计算器需要在 Windows 下运行。')
    # Do not inherit .NET startup hooks, Kestrel endpoints or player credentials.
    env = {key: os.environ[key] for key in ('SystemRoot', 'WINDIR', 'SystemDrive')
           if key in os.environ}
    env.update({
        'PATH': str(Path(env.get('SystemRoot', 'C:/Windows')) / 'System32'),
        'USERPROFILE': str(stage), 'APPDATA': str(stage), 'LOCALAPPDATA': str(stage),
        'TEMP': str(stage), 'TMP': str(stage),
        'DOTNET_BUNDLE_EXTRACT_BASE_DIR': str(stage / 'dotnet-bundle'),
        'DOTNET_PROCESSOR_COUNT': '2', 'DOTNET_CLI_TELEMETRY_OPTOUT': '1',
        'PCRCALC_PERSISTENT_DATA_PATH': str(cache), 'PCRCALC_VERSION_DATA': version_settings,
        'Logging__LogLevel__Microsoft.Hosting.Lifetime': 'Information',
    })
    return subprocess.Popen([str(stage / _SERVER), '--server', '--host', '127.0.0.1', '--port', '0'],
                            cwd=stage, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)


def _listen_output(stream, ready):
    tail = b''
    reported = False
    while chunk := stream.read1(8192):
        if reported:
            continue
        tail += chunk
        found = _LISTENING.search(tail)
        if found and 0 < int(found[1]) <= 65535:
            ready.put(int(found[1]))
            reported = True
        elif any(msg.encode(encoding) in tail for msg in ('AB资源初始化失败', '数据初始化失败')
                 for encoding in ('utf-8', 'gb18030')):
            ready.put(None)
            reported = True
        tail = tail[-512:]


def _await_port(process, ready, deadline):
    # Kestrel publishes its own ephemeral port through this child's stdout.
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise CalculatorError(f'计算器在启动阶段退出，退出码 {process.returncode}。')
        try:
            port = ready.get(timeout=min(.1, max(0, deadline - time.monotonic())))
        except Empty:
            continue
        if port is None:
            raise CalculatorError('计算器资源初始化失败，请核对缓存、网络与国服版本。')
        return port
    raise CalculatorError('等待计算器启动超时。首次运行需要准备数据库和角色资源，可延长等待时间。')


def _post(port, payload, count, remaining):
    client = http.client.HTTPConnection('127.0.0.1', port, timeout=max(.01, remaining))
    try:
        client.request('POST', '/simulate', body=payload, headers={'Content-Type': 'application/json'})
        response = client.getresponse()
        if response.status != 200:
            raise CalculatorError(f'本地计算器返回 HTTP {response.status}。')
        if response.length is not None and response.length > _RESPONSE_LIMIT:
            raise CalculatorError('本地计算器响应过大。')
        data = response.read(_RESPONSE_LIMIT + 1)
        if len(data) > _RESPONSE_LIMIT:
            raise CalculatorError('本地计算器响应过大。')
        try:
            results = json.loads(data)
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise CalculatorError('本地计算器响应不是有效的 JSON。') from exc
        if (not isinstance(results, list) or len(results) != count
                or not all(isinstance(row, dict) and type(row.get('Success')) is bool for row in results)):
            raise CalculatorError('本地计算器返回的结果数量或格式有误。')
        return results
    finally:
        client.close()


def _exchange(process, ready, payload, count, deadline):
    port = _await_port(process, ready, deadline)
    # The socket timeout alone would restart on each arriving chunk.
    expired = threading.Event()

    def expire():
        expired.set()
        process.kill()

    watchdog = threading.Timer(max(0, deadline - time.monotonic()), expire)
    watchdog.daemon = True
    watchdog.start()
    try:
        return _post(port, payload, count, deadline - time.monotonic())
    except (OSError, http.client.HTTPException) as exc:
        if expired.is_set() or time.monotonic() >= deadline or isinstance(exc, TimeoutError):
            raise CalculatorError('本地计算器模拟超时。') from exc
        raise CalculatorError('本地计算器在返回完整响应之前断开。') from exc
    finally:
        watchdog.cancel()
        watchdog.join()


@contextmanager
def server_process(cache, executable, version_settings, deadline):
    """Own one verified local process. Its caller holds the shared cache lock."""
    directory = tempfile.TemporaryDirectory(prefix='.maa-sim-', dir=cache)
    try:
        stage = Path(directory.name)
        _check_install(executable, stage)
        if deadline <= time.monotonic():
            raise CalculatorError('准备计算器资源超时。')
        process = _launch(stage, cache, version_settings)
        ready = Queue(maxsize=1)
        reader = threading.Thread(target=_listen_output, args=(process.stdout, ready), daemon=True)
        try:
            with kill_on_parent_exit(process):
                reader.start()
                yield process, ready
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            if reader.ident is not None:
                reader.join()
            process.stdout.close()
    finally:
        # Windows can briefly retain a mapped DLL/executable after process exit.
        for delay in (0, .1, .3, 1):
            time.sleep(delay)
            try:
                directory.cleanup()
                break
            except PermissionError as exc:
                if delay == 1 or getattr(exc, 'winerror', None) not in (5, 32, 33):
                    raise


def _run_server(cache, executable, version_settings, payload, count, deadline):
    with server_process(cache, executable, version_settings, deadline) as (process, ready):
        return _exchange(process, ready, payload, count, deadline)


def run_batch(executable: Path, cache_dir: Path, version: str, requests: list[dict], *,
              timeout: float = 420) -> list[dict]:
    """Run a batch prepared by the clan calculator and return the official response rows."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise CalculatorError('计算器等待时间必须是有限的正数。')
    settings = _version_settings(version)
    if not isinstance(requests, list) or not requests or not all(isinstance(r, dict) for r in requests):
        raise CalculatorError('公会战模拟需要非空的战斗请求列表。')
    if len(requests) > MAX_BATCH:
        raise CalculatorError(f'每批最多模拟 {MAX_BATCH} 场。')
    try:
        if not all(_valid_battle(row) for row in requests):
            raise CalculatorError('请求必须只包含五人公会战的计算参数。')
        payload = json.dumps(requests, allow_nan=False, separators=(',', ':')).encode()
    except (TypeError, ValueError, RecursionError) as exc:
        raise CalculatorError('战斗请求无法编码为 JSON。') from exc
    if len(payload) > _REQUEST_LIMIT:
        raise CalculatorError('战斗请求过大，请缩小模拟批次。')
    cache = Path(cache_dir).resolve()
    try:
        cache.mkdir(parents=True, exist_ok=True)
        with ExitStack() as stack:
            try:
                stack.enter_context(_quota_lock(cache / '.maa-simulation.lock'))
            except (BlockingIOError, PermissionError) as exc:
                raise CalculatorError('计算器缓存正被占用或无法访问。') from exc
            return _run_server(cache, executable, settings, payload, len(requests), time.monotonic() + timeout)
    except OSError as exc:
        raise CalculatorError(f'无法运行本地计算器：{exc}') from exc
