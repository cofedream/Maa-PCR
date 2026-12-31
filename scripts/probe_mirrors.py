"""Pre-release probe for the hardcoded GitHub accelerate mirrors; read-only.

Run manually from a maintainer machine before a release:

    python -X utf8 -B scripts/probe_mirrors.py
    python -X utf8 -B scripts/probe_mirrors.py --json

This is not a CI check: it needs the public internet, sends five requests per
mirror (index, raw, Range, HEAD, api.github.com) and uses a 25 second timeout.
The direct GitHub baseline is fetched first without any prefix, then every
mirror is fetched through `prefix + original URL` and compared byte for byte
against the baseline. Redirects must stay on the prefix host or return to
GitHub hosts; anything else marks the mirror unusable.

Only the release asset path decides usability, because the updater accelerates
release assets and nothing else. raw, Range, HEAD and api.github.com results
are informational (rate limiting can return 429/403) and never affect the exit
code. No files are written: the probe keeps everything in memory.

The mirror list is imported from the updater itself and there is no fallback
copy: probing a list the updater no longer uses would report on the wrong
mirrors, so a failed import stops the run instead.

Exit codes: 0 when every mirror is usable and matches the baseline, 1 when at
least one mirror is unusable, 2 when the direct baseline itself failed, 3 when
the updater's mirror list could not be imported.
"""
from pathlib import Path
import argparse
import hashlib
import importlib
import json
import os
import sys
import time
import unicodedata
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'shiwandehongbai/Maa-PCR'
INDEX_TARGET = 'https://github.com/' + REPOSITORY + '/releases/latest/download/update-index.json'
RAW_TARGET = 'https://raw.githubusercontent.com/' + REPOSITORY + '/main/README.md'
API_TARGET = 'https://api.github.com/repos/' + REPOSITORY
TIMEOUT_SECONDS = 25
MAX_BODY = 4 * 1024 * 1024
USER_AGENT = 'Maa-PCR-mirror-probe/1'
GITHUB_REDIRECT_HOSTS = frozenset((
    'github.com',
    'release-assets.githubusercontent.com',
    'objects.githubusercontent.com',
))
# The raw probe starts on raw.githubusercontent.com, so a mirror redirect back
# to that official host is acceptable for the raw target only.
RAW_REDIRECT_HOSTS = frozenset(('raw.githubusercontent.com',))
IMPORT_MODULES = ('pcr_maa.github_accelerate', 'pcr_maa.player_update')
PREFIX_NAMES = (
    'ACCELERATE_PREFIXES', 'GITHUB_ACCELERATE_PREFIXES', 'DEFAULT_ACCELERATE_PREFIXES',
    'GITHUB_PREFIXES', 'PREFIXES', 'DEFAULT_PREFIXES', 'ACCELERATE_SITES',
    'GITHUB_ACCELERATE_SITES', 'ACCELERATE_MIRRORS', 'GITHUB_MIRRORS', 'MIRRORS',
)
PREFIX_NAME_TOKENS = ('ACCELERATE', 'PREFIX', 'MIRROR', 'SITE')
PROXY_VARIABLES = ('HTTPS_PROXY', 'https_proxy', 'ALL_PROXY', 'all_proxy', 'HTTP_PROXY', 'http_proxy')
OPENER = build_opener()


def _looks_like_prefixes(value):
    if not isinstance(value, (tuple, list)) or not value:
        return False
    for item in value:
        if type(item) is not str or not item.startswith('https://') or not item.endswith('/'):
            return False
        if item == INDEX_TARGET or urlsplit(item).hostname is None or any(char.isspace() for char in item):
            return False
    return True


class MirrorListUnavailable(RuntimeError):
    """The updater's mirror list could not be imported; never probe a stale copy."""


def _load_prefixes():
    """Read the mirror list from the updater itself.

    There is deliberately no fallback copy here: probing a list that the
    updater no longer uses would report on the wrong mirrors.
    """
    sys.path.insert(0, str(ROOT / 'src'))
    failures = []
    for module_name in IMPORT_MODULES:
        try:
            module = importlib.import_module(module_name)
        except Exception as error:
            failures.append('%s: %s: %s' % (module_name, type(error).__name__, error))
            continue
        for name in PREFIX_NAMES:
            value = getattr(module, name, None)
            if _looks_like_prefixes(value):
                return list(value), '导入 %s.%s' % (module_name, name)
        for name in sorted(vars(module)):
            if not any(token in name.upper() for token in PREFIX_NAME_TOKENS):
                continue
            value = getattr(module, name)
            if _looks_like_prefixes(value):
                return list(value), '导入 %s.%s' % (module_name, name)
        failures.append('%s: 未找到可用的加速前缀常量' % module_name)
    raise MirrorListUnavailable('；'.join(failures) or '没有可导入的模块')


def _proxy_info():
    variables = {name: os.environ[name] for name in PROXY_VARIABLES if os.environ.get(name)}
    https_export = [name for name in ('HTTPS_PROXY', 'https_proxy', 'ALL_PROXY', 'all_proxy') if os.environ.get(name)]
    if https_export:
        note = ('检测到 %s，urllib 默认经该代理出网；以下延迟数据不代表中国大陆网络，'
                '请在中国大陆直连出口下复测。' % '/'.join(https_export))
    elif variables:
        note = '仅检测到 HTTP_PROXY，本脚本请求均为 HTTPS，延迟数据取自本机出口，仍受本地网络影响。'
    else:
        note = '未检测到 HTTPS_PROXY/ALL_PROXY，延迟数据取自本机直连出口，仍受本地网络影响。'
    return {'proxied': bool(https_export), 'variables': variables, 'note': note}


def _fetch(url, method='GET', headers=None):
    request = Request(url, headers={'User-Agent': USER_AGENT, **(headers or {})}, method=method)
    started = time.perf_counter()
    result = {'method': method, 'url': url, 'ok': False, 'status': None, 'final_url': None,
              'final_host': None, 'error': None, 'bytes': 0, 'sha256': None,
              'content_type': None, 'body': b''}
    try:
        with OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read(MAX_BODY) if method != 'HEAD' else b''
            result.update(ok=200 <= response.status < 300, status=response.status,
                          final_url=response.geturl(), content_type=response.headers.get('Content-Type'),
                          bytes=len(body), sha256=hashlib.sha256(body).hexdigest(), body=body)
    except HTTPError as error:
        body = b''
        if method != 'HEAD':
            try:
                body = error.read(MAX_BODY)
            except Exception:
                body = b''
        result.update(status=error.code, final_url=error.geturl(), error='HTTP %s' % error.code,
                      bytes=len(body), sha256=hashlib.sha256(body).hexdigest(), body=body)
    except Exception as error:
        reason = getattr(error, 'reason', error)
        result['error'] = '%s: %s' % (type(error).__name__, reason)
    result['latency_ms'] = round((time.perf_counter() - started) * 1000, 1)
    if result['final_url']:
        result['final_host'] = urlsplit(result['final_url']).hostname
    return result


def _summary(fetched):
    return {key: fetched[key] for key in (
        'method', 'url', 'ok', 'status', 'final_url', 'final_host', 'error',
        'bytes', 'sha256', 'content_type', 'latency_ms')}


def _probe_baseline():
    return {
        'index': _fetch(INDEX_TARGET),
        'raw': _fetch(RAW_TARGET),
        'api': _fetch(API_TARGET),
    }


def _allowed_hosts(prefix_host, target):
    allowed = {prefix_host} | set(GITHUB_REDIRECT_HOSTS)
    if target == 'raw':
        allowed |= set(RAW_REDIRECT_HOSTS)
    return allowed


def _target_verdict(fetched, baseline, allowed):
    reasons = []
    if not fetched['ok']:
        reasons.append('请求失败: ' + (fetched['error'] or 'HTTP %s' % fetched['status']))
        return reasons
    if fetched['body'] != baseline['body'] or fetched['sha256'] != baseline['sha256']:
        reasons.append('内容与直连基线不一致')
    if fetched['final_host'] not in allowed:
        reasons.append('终跳主机 %s 不在允许集合' % fetched['final_host'])
    if len(fetched['body']) >= MAX_BODY:
        reasons.append('响应超过 %s 字节上限' % MAX_BODY)
    return reasons


def _short_verdict(entry):
    if entry['ok']:
        return 'OK'
    if entry['status'] is None or not 200 <= entry['status'] < 300:
        return '失败'
    parts = []
    if not entry['matches_baseline']:
        parts.append('内容不符')
    if not entry['final_host_allowed']:
        parts.append('主机越界')
    return '+'.join(parts) if parts else '异常'


def _probe_station(prefix, baseline):
    prefix_host = urlsplit(prefix).hostname
    station = {'prefix': prefix, 'prefix_host': prefix_host}
    reasons = []
    for key, target in (('index', INDEX_TARGET), ('raw', RAW_TARGET)):
        fetched = _fetch(prefix + target)
        allowed = _allowed_hosts(prefix_host, key)
        verdict = _target_verdict(fetched, baseline[key], allowed)
        entry = _summary(fetched)
        entry.update(allowed_final_hosts=sorted(allowed), final_host_allowed=fetched['final_host'] in allowed,
                     matches_baseline=bool(fetched['ok'] and fetched['body'] == baseline[key]['body']
                                           and fetched['sha256'] == baseline[key]['sha256']))
        entry['ok'] = verdict == []
        station[key] = entry
        # Only the release asset path decides usability; the updater never accelerates
        # raw or api.github.com, so those results stay informational.
        if key == 'index':
            reasons.extend('索引: %s' % reason for reason in verdict)
    range_fetched = _fetch(prefix + INDEX_TARGET, headers={'Range': 'bytes=0-99'})
    range_entry = _summary(range_fetched)
    range_entry.update(supported=range_fetched['status'] == 206,
                       matches_prefix=bool(range_fetched['status'] == 206
                                           and range_fetched['body'] == baseline['index']['body'][:100]))
    station['range'] = range_entry
    station['head'] = _summary(_fetch(prefix + INDEX_TARGET, method='HEAD'))
    station['api'] = _summary(_fetch(prefix + API_TARGET))
    station['usable'] = station['index']['ok']
    station['reasons'] = reasons
    return station


def _build_report(prefixes, source, proxy, baseline):
    baseline_ok = all(baseline[key]['ok'] for key in ('index', 'raw'))
    report = {
        'read_only': True,
        'timeout_seconds': TIMEOUT_SECONDS,
        'targets': {'index': INDEX_TARGET, 'raw': RAW_TARGET, 'api': API_TARGET},
        'proxy': proxy,
        'mirrors_source': source,
        'mirrors': prefixes,
        'allowed_redirect_hosts': {
            'default': sorted(GITHUB_REDIRECT_HOSTS),
            'raw_extra': sorted(RAW_REDIRECT_HOSTS),
        },
        'baseline_ok': baseline_ok,
        'baseline': {key: _summary(baseline[key]) for key in ('index', 'raw', 'api')},
        'stations': [],
        'all_ok': False,
    }
    if not baseline_ok:
        report['error'] = '直连基线获取失败，无法比对加速站内容'
        return report
    for prefix in prefixes:
        report['stations'].append(_probe_station(prefix, baseline))
    report['all_ok'] = all(station['usable'] for station in report['stations'])
    return report


def _display_width(text):
    width = 0
    for char in str(text):
        width += 2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1
    return width


def _pad(text, width):
    text = str(text)
    return text + ' ' * max(0, width - _display_width(text))


def _code_text(entry):
    if entry['status'] is not None:
        return str(entry['status'])
    return 'ERR'


def _api_text(entry):
    text = _code_text(entry)
    if entry['status'] is not None and 200 <= entry['status'] < 300:
        text += '(JSON)' if 'json' in (entry['content_type'] or '').lower() else '(非JSON)'
    return text


def _render_table(headers, rows):
    widths = [max(_display_width(row[column]) for row in [headers, *rows]) for column in range(len(headers))]
    lines = ['  '.join(_pad(value, widths[index]) for index, value in enumerate(headers)).rstrip()]
    lines.append('  '.join('-' * widths[index] for index in range(len(headers))))
    for row in rows:
        lines.append('  '.join(_pad(value, widths[index]) for index, value in enumerate(row)).rstrip())
    return '\n'.join(lines)


def _render_human(report):
    lines = ['GitHub 加速站探测（只读，不写仓库文件）']
    lines.append('出口/代理: ' + report['proxy']['note'])
    if report['proxy']['variables']:
        lines.append('代理环境变量: ' + ', '.join('%s=%s' % pair for pair in report['proxy']['variables'].items()))
    lines.append('站点清单来源: %s（%s 个）' % (report['mirrors_source'], len(report['mirrors'])))
    baseline = report['baseline']
    if not report['baseline_ok']:
        lines.append('')
        for key, label in (('index', '索引'), ('raw', '原始')):
            entry = baseline[key]
            lines.append('直连基线%s失败: %s' % (label, entry['error'] or 'HTTP %s' % entry['status']))
        lines.append('无法建立内容基线，未探测加速站。请检查本机网络或代理出口后重试。')
        return '\n'.join(lines)
    lines.append('')
    lines.append('直连基线: 索引 sha256=%s bytes=%s 终跳=%s 耗时=%sms'
                 % (baseline['index']['sha256'], baseline['index']['bytes'],
                    baseline['index']['final_host'], baseline['index']['latency_ms']))
    lines.append('          原始 sha256=%s bytes=%s 终跳=%s 耗时=%sms'
                 % (baseline['raw']['sha256'], baseline['raw']['bytes'],
                    baseline['raw']['final_host'], baseline['raw']['latency_ms']))
    lines.append('          api.github.com 状态=%s 耗时=%sms'
                 % (_api_text(baseline['api']), baseline['api']['latency_ms']))
    lines.append('')
    headers = ('站点前缀', '索引', '原始', '索引终跳', '原始终跳', 'Range', 'HEAD', 'API',
               '延迟ms(索引/原始)', '可用')
    rows = []
    for station in report['stations']:
        index_entry, raw_entry = station['index'], station['raw']
        range_entry = station['range']
        range_text = _code_text(range_entry)
        if range_entry['supported'] and not range_entry['matches_prefix']:
            range_text += '(前缀不符)'
        rows.append((
            station['prefix'],
            _short_verdict(index_entry),
            _short_verdict(raw_entry),
            index_entry['final_host'] or '-',
            raw_entry['final_host'] or '-',
            range_text,
            _code_text(station['head']),
            _api_text(station['api']),
            '%s/%s' % (index_entry['latency_ms'], raw_entry['latency_ms']),
            '是' if station['usable'] else '否',
        ))
    lines.append(_render_table(headers, rows))
    lines.append('')
    unusable = [station for station in report['stations'] if not station['usable']]
    if unusable:
        lines.append('不可用站点:')
        for station in unusable:
            lines.append('  - %s: %s' % (station['prefix'], '; '.join(station['reasons'])))
    else:
        lines.append('判定: 全部站点的 Release 附件路径内容与直连基线一致，终跳主机均在允许范围内。')
    lines.append('')
    lines.append('说明: 可用性只看 Release 附件路径（索引列），因为更新器只加速 Release 附件；'
                 '原始文件、Range、HEAD 与 api.github.com 仅作信息展示，不影响退出码'
                 '（限流站点可能返回 429/403）；API 列的 JSON/非JSON 表示 2xx 响应是否为 GitHub API 内容。')
    lines.append('允许的终跳主机: 前缀主机、%s；原始文件探测额外允许 %s。'
                 % ('、'.join(sorted(GITHUB_REDIRECT_HOSTS)), '、'.join(sorted(RAW_REDIRECT_HOSTS))))
    if report['proxy']['proxied']:
        lines.append('延迟提示: 本次延迟数据经代理出口采集，不代表中国大陆网络。')
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='探测硬编码 GitHub 加速站清单是否可用（只读，不写任何文件；不进 CI）',
        epilog='退出码: 0 全部站点可用且内容一致；1 有站点不可用；2 直连基线获取失败；'
               '3 无法从更新器导入站点清单。')
    parser.add_argument('--json', action='store_true', help='只输出 JSON 报告')
    args = parser.parse_args(argv)
    try:
        prefixes, source = _load_prefixes()
    except MirrorListUnavailable as error:
        sys.stderr.write('无法从 src/pcr_maa 导入加速站清单，未进行探测：%s\n'
                         '请在源码检出根目录运行，并确认更新器模块可以导入。\n' % error)
        return 3
    proxy = _proxy_info()
    baseline = _probe_baseline()
    report = _build_report(prefixes, source, proxy, baseline)
    if args.json:
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    else:
        sys.stdout.write(_render_human(report) + '\n')
    sys.stdout.flush()
    if not report['baseline_ok']:
        return 2
    return 0 if report['all_ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
