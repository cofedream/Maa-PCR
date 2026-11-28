"""Screenshot capture backends shared by the axis runner and future configs.

This module owns the backend names, the default, the settings dropdown order and
the MaaFramework screencap-mask mapping. It is deliberately data/validation only:
the Owner builds the controller and applies the backend; Python callers only
validate and record it.

The axis runner is the first consumer. Once another configuration (for example
the labyrinth flow) has been validated with a non-default backend, this module can
back a global settings entry without touching each business module.
"""

# Every backend the wire protocol accepts. raw-netcat stays accepted for
# compatibility, but it showed no benefit over raw-gzip and is unstable.
# emulator-extras is the emulator-native path (MaaFramework: MuMu 12, LDPlayer 9,
# Androws and other vendor renderers); this build only wires the MuMu 12 route.
ALL = ('raw-gzip', 'encode', 'raw-netcat', 'minicap-stream', 'emulator-extras')

# The subset offered in the settings dropdown, in display order.
UI = ('raw-gzip', 'emulator-extras', 'minicap-stream', 'encode')

DEFAULT = 'raw-gzip'

# MaaFramework MaaAdbScreencapMethod values. Keeping plain ints here avoids a
# hard import of the native binding for callers that only validate data.
SCREENCAP_METHODS = {
    'encode': 2,
    'raw-gzip': 4,
    'raw-netcat': 8,
    'minicap-stream': 32,
    'emulator-extras': 64,
}

# Name MaaFramework prints in its speed-test log when this backend is selected.
EXPECTED_LOG_NAMES = {
    'encode': 'Encode',
    'raw-gzip': 'RawWithGzip',
    'raw-netcat': 'RawByNetcat',
    'minicap-stream': 'MinicapStream',
    'emulator-extras': 'MuMuPlayerExtras',
}


def validate(value):
    """Return the backend string, or raise ValueError('capture_backend_invalid')."""
    if type(value) is not str or value not in ALL:
        raise ValueError('capture_backend_invalid')
    return value


def screencap_mask(backend):
    """The MaaFramework screencap method bit for one backend."""
    return SCREENCAP_METHODS[validate(backend)]
