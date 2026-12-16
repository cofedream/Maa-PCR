"""Load account-channel login modes from the shared JSON configuration.

The GUI embeds the same ``channels.json``; this module is the Python policy
view of it.  Malformed or unsupported configuration fails at import time
instead of silently guessing a channel or login mode.
"""
from dataclasses import dataclass
from importlib.resources import files
import json

ACCOUNT_PASSWORD = 'account_password'
DEVICE_TOKEN = 'device_token'
_MODE_IDS = frozenset((ACCOUNT_PASSWORD, DEVICE_TOKEN))


@dataclass(frozen=True)
class LoginMode:
    id: str
    label: str
    tip: str


@dataclass(frozen=True)
class AccountChannel:
    id: str
    label: str
    enabled: bool
    modes: tuple
    tip: str


def _text(value, name, *, allow_empty=False):
    if type(value) is not str or (not allow_empty and not value.strip()):
        raise RuntimeError('设备令牌渠道配置字段无效：' + name)
    return value


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RuntimeError('设备令牌渠道配置存在重复字段：' + key)
        result[key] = value
    return result


def _load():
    raw = files(__package__).joinpath('channels.json').read_text(encoding='utf-8')
    data = json.loads(raw, object_pairs_hook=_unique)
    if type(data) is not dict or set(data) != {'schema_version', 'modes', 'channels'}:
        raise RuntimeError('设备令牌渠道配置格式无效。')
    if type(data['schema_version']) is not int or data['schema_version'] != 1:
        raise RuntimeError('设备令牌渠道配置版本不受支持。')
    if type(data['modes']) is not list or type(data['channels']) is not list:
        raise RuntimeError('设备令牌渠道配置列表无效。')
    modes = []
    for row in data['modes']:
        if type(row) is not dict or set(row) != {'id', 'label', 'tip'}:
            raise RuntimeError('设备令牌登录方式配置无效。')
        modes.append(LoginMode(_text(row['id'], 'modes.id'), _text(row['label'], 'modes.label'),
                               _text(row['tip'], 'modes.tip')))
    if {mode.id for mode in modes} != _MODE_IDS or len(modes) != len(_MODE_IDS):
        raise RuntimeError('设备令牌登录方式配置缺失或重复。')
    channels = []
    for row in data['channels']:
        if type(row) is not dict or not {'id', 'label', 'enabled', 'modes'} <= set(row) \
                or set(row) - {'id', 'label', 'enabled', 'modes', 'tip'}:
            raise RuntimeError('设备令牌渠道项配置无效。')
        if type(row['enabled']) is not bool or type(row['modes']) is not list or not row['modes']:
            raise RuntimeError('设备令牌渠道启用状态或登录方式无效。')
        mode_ids = tuple(_text(value, 'channels.modes') for value in row['modes'])
        if len(set(mode_ids)) != len(mode_ids) or not set(mode_ids) <= _MODE_IDS:
            raise RuntimeError('设备令牌渠道引用了未知或重复的登录方式。')
        tip = _text(row.get('tip', ''), 'channels.tip', allow_empty=True)
        if not row['enabled'] and not tip:
            raise RuntimeError('不可选择的设备令牌渠道必须提供提示。')
        channels.append(AccountChannel(_text(row['id'], 'channels.id'),
                                       _text(row['label'], 'channels.label'),
                                       row['enabled'], mode_ids, tip))
    if not channels or len({channel.id for channel in channels}) != len(channels):
        raise RuntimeError('设备令牌渠道配置为空或重复。')
    return tuple(modes), tuple(channels)


MODES, CHANNELS = _load()
_BY_ID = {channel.id: channel for channel in CHANNELS}
SUPPORTED_SERVERS = frozenset(_BY_ID)
READER_SERVERS = frozenset(channel.id for channel in CHANNELS if channel.enabled)


def get_channel(server_id):
    channel = _BY_ID.get(server_id) if type(server_id) is str else None
    if channel is None:
        raise ValueError('unknown_game_server')
    return channel


def default_mode(server_id):
    return get_channel(server_id).modes[0]


def allowed_modes(server_id):
    return frozenset(get_channel(server_id).modes)


def supports_account_password(server_id):
    return ACCOUNT_PASSWORD in get_channel(server_id).modes


def supports_device_token(server_id):
    return DEVICE_TOKEN in get_channel(server_id).modes
