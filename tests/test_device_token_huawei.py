"""Offline checks for the statically analysed, fail-closed Huawei reader.

All fixtures are synthetic: no real Huawei account, HMS Player, playerSign,
game user id, SharedPreferences copy or UO response is used.  The fixture shape
mirrors the preferences observed after the real 2026-12-20 login, including
``SP_KEY_UID``, ``user_account_uid`` and the login flags.  The tests also lock
in the central finding: the Huawei client persists only game user id markers,
never a reusable UO credential, so ``read_huawei_token`` must never return a
``DeviceToken`` or perform an HTTP request.
"""
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace as NS
from xml.sax.saxutils import escape

import pytest

from pcr_maa.device_token import (
    CHANNEL_UNSUPPORTED, DATABASE_MISSING, DeviceToken, READER_SERVERS,
    read_device_token,
)
from pcr_maa.device_token import huawei as hw

PKG = 'com.bilibili.priconne.huawei'
NOW = 1_800_000_000_000
UID = '2026121522324301000000'
REMOTE = hw.CONFIG_PREFS.format(package=PKG)
PLAYER_ID = 'synthetic-player-id'
PLAYER_SIGN = 'synthetic-player-sign'
DISPLAY_NAME = 'Tester'
SIGN_TS = '1800000000'
LEVEL = 12
DEVICE = {
    'udid': 'synthetic-udid',
    'bd_id': 'synthetic-bd-id',
    'old_buvid': 'synthetic-old-buvid',
    'cur_buvid': 'synthetic-cur-buvid',
}
RAW_INFO = json.dumps({
    **DEVICE,
    'oaid': 'synthetic-oaid',
    'android_id': '0123456789abcdef',
}, separators=(',', ':'))
# MD5(concatenated non-empty, non-excluded values in sorted key order + APP_KEY)
# for _build_form(PLAYER_ID, PLAYER_SIGN, DISPLAY_NAME, SIGN_TS, LEVEL, True,
# RAW_INFO, DEVICE, 'synthetic-oaid', NOW), cross-checked with a separate Java
# implementation of SignUtils.generateSign / MD5.sign.
EXPECTED_SIGNATURE = 'cc83c5e96d554e510f0043468659ab10'


def prefs_xml(body=''):
    return ('<?xml version="1.0" encoding="utf-8" standalone="yes" ?><map>'
            + body + '</map>')


def signed_in_xml():
    return prefs_xml(
        '<boolean name="has_agree_protocol" value="true" />'
        '<boolean name="is_new_user" value="false" />'
        '<boolean name="protocol_switch_account" value="false" />'
        '<string name="SP_KEY_UID">' + escape(UID) + '</string>'
        '<string name="user_account_uid">' + escape(UID) + '</string>'
        '<int name="privacy_version" value="110" />'
        '<boolean name="SCAN_QRCODE_AUTH_IS_FIRST" value="false" />'
        '<string name="unrelated_tracking_key">synthetic</string>')


class Adb:
    """Fake adb: serves remote fixtures on pull and records every command."""

    def __init__(self, files, *, missing=(), root_result=0, pull_result=0,
                 clock=None, step=0.0, stopped=None):
        self.files = files
        self.missing = set(missing)
        self.root_result = root_result
        self.pull_result = pull_result
        self.clock = clock
        self.step = step
        self.stopped = stopped
        self.is_root = False
        self.calls = []
        self.pulled = []

    def __call__(self, args, *, timeout):
        self.calls.append(list(args))
        if self.clock is not None:
            self.clock[0] += self.step
        if args[:2] == ['shell', 'id']:
            return NS(returncode=0, stdout='uid=0(root)' if self.is_root else 'uid=2000(shell)', stderr='')
        if args == ['root']:
            if self.root_result == 0:
                self.is_root = True
            return NS(returncode=self.root_result, stdout='restarting adbd', stderr='')
        if args == ['wait-for-device']:
            return NS(returncode=0, stdout='', stderr='')
        if args and args[0] == 'pull':
            if self.stopped is not None:
                self.stopped[0] = True
            remote, local = args[1], args[2]
            if self.pull_result != 0 or remote in self.missing or remote not in self.files:
                return NS(returncode=1, stdout='', stderr='adb: error: synthetic pull failure')
            Path(local).write_bytes(self.files[remote])
            self.pulled.append((remote, local))
            return NS(returncode=0, stdout='1 file pulled', stderr='')
        if args[:2] == ['shell', 'ls']:
            if args[2] in self.missing or args[2] not in self.files:
                return NS(returncode=1, stdout='', stderr='ls: No such file or directory')
            return NS(returncode=0, stdout=args[2] + '\n', stderr='')
        raise AssertionError('unexpected adb call: %r' % (args,))


class Post:
    """HTTP seam that fails the test if the reader ever tries to use it."""

    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        raise AssertionError('the Huawei reader must not perform HTTP requests')


def read(tmp_path, *, files=None, adb_kwargs=None, **kwargs):
    del tmp_path  # fixtures stay in memory; the fake adb writes to its own temp dir
    if files is None:
        files = {REMOTE: signed_in_xml().encode('utf-8')}
    adb = Adb(files, **(adb_kwargs or {}))
    post = Post()
    options = dict(runner=adb, post=post, now_ms=NOW, clock=lambda: 0.0)
    options.update(kwargs)
    result = hw.read_huawei_token('synthetic-adb.exe', '127.0.0.1:65530', PKG, **options)
    return result, adb, post


def assert_cleaned(adb):
    for _, local in adb.pulled:
        assert not Path(local).exists()
        assert not Path(local).parent.exists()


def reference_sign(form):
    excluded = {'item_name', 'item_desc', 'feign_sign', 'token', 'sign', 'appkey'}
    content = ''.join(
        value if type(value) is str else str(value)
        for key, value in sorted(form.items())
        if key.lower() not in excluded and value is not None
        and (value if type(value) is str else str(value)) != '')
    return hashlib.md5((content + hw.APP_KEY).encode('utf-8')).hexdigest()


def make_form(**overrides):
    options = dict(
        player_id=PLAYER_ID, player_sign=PLAYER_SIGN, display_name=DISPLAY_NAME,
        sign_ts=SIGN_TS, level=LEVEL, is_adult=True, raw_device_info=RAW_INFO,
        device=DEVICE, oaid='synthetic-oaid', now_ms=NOW)
    options.update(overrides)
    return hw._build_form(**options)


def test_persisted_login_marker_still_fails_closed_and_never_exchanges(tmp_path):
    result, adb, post = read(tmp_path)
    assert result == hw.CHANNEL_UNSUPPORTED == CHANNEL_UNSUPPORTED
    assert isinstance(result, str) and not isinstance(result, DeviceToken)
    assert result in hw.REASONS
    assert UID not in result and UID not in repr(result)
    assert not post.calls
    assert [Path(remote).name for remote, _ in adb.pulled] == ['uo_sdk_config_data.xml']
    assert_cleaned(adb)


def test_real_logged_in_prefs_shape_with_mirrored_uid_still_has_no_credential(tmp_path):
    """The 2026-12-20 logged-in device also held user_account_uid and flags.

    Both persisted values were just the numeric game user id; neither is a
    token.  Keep this observed shape as a regression fixture for the
    fail-closed path.
    """
    xml = signed_in_xml()
    assert '<string name="SP_KEY_UID">' in xml
    assert '<string name="user_account_uid">' in xml
    assert '<boolean name="protocol_switch_account" value="false" />' in xml
    result, adb, post = read(tmp_path, files={REMOTE: xml.encode('utf-8')})
    assert result == hw.CHANNEL_UNSUPPORTED
    assert not isinstance(result, DeviceToken)
    assert not post.calls
    assert [Path(remote).name for remote, _ in adb.pulled] == ['uo_sdk_config_data.xml']
    assert_cleaned(adb)


def test_missing_prefs_or_absent_marker_is_database_missing(tmp_path):
    result, adb, post = read(tmp_path, adb_kwargs={'missing': [REMOTE]})
    assert result == hw.DATABASE_MISSING == DATABASE_MISSING
    assert not adb.pulled and not post.calls
    assert any(call == ['shell', 'ls', REMOTE] for call in adb.calls)

    for xml in (
        prefs_xml('<string name="tracking_config">synthetic</string>'),
        prefs_xml('<string name="SP_KEY_UID"></string>'),
        prefs_xml('<string name="SP_KEY_UID" />'),
        prefs_xml('<string name="sp_key_uid">' + UID + '</string>'),
        prefs_xml('<int name="other" value="1" />'),
    ):
        result, adb, post = read(tmp_path, files={REMOTE: xml.encode('utf-8')})
        assert result == hw.DATABASE_MISSING
        assert not post.calls
        assert_cleaned(adb)


@pytest.mark.parametrize('xml', [
    '<map>',
    'not xml at all',
    '',
    '<map><string name="SP_KEY_UID">' + UID + '</string>',
])
def test_malformed_prefs_is_unreadable(tmp_path, xml):
    result, adb, post = read(tmp_path, files={REMOTE: xml.encode('utf-8')})
    assert result == hw.UNREADABLE
    assert not post.calls
    assert_cleaned(adb)


@pytest.mark.parametrize('xml', [
    '<prefs><string name="SP_KEY_UID">' + UID + '</string></prefs>',
    prefs_xml('<int name="SP_KEY_UID" value="123" />'),
    prefs_xml('<boolean name="SP_KEY_UID" value="true" />'),
    prefs_xml('<string name="SP_KEY_UID">not-a-number</string>'),
    prefs_xml('<string name="SP_KEY_UID">0</string>'),
    prefs_xml('<string name="SP_KEY_UID">-1</string>'),
    prefs_xml('<string name="SP_KEY_UID"> 123</string>'),
    prefs_xml('<string name="SP_KEY_UID">12 34</string>'),
    prefs_xml('<string name="SP_KEY_UID">' + '1' * 33 + '</string>'),
])
def test_wrong_prefs_schema_or_invalid_marker_is_schema_unknown(tmp_path, xml):
    result, adb, post = read(tmp_path, files={REMOTE: xml.encode('utf-8')})
    assert result == hw.SCHEMA_UNKNOWN
    assert not post.calls
    assert_cleaned(adb)


def test_duplicate_marker_is_ambiguous(tmp_path):
    xml = prefs_xml('<string name="SP_KEY_UID">111111</string>'
                    '<string name="SP_KEY_UID">222222</string>')
    result, adb, post = read(tmp_path, files={REMOTE: xml.encode('utf-8')})
    assert result == hw.AMBIGUOUS
    assert not post.calls
    assert_cleaned(adb)


def test_oversized_prefs_is_schema_unknown(tmp_path):
    xml = prefs_xml('<string name="SP_KEY_UID">' + UID + '</string>'
                    + ' ' * (hw._MAX_PREFS_BYTES + 1))
    raw = xml.encode('utf-8')
    assert len(raw) > hw._MAX_PREFS_BYTES
    result, adb, post = read(tmp_path, files={REMOTE: raw})
    assert result == hw.SCHEMA_UNKNOWN
    assert not post.calls
    assert_cleaned(adb)


def test_read_persisted_uid_is_internal_evidence_only(tmp_path):
    local = tmp_path / 'uo_sdk_config_data.xml'
    local.write_text(signed_in_xml(), encoding='utf-8')
    assert hw._read_persisted_uid(str(local)) == UID


def test_root_failure_skips_pull_and_never_exchanges(tmp_path):
    result, adb, post = read(tmp_path, adb_kwargs={'root_result': 1})
    assert result == hw.ROOT_UNAVAILABLE
    assert not adb.pulled and not post.calls
    assert not any(call[0] == 'pull' for call in adb.calls)


def test_failed_pull_on_existing_file_is_unreadable(tmp_path):
    result, adb, post = read(tmp_path, adb_kwargs={'pull_result': 1})
    assert result == hw.UNREADABLE
    assert not adb.pulled and not post.calls
    assert any(call == ['shell', 'ls', REMOTE] for call in adb.calls)


def test_missing_adb_path_and_invalid_package_are_fixed_reasons(tmp_path):
    result = hw.read_huawei_token(str(tmp_path / 'missing-adb.exe'), 'serial', PKG,
                                  now_ms=NOW, clock=lambda: 0.0)
    assert result == hw.ADB_MISSING
    result = hw.read_huawei_token('synthetic-adb.exe', 'serial', 'bad package!', now_ms=NOW)
    assert result == hw.SCHEMA_UNKNOWN


def test_uses_only_read_only_adb_commands_and_removes_temporary_copies(tmp_path):
    result, adb, post = read(tmp_path)
    assert result == CHANNEL_UNSUPPORTED
    assert adb.pulled
    for call in adb.calls:
        assert call[0] in ('root', 'wait-for-device', 'pull') \
            or call[:2] == ['shell', 'id'] or call[:2] == ['shell', 'ls']
    joined = [' '.join(call) for call in adb.calls]
    for forbidden in ('push', 'install', 'uninstall', ' force-stop', ' am ', ' start',
                      ' input', ' tap', ' swipe', ' rm ', ' mkdir', ' setprop', ' settings put'):
        assert not any(forbidden in call for call in joined)
    assert_cleaned(adb)


def test_initial_stop_touches_nothing(tmp_path):
    result, adb, post = read(tmp_path, stopped=lambda: True)
    assert result == hw.STOPPED
    assert not adb.calls and not post.calls


def test_stop_during_pull_is_reported_and_temp_copy_is_removed(tmp_path):
    stopped = [False]
    result, adb, post = read(tmp_path, adb_kwargs={'stopped': stopped},
                             stopped=lambda: stopped[0])
    assert result == hw.STOPPED
    assert adb.pulled and not post.calls
    assert_cleaned(adb)


def test_budget_timeout_returns_timeout_without_network(tmp_path):
    clock = [0.0]
    result, adb, post = read(tmp_path, adb_kwargs={'clock': clock, 'step': 100.0},
                             clock=lambda: clock[0], budget=30.0)
    assert result == hw.TIMEOUT
    assert not post.calls
    assert_cleaned(adb)


def test_build_form_matches_static_huawei_uo_fields():
    form = make_form()
    assert form == {
        'oaid': 'synthetic-oaid',
        'cp_id': '1',
        'app_id': '4058',
        'channel_id': '25',
        'udid': 'synthetic-udid',
        'channel_sdk_type': '0',
        'sdk_version': '3.5.6',
        'bd_info': RAW_INFO,
        'bd_id': 'synthetic-bd-id',
        'oldBuvid': 'synthetic-old-buvid',
        'curBuvid': 'synthetic-cur-buvid',
        'channel_sdk_version': '12.6.8',
        'timestamp': str(NOW),
        'auth_info_type': '3',
        'auth_info': '20',
        'auth_stats': '0',
        'channel_user_id': PLAYER_ID,
        'channel_token': PLAYER_SIGN,
        'channel_username': DISPLAY_NAME,
        'age': '20',
        'huawei_timestamp': SIGN_TS,
        'level': '12',
    }
    assert form['channel_user_id'] != UID
    assert 'appkey' not in form and 'sign' not in form
    for other_channel_field in ('oppo_ssoid', 'tencent_type', 'hf_sid', 'kaopu_openid',
                                'platformId', 'extra', 'channel_username2'):
        assert other_channel_field not in form


def test_build_form_minor_empty_device_info_and_missing_oaid():
    form = make_form(is_adult=False, raw_device_info='', oaid=None, level=0)
    assert form['age'] == '10'
    assert form['level'] == '0'
    assert 'bd_info' not in form
    assert form['oaid'] == ''
    assert DEVICE['udid'] == 'synthetic-udid'  # caller's mapping is not mutated
    # getLoginParams guards these fields with if-eqz, so null values are omitted.
    form = make_form(display_name=None, sign_ts=None, player_id=None, player_sign=None)
    for omitted in ('channel_user_id', 'channel_token', 'channel_username', 'huawei_timestamp'):
        assert omitted not in form
    assert form['bd_info'] == RAW_INFO


def test_sign_matches_independent_reference_and_hardcoded_vector():
    form = make_form()
    digest = hw._sign(form)
    assert re.fullmatch(r'[0-9a-f]{32}', digest) is not None
    assert digest == EXPECTED_SIGNATURE
    assert digest == reference_sign(form)
    excluded = {
        'sign': 'ignored', 'Sign': 'ignored', 'token': 'ignored', 'TOKEN': 'ignored',
        'item_name': 'ignored', 'ITEM_NAME': 'ignored', 'item_desc': 'ignored',
        'feign_sign': 'ignored', 'Feign_Sign': 'ignored', 'appkey': 'ignored',
        'APPKEY': 'ignored', 'empty': '', 'missing': None,
    }
    assert hw._sign({**form, **excluded}) == EXPECTED_SIGNATURE
    assert hw._sign({**form, 'channel_token': 'synthetic-other-player-sign'}) != digest
    assert hw._sign({**form, 'huawei_timestamp': '1800000001'}) != digest
    assert hw._sign({**form, 'extra': 'synthetic-extra'}) != digest


def test_reader_never_returns_a_device_token_or_uid(tmp_path):
    result, adb, post = read(tmp_path)
    assert type(result) is str
    assert not isinstance(result, DeviceToken)
    for hidden in (UID, PLAYER_ID, PLAYER_SIGN, DISPLAY_NAME):
        assert hidden not in str(result)
        assert hidden not in repr(result)
    assert not post.calls


def test_static_constants_match_huawei_client_resources():
    assert hw.APP_ID == '4058'
    assert hw.CP_ID == '1'
    assert hw.CHANNEL_ID == '25'
    assert hw.SDK_VERSION == '3.5.6'
    assert hw.CHANNEL_SDK_VERSION == '12.6.8'
    assert hw.CHANNEL_SDK_TYPE == '0'
    assert hw.APP_KEY == '9d3d0ccf7f1c4ec99e27b81cbf75a863'
    assert hw.USER_AGENT == 'Mozilla/5.0 UO-SDK-Client'
    assert hw.UID_KEY == 'SP_KEY_UID'
    assert hw.CONFIG_PREFS == '/data/data/{package}/shared_prefs/uo_sdk_config_data.xml'
    assert hw.EXCHANGE_URL == 'https://l1-uosdk-api.biligame.net/api/client/bind.session'


def test_reader_is_not_enabled_or_dispatched_by_shared_configuration():
    assert callable(hw.read_huawei_token)
    assert 'cn-huawei' not in READER_SERVERS
    assert read_device_token('cn-huawei', 'missing-adb', 'serial', PKG) == CHANNEL_UNSUPPORTED
