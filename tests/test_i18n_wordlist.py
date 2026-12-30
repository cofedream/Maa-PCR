"""User-visible source text wired through the i18n modules must have a繁體 entry.

The wiring convention is source-as-key: the exact Simplified-Chinese text is both
the dictionary key and the value passed to ``PcrText.T`` / ``{pcr:T '...'}`` /
``i18n.t``.  This suite extracts every wired literal from the product sources and
``interface.json`` labels, and fails when the flat wordlist
``assets/i18n/zh-Hant.json`` has no matching entry or when its placeholders do
not line up.  It is the coverage gate agreed for the 繁體（AI 翻译）option; it
does not scan for hardcoded Chinese that was deliberately left unwired (logs,
exception bodies, OCR patterns and tests are out of scope by design).
"""
from __future__ import annotations

import ast
import html
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORDLIST = ROOT / 'assets/i18n/zh-Hant.json'
GUI = ROOT / 'gui/MFAAvalonia'
CJK = re.compile(r'[\u4e00-\u9fff]')
PLACEHOLDER = re.compile(r'\{(\d+)\}')


def _load_pairs(path):
    duplicates = []

    def hook(pairs):
        seen = {}
        for key, value in pairs:
            if key in seen:
                duplicates.append(key)
            seen[key] = value
        return seen

    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=hook), duplicates


@pytest.fixture(scope='module')
def wordlist():
    data, duplicates = _load_pairs(WORDLIST)
    assert duplicates == [], f'duplicate wordlist keys: {sorted(set(duplicates))[:10]}'
    return data


def _unescape_csharp(text):
    out = []
    index = 0
    while index < len(text):
        char = text[index]
        if char != '\\':
            out.append(char)
            index += 1
            continue
        nxt = text[index + 1] if index + 1 < len(text) else ''
        mapping = {'n': '\n', 'r': '\r', 't': '\t', '\\': '\\', '"': '"', "'": "'", '0': '\0', 'a': '\a', 'b': '\b', 'f': '\f', 'v': '\v'}
        if nxt in mapping:
            out.append(mapping[nxt])
            index += 2
        elif nxt == 'u' and index + 5 < len(text):
            out.append(chr(int(text[index + 2:index + 6], 16)))
            index += 6
        else:
            out.append(char)
            index += 1
    return ''.join(out)


def _csharp_string(text, start):
    """Parse a C# string literal at ``start``; return (value, next_index) or None."""
    if text.startswith('@"', start):
        index = start + 2
        chars = []
        while index < len(text):
            if text[index] == '"':
                if index + 1 < len(text) and text[index + 1] == '"':
                    chars.append('"')
                    index += 2
                    continue
                return ''.join(chars), index + 1
            chars.append(text[index])
            index += 1
        return None
    if text[start:start + 1] == '"':
        index = start + 1
        chars = []
        while index < len(text):
            if text[index] == '\\':
                chars.append(text[index:index + 2])
                index += 2
                continue
            if text[index] == '"':
                return _unescape_csharp(''.join(chars)), index + 1
            chars.append(text[index])
            index += 1
        return None
    return None


MODULE_FILES = {
    'gui/MFAAvalonia/MFAAvalonia/Pcr/PcrText.cs',
    'gui/MFAAvalonia/MFAAvalonia/Pcr/PcrTextExtension.cs',
}


def _product_sources(suffix):
    """GUI product sources; bin/obj and the private *.Tests harness are excluded."""
    for path in sorted(GUI.rglob('*' + suffix)):
        parts = [part.lower() for part in path.relative_to(GUI).parts]
        if {'bin', 'obj'} & set(parts):
            continue
        if any(part.endswith('.tests') for part in parts):
            continue
        yield path


def _translation_alias_names():
    """Local ``string Tr(string source, ...)`` helpers that route to PcrText.T."""
    definition = re.compile(r'\bstring\s+(\w+)\s*\(\s*string\s+source\s*,\s*params\s+object\??\[\]\s+args\s*\)')
    names = set()
    for path in _product_sources('.cs'):
        if path.relative_to(ROOT).as_posix() in MODULE_FILES:
            continue
        for match in definition.finditer(path.read_text(encoding='utf-8')):
            if match.group(1) not in {'T', 'Translate'}:
                names.add(match.group(1))
    return names


def _csharp_keys():
    keys, problems = [], []
    aliases = sorted(_translation_alias_names())
    pattern = r'PcrText\s*\.\s*T\s*\(\s*' + (''.join(r'|(?<![\w.])' + re.escape(alias) + r'\s*\(\s*' for alias in aliases) if aliases else '')
    call = re.compile(pattern)
    for path in _product_sources('.cs'):
        if path.relative_to(ROOT).as_posix() in MODULE_FILES:
            continue
        text = path.read_text(encoding='utf-8')
        for match in call.finditer(text):
            # Skip the definition of a local helper (``string Tr(string source, ...``).
            if re.search(r'\bstring\s+$', text[max(0, match.start() - 20):match.start()]):
                continue
            line_start = text.rfind('\n', 0, match.start()) + 1
            line = text[line_start:text.find('\n', match.start())]
            if line.lstrip().startswith('//'):
                continue
            index = match.end()
            while index < len(text) and text[index] in ' \t\r\n':
                index += 1
            if text.startswith('$', index):
                problems.append(f'{path.relative_to(ROOT)}:{text.count(chr(10), 0, match.start()) + 1}: interpolated string passed to a translation call')
                continue
            parsed = _csharp_string(text, index)
            line_no = text.count('\n', 0, match.start()) + 1
            if parsed is None:
                # Pass-through helpers (``string Tr(string source, ...) => PcrText.T(source, args)``)
                # are covered through their literal call sites, not here.
                if re.match(r'(?:source|Source)\b', text[index:index + 40]):
                    continue
                problems.append(f'{path.relative_to(ROOT)}:{line_no}: translation call first argument is not a string literal')
                continue
            keys.append((parsed[0], f'{path.relative_to(ROOT)}:{line_no}'))
    return keys, problems


def _xaml_keys():
    keys = []
    extension = re.compile(r'\{pcr:T\s+(?:Source\s*=\s*)?([\'"])(.*?)\1\s*\}')
    for path in _product_sources('.axaml'):
        for line_no, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            for match in extension.finditer(line):
                keys.append((html.unescape(match.group(2)), f'{path.relative_to(ROOT)}:{line_no}'))
    return keys


def _python_modules_with_i18n():
    """Files that import the i18n helper, with the local names bound to ``t``/``i18n``."""
    modules = {}
    for path in sorted((ROOT / 'src/pcr_maa').rglob('*.py')):
        text = path.read_text(encoding='utf-8')
        if 'i18n' not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as error:  # pragma: no cover - surfaced by import tests
            raise AssertionError(f'{path.relative_to(ROOT)} does not parse: {error}')
        names, module_names = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.split('.')[-1] == 'i18n':
                for alias in node.names:
                    if alias.name == 't':
                        names.add(alias.asname or 't')
            if isinstance(node, ast.ImportFrom) and node.level and not node.module:
                for alias in node.names:
                    if alias.name == 'i18n':
                        module_names.add(alias.asname or 'i18n')
            if isinstance(node, ast.ImportFrom) and node.module == 'i18n':
                for alias in node.names:
                    if alias.name == 't':
                        names.add(alias.asname or 't')
                    if alias.name == 'i18n':
                        module_names.add(alias.asname or 'i18n')
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == 'pcr_maa.i18n' or alias.name.endswith('.i18n'):
                        module_names.add(alias.asname or alias.name)
        if names or module_names:
            modules[path] = (tree, names, module_names)
    return modules


def _python_keys():
    keys, problems = [], []
    for path, (tree, names, module_names) in _python_modules_with_i18n().items():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            is_t = (isinstance(func, ast.Name) and func.id in names) or (
                isinstance(func, ast.Attribute) and func.attr == 't'
                and isinstance(func.value, ast.Name) and func.value.id in module_names)
            if not is_t:
                continue
            location = f'{path.relative_to(ROOT)}:{node.lineno}'
            if not node.args:
                problems.append(f'{location}: t() called without a source text')
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                keys.append((first.value, location))
            else:
                problems.append(f'{location}: t() first argument is not a string literal')
    return keys, problems


def _interface_keys():
    data = json.loads((ROOT / 'interface.json').read_text(encoding='utf-8'))
    keys = []

    def walk(value, where):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in ('label', 'description') and isinstance(child, str) and CJK.search(child):
                    keys.append((child, f'interface.json{where}/{key}'))
                walk(child, f'{where}/{key}')
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f'{where}[{index}]')

    walk(data, '')
    return keys


def _channel_keys():
    """Display text embedded in the account-channel catalog.

    The catalog is shared with the Python protocol (ids, labels and tips stay
    Simplified data), so only the display fields that the GUI passes through
    PcrText.T are required: login mode labels/tips and channel tips. Channel
    and server names are preserved as proper nouns (see docs/I18N.md).
    """
    data = json.loads((ROOT / 'src/pcr_maa/device_token/channels.json').read_text(encoding='utf-8'))
    keys = []
    for index, mode in enumerate(data.get('modes', [])):
        for field in ('label', 'tip'):
            value = mode.get(field)
            if isinstance(value, str) and CJK.search(value):
                keys.append((value, f'channels.json modes[{index}].{field}'))
    for index, channel in enumerate(data.get('channels', [])):
        tip = channel.get('tip')
        if isinstance(tip, str) and CJK.search(tip):
            keys.append((tip, f'channels.json channels[{index}].tip'))
    return keys


@pytest.fixture(scope='module')
def wired():
    csharp, csharp_problems = _csharp_keys()
    python, python_problems = _python_keys()
    entries = csharp + _xaml_keys() + python + _interface_keys()
    return entries, csharp_problems + python_problems


def test_wired_calls_use_string_literals(wired):
    _, problems = wired
    assert problems == [], 'i18n calls must pass the Simplified-Chinese source as a string literal:\n' + '\n'.join(problems[:40])


def test_every_wired_source_text_has_a_traditional_entry(wired, wordlist):
    entries, _ = wired
    assert entries, 'no wired i18n call sites were found; the extraction scan is broken'
    missing = sorted({(key, where) for key, where in entries if key not in wordlist})
    assert missing == [], (
        'wired source text without a assets/i18n/zh-Hant.json entry:\n'
        + '\n'.join(f'  {where}: {key!r}' for key, where in missing[:60]))


def test_wordlist_placeholders_match_arg_slots(wired, wordlist):
    entries, _ = wired
    keys = {key for key, _ in entries}
    mismatched = []
    for key, value in wordlist.items():
        if key not in keys:
            continue
        expected = PLACEHOLDER.findall(key)
        actual = PLACEHOLDER.findall(value)
        if expected != actual:
            mismatched.append((key, value, expected, actual))
    assert mismatched == [], 'placeholder slots differ between source and translation:\n' + '\n'.join(
        f'  {key!r} -> {value!r} ({expected} != {actual})' for key, value, expected, actual in mismatched[:40])


def test_wordlist_has_no_entries_without_a_wired_call_site(wired, wordlist):
    entries, _ = wired
    keys = {key for key, _ in entries}
    keys.update(key for key, _ in _channel_keys())
    stale = sorted(set(wordlist) - keys)
    assert stale == [], 'wordlist entries that no wired call site or interface label uses:\n' + '\n'.join(
        f'  {key!r}' for key in stale[:40])


def test_channel_catalog_display_text_has_traditional_entries(wordlist):
    missing = [(key, where) for key, where in _channel_keys() if key not in wordlist]
    assert missing == [], 'account-channel display text without a wordlist entry:\n' + '\n'.join(
        f'  {where}: {key!r}' for key, where in missing)


def test_wordlist_is_flat_nonempty_and_format_safe(wordlist):
    problems = []
    for key, value in wordlist.items():
        if not isinstance(value, str) or not value.strip():
            problems.append(f'{key!r} -> {value!r}')
            continue
        if not isinstance(key, str) or not key.strip():
            problems.append(f'{key!r} -> {value!r}')
            continue
        slots = [int(number) for number in PLACEHOLDER.findall(key)]
        if slots:
            template = key if key == value else value
            try:
                template.format(*['x'] * (max(slots) + 1))
            except (IndexError, KeyError, ValueError):
                problems.append(f'{key!r} -> {value!r} is not format-safe')
    assert problems == [], 'invalid wordlist entries:\n' + '\n'.join(problems[:40])


def test_wordlist_has_no_metadata_or_nested_values(wordlist):
    for key, value in wordlist.items():
        assert not key.startswith('_'), f'wordlist must stay flat (no metadata key): {key!r}'
        assert isinstance(value, str), f'wordlist value must be a string: {key!r}'


def test_every_wired_source_text_is_simplified_chinese(wired):
    entries, _ = wired
    # Punctuation-only templates such as "{0} · {1}" carry no Chinese but are
    # still display text; identifiers/error codes such as "owner_denied" are not.
    identifier = re.compile(r'[A-Za-z0-9_./:\-]+')
    suspicious = sorted({(key, where) for key, where in entries
                         if not CJK.search(key) and identifier.fullmatch(key)})
    assert suspicious == [], 'wired identifier/error code was treated as display text:\n' + '\n'.join(
        f'  {where}: {key!r}' for key, where in suspicious[:40])
