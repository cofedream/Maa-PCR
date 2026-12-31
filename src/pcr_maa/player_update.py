"""Stable Maa-PCR Release updates; stdout is one JSON result, never game input."""
import argparse
from base64 import b64encode
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from http.client import HTTPException
import ipaddress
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
from urllib.request import (BaseHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener,
    getproxies, proxy_bypass, urlopen)
from uuid import uuid4
import zipfile

from . import player_maintenance as maintenance

REPOSITORY = 'shiwandehongbai/Maa-PCR'
INDEX_NAME = 'update-index.json'
INDEX_URL = 'https://github.com/' + REPOSITORY + '/releases/latest/download/' + INDEX_NAME
MAX_METADATA = 1024 * 1024
TRANSIENT_CONNECTION_ERRORS = (ssl.SSLEOFError, ConnectionResetError, ConnectionAbortedError, TimeoutError)
GITHUB_UPDATE_HOSTS = frozenset(('github.com', 'release-assets.githubusercontent.com',
    'objects.githubusercontent.com'))
GITHUB_ACCELERATE_PREFIXES = (
    'https://gh-proxy.com/',
    'https://xsadwsd.kdns.fr/',
    'https://github.ednovas.xyz/',
    'https://fastgit.cc/',
    'https://ghproxy.imciel.com/',
)
ACCELERATE_MODES = ('auto', 'always', 'never')
# Keep the download command line far below the Windows CreateProcess limit of 32767
# characters: 16 prefixes of 512 characters cost at most 8528 characters, leaving
# more than 22000 for the interpreter, script and player paths.
MAX_ACCELERATE_PREFIX_LENGTH = 512
MAX_ACCELERATE_PREFIXES = 16
# Automatic mode probes GitHub itself before touching a third-party mirror: the
# first MiB of the asset must arrive within the probe timeout, which is roughly
# 100 KiB/s. Slower than that means a patch would take far too long.
DIRECT_PROBE_BYTES = 1024 * 1024
DIRECT_PROBE_CHUNK = 256 * 1024
DIRECT_PROBE_TIMEOUT = 10
DIRECT_DOWNLOAD_SITE = 'direct'
PREFERRED_DOWNLOAD_SITE = '.runtime/player-maintenance/accelerate-preferred.json'
DOWNLOAD_DIRECTORY = '.runtime/player-maintenance/downloads'
DOWNLOAD_FAILURE_CODES = ('accelerate_sites_failed', 'direct_download_failed')
ACCELERATE_PREFIX_CODES = ('invalid_accelerate_prefix', 'too_many_accelerate_prefixes')
DOWNLOAD_REASON_TEXT = {
    'connection_failed': '连接失败',
    'timeout': '连接超时',
    'tls_failed': 'TLS 连接失败',
    'unsafe_update_redirect': '重定向被拒绝',
    'invalid_release_asset_url': '下载地址无效',
    'unexpected_range_response': '续传响应无效',
    'download_size_mismatch': '大小不符',
    'download_hash_mismatch': 'SHA256 不符',
    'download_target_mismatch': '目标清单不匹配',
    'download_kind_mismatch': '更新包类型不匹配',
    'invalid_archive': '更新包无效',
    'archive_too_large': '更新包过大',
    'invalid_archive_entry': '更新包条目无效',
    'archive_manifest_missing': '更新包清单缺失',
    'update_not_newer': '更新包版本未提升',
    'update_layout_mismatch': '更新包布局不匹配',
    'archive_inventory_mismatch': '更新包内容不一致',
    'archive_size_mismatch': '更新包文件大小不符',
    'archive_hash_mismatch': '更新包文件哈希不符',
    'update_payload_incomplete': '更新包不完整',
    'repository_binding_changed': '仓库绑定已变化',
}
ACCELERATE_PATH_SEGMENT = re.compile(r'[A-Za-z0-9._~-]+')
HOST_LABEL = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?')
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


def _release_asset_url(url):
    """Strict this-repository Release asset URL shape; no prefix is accepted."""
    if type(url) is not str:
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    base = '/' + REPOSITORY + '/releases/download/'
    path = unquote(parsed.path)
    if (parsed.scheme != 'https' or parsed.netloc != 'github.com'
            or parsed.query or parsed.fragment or not path.startswith(base)):
        return False
    parts = path[len(base):].split('/')
    return (len(parts) == 2 and re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', parts[0]) is not None
        and bool(parts[1]) and parts[1].lower().endswith('.zip'))


def validate_accelerate_prefix(value):
    """Accept only https://host/ or https://host/one-segment/ for a public host."""
    _require(type(value) is str and bool(value) and value == value.strip()
        and not any(char.isspace() or ord(char) < 32 for char in value)
        and not any(char in value for char in '?#\\')
        and len(value) <= MAX_ACCELERATE_PREFIX_LENGTH, 'invalid_accelerate_prefix')
    _require(value.startswith('https://'), 'invalid_accelerate_prefix')
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
    except ValueError:
        raise ValueError('invalid_accelerate_prefix') from None
    _require(parsed.scheme == 'https' and parsed.username is None and parsed.password is None
        and '@' not in parsed.netloc and not parsed.query and not parsed.fragment
        and type(host) is str and bool(host) and not host.endswith('.'),
        'invalid_accelerate_prefix')
    try:
        port = parsed.port
    except ValueError:
        raise ValueError('invalid_accelerate_prefix') from None
    _require(port in (None, 443), 'invalid_accelerate_prefix')
    host_lower = host.lower()
    bracketed = ('[' + host_lower + ']') if ':' in host_lower else host_lower
    _require(parsed.netloc.lower() in (bracketed, bracketed + ':443'),
        'invalid_accelerate_prefix')
    _require(host_lower != 'localhost' and not host_lower.endswith('.localhost'),
        'invalid_accelerate_prefix')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split('.')
        _require(len(host) <= 253 and all(HOST_LABEL.fullmatch(label) for label in labels)
            and not all(re.fullmatch(r'0x[0-9a-f]+|[0-9]+', label, re.IGNORECASE)
                for label in labels), 'invalid_accelerate_prefix')
    else:
        mapped = getattr(address, 'ipv4_mapped', None)
        _require(all(not (item.is_private or item.is_loopback or item.is_link_local
            or item.is_unspecified or item.is_multicast or item.is_reserved)
            for item in (address, mapped) if item is not None), 'invalid_accelerate_prefix')
    path = parsed.path
    _require(path.startswith('/') and path.endswith('/'), 'invalid_accelerate_prefix')
    if path != '/':
        segment = path[1:-1]
        decoded = unquote(segment)
        _require(bool(segment) and '/' not in segment and ACCELERATE_PATH_SEGMENT.fullmatch(segment)
            is not None and decoded not in ('.', '..') and '/' not in decoded
            and '\\' not in decoded, 'invalid_accelerate_prefix')
    return value


def validate_accelerate_prefixes(values):
    """Validate a list of user prefixes as one unit; reject any invalid entry."""
    if values is None:
        return ()
    _require(isinstance(values, (list, tuple)), 'invalid_accelerate_prefix')
    prefixes = []
    for value in values:
        prefix = validate_accelerate_prefix(value)
        if prefix not in prefixes:
            prefixes.append(prefix)
    _require(len(prefixes) <= MAX_ACCELERATE_PREFIXES, 'too_many_accelerate_prefixes')
    return tuple(prefixes)


def accelerate_candidates(custom=()):
    """Built-in accelerator order, then validated custom prefixes, deduplicated."""
    candidates = []
    for prefix in (*GITHUB_ACCELERATE_PREFIXES, *validate_accelerate_prefixes(custom)):
        if prefix not in candidates:
            candidates.append(prefix)
    return tuple(candidates)


def accelerate_url(prefix, url):
    """Prefix a strict this-repository Release asset URL; never relax its checks."""
    prefix = validate_accelerate_prefix(prefix)
    _require(_release_asset_url(url), 'invalid_release_asset_url')
    combined = prefix + url
    parsed = urlsplit(combined)
    _require(parsed.scheme == 'https' and parsed.hostname == urlsplit(prefix).hostname
        and parsed.username is None and parsed.password is None and parsed.port in (None, 443),
        'invalid_release_asset_url')
    return combined


def _environment_proxy(url):
    parsed = urlsplit(url)
    if not parsed.hostname or proxy_bypass(parsed.hostname):
        return None
    proxies = getproxies()
    return proxies.get(parsed.scheme) or proxies.get('all') or None


def _accelerate_enabled(mode, url, *, proxy_resolver=None):
    _require(mode in ACCELERATE_MODES, 'invalid_accelerate_mode')
    if mode == 'never':
        return False
    if mode == 'always':
        return True
    resolved = proxy_resolver(url) if proxy_resolver is not None else _environment_proxy(url)
    return resolved is None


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

    def resolve(self, url):
        """Ask the GUI which proxy this URL uses; None means DIRECT."""
        print('PCR_UPDATE_PROXY ' + url, file=sys.stderr, flush=True)
        reply = sys.stdin.readline(8192).strip()
        if reply == 'DIRECT':
            return None
        proxy = urlsplit(reply)
        _require(proxy.scheme in ('http', 'https') and proxy.hostname and not proxy.query
                 and not proxy.fragment and proxy.path in ('', '/'), 'system_update_proxy_failed')
        return reply

    def https_request(self, request):
        reply = self.resolve(request.full_url)
        if reply is None:
            return request
        proxy = urlsplit(reply)
        if proxy.username is not None:
            credentials = unquote(proxy.username) + ':' + unquote(proxy.password or '')
            request.add_unredirected_header('Proxy-Authorization', 'Basic ' + b64encode(
                credentials.encode('utf-8')).decode('ascii'))
        request.set_proxy(proxy.netloc.rsplit('@', 1)[-1], proxy.scheme)
        return request

    def http_request(self, request):
        raise ValueError('unsafe_update_redirect')


def _safe_update_target(url, allowed):
    """One redirect hop or the final URL: https, allowed host, no credentials, default port."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    hostname = parsed.hostname
    bracketed = (('[' + hostname + ']') if hostname and ':' in hostname else hostname or '').lower()
    if (parsed.scheme != 'https' or hostname not in allowed
            or parsed.username is not None or parsed.password is not None
            or port not in (None, 443)
            or parsed.netloc.lower() not in (bracketed, bracketed + ':443')):
        return False
    # A hop back to github.com must still address this repository's releases.
    return not (hostname == 'github.com'
        and not unquote(parsed.path).startswith('/' + REPOSITORY + '/releases/'))


class _UpdateRedirectHandler(HTTPRedirectHandler):
    """Validate every hop; the default handler only rejects non-http(s) schemes.

    Without this an untrusted mirror could bounce the updater through arbitrary
    intermediate hosts, including http:// and private addresses, before landing
    on an allowed host.
    """

    def __init__(self, allowed):
        super().__init__()
        self._allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _require(_safe_update_target(newurl, self._allowed), 'unsafe_update_redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _direct_opener(allowed):
    """Accelerated transport: no proxy at all, and every redirect hop is validated."""
    return build_opener(ProxyHandler({}), _UpdateRedirectHandler(allowed)).open


def _open(url, opener=None, *, accelerate_prefix=None, direct_opener=None, attempts=None, timeout=None,
        headers=None):
    allowed = set(GITHUB_UPDATE_HOSTS)
    if accelerate_prefix is None:
        transport = opener or urlopen
        attempts = 3 if attempts is None else attempts
        timeout = 30 if timeout is None else timeout
    else:
        prefix = validate_accelerate_prefix(accelerate_prefix)
        prefix_host = urlsplit(prefix).hostname
        _require(type(url) is str, 'invalid_release_asset_url')
        try:
            request_url = urlsplit(url)
            request_port = request_url.port
        except ValueError:
            raise ValueError('invalid_release_asset_url') from None
        _require(request_url.scheme == 'https' and request_url.hostname == prefix_host
            and request_url.username is None and request_url.password is None
            and request_port in (None, 443), 'unsafe_update_redirect')
        _require(url.startswith(prefix) and _release_asset_url(url[len(prefix):]),
            'invalid_release_asset_url')
        allowed.add(prefix_host)
        transport = direct_opener or _direct_opener(allowed)
        attempts = 1 if attempts is None else attempts
        timeout = 10 if timeout is None else timeout
    request_headers = {'Accept': 'application/octet-stream',
        'User-Agent': 'Maa-PCR-player-updater/1'}
    if headers is not None:
        _require(type(headers) is dict and all(type(key) is str
            and re.fullmatch(r'[A-Za-z][A-Za-z0-9-]*', key) is not None
            and type(value) is str and '\r' not in value and '\n' not in value
            for key, value in headers.items()), 'invalid_request_header')
        request_headers.update(headers)
    for attempt in range(attempts):
        # Proxy resolution mutates the request. Start from the original URL on every attempt.
        request = Request(url, headers=dict(request_headers))
        try:
            response = transport(request, timeout=timeout)
            break
        except HTTPError:
            raise
        except OSError as error:
            reason = error.reason if isinstance(error, URLError) else error
            if attempt == attempts - 1 or not isinstance(reason, TRANSIENT_CONNECTION_ERRORS):
                raise
            time.sleep(attempt + 1)
    if not _safe_update_target(response.geturl(), allowed):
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


def _failure_code(value):
    return type(value) is str and re.fullmatch('[a-z][a-z0-9_]{2,127}', value) is not None


def _failure_reason_text(reason):
    if type(reason) is str and reason.startswith('http_'):
        return 'HTTP ' + reason[5:]
    return DOWNLOAD_REASON_TEXT.get(reason, '下载失败')


def _download_failure_message(code, failures):
    details = []
    for host, reason in failures:
        detail = str(host) + '（' + _failure_reason_text(reason) + '）'
        if detail not in details:
            details.append(detail)
    tried = '、'.join(details)
    if code == 'accelerate_sites_failed':
        message = '所有 GitHub 加速站均失败'
        if tried:
            message += '（已尝试：' + tried + '）'
        return message + '；回退到 GitHub 也未能下载更新包，请检查网络、切换加速模式或导入离线更新包'
    message = '无法从 GitHub 下载更新包'
    if tried:
        message += '（已尝试：' + tried + '）'
    return message + '，请检查网络或导入离线更新包'


def _accelerate_prefix_message(code):
    if code == 'too_many_accelerate_prefixes':
        return '自定义加速前缀最多 %d 个，请删减后重试' % MAX_ACCELERATE_PREFIXES
    return ('自定义加速前缀格式不合法，请按 https://主机/ 或 https://主机/单段路径/ 填写，每行一个，'
            '单个不超过 %d 个字符' % MAX_ACCELERATE_PREFIX_LENGTH)


def _connection_failure_reason(error):
    if isinstance(error, HTTPError):
        return 'http_' + str(error.code)
    if isinstance(error, TimeoutError):
        return 'timeout'
    if isinstance(error, URLError):
        if isinstance(error.reason, TimeoutError):
            return 'timeout'
        if isinstance(error.reason, ssl.SSLError):
            return 'tls_failed'
        return 'connection_failed'
    if isinstance(error, ssl.SSLError):
        return 'tls_failed'
    return 'connection_failed'


def _response_status(response):
    status = getattr(response, 'status', None)
    if type(status) is not int:
        status = getattr(response, 'code', None)
    if type(status) is int:
        return status
    headers = getattr(response, 'headers', None)
    if headers is not None and hasattr(headers, 'get') and headers.get('Content-Range'):
        return 206
    return 200


def _response_validator(response):
    """Strong-ish validator for If-Range: ETag when usable, else Last-Modified."""
    headers = getattr(response, 'headers', None)
    if headers is None or not hasattr(headers, 'get'):
        return None
    for name in ('ETag', 'Last-Modified'):
        value = headers.get(name)
        if (type(value) is str and 0 < len(value) <= 256
                and all(32 <= ord(char) < 127 for char in value)):
            return value
    return None


def _download_site_host(site):
    return 'github.com' if site == DIRECT_DOWNLOAD_SITE else urlsplit(site).hostname


def _mirror_order(candidates, preferred):
    # Only a remembered accelerator prefix is promoted; direct is decided separately.
    mirrors = [prefix for prefix in candidates if prefix != preferred]
    return ([preferred] if preferred in candidates else []) + mirrors


def _download_site_order(candidates, preferred):
    return _mirror_order(candidates, preferred) + [DIRECT_DOWNLOAD_SITE]


def _direct_download_works(url, size, *, opener=None):
    """Probe GitHub itself: the first MiB must arrive within the probe timeout.

    Automatic mode uses this to keep traffic off third-party mirrors whenever
    GitHub can still serve the asset at a usable rate. Reachability alone is not
    enough: a slow link would pass it and then stall the real download. Never
    raises, never writes a file and never emits progress.
    """
    expected = min(DIRECT_PROBE_BYTES, size)
    deadline = time.monotonic() + DIRECT_PROBE_TIMEOUT
    try:
        response = _open(url, opener, attempts=1, timeout=DIRECT_PROBE_TIMEOUT,
            headers={'Range': 'bytes=0-' + str(expected - 1)})
    except (HTTPError, URLError, OSError, HTTPException, ValueError):
        return False
    try:
        if _response_status(response) not in (200, 206):
            return False
        # A socket timeout limits idle time, not the duration of a slow stream.
        read = getattr(response, 'read1', response.read)
        count = 0
        while count < expected and time.monotonic() < deadline:
            block = read(min(DIRECT_PROBE_CHUNK, expected - count))
            if not block:
                return False
            count += len(block)
        return count >= expected and time.monotonic() <= deadline
    except (OSError, HTTPException):
        return False
    finally:
        response.close()


def _preferred_download_site(player, candidates):
    """Last successful site, or None when missing, corrupt, unreadable or stale."""
    try:
        path = maintenance._path(player, PREFERRED_DOWNLOAD_SITE, optional=True)
        if not path.exists():
            return None
        _require(maintenance._plain(path).st_size <= maintenance.MAX_JSON, 'json_too_large')
        record = maintenance._json(path.read_bytes())
    except (OSError, ValueError):
        return None
    prefix = record.get('prefix')
    if (type(record.get('schema_version')) is not int or record['schema_version'] != 1
            or type(prefix) is not str):
        return None
    return prefix if prefix == DIRECT_DOWNLOAD_SITE or prefix in candidates else None


def _remember_download_site(player, site):
    """Best-effort atomic memory of the last fully validated download site."""
    temporary = None
    try:
        path = maintenance._path(player, PREFERRED_DOWNLOAD_SITE, optional=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
        with temporary.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump({'schema_version': 1, 'prefix': site}, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    except (OSError, ValueError):
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _report_download(count, total, mirror):
    print(json.dumps({'phase': 'download', 'progress': int(count * 100 / total),
        'bytes': count, 'total': total, 'mirror': mirror}), file=sys.stderr, flush=True)


def _partial_state_path(partial):
    return partial.with_name(partial.name + '.json')


def _discard_partial(partial):
    """Drop retained bytes together with the record of which site produced them."""
    for path in (partial, _partial_state_path(partial)):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _retain_partial(partial, asset):
    """Keep only an incomplete prefix that can still be resumed from the same site."""
    try:
        if partial.is_file() and 0 < maintenance._plain(partial).st_size < asset['size']:
            return
    except (OSError, ValueError):
        pass
    _discard_partial(partial)


def _read_partial_state(partial, asset, sites):
    """Retained bytes count only for this exact asset and a site still in this order."""
    state = _partial_state_path(partial)
    try:
        if not partial.is_file() or not state.is_file():
            return None
        if not 0 < maintenance._plain(partial).st_size < asset['size']:
            return None
        _require(maintenance._plain(state).st_size <= maintenance.MAX_JSON, 'json_too_large')
        record = maintenance._json(state.read_bytes())
    except (OSError, ValueError):
        return None
    validator = record.get('validator')
    if (type(record.get('schema_version')) is not int or record['schema_version'] != 1
            or record.get('asset') != asset['name'] or type(record.get('size')) is not int
            or record['size'] != asset['size'] or record.get('sha256') != asset['sha256']
            or record.get('site') not in sites
            or (validator is not None and type(validator) is not str)):
        return None
    return record


def _write_partial_state(partial, asset, site, validator):
    """Record the site and validator before reading the body, so a killed process can resume."""
    state = _partial_state_path(partial)
    temporary = None
    try:
        temporary = state.with_name(state.name + '.' + uuid4().hex + '.tmp')
        with temporary.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump({'schema_version': 1, 'asset': asset['name'], 'size': asset['size'],
                'sha256': asset['sha256'], 'site': site, 'validator': validator}, stream,
                ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, state)
        temporary = None
    except (OSError, ValueError):
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _prune_downloads(downloads, partial):
    """Remove earlier run directories and every retained partial except this asset's."""
    keep = (partial.name, _partial_state_path(partial).name)
    try:
        for entry in downloads.iterdir():
            if entry.name in keep:
                continue
            if entry.is_dir():
                if entry.name.startswith('download-'):
                    shutil.rmtree(entry, ignore_errors=True)
            elif entry.name.endswith(('.part', '.part.json')):
                entry.unlink(missing_ok=True)
    except OSError:
        pass


def _download_site(player, result, asset, site, *, opener, direct_opener, partial, resume=None):
    """Download and validate one site; return None on success or a short failure reason."""
    url = asset['url'] if site == DIRECT_DOWNLOAD_SITE else accelerate_url(site, asset['url'])
    mirror = _download_site_host(site)
    validator = resume.get('validator') if resume is not None else None
    ranged = resume is not None
    for phase in (0, 1):
        headers, existing = None, 0
        if phase == 1 or ranged:
            if not partial.is_file() or partial.stat().st_size <= 0:
                if phase == 1:
                    return 'connection_failed'
                # The retained bytes vanished; fall back to a whole-package request.
                ranged = False
            else:
                existing = partial.stat().st_size
                if existing >= asset['size']:
                    return 'download_size_mismatch'
                headers = {'Range': 'bytes=' + str(existing) + '-'}
                if validator is not None:
                    headers['If-Range'] = validator
        request_ranged = headers is not None
        try:
            if site == DIRECT_DOWNLOAD_SITE:
                response = _open(url, opener, headers=headers)
            else:
                response = _open(url, accelerate_prefix=site, direct_opener=direct_opener,
                    headers=headers)
        except HTTPError as error:
            return 'http_' + str(error.code)
        except (URLError, OSError, HTTPException) as error:
            return _connection_failure_reason(error)
        except ValueError as error:
            code = str(error)
            if site == DIRECT_DOWNLOAD_SITE and code in ('unsafe_update_redirect',
                    'invalid_release_asset_url'):
                raise
            return code if _failure_code(code) else type(error).__name__
        try:
            status = _response_status(response)
            if request_ranged and status == 200:
                # Server ignored Range: discard the partial file and read this whole response.
                digest, count, mode = hashlib.sha256(), 0, 'wb'
            elif request_ranged and status == 206:
                digest = hashlib.sha256()
                with partial.open('rb') as reader:
                    while block := reader.read(1024 * 1024):
                        digest.update(block)
                count, mode = existing, 'ab'
            elif request_ranged:
                return 'unexpected_range_response'
            else:
                digest, count, mode = hashlib.sha256(), 0, 'wb'
            # Written before the body so an interrupted or killed process still knows the site.
            validator = _response_validator(response)
            _write_partial_state(partial, asset, site, validator)
            interrupted = None
            expected_length = asset['size'] - count
            with partial.open(mode) as writer:
                while True:
                    try:
                        block = response.read(1024 * 1024)
                    except (OSError, HTTPException) as error:
                        interrupted = _connection_failure_reason(error)
                        break
                    if not block:
                        break
                    count += len(block)
                    if count > asset['size']:
                        return 'download_size_mismatch'
                    writer.write(block)
                    digest.update(block)
                    _report_download(count, asset['size'], mirror)
            if count != asset['size']:
                # Sized reads may return EOF without raising IncompleteRead.
                declared = (getattr(response, 'headers', None) or {}).get('Content-Length')
                if phase == 0 and count > 0 and (interrupted or declared == str(expected_length)):
                    continue
                return interrupted or 'download_size_mismatch'
            try:
                _require(digest.hexdigest() == asset['sha256'], 'download_hash_mismatch')
                validate_archive(player, partial, expected=result)
            except (ValueError, OSError, zipfile.BadZipFile, EOFError) as error:
                code = str(error)
                return code if _failure_code(code) else type(error).__name__
            return None
        finally:
            response.close()


def download_update(player, *, opener=None, accelerate='never', accelerate_prefixes=(),
        proxy_resolver=None, direct_opener=None):
    _require(accelerate in ACCELERATE_MODES, 'invalid_accelerate_mode')
    accelerate_prefixes = validate_accelerate_prefixes(accelerate_prefixes)
    result = check_update(player, opener=opener)
    _require(result['status'] == 'update_available', 'no_update_available')
    player = maintenance._root(player)
    asset = result['asset']
    candidates = accelerate_candidates(accelerate_prefixes)
    accelerated = bool(candidates) and _accelerate_enabled(accelerate, asset['url'],
        proxy_resolver=proxy_resolver)
    maintenance._path(player, DOWNLOAD_DIRECTORY + '/placeholder', optional=True)
    downloads = player / DOWNLOAD_DIRECTORY
    downloads.mkdir(parents=True, exist_ok=True)
    maintenance._root(downloads)
    # One stable path per asset, so a cancelled or killed run can resume the same site later.
    # The state is written before the body is read, so a killed process still leaves a usable record.
    retained = downloads / (asset['name'] + '.part')
    state = _read_partial_state(retained, asset,
        [*candidates, DIRECT_DOWNLOAD_SITE] if accelerated else [DIRECT_DOWNLOAD_SITE])
    _prune_downloads(downloads, retained)
    if not accelerated:
        sites = [DIRECT_DOWNLOAD_SITE]
    else:
        mirrors = _mirror_order(candidates, _preferred_download_site(player, candidates))
        # A retained partial already names a working site, so probing again would
        # only waste time and traffic.
        direct_first = (state is None and accelerate == 'auto'
            and _direct_download_works(asset['url'], asset['size'], opener=opener))
        sites = ([DIRECT_DOWNLOAD_SITE, *mirrors] if direct_first
            else [*mirrors, DIRECT_DOWNLOAD_SITE])
    if state is not None and state['site'] in sites and sites[0] != state['site']:
        # Resuming saves the most traffic, so the interrupted site goes first.
        sites = [state['site'], *(site for site in sites if site != state['site'])]
    directory = downloads / ('download-' + uuid4().hex)
    directory.mkdir(parents=True)
    maintenance._root(directory)
    archive = directory / asset['name']
    try:
        failures, succeeded = [], None
        for site in sites:
            resume = state if state is not None and site == state['site'] else None
            # Only the site that produced the retained bytes may resume them.
            if resume is None:
                _discard_partial(retained)
            failure = _download_site(player, result, asset, site, opener=opener,
                direct_opener=direct_opener, partial=retained, resume=resume)
            if failure is None:
                succeeded = site
                break
            _retain_partial(retained, asset)
            failures.append((_download_site_host(site), failure))
        if succeeded is None:
            code = 'accelerate_sites_failed' if accelerated else 'direct_download_failed'
            error = ValueError(code)
            error.update_failures = failures
            raise error
        os.replace(retained, archive)
        _discard_partial(retained)
        _remember_download_site(player, succeeded)
    except BaseException:
        _retain_partial(retained, asset)
        if not archive.exists():
            shutil.rmtree(directory, ignore_errors=True)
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
        if name == 'download':
            command.add_argument('--accelerate', choices=ACCELERATE_MODES, default='never',
                help='GitHub acceleration mode for the release asset download')
            command.add_argument('--accelerate-prefix', action='append', default=[],
                metavar='PREFIX', help='custom https://host/ or https://host/path/ prefix; repeatable')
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
            proxy = _SystemUpdateProxy() if args.system_proxy else None
            opener = build_opener(ProxyHandler({}), proxy).open if proxy else None
            if args.command == 'check':
                result = check_update(args.player, opener=opener)
            else:
                result = download_update(args.player, opener=opener, accelerate=args.accelerate,
                    accelerate_prefixes=args.accelerate_prefix,
                    proxy_resolver=proxy.resolve if proxy else None)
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
        if code in DOWNLOAD_FAILURE_CODES:
            failure['error'] = _download_failure_message(code, getattr(error, 'update_failures', ()))
            failure['error_code'] = code
        elif code in ACCELERATE_PREFIX_CODES:
            failure['error'] = _accelerate_prefix_message(code)
            failure['error_code'] = code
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
