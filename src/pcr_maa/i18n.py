"""User-visible text translated through keyed ``assets/i18n`` dictionaries.

Callers pass a stable messageKey (for example ``t('pcr.daily.supported.detail')``).
The dictionaries are flat ``{"messageKey": "text"}`` maps: ``zh-CN.json`` is the
Base Simplified-Chinese text and the other files (currently ``zh-Hant.json``)
carry translations.  The language comes from the GUI's ``PI_CLIENT_LANGUAGE``
environment variable.  Translation is presentation only: a missing translation
falls back to the Simplified-Chinese base text, then to the key, and records the
missing key instead of raising, so a translation gap can never stop a run.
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
_dictionaries = {}   # language -> {messageKey: text}
_load_failures = {}  # language -> 'missing_file' | 'read_error' | 'invalid_json' | 'invalid_dictionary'
_missing_keys = {}   # language -> set(messageKey)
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
    """Sorted messageKeys with no translation in ``language`` (recorded, not raised)."""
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


def _lookup(language, key):
    template = _dictionary(language).get(key)
    return template if isinstance(template, str) and template else None


def t(key, *args):
    """Translate messageKey and fill ``{0}`` placeholders with ``args``.

    Missing translations fall back to ``zh-CN`` then to the key; formatting
    failures fall back to the base text so the key is never shown as UI copy.
    """
    if not isinstance(key, str):
        return ''
    if not key:
        return key
    language = current_language()
    template = _lookup(language, key)
    if template is None:
        with _STATE_LOCK:
            _missing_keys.setdefault(language, set()).add(key)
        if language != SIMPLIFIED:
            template = _lookup(SIMPLIFIED, key)
        if template is None:
            template = key
    if not args:
        return template
    try:
        return template.format(*args)
    except Exception:
        fallback = _lookup(SIMPLIFIED, key) or template
        try:
            return fallback.format(*args)
        except Exception:
            return fallback
