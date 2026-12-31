"""Offline GitHub acceleration checks: fake transports only, no real network."""
import hashlib
import http.client
import io
import json
import ssl
from types import SimpleNamespace
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

import pytest

from pcr_maa import player_maintenance as maintenance
from pcr_maa import player_update as updater

MIRROR_ONE = 'https://mirror-one.example/'
MIRROR_TWO = 'https://mirror-two.example/'
CUSTOM_MIRROR = 'https://custom.example/gh/'

# Shared with gui/MFAAvalonia/PcrUpdate.Tests/AccelerateChecks.cs so both
# validators agree on the same representative literals.
VALID_PREFIXES = [
    'https://gh-proxy.com/',
    'https://mirror.example/gh/',
    'https://gh-proxy.com:443/',
    'https://GH-PROXY.COM/',
    'https://[2606:4700::1]/',
    'https://[2606:4700::1]:443/',
    'https://8.8.8.8/',
    'https://192.0.0.9/',
    'https://[::ffff:8.8.8.8]/',
]
INVALID_PREFIXES = [
    'http://gh-proxy.com/',
    'https:///',
    'https://gh-proxy.com',
    'https://gh-proxy.com/gh',
    'https://gh-proxy.com/a/b/',
    'https://gh-proxy.com//',
    'https://gh-proxy.com/./',
    'https://gh-proxy.com/../',
    'https://gh-proxy.com:8443/',
    'https://gh-proxy.com./',
    'https://localhost/',
    'https://sub.localhost/',
    'https://127.0.0.1/',
    'https://[::1]/',
    'https://10.0.0.1/',
    'https://192.168.1.1/',
    'https://172.16.0.1/',
    'https://172.31.255.255/',
    'https://169.254.1.1/',
    'https://[fe80::1]/',
    'https://0.0.0.0/',
    'https://[::]/',
    'https://224.0.0.1/',
    'https://[ff02::1]/',
    'https://240.0.0.1/',
    'https://192.0.2.1/',
    'https://198.51.100.1/',
    'https://203.0.113.1/',
    'https://[::ffff:127.0.0.1]/',
    'https://127.1/',
    'https://2130706433/',
    'https://0x7f000001/',
    'https://user:pass@gh-proxy.com/',
    'https://user@gh-proxy.com/',
    'https://gh-proxy.com/?x=1',
    'https://gh-proxy.com/#x',
    'https://gh-proxy.com\\mal/',
    ' https://gh-proxy.com/',
]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def manifest(payload, revision, version):
    return {
        'layout': 'portable-offline-validation',
        'distribution_ready': False,
        'personal_settings_or_ledgers_included': False,
        'update': {'schema_version': 1, 'product': maintenance.PRODUCT,
                   'revision': revision, 'version': version},
        'files': [{'path': name, 'size': len(data), 'sha256': sha(data)}
                  for name, data in sorted(payload.items())],
    }


def packet(payload, target_bytes):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in payload.items():
            archive.writestr(name, data)
        archive.writestr(maintenance.MANIFEST, target_bytes)
    return output.getvalue()


def asset(name, data):
    return {'name': name, 'size': len(data), 'sha256': sha(data)}


def download_url(name, tag='v0.1.1'):
    return ('https://github.com/shiwandehongbai/Maa-PCR/releases/download/'
            + tag + '/' + quote(name, safe=''))


@pytest.fixture
def accelerate_case(tmp_path):
    player = tmp_path / 'synthetic player Chinese space'
    old = {
        'MFAAvalonia.exe': b'synthetic GUI never execute',
        'MFAAvalonia.Core.dll': b'old synthetic core',
        'pcr-repository.txt': b'.',
        'runtime/python/python.exe': b'synthetic interpreter never execute',
        'scripts/player-update.py': b'# synthetic online wrapper',
        'scripts/player-maintenance.py': b'# synthetic offline wrapper',
        'scripts/recover-player-update.ps1': b'# synthetic independent recovery',
        'src/pcr_maa/__init__.py': b'',
        'src/pcr_maa/player_update.py': b'# synthetic online module',
        'src/pcr_maa/player_maintenance.py': b'# synthetic maintenance module',
    }
    for name, data in old.items():
        destination = player / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    old_bytes = encode(manifest(old, 39, 'v0.1.0'))
    (player / maintenance.MANIFEST).write_bytes(old_bytes)
    new = {**old, 'MFAAvalonia.Core.dll': b'new synthetic core'}
    target_bytes = encode(manifest(new, 40, 'v0.1.1'))
    full = packet(new, target_bytes)
    name = 'Maa-PCR-v0.1.1-win-x64.zip'
    index = {
        'schema_version': 1, 'product': maintenance.PRODUCT, 'platform': 'win-x64',
        'tag': 'v0.1.1', 'version': 'v0.1.1', 'revision': 40,
        'target_manifest_sha256': sha(target_bytes),
        'full': {'name': name, 'size': len(full), 'sha256': sha(full)},
        'patches': [],
    }
    return {'player': player, 'old': old, 'new': new, 'old_bytes': old_bytes,
            'target_bytes': target_bytes, 'index': index, 'full': full,
            'asset_name': name, 'asset_url': download_url(name),
            'index_bytes': encode(index), 'tmp_path': tmp_path}


@pytest.fixture
def two_mirrors(monkeypatch):
    monkeypatch.setattr(updater, 'GITHUB_ACCELERATE_PREFIXES', (MIRROR_ONE, MIRROR_TWO))
    return MIRROR_ONE, MIRROR_TWO


class FakeResponse:
    def __init__(self, url, data=b'', *, status=200, headers=None, fail_after=None,
            fail_error=None):
        self._url = url
        self._data = data
        self._position = 0
        self.status = status
        self.code = status
        self.headers = {'Content-Length': str(len(data)), **(headers or {})}
        self._fail_after = fail_after
        self._fail_error = fail_error if fail_error is not None else ConnectionResetError(
            'synthetic interruption')
        self.closed = False

    def geturl(self):
        return self._url

    def read(self, size=-1):
        if self._fail_after is not None and self._position >= self._fail_after:
            raise self._fail_error
        limit = len(self._data) if size is None or size < 0 else size
        count = min(limit, len(self._data) - self._position)
        if self._fail_after is not None:
            count = min(count, self._fail_after - self._position)
        block = self._data[self._position:self._position + count]
        self._position += len(block)
        return block

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class Transport:
    """Fake urllib opener that records request URLs, headers and timeouts."""

    def __init__(self, routes, *, log=None):
        self.routes = {url: (list(spec) if isinstance(spec, list) else [spec])
                       for url, spec in routes.items()}
        self.calls = []
        self.log = log if log is not None else []
        self._counts = {}

    def __call__(self, request, timeout=30):
        url = request.full_url
        self.log.append(url)
        self.calls.append({'url': url, 'timeout': timeout,
            'headers': {key.lower(): value for key, value in request.headers.items()}})
        if url not in self.routes:
            raise AssertionError('unexpected network request: ' + url)
        specs = self.routes[url]
        number = self._counts.get(url, 0)
        self._counts[url] = number + 1
        spec = specs[min(number, len(specs) - 1)]
        if callable(spec):
            spec = spec(request)
        if isinstance(spec, BaseException):
            raise spec
        if isinstance(spec, bytes):
            return FakeResponse(url, spec)
        return FakeResponse(spec.get('url', url), spec.get('data', b''),
            status=spec.get('status', 200), headers=spec.get('headers'),
            fail_after=spec.get('fail_after'), fail_error=spec.get('fail_error'))


def mirror_url(prefix, case):
    url = case['asset_url'] if isinstance(case, dict) else case
    return updater.accelerate_url(prefix, url)


def http_error(code):
    def fail(request):
        return HTTPError(request.full_url, code, 'synthetic', {}, None)
    return fail


def network_transports(case, *, mirrors=None, opener_routes=None, index_bytes=None, log=None):
    index = case['index_bytes'] if index_bytes is None else index_bytes
    routes = {updater.INDEX_URL: index, case['asset_url']: case['full']}
    routes.update(opener_routes or {})
    opener = Transport(routes, log=log)
    mirror = Transport(mirrors or {}, log=log)
    return opener, mirror


def preferred_path(case):
    return case['player'] / updater.PREFERRED_DOWNLOAD_SITE


def memory_prefixes(case):
    path = preferred_path(case)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding='utf-8'))['prefix']


def progress_lines(stderr):
    lines = []
    for line in stderr.splitlines():
        line = line.strip()
        if not line.startswith('{'):
            continue
        value = json.loads(line)
        assert value['phase'] == 'download'
        lines.append(value)
    return lines


# --- Prefix concatenation and original asset URL validation -----------------

def test_accelerate_url_concatenates_builtin_and_custom_prefixes(accelerate_case):
    case = accelerate_case
    for prefix in updater.GITHUB_ACCELERATE_PREFIXES:
        assert updater.accelerate_url(prefix, case['asset_url']) == prefix + case['asset_url']
    assert updater.accelerate_url(CUSTOM_MIRROR, case['asset_url']) == (
        CUSTOM_MIRROR + case['asset_url'])
    with pytest.raises(ValueError, match='invalid_accelerate_prefix'):
        updater.accelerate_url('http://mirror.example/', case['asset_url'])


@pytest.mark.parametrize('url', [
    'https://github.com/shiwandehongbai/Maa-PCR/releases/download/latest/asset.zip',
    'https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.txt',
    'https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/extra/asset.zip',
    'https://github.com/someone-else/Maa-PCR/releases/download/v0.1.1/asset.zip',
    'https://release-assets.githubusercontent.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip',
    'http://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip',
    'https://user@github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip',
    'https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip?download=1',
    'https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip#fragment',
    'https://github.com/shiwandehongbai/Maa-PCR/releases/latest/download/asset.zip',
])
def test_accelerate_url_keeps_strict_original_url_validation(accelerate_case, url):
    with pytest.raises(ValueError, match='invalid_release_asset_url'):
        updater.accelerate_url(MIRROR_ONE, url)


def test_accelerate_candidates_keeps_builtin_order_then_deduplicated_custom():
    builtins = updater.GITHUB_ACCELERATE_PREFIXES
    assert updater.accelerate_candidates() == builtins
    assert updater.accelerate_candidates((CUSTOM_MIRROR,)) == (*builtins, CUSTOM_MIRROR)
    assert updater.accelerate_candidates((builtins[0], CUSTOM_MIRROR, CUSTOM_MIRROR)) == (
        *builtins, CUSTOM_MIRROR)
    with pytest.raises(ValueError, match='invalid_accelerate_prefix'):
        updater.accelerate_candidates((MIRROR_ONE, 'http://invalid.example/'))


# --- Custom prefix validation ----------------------------------------------

@pytest.mark.parametrize('prefix', VALID_PREFIXES)
def test_valid_accelerate_prefixes_are_accepted(prefix):
    assert updater.validate_accelerate_prefix(prefix) == prefix


@pytest.mark.parametrize('prefix', INVALID_PREFIXES)
def test_invalid_accelerate_prefixes_are_rejected(prefix):
    with pytest.raises(ValueError, match='invalid_accelerate_prefix'):
        updater.validate_accelerate_prefix(prefix)


@pytest.mark.parametrize('value', [None, 0, True, {}, 'https://mirror.example/', ['x', 1]])
def test_accelerate_prefix_list_rejects_bad_container_types(value):
    if value is None:
        assert updater.validate_accelerate_prefixes(None) == ()
        return
    with pytest.raises(ValueError, match='invalid_accelerate_prefix'):
        updater.validate_accelerate_prefixes(value)


def test_accelerate_prefix_list_deduplicates_and_rejects_whole_group_on_any_invalid():
    assert updater.validate_accelerate_prefixes([MIRROR_ONE, MIRROR_TWO, MIRROR_ONE]) == (
        MIRROR_ONE, MIRROR_TWO)
    assert updater.validate_accelerate_prefixes((MIRROR_ONE,)) == (MIRROR_ONE,)
    for bad in ['http://mirror.example/', 'https://localhost/', 'https://mirror.example/a/b/']:
        with pytest.raises(ValueError, match='invalid_accelerate_prefix'):
            updater.validate_accelerate_prefixes([MIRROR_ONE, bad, MIRROR_TWO])


# --- Proxy gating -----------------------------------------------------------

def test_accelerate_enabled_auto_follows_proxy_resolver():
    case_url = 'https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip'
    calls = []
    assert updater._accelerate_enabled('auto', case_url,
        proxy_resolver=lambda url: calls.append(url) or None) is True
    assert calls == [case_url]
    assert updater._accelerate_enabled('auto', case_url,
        proxy_resolver=lambda url: 'http://127.0.0.1:7890') is False


def test_accelerate_enabled_always_and_never_do_not_resolve_proxy():
    url = 'https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip'

    def forbidden(_):
        raise AssertionError('always/never must not resolve a proxy')

    assert updater._accelerate_enabled('always', url, proxy_resolver=forbidden) is True
    assert updater._accelerate_enabled('never', url, proxy_resolver=forbidden) is False
    with pytest.raises(ValueError, match='invalid_accelerate_mode'):
        updater._accelerate_enabled('sometimes', url, proxy_resolver=forbidden)


def test_accelerate_enabled_auto_uses_environment_proxy_when_no_resolver(monkeypatch):
    url = 'https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip'
    monkeypatch.setattr(updater, 'proxy_bypass', lambda host: False)
    monkeypatch.setattr(updater, 'getproxies', lambda: {})
    assert updater._accelerate_enabled('auto', url) is True
    monkeypatch.setattr(updater, 'getproxies',
        lambda: {'https': 'http://127.0.0.1:7890'})
    assert updater._accelerate_enabled('auto', url) is False
    monkeypatch.setattr(updater, 'proxy_bypass', lambda host: True)
    assert updater._accelerate_enabled('auto', url) is True


# --- Accelerated transport and final host whitelist -------------------------

@pytest.mark.parametrize('final_url', [
    MIRROR_ONE + 'https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip',
    'https://release-assets.githubusercontent.com/synthetic',
    'https://objects.githubusercontent.com/synthetic',
    'https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip',
])
def test_accelerated_open_accepts_prefix_host_or_original_github_domains(accelerate_case,
        two_mirrors, final_url):
    url = mirror_url(MIRROR_ONE, accelerate_case)
    transport = Transport({url: {'url': final_url, 'data': b'asset'}})

    def forbidden(*args, **kwargs):
        raise AssertionError('the accelerate branch must ignore the proxy opener')

    response = updater._open(url, opener=forbidden, accelerate_prefix=MIRROR_ONE,
        direct_opener=transport)
    assert response.geturl() == final_url
    assert len(transport.calls) == 1
    assert transport.calls[0]['url'] == url and transport.calls[0]['timeout'] == 10
    assert transport.calls[0]['headers']['accept'] == 'application/octet-stream'
    response.close()
    assert response.closed


@pytest.mark.parametrize('final_url', [
    'http://mirror-one.example/asset',
    'https://foreign.example/asset',
    'https://user:password@mirror-one.example/asset',
    'https://mirror-one.example:8443/asset',
    'https://mirror-two.example/https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip',
    # A hop back to github.com must still address this repository's releases.
    'https://github.com/somewhere/else',
    'https://github.com/someone-else/Maa-PCR/releases/download/v0.1.1/asset.zip',
])
def test_accelerated_open_rejects_unsafe_final_redirects(accelerate_case, two_mirrors,
        final_url):
    url = mirror_url(MIRROR_ONE, accelerate_case)
    transport = Transport({url: {'url': final_url, 'data': b'asset'}})
    with pytest.raises(ValueError, match='unsafe_update_redirect'):
        updater._open(url, accelerate_prefix=MIRROR_ONE, direct_opener=transport)
    assert transport.calls and transport.calls[0]['timeout'] == 10


def test_accelerated_open_rejects_bad_request_url_or_prefix(accelerate_case, two_mirrors):
    transport = Transport({})
    with pytest.raises(ValueError, match='invalid_accelerate_prefix'):
        updater._open(MIRROR_ONE + accelerate_case['asset_url'],
            accelerate_prefix='http://mirror-one.example/', direct_opener=transport)
    with pytest.raises(ValueError, match='unsafe_update_redirect'):
        updater._open(accelerate_case['asset_url'], accelerate_prefix=MIRROR_ONE,
            direct_opener=transport)
    with pytest.raises(ValueError, match='invalid_release_asset_url'):
        updater._open(MIRROR_ONE + 'https://github.com/other/repository/releases/download/v0.1.1/x.zip',
            accelerate_prefix=MIRROR_ONE, direct_opener=transport)
    assert transport.calls == []


def test_accelerated_open_never_uses_system_proxy_handshake(accelerate_case, two_mirrors,
        monkeypatch):
    url = mirror_url(MIRROR_ONE, accelerate_case)
    transport = Transport({url: accelerate_case['full']})
    proxy = updater._SystemUpdateProxy()
    stdin = io.StringIO('DIRECT\n')
    stderr = io.StringIO()
    monkeypatch.setattr(updater.sys, 'stdin', stdin)
    monkeypatch.setattr(updater.sys, 'stderr', stderr)

    class ForbiddenHTTPS(HTTPSHandler):
        def https_open(self, request):
            raise AssertionError('accelerated request reached the system proxy transport')

    proxy_opener = build_opener(ProxyHandler({}), proxy, ForbiddenHTTPS()).open
    response = updater._open(url, opener=proxy_opener, accelerate_prefix=MIRROR_ONE,
        direct_opener=transport)
    assert response.status == 200
    assert transport.calls and transport.calls[0]['timeout'] == 10
    assert len(transport.calls) == 1
    assert stderr.getvalue() == '' and stdin.tell() == 0
    response.close()


# --- Download flow: index direct, mirror fallback, memory, progress ---------

def test_check_update_never_uses_acceleration_helpers(accelerate_case, monkeypatch):
    case = accelerate_case
    opener = Transport({updater.INDEX_URL: case['index_bytes']})

    def forbidden(*args, **kwargs):
        raise AssertionError('the update index must never be accelerated')

    monkeypatch.setattr(updater, 'accelerate_url', forbidden)
    monkeypatch.setattr(updater, 'validate_accelerate_prefix', forbidden)
    result = updater.check_update(case['player'], opener=opener)
    assert result['status'] == 'update_available' and result['revision'] == 40
    assert [call['url'] for call in opener.calls] == [updater.INDEX_URL]
    assert opener.calls[0]['timeout'] == 30


def test_index_is_never_prefixed_and_mirror_serves_asset(accelerate_case, two_mirrors,
        capsys):
    case = accelerate_case
    opener, mirrors = network_transports(case,
        mirrors={mirror_url(MIRROR_ONE, case): case['full']})
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors,
        proxy_resolver=lambda _: (_ for _ in ()).throw(AssertionError('always resolves no proxy')))
    assert result['status'] == 'downloaded'
    assert Path(result['archive']).read_bytes() == case['full']
    assert result['sha256'] == sha(case['full'])
    assert [call['url'] for call in opener.calls] == [updater.INDEX_URL]
    assert opener.calls[0]['timeout'] == 30
    assert [call['url'] for call in mirrors.calls] == [mirror_url(MIRROR_ONE, case)]
    assert mirrors.calls[0]['timeout'] == 10
    assert memory_prefixes(case) == MIRROR_ONE
    stderr = capsys.readouterr().err
    assert 'PCR_UPDATE_PROXY' not in stderr
    progress = progress_lines(stderr)
    assert progress and all(line['mirror'] == 'mirror-one.example' for line in progress)
    assert progress[-1]['bytes'] == case['index']['full']['size']
    assert progress[-1]['progress'] == 100
    assert set(progress[0]) == {'phase', 'progress', 'bytes', 'total', 'mirror'}


def test_serial_fallback_uses_each_mirror_once_then_direct_with_30s_timeout(
        accelerate_case, two_mirrors, capsys):
    case = accelerate_case
    order = []
    opener, mirrors = network_transports(case, opener_routes={}, log=order)
    mirror_one = mirror_url(MIRROR_ONE, case)
    mirror_two = mirror_url(MIRROR_TWO, case)
    mirrors.routes[mirror_one] = [{'data': case['full'][:-1]}]
    mirrors.routes[mirror_two] = [{'data': case['full'][:-2]}]

    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert order == [updater.INDEX_URL, mirror_one, mirror_two, case['asset_url']]
    assert [call['timeout'] for call in mirrors.calls] == [10, 10]
    assert [call['timeout'] for call in opener.calls] == [30, 30]
    assert [call['url'] for call in opener.calls] == [updater.INDEX_URL, case['asset_url']]
    assert memory_prefixes(case) == 'direct'
    progress = progress_lines(capsys.readouterr().err)
    assert {line['mirror'] for line in progress} == {'mirror-one.example',
        'mirror-two.example', 'github.com'}
    assert progress[-1]['mirror'] == 'github.com'


@pytest.mark.parametrize('kind,spec,expected', [
    ('connection', URLError('synthetic offline mirror'), 'connection_failed'),
    ('timeout', TimeoutError('synthetic mirror timeout'), 'timeout'),
    ('tls', URLError(ssl.SSLCertVerificationError('synthetic tls')), 'tls_failed'),
    ('http_403', http_error(403), 'http_403'),
    ('http_404', http_error(404), 'http_404'),
    ('http_429', http_error(429), 'http_429'),
    ('size_short', {'data': None}, 'download_size_mismatch'),
    ('size_long', {'data': None, 'extra': True}, 'download_size_mismatch'),
    ('hash', {'data': None, 'tamper': True}, 'download_hash_mismatch'),
])
def test_mirror_failure_kinds_are_classified_and_switch_sites(accelerate_case,
        two_mirrors, kind, spec, expected):
    case = accelerate_case
    if kind == 'size_short':
        spec = {'data': case['full'][:-1]}
    if kind == 'size_long':
        spec = {'data': case['full'] + b'x'}
    if kind == 'hash':
        tampered = bytearray(case['full'])
        tampered[-1] ^= 1
        spec = {'data': bytes(tampered)}
    result = updater.validate_index(case['index'], case['old_bytes'])
    url = mirror_url(MIRROR_ONE, result['asset']['url'])
    first = Transport({url: spec})
    partial = case['tmp_path'] / 'first.part'
    failure = updater._download_site(case['player'], result, result['asset'], MIRROR_ONE,
        opener=lambda *a, **k: (_ for _ in ()).throw(AssertionError('mirror used opener')),
        direct_opener=first, partial=partial)
    assert failure == expected
    assert len(first.calls) == 1 and first.calls[0]['timeout'] == 10

    # The same failure on one mirror must fall through to the next site.
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): spec,
        mirror_url(MIRROR_TWO, case): case['full'],
    })
    assert updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)['status'] == 'downloaded'
    assert [call['url'] for call in mirrors.calls] == [
        mirror_url(MIRROR_ONE, case), mirror_url(MIRROR_TWO, case)]
    assert memory_prefixes(case) == MIRROR_TWO


def test_archive_validation_failure_is_classified_and_switches_sites(accelerate_case,
        monkeypatch):
    case = accelerate_case
    monkeypatch.setattr(updater, 'GITHUB_ACCELERATE_PREFIXES', (MIRROR_ONE,))
    result = updater.validate_index(case['index'], case['old_bytes'])
    expected = {**result, 'target_manifest_sha256': 'b' * 64}
    url = mirror_url(MIRROR_ONE, result['asset']['url'])
    mirror = Transport({url: case['full']})
    partial = case['tmp_path'] / 'archive.part'
    failure = updater._download_site(case['player'], expected, result['asset'], MIRROR_ONE,
        opener=lambda *a, **k: (_ for _ in ()).throw(AssertionError('mirror used opener')),
        direct_opener=mirror, partial=partial)
    assert failure == 'download_target_mismatch'
    assert len(mirror.calls) == 1

    # An archive failure on the mirror falls back to direct, which fails the same way.
    index = {**case['index'], 'target_manifest_sha256': 'b' * 64}
    opener = Transport({updater.INDEX_URL: encode(index), case['asset_url']: case['full']})
    mirror = Transport({url: case['full']})
    with pytest.raises(ValueError) as raised:
        updater.download_update(case['player'], opener=opener, accelerate='always',
            direct_opener=mirror)
    error = raised.value
    assert str(error) == 'accelerate_sites_failed'
    assert error.update_failures == [('mirror-one.example', 'download_target_mismatch'),
        ('github.com', 'download_target_mismatch')]
    assert memory_prefixes(case) is None
    assert (case['player'] / maintenance.MANIFEST).read_bytes() == case['old_bytes']


def test_hash_mismatch_on_one_mirror_prefers_the_valid_next_mirror(accelerate_case,
        two_mirrors):
    case = accelerate_case
    tampered = bytearray(case['full'])
    tampered[-1] ^= 1
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): bytes(tampered),
        mirror_url(MIRROR_TWO, case): case['full'],
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert Path(result['archive']).read_bytes() == case['full']
    assert [call['url'] for call in mirrors.calls] == [
        mirror_url(MIRROR_ONE, case), mirror_url(MIRROR_TWO, case)]
    assert [call['url'] for call in opener.calls] == [updater.INDEX_URL]
    assert memory_prefixes(case) == MIRROR_TWO


def test_all_sites_failed_reports_accelerate_sites_failed_with_update_failures(
        accelerate_case, two_mirrors):
    case = accelerate_case
    opener, mirrors = network_transports(case, opener_routes={})
    mirrors.routes[mirror_url(MIRROR_ONE, case)] = [http_error(403)]
    mirrors.routes[mirror_url(MIRROR_TWO, case)] = [URLError('synthetic offline')]
    opener.routes[case['asset_url']] = [http_error(429)]

    with pytest.raises(ValueError) as raised:
        updater.download_update(case['player'], opener=opener, accelerate='always',
            direct_opener=mirrors)
    error = raised.value
    assert str(error) == 'accelerate_sites_failed'
    assert error.update_failures == [
        ('mirror-one.example', 'http_403'),
        ('mirror-two.example', 'connection_failed'),
        ('github.com', 'http_429'),
    ]
    assert [call['url'] for call in mirrors.calls] == [
        mirror_url(MIRROR_ONE, case), mirror_url(MIRROR_TWO, case)]
    assert [call['timeout'] for call in mirrors.calls] == [10, 10]
    assert [call['url'] for call in opener.calls] == [updater.INDEX_URL, case['asset_url']]
    assert [call['timeout'] for call in opener.calls] == [30, 30]
    assert memory_prefixes(case) is None
    assert not list((case['player'] / '.runtime/player-maintenance/downloads')
        .glob('*/Maa-PCR-v0.1.1-win-x64.zip'))


def test_never_mode_never_uses_a_mirror_and_remembers_direct(accelerate_case, two_mirrors,
        capsys):
    case = accelerate_case
    opener, mirrors = network_transports(case)
    result = updater.download_update(case['player'], opener=opener, accelerate='never',
        direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert mirrors.calls == []
    assert [call['url'] for call in opener.calls] == [updater.INDEX_URL, case['asset_url']]
    assert [call['timeout'] for call in opener.calls] == [30, 30]
    assert memory_prefixes(case) == 'direct'
    progress = progress_lines(capsys.readouterr().err)
    assert progress and all(line['mirror'] == 'github.com' for line in progress)


@pytest.mark.parametrize('reply', ['http://127.0.0.1:7890\n'])
def test_auto_with_a_proxy_never_probes_or_accelerates(accelerate_case, two_mirrors,
        monkeypatch, reply):
    case = accelerate_case
    opener, mirrors = network_transports(case,
        mirrors={mirror_url(MIRROR_ONE, case): case['full']})
    proxy = updater._SystemUpdateProxy()
    stdin = io.StringIO(reply)
    stderr = io.StringIO()
    monkeypatch.setattr(updater.sys, 'stdin', stdin)
    monkeypatch.setattr(updater.sys, 'stderr', stderr)

    result = updater.download_update(case['player'], opener=opener, accelerate='auto',
        proxy_resolver=proxy.resolve, direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    lines = stderr.getvalue().splitlines()
    assert [line for line in lines if line.startswith('PCR_UPDATE_PROXY ')] == [
        'PCR_UPDATE_PROXY ' + case['asset_url']]
    assert mirrors.calls == []
    # Index, then the asset itself: no probe and no mirror.
    assert [call['url'] for call in opener.calls] == [updater.INDEX_URL, case['asset_url']]
    assert [call['timeout'] for call in opener.calls] == [30, 30]
    assert memory_prefixes(case) == 'direct'


def test_auto_without_a_proxy_probes_github_and_keeps_direct_when_it_works(accelerate_case,
        two_mirrors, monkeypatch, capsys):
    case = accelerate_case
    opener, mirrors = network_transports(case,
        mirrors={mirror_url(MIRROR_ONE, case): case['full']})
    proxy = updater._SystemUpdateProxy()
    stdin = io.StringIO('DIRECT\n')
    monkeypatch.setattr(updater.sys, 'stdin', stdin)
    monkeypatch.setattr(updater.sys, 'stderr', io.StringIO())

    result = updater.download_update(case['player'], opener=opener, accelerate='auto',
        proxy_resolver=proxy.resolve, direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert mirrors.calls == []
    assert [call['url'] for call in opener.calls] == [
        updater.INDEX_URL, case['asset_url'], case['asset_url']]
    probe, download = opener.calls[1], opener.calls[2]
    assert probe['timeout'] == 10 and download['timeout'] == 30
    assert probe['headers']['range'] == 'bytes=0-%d' % (
        min(updater.DIRECT_PROBE_BYTES, len(case['full'])) - 1)
    assert 'range' not in download['headers']
    assert memory_prefixes(case) == 'direct'
    assert all(line['mirror'] == 'github.com' for line in progress_lines(
        capsys.readouterr().err))


@pytest.mark.parametrize('seconds,expected', [(2.5, True), (2.7, False)])
def test_direct_probe_measures_total_transfer_time(monkeypatch, seconds, expected):
    url = download_url('asset.zip')
    size = updater.DIRECT_PROBE_BYTES
    response = FakeResponse(url, b'x' * size)
    read = response.read
    elapsed = 0.0

    def slow_read(count):
        nonlocal elapsed
        elapsed += seconds
        return read(count)

    response.read = slow_read
    monkeypatch.setattr(updater, 'time', SimpleNamespace(monotonic=lambda: elapsed))
    assert updater._direct_download_works(url, size,
        opener=lambda request, timeout: response) is expected
    assert response.closed


def test_declared_body_cut_short_resumes_at_received_offset(accelerate_case, two_mirrors):
    case = accelerate_case
    data = case['full']
    split = len(data) // 2
    url = mirror_url(MIRROR_ONE, case)
    opener, mirrors = network_transports(case, mirrors={url: [
        {'data': data[:split], 'headers': {'Content-Length': str(len(data))}},
        {'data': data[split:], 'status': 206},
    ]})
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert Path(result['archive']).read_bytes() == data
    assert [call['url'] for call in mirrors.calls] == [url, url]
    assert mirrors.calls[1]['headers']['range'] == 'bytes=%d-' % split


def test_auto_without_a_proxy_accelerates_when_the_github_probe_fails(accelerate_case,
        two_mirrors, monkeypatch):
    case = accelerate_case
    opener, mirrors = network_transports(case,
        opener_routes={case['asset_url']: [URLError('synthetic offline')]},
        mirrors={mirror_url(MIRROR_ONE, case): case['full']})
    proxy = updater._SystemUpdateProxy()
    monkeypatch.setattr(updater.sys, 'stdin', io.StringIO('DIRECT\n'))
    monkeypatch.setattr(updater.sys, 'stderr', io.StringIO())

    result = updater.download_update(case['player'], opener=opener, accelerate='auto',
        proxy_resolver=proxy.resolve, direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    # Index and the failed probe only; the mirror served the package.
    assert [call['url'] for call in opener.calls] == [updater.INDEX_URL, case['asset_url']]
    assert [call['url'] for call in mirrors.calls] == [mirror_url(MIRROR_ONE, case)]
    assert memory_prefixes(case) == MIRROR_ONE


def test_auto_skips_the_probe_when_a_retained_partial_names_a_site(accelerate_case,
        two_mirrors, monkeypatch):
    case = accelerate_case
    split = len(case['full']) // 2
    write_retained_state(case, MIRROR_ONE, '"synthetic-etag"')
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): {'data': case['full'][split:], 'status': 206},
    })
    monkeypatch.setattr(updater.sys, 'stdin', io.StringIO('DIRECT\n'))
    monkeypatch.setattr(updater.sys, 'stderr', io.StringIO())
    result = updater.download_update(case['player'], opener=opener, accelerate='auto',
        proxy_resolver=lambda url: None, direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert [call['url'] for call in opener.calls] == [updater.INDEX_URL]
    assert [call['url'] for call in mirrors.calls] == [mirror_url(MIRROR_ONE, case)]
    assert mirrors.calls[0]['headers']['range'] == 'bytes=%d-' % split


def test_auto_falls_back_to_mirrors_when_direct_fails_after_a_good_probe(accelerate_case,
        two_mirrors, monkeypatch):
    case = accelerate_case
    opener, mirrors = network_transports(case,
        opener_routes={case['asset_url']: [
            {'data': case['full'][:updater.DIRECT_PROBE_BYTES]},
            http_error(500),
        ]},
        mirrors={mirror_url(MIRROR_ONE, case): case['full']})
    monkeypatch.setattr(updater.sys, 'stdin', io.StringIO('DIRECT\n'))
    monkeypatch.setattr(updater.sys, 'stderr', io.StringIO())
    result = updater.download_update(case['player'], opener=opener, accelerate='auto',
        proxy_resolver=lambda url: None, direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert [call['url'] for call in opener.calls] == [
        updater.INDEX_URL, case['asset_url'], case['asset_url']]
    assert [call['url'] for call in mirrors.calls] == [mirror_url(MIRROR_ONE, case)]
    assert memory_prefixes(case) == MIRROR_ONE


def test_always_mode_never_probes_github(accelerate_case, two_mirrors, monkeypatch):
    case = accelerate_case
    opener, mirrors = network_transports(case,
        mirrors={mirror_url(MIRROR_ONE, case): case['full']})
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert [call['url'] for call in opener.calls] == [updater.INDEX_URL]
    assert [call['url'] for call in mirrors.calls] == [mirror_url(MIRROR_ONE, case)]


def test_auto_proxy_gated_direct_failure_is_direct_download_failed(accelerate_case,
        two_mirrors):
    case = accelerate_case
    opener, mirrors = network_transports(case, opener_routes={})
    opener.routes[case['asset_url']] = [http_error(503)]
    calls = []
    with pytest.raises(ValueError) as raised:
        updater.download_update(case['player'], opener=opener, accelerate='auto',
            proxy_resolver=lambda url: calls.append(url) or 'http://127.0.0.1:7890',
            direct_opener=mirrors)
    error = raised.value
    assert str(error) == 'direct_download_failed'
    assert error.update_failures == [('github.com', 'http_503')]
    assert calls == [case['asset_url']]
    assert mirrors.calls == []
    assert memory_prefixes(case) is None


def test_direct_only_failure_without_memory_is_direct_download_failed(accelerate_case,
        two_mirrors):
    case = accelerate_case
    opener, mirrors = network_transports(case, opener_routes={})
    opener.routes[case['asset_url']] = [URLError('synthetic offline')]
    with pytest.raises(ValueError) as raised:
        updater.download_update(case['player'], opener=opener, accelerate='never',
            direct_opener=mirrors)
    error = raised.value
    assert str(error) == 'direct_download_failed'
    assert error.update_failures == [('github.com', 'connection_failed')]
    assert mirrors.calls == []


# --- Preferred-site memory ---------------------------------------------------

@pytest.mark.parametrize('preferred,expected', [
    (None, [MIRROR_ONE, MIRROR_TWO, 'direct']),
    ('direct', [MIRROR_ONE, MIRROR_TWO, 'direct']),
    (MIRROR_TWO, [MIRROR_TWO, MIRROR_ONE, 'direct']),
    ('https://stale.example/', [MIRROR_ONE, MIRROR_TWO, 'direct']),
])
def test_download_site_order_promotes_only_remembered_candidates(preferred, expected):
    assert updater._download_site_order((MIRROR_ONE, MIRROR_TWO), preferred) == expected


def test_preferred_memory_write_read_and_corrupt_inputs(accelerate_case):
    case = accelerate_case
    player, candidates = case['player'], (MIRROR_ONE, MIRROR_TWO)
    assert updater._preferred_download_site(player, candidates) is None
    updater._remember_download_site(player, MIRROR_TWO)
    assert preferred_path(case).read_text(encoding='utf-8') == (
        '{\n  "schema_version": 1,\n  "prefix": "https://mirror-two.example/"\n}\n')
    assert not list(preferred_path(case).parent.glob('accelerate-preferred.json.*.tmp'))
    assert updater._preferred_download_site(player, candidates) == MIRROR_TWO
    updater._remember_download_site(player, 'direct')
    assert updater._preferred_download_site(player, candidates) == 'direct'

    path = preferred_path(case)
    for content, expected in [
        (b'{', None),
        (b'[]', None),
        (b'{"schema_version":2,"prefix":"' + MIRROR_ONE.encode() + b'"}', None),
        (b'{"schema_version":true,"prefix":"' + MIRROR_ONE.encode() + b'"}', None),
        (b'{"schema_version":1,"prefix":123}', None),
        (b'{"schema_version":1,"prefix":null}', None),
        (b'{"schema_version":1,"prefix":"https://stale.example/"}', None),
        (b'{"schema_version":1,"prefix":"' + MIRROR_ONE.encode() + b'"}', MIRROR_ONE),
        (b'{"schema_version":1,"prefix":"direct"}', 'direct'),
    ]:
        path.write_bytes(content)
        assert updater._preferred_download_site(player, candidates) == expected
    path.unlink()
    assert updater._preferred_download_site(player, candidates) is None


def test_preferred_memory_is_tried_first_and_stale_memory_is_ignored(accelerate_case,
        two_mirrors):
    case = accelerate_case
    updater._remember_download_site(case['player'], MIRROR_TWO)
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): case['full'],
        mirror_url(MIRROR_TWO, case): case['full'],
    })
    assert updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)['status'] == 'downloaded'
    assert [call['url'] for call in mirrors.calls] == [mirror_url(MIRROR_TWO, case)]
    assert memory_prefixes(case) == MIRROR_TWO

    updater._remember_download_site(case['player'], 'https://stale.example/')
    opener, mirrors = network_transports(case,
        mirrors={mirror_url(MIRROR_ONE, case): case['full']})
    assert updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)['status'] == 'downloaded'
    assert [call['url'] for call in mirrors.calls] == [mirror_url(MIRROR_ONE, case)]
    assert memory_prefixes(case) == MIRROR_ONE


def test_failed_download_never_writes_or_overwrites_preferred_memory(accelerate_case,
        two_mirrors):
    case = accelerate_case
    opener, mirrors = network_transports(case, opener_routes={})
    mirrors.routes[mirror_url(MIRROR_ONE, case)] = [http_error(500)]
    mirrors.routes[mirror_url(MIRROR_TWO, case)] = [http_error(500)]
    opener.routes[case['asset_url']] = [http_error(500)]
    with pytest.raises(ValueError):
        updater.download_update(case['player'], opener=opener, accelerate='always',
            direct_opener=mirrors)
    assert preferred_path(case).exists() is False

    updater._remember_download_site(case['player'], MIRROR_ONE)
    opener, mirrors = network_transports(case, opener_routes={})
    mirrors.routes[mirror_url(MIRROR_ONE, case)] = [http_error(500)]
    mirrors.routes[mirror_url(MIRROR_TWO, case)] = [http_error(500)]
    opener.routes[case['asset_url']] = [http_error(500)]
    with pytest.raises(ValueError):
        updater.download_update(case['player'], opener=opener, accelerate='always',
            direct_opener=mirrors)
    assert memory_prefixes(case) == MIRROR_ONE


# --- Same-site resume --------------------------------------------------------

@pytest.mark.parametrize('validator_name,validator_value', [
    ('ETag', '"synthetic-etag"'),
    ('Last-Modified', 'Wed, 01 Jan 2026 00:00:00 GMT'),
    (None, None),
])
@pytest.mark.parametrize('interruption', [
    ConnectionResetError('synthetic reset'),
    http.client.IncompleteRead(b'partial'),
])
def test_interrupted_download_resumes_once_with_range_and_if_range(accelerate_case,
        monkeypatch, capsys, validator_name, validator_value, interruption):
    case = accelerate_case
    monkeypatch.setattr(updater, 'GITHUB_ACCELERATE_PREFIXES', (MIRROR_ONE,))
    split = len(case['full']) // 2
    headers = {validator_name: validator_value} if validator_name else {}
    url = mirror_url(MIRROR_ONE, case)
    opener, mirrors = network_transports(case, mirrors={
        url: [
            {'data': case['full'], 'fail_after': split, 'fail_error': interruption,
             'headers': headers},
            {'data': case['full'][split:], 'status': 206,
             'headers': {'Content-Range': 'bytes %d-%d/%d' % (
                 split, len(case['full']) - 1, len(case['full']))}},
        ],
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert Path(result['archive']).read_bytes() == case['full']
    assert result['sha256'] == sha(case['full'])
    assert len(mirrors.calls) == 2
    assert 'range' not in mirrors.calls[0]['headers']
    assert mirrors.calls[1]['headers']['range'] == 'bytes=%d-' % split
    if validator_name:
        assert mirrors.calls[1]['headers']['if-range'] == validator_value
    else:
        assert 'if-range' not in mirrors.calls[1]['headers']
    assert [call['timeout'] for call in mirrors.calls] == [10, 10]
    progress = progress_lines(capsys.readouterr().err)
    assert progress and all(line['mirror'] == 'mirror-one.example' for line in progress)
    assert [line['bytes'] for line in progress] == [split, len(case['full'])]
    assert progress[-1]['progress'] == 100


def test_resume_200_response_discards_partial_and_rereads_whole_package(
        accelerate_case, monkeypatch):
    case = accelerate_case
    monkeypatch.setattr(updater, 'GITHUB_ACCELERATE_PREFIXES', (MIRROR_ONE,))
    split = len(case['full']) // 2
    url = mirror_url(MIRROR_ONE, case)
    opener, mirrors = network_transports(case, mirrors={
        url: [
            {'data': b'X' * len(case['full']), 'fail_after': split,
             'fail_error': ConnectionResetError('synthetic reset'),
             'headers': {'ETag': '"synthetic-etag"'}},
            {'data': case['full'], 'status': 200},
        ],
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert Path(result['archive']).read_bytes() == case['full']
    assert len(mirrors.calls) == 2
    assert mirrors.calls[1]['headers']['range'] == 'bytes=%d-' % split
    assert mirrors.calls[1]['headers']['if-range'] == '"synthetic-etag"'


def test_resume_206_digest_covers_the_retained_partial_bytes(accelerate_case,
        two_mirrors):
    case = accelerate_case
    split = len(case['full']) // 2
    url_one = mirror_url(MIRROR_ONE, case)
    url_two = mirror_url(MIRROR_TWO, case)
    opener, mirrors = network_transports(case, mirrors={
        url_one: [
            # The retained prefix is not the real package: only hashing the
            # resumed bytes would miss it and accept an invalid archive.
            {'data': b'X' * len(case['full']), 'fail_after': split,
             'fail_error': ConnectionResetError('synthetic reset')},
            {'data': case['full'][split:], 'status': 206},
        ],
        url_two: case['full'],
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert [call['url'] for call in mirrors.calls] == [url_one, url_one, url_two]
    assert 'range' not in mirrors.calls[2]['headers']
    assert Path(result['archive']).read_bytes() == case['full']
    assert memory_prefixes(case) == MIRROR_TWO


def test_resume_only_once_then_switches_site_without_range(accelerate_case, two_mirrors):
    case = accelerate_case
    split = len(case['full']) // 2
    url_one = mirror_url(MIRROR_ONE, case)
    url_two = mirror_url(MIRROR_TWO, case)
    opener, mirrors = network_transports(case, mirrors={
        url_one: [
            {'data': case['full'], 'fail_after': split,
             'fail_error': ConnectionResetError('synthetic reset')},
            {'data': case['full'][split:], 'fail_after': 0,
             'fail_error': ConnectionResetError('synthetic reset again')},
        ],
        url_two: case['full'],
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert [call['url'] for call in mirrors.calls] == [url_one, url_one, url_two]
    assert 'range' not in mirrors.calls[0]['headers']
    assert mirrors.calls[1]['headers']['range'] == 'bytes=%d-' % split
    assert 'range' not in mirrors.calls[2]['headers']
    assert Path(result['archive']).read_bytes() == case['full']
    assert memory_prefixes(case) == MIRROR_TWO


def test_resume_unexpected_status_switches_site(accelerate_case, two_mirrors):
    case = accelerate_case
    split = len(case['full']) // 2
    url_one = mirror_url(MIRROR_ONE, case)
    url_two = mirror_url(MIRROR_TWO, case)
    opener, mirrors = network_transports(case, mirrors={
        url_one: [
            {'data': case['full'], 'fail_after': split,
             'fail_error': ConnectionResetError('synthetic reset')},
            {'data': b'', 'status': 416},
        ],
        url_two: case['full'],
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert [call['url'] for call in mirrors.calls] == [url_one, url_one, url_two]
    assert 'range' not in mirrors.calls[2]['headers']
    assert Path(result['archive']).read_bytes() == case['full']


@pytest.mark.parametrize('fault', ['short_body', 'http_404'])
def test_clean_or_http_failure_sends_no_range_and_next_site_downloads_from_scratch(
        accelerate_case, two_mirrors, fault):
    case = accelerate_case
    url_one = mirror_url(MIRROR_ONE, case)
    url_two = mirror_url(MIRROR_TWO, case)
    failure = {'data': case['full'][:-1]} if fault == 'short_body' else http_error(404)
    opener, mirrors = network_transports(case, mirrors={
        url_one: [failure],
        url_two: [case['full']],
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert [call['url'] for call in mirrors.calls] == [url_one, url_two]
    assert 'range' not in mirrors.calls[0]['headers']
    assert 'range' not in mirrors.calls[1]['headers']
    assert Path(result['archive']).read_bytes() == case['full']


def test_interruption_with_no_bytes_written_does_not_send_range(accelerate_case,
        two_mirrors):
    case = accelerate_case
    url_one = mirror_url(MIRROR_ONE, case)
    url_two = mirror_url(MIRROR_TWO, case)
    opener, mirrors = network_transports(case, mirrors={
        url_one: [{'data': case['full'], 'fail_after': 0,
                   'fail_error': ConnectionResetError('synthetic reset')}],
        url_two: [case['full']],
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert [call['url'] for call in mirrors.calls] == [url_one, url_two]
    assert 'range' not in mirrors.calls[1]['headers']


# --- CLI and failure messages ------------------------------------------------

def test_download_update_rejects_invalid_mode_or_prefixes_before_check(accelerate_case,
        monkeypatch):
    case = accelerate_case

    def forbidden(*args, **kwargs):
        raise AssertionError('validation must happen before any network access')

    monkeypatch.setattr(updater, 'check_update', forbidden)
    with pytest.raises(ValueError, match='invalid_accelerate_mode'):
        updater.download_update(case['player'], accelerate='sometimes')
    with pytest.raises(ValueError, match='invalid_accelerate_prefix'):
        updater.download_update(case['player'], accelerate='always',
            accelerate_prefixes=[MIRROR_ONE, 'http://bad.example/'])
    with pytest.raises(ValueError, match='invalid_accelerate_prefix'):
        updater.download_update(case['player'], accelerate='always',
            accelerate_prefixes='https://mirror-one.example/')
    assert not (case['player'] / '.runtime/player-maintenance/downloads').exists()


def test_main_rejects_invalid_prefix_before_any_network(accelerate_case, monkeypatch,
        capsys):
    case = accelerate_case

    def forbidden(*args, **kwargs):
        raise AssertionError('invalid prefixes must fail before the index request')

    monkeypatch.setattr(updater, 'check_update', forbidden)
    monkeypatch.setattr(updater, 'urlopen', forbidden)
    assert updater.main(['download', '--player', str(case['player']), '--accelerate',
        'always', '--accelerate-prefix', MIRROR_ONE, '--accelerate-prefix',
        'https://localhost/']) == 1
    output = json.loads(capsys.readouterr().out)
    assert output['status'] == 'failed' and output['error_code'] == 'invalid_accelerate_prefix'
    assert '自定义加速前缀格式不合法' in output['error']
    assert 'https://localhost/' not in output['error']


def test_main_passes_accelerate_arguments_to_download_only(accelerate_case, monkeypatch,
        capsys):
    case = accelerate_case
    calls = []

    def fake_download(player, **kwargs):
        calls.append((player, kwargs))
        return {'status': 'downloaded'}

    monkeypatch.setattr(updater, 'download_update', fake_download)
    assert updater.main(['download', '--player', str(case['player'])]) == 0
    assert json.loads(capsys.readouterr().out) == {'status': 'downloaded'}
    assert calls[-1][1]['accelerate'] == 'never'
    assert calls[-1][1]['accelerate_prefixes'] == []
    assert calls[-1][1]['opener'] is None and calls[-1][1]['proxy_resolver'] is None

    assert updater.main(['download', '--player', str(case['player']), '--accelerate',
        'auto', '--accelerate-prefix', MIRROR_ONE, '--accelerate-prefix', CUSTOM_MIRROR,
        '--system-proxy']) == 0
    json.loads(capsys.readouterr().out)
    player, kwargs = calls[-1]
    assert str(player) == str(case['player'])
    assert kwargs['accelerate'] == 'auto'
    assert kwargs['accelerate_prefixes'] == [MIRROR_ONE, CUSTOM_MIRROR]
    assert callable(kwargs['opener']) and callable(kwargs['proxy_resolver'])


@pytest.mark.parametrize('argv', [
    ['check', '--player', 'PLAYER'],
    ['inspect', '--player', 'PLAYER', '--archive', 'ARCHIVE'],
    ['launch', '--player', 'PLAYER'],
    ['worker', '--player', 'PLAYER'],
    ['recover', '--player', 'PLAYER'],
])
def test_only_download_accepts_accelerate_flags(accelerate_case, capsys, argv):
    player = str(accelerate_case['player'])
    archive = str(accelerate_case['tmp_path'] / 'unused.zip')
    args = [player if item == 'PLAYER' else archive if item == 'ARCHIVE' else item
            for item in argv]
    with pytest.raises(SystemExit) as raised:
        updater.main(args + ['--accelerate', 'auto'])
    assert raised.value.code == 2
    assert '--accelerate' in capsys.readouterr().err


@pytest.mark.parametrize('code,failures,expected', [
    ('accelerate_sites_failed',
     [('gh-proxy.com', 'http_502'), ('github.com', 'timeout')],
     ['所有 GitHub 加速站均失败', 'gh-proxy.com（HTTP 502）', 'github.com（连接超时）',
      '回退到 GitHub 也未能下载']),
    ('direct_download_failed',
     [('github.com', 'http_503')],
     ['无法从 GitHub 下载更新包', 'github.com（HTTP 503）']),
])
def test_main_reports_site_failure_code_and_chinese_message(accelerate_case, monkeypatch,
        capsys, code, failures, expected):
    case = accelerate_case

    def fail(*args, **kwargs):
        error = ValueError(code)
        error.update_failures = failures
        raise error

    monkeypatch.setattr(updater, 'download_update', fail)
    assert updater.main(['download', '--player', str(case['player']), '--accelerate',
        'always']) == 1
    output = json.loads(capsys.readouterr().out)
    assert output['status'] == 'failed' and output['error_code'] == code
    for fragment in expected:
        assert fragment in output['error']
    assert 'http://' not in output['error'] and 'https://' not in output['error']
    assert case['player'].exists()


def test_main_other_failures_keep_the_existing_error_shape(accelerate_case, monkeypatch,
        capsys):
    case = accelerate_case

    def fail(*args, **kwargs):
        raise ValueError('no_update_available')

    monkeypatch.setattr(updater, 'download_update', fail)
    assert updater.main(['download', '--player', str(case['player'])]) == 1
    output = json.loads(capsys.readouterr().out)
    assert output == {'status': 'failed', 'error': 'no_update_available'}


# --- Cross-run resume and download directory hygiene ------------------------

def retained_paths(case):
    downloads = case['player'] / updater.DOWNLOAD_DIRECTORY
    partial = downloads / (case['asset_name'] + '.part')
    return partial, partial.with_name(partial.name + '.json')


def write_retained_state(case, site, validator, *, size=None, sha256=None):
    partial, state = retained_paths(case)
    partial.parent.mkdir(parents=True, exist_ok=True)
    partial.write_bytes(case['full'][:len(case['full']) // 2])
    state.write_text(json.dumps({'schema_version': 1, 'asset': case['asset_name'],
        'size': len(case['full']) if size is None else size,
        'sha256': sha(case['full']) if sha256 is None else sha256,
        'site': site, 'validator': validator}), encoding='utf-8')
    return partial, state


def test_killed_run_leaves_resumable_state_and_next_run_resumes(accelerate_case, two_mirrors):
    case = accelerate_case
    split = len(case['full']) // 2
    url = mirror_url(MIRROR_ONE, case)
    partial, state_path = retained_paths(case)

    class Killed(Exception):
        pass

    opener, mirrors = network_transports(case, mirrors={
        url: {'data': case['full'], 'fail_after': split, 'fail_error': Killed('process killed'),
              'headers': {'ETag': '"synthetic-etag"'}},
    })
    with pytest.raises(Killed):
        updater.download_update(case['player'], opener=opener, accelerate='always',
            direct_opener=mirrors)
    assert partial.read_bytes() == case['full'][:split]
    record = json.loads(state_path.read_text(encoding='utf-8'))
    assert record == {'schema_version': 1, 'asset': case['asset_name'],
        'size': len(case['full']), 'sha256': sha(case['full']),
        'site': MIRROR_ONE, 'validator': '"synthetic-etag"'}

    opener, mirrors = network_transports(case, mirrors={
        url: {'data': case['full'][split:], 'status': 206,
              'headers': {'Content-Range': 'bytes %d-%d/%d' % (
                  split, len(case['full']) - 1, len(case['full']))}},
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert Path(result['archive']).read_bytes() == case['full']
    assert len(mirrors.calls) == 1
    assert mirrors.calls[0]['headers']['range'] == 'bytes=%d-' % split
    assert mirrors.calls[0]['headers']['if-range'] == '"synthetic-etag"'
    assert not partial.exists() and not state_path.exists()


def test_partial_state_is_written_before_the_first_body_read(accelerate_case, two_mirrors):
    case = accelerate_case
    url = mirror_url(MIRROR_ONE, case)
    _, state_path = retained_paths(case)
    observed = {}

    def direct_opener(request, timeout=30):
        observed['timeout'] = timeout
        response = FakeResponse(url, case['full'], headers={'ETag': '"synthetic-etag"'})
        original = response.read

        def read(size=-1):
            if 'state' not in observed:
                observed['state'] = (json.loads(state_path.read_text(encoding='utf-8'))
                    if state_path.exists() else None)
            return original(size)

        response.read = read
        return response

    opener = Transport({updater.INDEX_URL: case['index_bytes']})
    assert updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=direct_opener)['status'] == 'downloaded'
    assert observed['timeout'] == 10
    assert observed['state'] == {'schema_version': 1, 'asset': case['asset_name'],
        'size': len(case['full']), 'sha256': sha(case['full']),
        'site': MIRROR_ONE, 'validator': '"synthetic-etag"'}


def test_interrupted_site_is_tried_before_the_remembered_preferred_site(accelerate_case,
        two_mirrors):
    case = accelerate_case
    split = len(case['full']) // 2
    write_retained_state(case, MIRROR_TWO, '"synthetic-etag"')
    updater._remember_download_site(case['player'], MIRROR_ONE)
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): case['full'],
        mirror_url(MIRROR_TWO, case): {'data': case['full'][split:], 'status': 206},
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert [call['url'] for call in mirrors.calls] == [mirror_url(MIRROR_TWO, case)]
    assert mirrors.calls[0]['headers']['range'] == 'bytes=%d-' % split
    assert Path(result['archive']).read_bytes() == case['full']


def test_another_site_never_resumes_retained_bytes(accelerate_case, two_mirrors):
    case = accelerate_case
    partial, state_path = write_retained_state(case, 'https://retired.example/', None)
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): case['full'],
        mirror_url(MIRROR_TWO, case): case['full'],
    })
    assert updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)['status'] == 'downloaded'
    assert len(mirrors.calls) == 1
    assert 'range' not in mirrors.calls[0]['headers']
    assert not partial.exists() and not state_path.exists()


def test_switching_site_discards_the_previous_site_bytes(accelerate_case, two_mirrors):
    case = accelerate_case
    split = len(case['full']) // 2
    partial, state_path = write_retained_state(case, MIRROR_ONE, '"synthetic-etag"')
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): [http_error(500)],
        mirror_url(MIRROR_TWO, case): case['full'],
    })
    assert updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)['status'] == 'downloaded'
    assert [call['url'] for call in mirrors.calls] == [
        mirror_url(MIRROR_ONE, case), mirror_url(MIRROR_TWO, case)]
    assert 'range' not in mirrors.calls[1]['headers']
    assert not partial.exists() and not state_path.exists()


@pytest.mark.parametrize('mutate', [
    lambda record: record.update(schema_version=2),
    lambda record: record.update(schema_version='1'),
    lambda record: record.update(asset='other.zip'),
    lambda record: record.update(size=record['size'] + 1),
    lambda record: record.update(sha256='0' * 64),
    lambda record: record.update(validator=7),
])
def test_unusable_retained_state_is_ignored_and_downloads_from_scratch(accelerate_case,
        two_mirrors, mutate):
    case = accelerate_case
    partial, state_path = write_retained_state(case, MIRROR_ONE, '"synthetic-etag"')
    record = json.loads(state_path.read_text(encoding='utf-8'))
    mutate(record)
    state_path.write_text(json.dumps(record), encoding='utf-8')
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): case['full'],
        mirror_url(MIRROR_TWO, case): case['full'],
    })
    assert updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)['status'] == 'downloaded'
    assert len(mirrors.calls) == 1
    assert 'range' not in mirrors.calls[0]['headers']


def test_complete_but_unverified_partial_is_not_resumed(accelerate_case, two_mirrors):
    case = accelerate_case
    partial, state_path = write_retained_state(case, MIRROR_ONE, None)
    partial.write_bytes(case['full'])
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): case['full'],
        mirror_url(MIRROR_TWO, case): case['full'],
    })
    assert updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)['status'] == 'downloaded'
    assert len(mirrors.calls) == 1
    assert 'range' not in mirrors.calls[0]['headers']


def test_corrupt_state_file_is_ignored_without_raising(accelerate_case, two_mirrors):
    case = accelerate_case
    partial, state_path = write_retained_state(case, MIRROR_ONE, None)
    state_path.write_text('{not json', encoding='utf-8')
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): case['full'],
    })
    assert updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)['status'] == 'downloaded'
    assert len(mirrors.calls) == 1
    assert 'range' not in mirrors.calls[0]['headers']
    assert not partial.exists() and not state_path.exists()


def test_failed_hash_discards_the_retained_bytes(accelerate_case, two_mirrors):
    case = accelerate_case
    tampered = bytearray(case['full'])
    tampered[-1] ^= 1
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): bytes(tampered),
        mirror_url(MIRROR_TWO, case): [http_error(500)],
    })
    opener.routes[case['asset_url']] = [http_error(500)]
    with pytest.raises(ValueError):
        updater.download_update(case['player'], opener=opener, accelerate='always',
            direct_opener=mirrors)
    partial, state_path = retained_paths(case)
    assert not partial.exists() and not state_path.exists()


def test_previous_run_directories_and_other_partials_are_pruned(accelerate_case, two_mirrors):
    case = accelerate_case
    downloads = case['player'] / updater.DOWNLOAD_DIRECTORY
    stale = downloads / ('download-' + '0' * 32)
    stale.mkdir(parents=True)
    (stale / case['asset_name']).write_bytes(case['full'])
    other = downloads / 'other-package.zip.part'
    other.write_bytes(b'stale')
    (downloads / 'other-package.zip.part.json').write_text('{}', encoding='utf-8')
    opener, mirrors = network_transports(case, mirrors={
        mirror_url(MIRROR_ONE, case): case['full'],
    })
    result = updater.download_update(case['player'], opener=opener, accelerate='always',
        direct_opener=mirrors)
    assert result['status'] == 'downloaded'
    assert not stale.exists()
    assert not other.exists()
    assert not (downloads / 'other-package.zip.part.json').exists()
    assert not list(downloads.glob('*.part'))
    assert [entry.name for entry in downloads.iterdir()] == [Path(result['archive']).parent.name]


# --- Per-hop redirect validation and prefix limits --------------------------

def test_direct_opener_disables_proxies_and_installs_the_hop_guard(monkeypatch):
    captured = {}

    def fake_build_opener(*handlers):
        captured['handlers'] = handlers
        return SimpleNamespace(open=lambda request, timeout=30: 'response')

    monkeypatch.setattr(updater, 'build_opener', fake_build_opener)
    assert updater._direct_opener({'mirror-one.example'})('request') == 'response'
    handlers = captured['handlers']
    proxy = next(handler for handler in handlers if isinstance(handler, ProxyHandler))
    assert proxy.proxies == {}
    guard = next(handler for handler in handlers
                 if isinstance(handler, updater._UpdateRedirectHandler))
    assert guard._allowed == {'mirror-one.example'}


def test_accelerated_open_without_injected_transport_uses_the_guarded_opener(
        accelerate_case, two_mirrors, monkeypatch):
    case = accelerate_case
    url = mirror_url(MIRROR_ONE, case)
    captured = {}

    def fake_build_opener(*handlers):
        captured['handlers'] = handlers
        return SimpleNamespace(open=lambda request, timeout=30: FakeResponse(url, b'asset'))

    monkeypatch.setattr(updater, 'build_opener', fake_build_opener)
    response = updater._open(url, accelerate_prefix=MIRROR_ONE)
    assert response.geturl() == url
    assert any(isinstance(handler, updater._UpdateRedirectHandler)
               for handler in captured['handlers'])
    assert any(isinstance(handler, ProxyHandler) and handler.proxies == {}
               for handler in captured['handlers'])
    response.close()


@pytest.mark.parametrize('hop', [
    'http://192.168.0.1/reboot',
    'http://169.254.169.254/latest/meta-data',
    'ftp://192.168.0.1/file',
    'https://192.168.0.1/',
    'https://foreign.example/',
    'https://user:password@mirror-one.example/',
    'https://mirror-one.example:8443/',
    'https://github.com/somewhere/else',
])
def test_every_redirect_hop_must_stay_on_allowed_hosts(hop):
    guard = updater._UpdateRedirectHandler(
        {'mirror-one.example', *updater.GITHUB_UPDATE_HOSTS})
    request = Request('https://mirror-one.example/https://github.com/x')
    with pytest.raises(ValueError, match='unsafe_update_redirect'):
        guard.redirect_request(request, None, 302, 'Found', {}, hop)


@pytest.mark.parametrize('hop', [
    'https://mirror-one.example/https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip',
    'https://release-assets.githubusercontent.com/github-production-release-asset/1?sp=r',
    'https://objects.githubusercontent.com/synthetic',
    'https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/asset.zip',
])
def test_allowed_redirect_hops_are_followed(hop):
    guard = updater._UpdateRedirectHandler(
        {'mirror-one.example', *updater.GITHUB_UPDATE_HOSTS})
    request = Request('https://mirror-one.example/https://github.com/x')
    followed = guard.redirect_request(request, None, 302, 'Found', {}, hop)
    assert followed.full_url == hop


def test_prefix_length_and_count_limits():
    host = 'a' * 240 + '.example'
    exact = 'https://' + host + '/' + 'b' * (updater.MAX_ACCELERATE_PREFIX_LENGTH
        - len('https://') - len(host) - 2) + '/'
    assert len(exact) == updater.MAX_ACCELERATE_PREFIX_LENGTH
    assert updater.validate_accelerate_prefix(exact) == exact
    with pytest.raises(ValueError, match='invalid_accelerate_prefix'):
        updater.validate_accelerate_prefix(exact + 'c')

    allowed = ['https://mirror-%d.example/' % number
               for number in range(updater.MAX_ACCELERATE_PREFIXES)]
    assert len(updater.validate_accelerate_prefixes(allowed)) == updater.MAX_ACCELERATE_PREFIXES
    with pytest.raises(ValueError, match='too_many_accelerate_prefixes'):
        updater.validate_accelerate_prefixes(allowed + ['https://mirror-extra.example/'])


def test_main_reports_too_many_prefixes_with_a_readable_message(accelerate_case, monkeypatch,
        capsys):
    case = accelerate_case

    def forbidden(*args, **kwargs):
        raise AssertionError('invalid prefixes must fail before the index request')

    monkeypatch.setattr(updater, 'check_update', forbidden)
    argv = ['download', '--player', str(case['player']), '--accelerate', 'always']
    for number in range(updater.MAX_ACCELERATE_PREFIXES + 1):
        argv += ['--accelerate-prefix', 'https://mirror-%d.example/' % number]
    assert updater.main(argv) == 1
    output = json.loads(capsys.readouterr().out)
    assert output['status'] == 'failed' and output['error_code'] == 'too_many_accelerate_prefixes'
    assert '自定义加速前缀最多' in output['error']
