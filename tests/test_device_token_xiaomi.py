"""Offline checks for the statically analysed, *fail-closed* Xiaomi reader.

All fixtures are synthetic.  The MiLink file shape (``files/milink_<ordinal>``,
AES/ECB/PKCS5Padding, key ``waligamesdktoken``, JSON keys) was taken from the
decompiled 11.7.2/354 client's ``MilinkAccount``/``AESEncryption``/``ProDefine``
classes; no real Xiaomi account, session, service token or server response is
used here.
"""
import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from types import SimpleNamespace as NS

from pcr_maa.device_token import (
    CHANNEL_UNSUPPORTED, READER_SERVERS, DeviceToken, read_device_token,
)
from pcr_maa.device_token import xiaomi as xm

PKG = 'com.bilibili.priconne.mi'
KEY = b'waligamesdktoken'
UUID = 123456789
SERVICE_TOKEN = 'synthetic-service-token'
SECURITY_KEY = 'synthetic-security-key'
PASS_TOKEN = 'synthetic-pass-token'
NICKNAME = 'Tester'

# SHA-256 of the ciphertext produced from account_fields() below under
# AES-128-ECB/PKCS5 with KEY, pinned as a regression digest so a change of key,
# mode or padding cannot pass silently.
FIXTURE_SHA256 = '74695f1618e1622475f990f1712604e2c097ddba90a74fcdfc290844ed26ecaf'


def account_fields(**overrides):
    data = {
        'retCode': 0,
        'uuid': UUID,
        'serviceToken': SERVICE_TOKEN,
        'securityKey': SECURITY_KEY,
        'passToken': PASS_TOKEN,
        'nickname': NICKNAME,
        'headimgurl': '',
        'sex': 1,
        # Keys the SDK writes but MilinkAccount.a(String, AccountType) ignores.
        'loginStatus': 1,
        'hasInnerAvatar': False,
        'hasInnerNickname': True,
        'hasInnerSex': False,
        'isSetGuide': False,
    }
    data.update(overrides)
    return data


def account_json(**overrides):
    return json.dumps(account_fields(**overrides), ensure_ascii=False,
                      separators=(',', ':')).encode('utf-8')


def encrypt(plain):
    return AES.new(KEY, AES.MODE_ECB).encrypt(pad(plain, 16))


def blob_for(**overrides):
    return encrypt(account_json(**overrides))


def remote(ordinal):
    return xm.ACCOUNT_FILE.format(package=PKG, ordinal=ordinal)


def make_files(ordinals=(4,), **overrides):
    return {remote(ordinal): blob_for(**overrides) for ordinal in ordinals}


class Adb:
    """Fake adb: serves MiLink fixtures on pull and records every command."""

    def __init__(self, files, *, root_result=0, clock=None, step=0.0, stopped=None,
                 unpullable=()):
        self.files = files
        self.root_result = root_result
        self.clock = clock
        self.step = step
        self.stopped = stopped
        self.unpullable = set(unpullable)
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
            remote_path, local = args[1], args[2]
            if remote_path in self.unpullable or remote_path not in self.files:
                return NS(returncode=1, stdout='adb: error: failed to stat remote object', stderr='')
            with open(local, 'wb') as handle:
                handle.write(self.files[remote_path])
            self.pulled.append((remote_path, local))
            return NS(returncode=0, stdout='1 file pulled', stderr='')
        if args[:2] == ['shell', 'ls']:
            if args[2] in self.files:
                return NS(returncode=0, stdout=args[2], stderr='')
            if args[2] in self.unpullable:
                return NS(returncode=0, stdout=args[2], stderr='')
            return NS(returncode=1, stdout='', stderr='No such file or directory')
        raise AssertionError('unexpected adb call: %r' % (args,))


def run_account(*, files=None, adb_kwargs=None, **kwargs):
    files = make_files() if files is None else files
    adb = Adb(files, **(adb_kwargs or {}))
    options = dict(runner=adb, clock=lambda: 0.0)
    options.update(kwargs)
    return xm.read_xiaomi_account('synthetic-adb.exe', '127.0.0.1:65530', PKG, **options), adb


def run_token(*, files=None, adb_kwargs=None, **kwargs):
    files = make_files() if files is None else files
    adb = Adb(files, **(adb_kwargs or {}))
    options = dict(runner=adb, clock=lambda: 0.0)
    options.update(kwargs)
    return xm.read_xiaomi_token('synthetic-adb.exe', '127.0.0.1:65530', PKG, **options), adb


def test_static_key_paths_and_account_type_ordinals_match_the_sdk():
    assert xm.ACCOUNT_KEY == b'waligamesdktoken' and len(xm.ACCOUNT_KEY) == 16
    assert xm.ACCOUNT_TYPES == (
        'NOACCOUNT', 'XIAOMIClOUD', 'MITALK', 'LOCAL', 'MI', 'WX', 'QQ', 'WB', 'CANCEL')
    assert xm.ACCOUNT_TYPES[4] == 'MI' and xm.ACCOUNT_TYPES[6] == 'QQ'
    assert xm.ACCOUNT_FILE.format(package=PKG, ordinal=4) == \
        '/data/data/com.bilibili.priconne.mi/files/milink_4'
    assert xm.CANDIDATE_ORDINALS == (1, 2, 3, 4, 5, 6, 7)
    assert xm.ONLINE_SESSION_REQUIRED == 'device_token_xiaomi_online_session_required'
    assert xm.ONLINE_SESSION_REQUIRED in xm.REASONS
    assert xm.REASONS <= xm.TENCENT_REASONS | {xm.ONLINE_SESSION_REQUIRED}


def test_aes_ecb_fixture_is_pinned_and_round_trips():
    # Pin the exact ciphertext so a change of key, mode or padding cannot pass.
    ciphertext = blob_for()
    assert len(ciphertext) == 304
    digest = hashlib.sha256(ciphertext).hexdigest()
    assert digest == FIXTURE_SHA256
    account = xm._decrypt_account(ciphertext, 4)
    assert isinstance(account, xm.XiaomiAccount)
    assert (account.ordinal, account.account_type) == (4, 'MI')
    assert (account.ret_code, account.uuid, account.sex) == (0, UUID, 1)
    assert account.service_token == SERVICE_TOKEN
    assert account.security_key == SECURITY_KEY
    assert account.pass_token == PASS_TOKEN
    assert account.nickname == NICKNAME and account.headimgurl == ''
    assert account.has_avatar is False and account.has_nickname is True


def test_reads_local_snapshot_but_token_reader_fails_closed_without_network():
    result, adb = run_account()
    assert isinstance(result, xm.XiaomiAccount)
    assert result.service_token == SERVICE_TOKEN
    assert [remote_path for remote_path, _ in adb.pulled] == [remote(4)]

    token, adb = run_token()
    assert token == xm.ONLINE_SESSION_REQUIRED
    assert isinstance(token, str) and not isinstance(token, xm.XiaomiAccount)
    assert not isinstance(token, DeviceToken)
    assert [remote_path for remote_path, _ in adb.pulled] == [remote(4)]


def test_repr_is_redacted_and_clear_wipes_credentials():
    account, _ = run_account()
    shown = repr(account)
    assert shown == 'XiaomiAccount(<redacted>)'
    for secret in (SERVICE_TOKEN, SECURITY_KEY, PASS_TOKEN, NICKNAME, str(UUID)):
        assert secret not in shown
    account.clear()
    assert account.service_token == account.security_key == account.pass_token == ''
    assert account.nickname == account.headimgurl == account.account_type == ''
    assert (account.ordinal, account.uuid, account.ret_code, account.sex) == (0, 0, 0, 0)
    assert account.has_avatar is False and account.has_nickname is False


def test_maps_exact_json_fields_and_ignores_extra_sdk_keys():
    account = xm._decrypt_account(blob_for(
        uuid=42, nickname='测试昵称😀', headimgurl='https://example.invalid/a.png',
        securityKey='', passToken=''), 6)
    assert (account.ordinal, account.account_type) == (6, 'QQ')
    assert account.uuid == 42 and account.nickname == '测试昵称😀'
    assert account.headimgurl == 'https://example.invalid/a.png'
    assert account.security_key == '' and account.pass_token == ''
    assert account.has_avatar is True and account.has_nickname is True
    # An unknown future key is tolerated: MilinkAccount.a(String, AccountType)
    # only reads the documented keys, just like org.json.
    data = account_fields()
    data['futureKey'] = {'nested': [1, 2, 3]}
    assert xm._parse_account(data, 4).service_token == SERVICE_TOKEN


def test_selects_the_only_existing_candidate_across_types():
    for ordinal, name in ((1, 'XIAOMIClOUD'), (2, 'MITALK'), (3, 'LOCAL'),
                          (4, 'MI'), (5, 'WX'), (6, 'QQ'), (7, 'WB')):
        account, adb = run_account(files=make_files((ordinal,)))
        assert isinstance(account, xm.XiaomiAccount)
        assert (account.ordinal, account.account_type) == (ordinal, name)
        assert [remote_path for remote_path, _ in adb.pulled] == [remote(ordinal)]
    # NOACCOUNT(0)/CANCEL(8) are never treated as login snapshots.
    assert 0 not in xm.CANDIDATE_ORDINALS and 8 not in xm.CANDIDATE_ORDINALS
    result, adb = run_account(files=make_files((0, 8)))
    assert result == xm.DATABASE_MISSING and not adb.pulled


def test_no_snapshot_is_database_missing_and_multiple_valid_are_ambiguous():
    result, adb = run_account(files={})
    assert result == xm.DATABASE_MISSING and not adb.pulled
    result, adb = run_token(files={})
    assert result == xm.DATABASE_MISSING
    # Missing candidates are only probed: failed pull + read-only `ls`, never staged.
    for call in adb.calls:
        assert call[0] in ('root', 'wait-for-device', 'pull') or call[:2] in (['shell', 'id'], ['shell', 'ls'])

    files = make_files((4, 6))
    result, adb = run_token(files=files)
    assert result == xm.AMBIGUOUS
    assert [remote_path for remote_path, _ in adb.pulled] == [remote(4), remote(6)]


@pytest.mark.parametrize('blob', [
    b'',
    b'x' * 16,
    b'plain text not encrypted',
    encrypt(b'not-json'),
    encrypt(b'[]'),
    encrypt(b'"text"'),
    encrypt(b'{}'),
    encrypt(json.dumps([account_fields()]).encode('utf-8')),
    encrypt(account_json()[:-1]),
    account_json(),
    blob_for(serviceToken=''),
    blob_for(serviceToken='has space'),
    blob_for(serviceToken='line\nbreak'),
    blob_for(uuid=0),
    blob_for(uuid=-1),
    blob_for(uuid='123'),
    blob_for(uuid=True),
    blob_for(retCode='0'),
    blob_for(sex='1'),
    blob_for(sex=True),
    blob_for(nickname=None),
    blob_for(headimgurl=123),
    blob_for(headimgurl='bad\nurl'),
    blob_for(securityKey='bad key'),
    blob_for(passToken=7),
])
def test_malformed_or_unrelated_blobs_fail_closed(blob):
    files = {remote(4): blob}
    result, adb = run_account(files=files)
    assert result == xm.SCHEMA_UNKNOWN
    result, adb = run_token(files=files)
    assert result == xm.SCHEMA_UNKNOWN


def test_missing_keys_and_oversize_inputs_are_schema_unknown():
    for missing in ('retCode', 'uuid', 'serviceToken', 'securityKey',
                    'passToken', 'nickname', 'headimgurl', 'sex'):
        data = account_fields()
        del data[missing]
        with pytest.raises(xm._Failure) as caught:
            xm._parse_account(data, 4)
        assert caught.value.code == xm.SCHEMA_UNKNOWN
    with pytest.raises(xm._Failure):
        xm._parse_account(account_fields(), 0)
    with pytest.raises(xm._Failure):
        xm._parse_account(account_fields(), 8)
    with pytest.raises(xm._Failure):
        xm._decrypt_account(b'a' * 16, 4)
    with pytest.raises(xm._Failure):
        xm._decrypt_account(b'\x00' * (xm._MAX_ACCOUNT_FILE + 16), 4)
    with pytest.raises(xm._Failure):
        xm._decrypt_account('not-bytes', 4)
    with pytest.raises(xm._Failure):
        xm._parse_account(account_fields(nickname='x' * (xm._MAX_NICKNAME + 1)), 4)
    with pytest.raises(xm._Failure):
        xm._parse_account(account_fields(serviceToken='x' * (xm._MAX_TOKEN + 1)), 4)


def test_existing_corrupt_candidate_wins_over_fail_closed_choice():
    files = make_files((4,))
    files[remote(6)] = b'corrupt'
    result, adb = run_account(files=files)
    assert result == xm.SCHEMA_UNKNOWN
    result, adb = run_token(files=files)
    assert result == xm.SCHEMA_UNKNOWN


def test_only_read_only_adb_commands_and_temporary_copies_are_removed():
    account, adb = run_account(files=make_files((4,)))
    assert isinstance(account, xm.XiaomiAccount)
    for call in adb.calls:
        assert call[0] in ('root', 'wait-for-device', 'pull') or call[:2] == ['shell', 'id'] \
            or call[:2] == ['shell', 'ls']
    joined = ' '.join(' '.join(call) for call in adb.calls)
    for word in ('am ', 'force-stop', 'start', 'input', 'tap', 'swipe', 'run-as', 'rm ', 'mv ', 'cp '):
        assert word not in joined
    for _, local in adb.pulled:
        assert not Path(local).exists()
        assert not Path(local).parent.exists()


def test_root_failure_skips_pulls():
    result, adb = run_account(adb_kwargs={'root_result': 1})
    assert result == xm.ROOT_UNAVAILABLE and not adb.pulled
    token, adb = run_token(adb_kwargs={'root_result': 1})
    assert token == xm.ROOT_UNAVAILABLE and not adb.pulled


def test_present_but_unpullable_snapshot_is_unreadable_not_missing():
    files = make_files((4,))
    result, adb = run_account(files=files, adb_kwargs={'unpullable': [remote(4)]})
    assert result == xm.UNREADABLE
    # A pull failure with an inconclusive existence probe is also unreadable.
    class WeirdAdb(Adb):
        def __call__(self, args, *, timeout):
            self.calls.append(list(args))
            if args[:2] == ['shell', 'id']:
                return NS(returncode=0, stdout='uid=0(root)', stderr='')
            if args and args[0] == 'pull':
                return NS(returncode=1, stdout='', stderr='')
            return NS(returncode=None, stdout='', stderr='')
    adb = WeirdAdb(files)
    assert xm.read_xiaomi_account('synthetic-adb.exe', 'serial', PKG,
                                  runner=adb, clock=lambda: 0.0) == xm.UNREADABLE


def test_stopped_and_timeout_map_to_fixed_reasons():
    files = make_files((4,))
    stopped = [False]
    result, adb = run_account(files=files, adb_kwargs={'stopped': stopped, 'clock': None},
                              stopped=lambda: stopped[0])
    assert result == xm.STOPPED and not adb.pulled
    token, adb = run_token(files=files, adb_kwargs={'stopped': stopped},
                           stopped=lambda: stopped[0])
    assert token == xm.STOPPED and not adb.pulled
    # Already stopped: no ADB command at all.
    calls = []
    assert xm.read_xiaomi_token('synthetic-adb.exe', 'serial', PKG, runner=lambda *a, **k: calls.append(a),
                                stopped=lambda: True) == xm.STOPPED
    assert calls == []
    # Shared preflight budget exhausted by a slow command.
    clock = [0.0]
    result, adb = run_account(files=files, clock=lambda: clock[0],
                              adb_kwargs={'clock': clock, 'step': 100.0}, budget=30.0)
    assert result == xm.TIMEOUT and not adb.pulled
    # Timeout raised by the runner mid-probe is mapped without leaking details.
    def slow(args, *, timeout):
        raise subprocess.TimeoutExpired('adb', timeout)
    result = xm.read_xiaomi_account('synthetic-adb.exe', 'serial', PKG, runner=slow,
                                    clock=lambda: 0.0, budget=0.0001)
    assert result == xm.TIMEOUT


def test_missing_adb_path_is_reported_without_running(tmp_path):
    result = xm.read_xiaomi_token(str(tmp_path / 'missing-adb.exe'), 'serial', PKG,
                                  clock=lambda: 0.0)
    assert result == xm.ADB_MISSING
    result = xm.read_xiaomi_account(str(tmp_path / 'missing-adb.exe'), 'serial', PKG,
                                    clock=lambda: 0.0)
    assert result == xm.ADB_MISSING


@pytest.mark.parametrize('package', ['bad package!', '', None, 'a' * 200, 'x;rm -rf /'])
def test_invalid_package_is_schema_unknown(package):
    result = xm.read_xiaomi_token('synthetic-adb.exe', 'serial', package, clock=lambda: 0.0)
    assert result == xm.SCHEMA_UNKNOWN


def test_unverified_reader_is_not_enabled_or_dispatched():
    assert 'cn-xiaomi' not in READER_SERVERS
    result = read_device_token('cn-xiaomi', 'missing-adb', 'serial', PKG)
    assert result == CHANNEL_UNSUPPORTED
