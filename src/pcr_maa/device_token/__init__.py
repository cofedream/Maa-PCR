"""Read device-resident login tokens without depending on a game feature.

The readers extract login material that an already signed-in emulator client
keeps on the device.  They only read private temporary copies, never persist
tokens on the PC, and report every failure as a fixed reason code.
"""
from .common import (
    ADB_MISSING, ALL_REASONS, AMBIGUOUS, BILIBILI_REASONS, CHANNEL_UNSUPPORTED,
    DATABASE_MISSING, EXCHANGE_FAILED, EXPIRED, ROOT_UNAVAILABLE,
    SCHEMA_UNKNOWN, STOPPED, TENCENT_REASONS, TIMEOUT, UNREADABLE, DeviceToken,
)
from .channels import (
    ACCOUNT_PASSWORD, CHANNELS, DEVICE_TOKEN, MODES, READER_SERVERS,
    SUPPORTED_SERVERS, AccountChannel, LoginMode, allowed_modes, default_mode,
    get_channel, supports_account_password, supports_device_token,
)
from . import bilibili, channels, mumu, oppo, tencent
from .bilibili import read_sdk_token
from .mumu import read_mumu_token
from .oppo import read_oppo_token
from .tencent import read_tencent_token


def read_device_token(server_id, adb_path, serial, package, *, stopped=lambda: False):
    """Return the signed-in device's token for ``server_id`` or a fixed reason.

    Every supported server uses the device-token path.  Only Bilibili, 应用宝
    and OPPO have calibrated readers; the remaining channels fail closed with
    ``device_token_channel_unsupported`` before touching ADB.  The MuMu reader
    exists but is not calibrated or dispatched here until real-device tests
    pass; call ``read_mumu_token`` directly for a trial.  Unknown server ids
    raise ``ValueError``; request validation rejects them before this point.
    """
    if server_id == 'cn-tencent':
        return tencent.read_tencent_token(adb_path, serial, package, stopped=stopped)
    if server_id == 'cn-oppo':
        return oppo.read_oppo_token(adb_path, serial, package, stopped=stopped)
    if server_id == 'cn-bilibili':
        return bilibili.read_sdk_token(adb_path, serial, package, stopped=stopped)
    if server_id in SUPPORTED_SERVERS:
        return CHANNEL_UNSUPPORTED
    raise ValueError('unsupported_device_token_server')


__all__ = [
    'ACCOUNT_PASSWORD', 'ADB_MISSING', 'ALL_REASONS', 'AMBIGUOUS',
    'AccountChannel', 'BILIBILI_REASONS', 'CHANNEL_UNSUPPORTED', 'CHANNELS',
    'DATABASE_MISSING', 'DEVICE_TOKEN', 'DeviceToken', 'EXCHANGE_FAILED',
    'EXPIRED', 'LoginMode', 'MODES', 'READER_SERVERS', 'ROOT_UNAVAILABLE',
    'SCHEMA_UNKNOWN', 'STOPPED', 'SUPPORTED_SERVERS', 'TENCENT_REASONS',
    'TIMEOUT', 'UNREADABLE', 'allowed_modes', 'bilibili', 'channels',
    'default_mode', 'get_channel', 'mumu', 'oppo', 'read_device_token',
    'read_mumu_token', 'read_oppo_token', 'read_sdk_token', 'read_tencent_token',
    'supports_account_password',
    'supports_device_token', 'tencent',
]
