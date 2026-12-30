"""Simplified-Chinese source text translated through ``assets/i18n`` dictionaries.

Callers pass the exact Simplified-Chinese text the GUI shows (for example
``t('每日任务')``).  The dictionary is a flat ``{"简体原文": "繁體译文"}`` map shipped
with the resources; the language comes from the GUI's ``PI_CLIENT_LANGUAGE``
environment variable.  Translation is presentation only: a missing key, a
missing file or broken JSON keeps the source text and records the key instead
of raising, so a translation gap can never stop a run.
"""
from pathlib import Path
import json
import os
import threading

SIMPLIFIED = 'zh-CN'
TRADITIONAL = 'zh-Hant'
LANGUAGE_ENVIRONMENT_VARIABLE = 'PI_CLIENT_LANGUAGE'

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]
_STATE_LOCK = threading.RLock()
_dictionary_root = _DEFAULT_ROOT
_language_override = None
_dictionaries = {}   # language -> {source: translation}
_load_failures = {}  # language -> 'missing_file' | 'read_error' | 'invalid_json' | 'invalid_dictionary'
_missing_keys = {}   # language -> set(source)
_load_count = {}


def _normalize(language):
    """Map the GUI's language codes to the dictionaries we ship; unknown is simplified."""
    if not isinstance(language, str) or not language.strip():
        return SIMPLIFIED
    normalized = language.strip().lower().replace('-', '_')
    if normalized in ('zh_hant', 'zh_tw', 'zh_hk', 'zh_mo'):
        return TRADITIONAL
    return SIMPLIFIED


def current_language():
    """The language used by :func:`t`: an explicit override, else the environment."""
    with _STATE_LOCK:
        override = _language_override
    if override is not None:
        return _normalize(override)
    return _normalize(os.environ.get(LANGUAGE_ENVIRONMENT_VARIABLE, ''))


def set_language(language):
    """Force a language for tests or embedding; ``None`` returns to the environment."""
    global _language_override
    with _STATE_LOCK:
        _language_override = None if language is None else str(language)
    return current_language()


def reset_for_tests():
    """Drop overrides, cached dictionaries and recorded diagnostics."""
    global _dictionary_root, _language_override
    with _STATE_LOCK:
        _dictionary_root = _DEFAULT_ROOT
        _language_override = None
        _dictionaries.clear()
        _load_failures.clear()
        _missing_keys.clear()
        _load_count.clear()


def set_dictionary_root(root):
    """Point the dictionary lookup at another repository root; ``None`` restores the default."""
    global _dictionary_root
    with _STATE_LOCK:
        _dictionary_root = _DEFAULT_ROOT if root is None else Path(root)
        _dictionaries.clear()
        _load_failures.clear()
        _missing_keys.clear()
        _load_count.clear()
    return _dictionary_root


def dictionary_path(language=None):
    """The JSON file :func:`t` reads for ``language`` (the current language by default)."""
    with _STATE_LOCK:
        root = _dictionary_root
    language = current_language() if language is None else _normalize(language)
    return Path(root) / 'assets' / 'i18n' / (language + '.json')


def missing_keys(language=None):
    """Sorted source keys that had no translation in ``language`` (recorded, not raised)."""
    language = current_language() if language is None else _normalize(language)
    with _STATE_LOCK:
        return sorted(_missing_keys.get(language, ()))


def load_failure(language=None):
    """Why the last dictionary load for ``language`` failed, or ``None`` when it loaded."""
    language = current_language() if language is None else _normalize(language)
    with _STATE_LOCK:
        return _load_failures.get(language)


def load_count(language=None):
    """How often the dictionary for ``language`` was read from disk (at most once per root)."""
    language = current_language() if language is None else _normalize(language)
    with _STATE_LOCK:
        return _load_count.get(language, 0)


def _dictionary(language):
    """Cached flat dictionary; a language is read from disk at most once per root."""
    with _STATE_LOCK:
        cached = _dictionaries.get(language)
        if cached is not None:
            return cached
        path = Path(_dictionary_root) / 'assets' / 'i18n' / (language + '.json')
        _load_count[language] = _load_count.get(language, 0) + 1
        entries = {}
        try:
            text = path.read_text(encoding='utf-8-sig')
        except FileNotFoundError:
            _load_failures[language] = 'missing_file'
        except (OSError, ValueError):
            _load_failures[language] = 'read_error'
        else:
            try:
                document = json.loads(text)
            except ValueError:
                _load_failures[language] = 'invalid_json'
            else:
                if not isinstance(document, dict):
                    _load_failures[language] = 'invalid_dictionary'
                else:
                    # Flat string maps only; a nested value is a missing translation, not a crash.
                    entries = {key: value for key, value in document.items()
                               if isinstance(key, str) and isinstance(value, str)}
        _dictionaries[language] = entries
        return entries


def t(source, *args):
    """Translate ``source`` and fill ``{0}`` placeholders with ``args``.

    Simplified Chinese (the authored language), missing translations and any
    formatting failure return the source text unchanged.
    """
    if not isinstance(source, str):
        return ''
    if not source:
        return source
    language = current_language()
    if language == SIMPLIFIED:
        template = source
    else:
        template = _dictionary(language).get(source)
        if not isinstance(template, str) or not template:
            with _STATE_LOCK:
                _missing_keys.setdefault(language, set()).add(source)
            template = source
    if not args:
        return template
    try:
        return template.format(*args)
    except Exception:
        return source
