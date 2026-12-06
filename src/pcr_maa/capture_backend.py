"""Shared screenshot capture schemes for PCR profiles.

This module owns the backend names, the default, the settings dropdown order, the
MaaFramework screencap-mask mapping, the display restriction and the validation of
emulator-native extras. The GUI owns the settings UI, labels and the emulator
vendor resolution; a profile that builds its Maa controller in Python (the
Labyrinth child) uses this module to validate what reaches that controller and to
record the requested mask for capture evidence.

The C# side (PcrCaptureBackends.cs / PcrCaptureScheme.cs) keeps the matching
names and masks; both lists must be updated together.
"""
import json
import re
from pathlib import Path

ALL = ('raw-gzip', 'encode', 'raw-netcat', 'minicap-stream', 'emulator-extras')

# The subset offered in the settings dropdown, in display order.
UI = ('raw-gzip', 'emulator-extras', 'minicap-stream', 'encode')

DEFAULT = 'raw-gzip'

# Emulator-native capture is one backend; the Owner auto-detects the emulator
# vendor (MuMu 12, LDPlayer 9 or Androws) from the selected device. MuMu 12 is
# the only route with device evidence here; the other two are pre-configured but
# untested.
EMULATOR_EXTRAS_KINDS = ('mumu', 'ldplayer', 'androws')
TESTED_EMULATOR_EXTRAS_KIND = 'mumu'

# MaaFramework MaaAdbScreencapMethod values. Keeping plain ints here avoids a
# hard import of the native binding for callers that only validate data.
SCREENCAP_METHODS = {
    'encode': 2,
    'raw-gzip': 4,
    'raw-netcat': 8,
    'minicap-stream': 32,
    'emulator-extras': 64,
}

# Default scheme requests the lossless pair; every other scheme runs one method so
# the selected backend is the only one Maa may choose.
LOSSLESS_PAIR_MASK = SCREENCAP_METHODS['raw-gzip'] | SCREENCAP_METHODS['encode']

# These backends cannot bind an explicit physical display id. The Labyrinth child
# rejects a non-default display for them before allocating a controller.
DEFAULT_DISPLAY_ONLY = ('raw-netcat', 'minicap-stream', 'emulator-extras')

# Name MaaFramework prints in its speed-test log when this backend is selected.
# The emulator-native mask covers several vendor names; the caller only records
# the one the framework actually selected.
EXPECTED_LOG_NAMES = {
    'encode': 'Encode',
    'raw-gzip': 'RawWithGzip',
    'raw-netcat': 'RawByNetcat',
    'minicap-stream': 'MinicapStream',
    'emulator-extras': ('MuMuPlayerExtras', 'LDPlayerExtras', 'AndrowsExtras'),
}

_PACKAGE = re.compile(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+')
_MUMU_FIELDS = {'enable', 'path', 'lib', 'index', 'app_cloned_index'}
_LDPLAYER_FIELDS = {'enable', 'path', 'lib', 'index', 'pid'}


def validate(value):
    """Return the backend string, or raise ValueError('capture_backend_invalid')."""
    if type(value) is not str or value not in ALL:
        raise ValueError('capture_backend_invalid')
    return value


def screencap_mask(backend):
    """The MaaFramework screencap method bit for one backend."""
    return SCREENCAP_METHODS[validate(backend)]


def requested_mask(backend):
    """The mask a caller asks Maa for: the lossless pair, or the one method."""
    value = validate(backend)
    return LOSSLESS_PAIR_MASK if value == 'raw-gzip' else SCREENCAP_METHODS[value]


def expected_log_names(backend):
    """Speed-test log names this request may select."""
    names = EXPECTED_LOG_NAMES[validate(backend)]
    return names if isinstance(names, tuple) else (names,)


def requires_default_display(backend):
    """True when the scheme cannot bind a non-default physical display."""
    return validate(backend) in DEFAULT_DISPLAY_ONLY


def _path(value, *, directory, name=None):
    if (type(value) is not str or not value or len(value) > 4096
            or any(character in value for character in '\x00\r\n')
            or value.startswith(('\\\\', '//'))):
        raise ValueError('capture_extras_invalid')
    path = Path(value)
    exists = path.is_dir() if directory else path.is_file()
    if not path.is_absolute() or not exists:
        raise ValueError('capture_extras_invalid')
    if name is not None and path.name.lower() != name:
        raise ValueError('capture_extras_invalid')
    return value


def _integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError('capture_extras_invalid')
    return value


def _enable(config, expected):
    if set(config) != expected or config['enable'] is not True:
        raise ValueError('capture_extras_invalid')


def _package(value):
    if type(value) is not str or not 0 < len(value) <= 200 or not _PACKAGE.fullmatch(value):
        raise ValueError('capture_extras_invalid')
    return value


def validate_extras(backend, value, *, package):
    """Validate the emulator-native extras and bind the selected game package.

    ``value`` is the JSON object the Owner resolved from the selected device; the
    child never runs a vendor manager itself. The game package always comes from
    the selected server, so a mismatched or missing package fails closed.
    """
    backend = validate(backend)
    if backend != 'emulator-extras':
        if value is not None:
            raise ValueError('capture_extras_unexpected')
        return None
    if type(value) is not dict or len(value) != 1:
        raise ValueError('capture_extras_invalid')
    vendor, config = next(iter(value.items()))
    if type(config) is not dict:
        raise ValueError('capture_extras_invalid')
    package = _package(package)
    if vendor == 'mumu':
        _enable(config, _MUMU_FIELDS)
        _path(config['path'], directory=True)
        _path(config['lib'], directory=False, name='external_renderer_ipc.dll')
        _integer(config['index'], 0, 255)
        _integer(config['app_cloned_index'], 0, 255)
        return {'mumu': dict(config, app_package=package)}
    if vendor == 'ldplayer':
        _enable(config, _LDPLAYER_FIELDS)
        _path(config['path'], directory=True)
        _path(config['lib'], directory=False, name='ldopengl64.dll')
        _integer(config['index'], 0, 255)
        _integer(config['pid'], 1, 2**31 - 1)
        return {'ldplayer': dict(config)}
    if vendor == 'androws':
        _enable(config, {'enable'})
        return {'androws': {'enable': True, 'app_package': package}}
    raise ValueError('capture_extras_invalid')


def with_extras(options, backend, extras):
    """Return a JSON copy of the controller options with the extras merged."""
    if type(options) is not dict:
        raise ValueError('capture_options_invalid')
    value = validate(backend)
    result = json.loads(json.dumps(options, ensure_ascii=False))
    if extras is not None:
        if value != 'emulator-extras' or type(extras) is not dict:
            raise ValueError('capture_extras_unexpected')
        result['extras'] = json.loads(json.dumps(extras, ensure_ascii=False))
    elif value == 'emulator-extras':
        raise ValueError('capture_extras_required')
    return result
