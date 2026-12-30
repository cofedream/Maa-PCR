"""Independent fixed-scope CN labyrinth client.

Reuses the existing read-only authentication/wire primitives without changing
its request classes or allowlist. No general URL/body entry point is exposed.
Passwords and SID remain in memory; optional SDK tokens use current-user DPAPI.
"""
import asyncio
import base64
import hashlib
import random
import secrets
from enum import Enum
from contextlib import asynccontextmanager
from pathlib import Path
from time import time
import sys
from urllib.parse import urlsplit
from .. import player_log
from .config import valid_guild_id
from .routes import Node
from .timing import Timings
from .servers import get_server

class ProtocolFailure(RuntimeError):
    pass


class _MutationGatewayError(ProtocolFailure):
    """Only a guarded opening operation can leave the SDK available for readback."""


class IdleAfterGateway:
    """Two authenticated idle reads. No acknowledgement of the lost request."""
    def __init__(self, top):
        self.top = top


def _game_day():
    return int((time() + 4 * 3600) // 86400)  # 04:00 China standard time


def _tickets(items, *, refund=False):
    """InventoryInfo.stock is the balance. count is only a change on RETIRE."""
    if not items:
        return None
    balance = None
    for item in items:
        fields = item if isinstance(item, dict) else vars(item)
        if fields.get('id') != 99013:
            continue
        stock = fields.get('stock')
        if (balance is not None or type(stock) is not int or not 0 <= stock <= 99
                or refund and 'count' in fields and (type(fields['count']) is not int or fields['count'] != 1)):
            raise ProtocolFailure('passport_unverified')
        balance = stock
    return balance


# One request may spend 10 s on connect/TLS and 10 s on the response. A login
# step performs at most two sequential requests, so the outer walls below keep
# one handshake spike from cancelling an otherwise valid login.
REQUEST_TIMEOUT_SECONDS = (10, 10)
SDK_LOGIN_TIMEOUT_SECONDS = 60
AUTH_REQUEST_TIMEOUT_SECONDS = 45

class Endpoint(Enum):
    TOP='labyrinth/top'
    ENTER='labyrinth/enter'
    RESUME='labyrinth/resume'
    RETIRE='labyrinth/retire'

class LabyrinthClient:
    def __init__(self,username,password,*,content_version='',app_version=None,http=None,manual_captcha=None,captcha_http=None,timings=None,server='cn-bilibili',before_game_login=None,cache_root=None,sdk_token=None):
        try:self.server=get_server(server)
        except ValueError:raise ProtocolFailure('unknown_game_server') from None
        if sdk_token is not None:
            # Every channel except Bilibili uses the device-token path.  It
            # never coexists with a password: the token is read before the
            # owner builds this client.
            from ..device_token import DeviceToken, allowed_modes
            device_server='device_token' in allowed_modes(self.server.server_id)
            if (not device_server or type(sdk_token) is not DeviceToken or username or password):
                raise ProtocolFailure('invalid_configuration')
            max_uid_len=32 if self.server.channel else 19
            if (type(sdk_token.uid) is not str or not sdk_token.uid.isascii() or not sdk_token.uid.isdecimal()
                    or not 0 < len(sdk_token.uid) <= max_uid_len or type(sdk_token.access_key) is not str
                    or not 0 < len(sdk_token.access_key) <= 4096):
                raise ProtocolFailure('device_token_unreadable')
        self._device_token=sdk_token
        self._device_login=sdk_token is not None
        if sdk_token is None:
            from ..device_token import ACCOUNT_PASSWORD, allowed_modes
            if ACCOUNT_PASSWORD not in allowed_modes(self.server.server_id):
                # The configured channel does not accept account/password login.
                raise ProtocolFailure('channel_credentials_invalid')
        self.before_game_login=before_game_login
        self.cache_root=cache_root
        # Package belongs to this checkout/player. Never search arbitrary PATHs.
        vendor=Path(__file__).resolve().parents[3]/'vendor/autopcr_sync'
        if str(vendor) not in sys.path: sys.path.insert(0,str(vendor))
        from autopcr_sync.core.readonly import ReadOnlyClient
        self.auth=ReadOnlyClient(username,password,content_version=content_version)
        self.auth.root=self.server.root
        self.auth.headers.update({'RES-KEY':self.server.res_key,'PLATFORM-ID':self.server.platform_id})
        if sdk_token is not None:
            # Keep the client device identity stable per account without a password.
            self.auth.headers['DEVICE-ID']=hashlib.md5(sdk_token.uid.encode('utf-8')).hexdigest()
        if app_version is not None:
            from .app_version import validate_version
            try:self.auth.headers['APP-VER']=validate_version(app_version)
            except ValueError:raise ProtocolFailure('game_version_unavailable') from None
        self.http=http
        # One keep-alive session per contiguous protocol phase. Every labyrinth
        # endpoint otherwise pays a fresh TCP+TLS handshake, and a single slow
        # handshake at retire leaves the ledger in flight. The session is dropped
        # whenever the game client takes over, so a long idle gap cannot surface
        # as a stale keep-alive request later.
        self._session=None
        self.manual_captcha=manual_captcha
        self.captcha_http=captcha_http
        self.logged_in=False
        self.lock=asyncio.Lock()
        self._phase='new'
        self._active_task=None
        self._gateway_task=None
        self._gateway_stop=None
        self.passports = self.refund = self._opening_balance = None
        self._balance_day = _game_day()
        self.request_sequence=0
        self._first_visit = False
        self._sdk_uid=self._sdk_access_key=''
        self._expected_viewer_id=None
        self._session_generation=None
        self.timings=timings or Timings()

    async def _timed_auth(self,label,operation,stage):
        with self.timings.measure('protocol_request',label=label):
            try:
                return await operation
            except Exception as error:
                from autopcr_sync.core.readonly import SyncFailure
                from requests.exceptions import RequestException
                # Only fixed reason codes can enter a player export; SDK errors can contain credentials.
                reason='未取得可用响应'
                if isinstance(error,SyncFailure) and str(error) in (
                        'network_failed','network_or_protocol_failed','invalid_response','app_version_changed',
                        'protocol_update_required','game_request_failed','sdk_session_rejected','captcha_rejected','server_maintenance',
                        'request_rejected','server_rejected'):
                    reason=str(error)
                elif type(error) is RuntimeError and str(error) in (
                        'sdk_request_failed','oversize_sdk_response','sdk_request_rejected'):
                    reason=str(error)
                elif isinstance(error,TimeoutError):
                    reason='请求超时'
                elif isinstance(error,RequestException):
                    reason='网络请求失败'
                player_log.text(f'登录请求未完成（{stage}）：{reason}。')
                raise

    @property
    def phase(self):
        """Explicit Owner phase; no session material is exposed."""
        return self._phase

    @property
    def session_generation(self):
        """Memory-only identity for this authentication; compare with is, never serialize/log."""
        return self._session_generation

    @staticmethod
    def _positive_id(value):
        return type(value) is int and 0<value<=9223372036854775807

    def _poster(self):
        """Injected transport in tests; otherwise one keep-alive session."""
        if self.http is not None:return self.http
        if self._session is None:
            import requests
            self._session=requests.Session()
        return self._session.post

    def _close_session(self):
        session,self._session=self._session,None
        if session is not None:
            try:session.close()
            except Exception:pass

    @asynccontextmanager
    async def _operation(self,phase=None):
        # Reject concurrent work rather than queueing a request from an obsolete
        # protocol/game phase. A close from the Owner cancels this sole operation.
        if self._phase=='closed':raise ProtocolFailure('session_closed')
        if self.lock.locked():raise ProtocolFailure('operation_in_progress')
        async with self.lock:
            if self._phase=='closed':raise ProtocolFailure('session_closed')
            if phase is not None and self._phase!=phase:raise ProtocolFailure('phase_rejected')
            if phase is None and not self.logged_in:raise ProtocolFailure('not_authenticated')
            self._active_task=asyncio.current_task()
            try:yield
            finally:self._active_task=None

    async def _verify_captcha(self,stage):
        from .captcha import start_challenge,Proof,CaptchaFailure
        if self.manual_captcha is None:raise ProtocolFailure('manual_verification_required')
        try:
            challenge=await start_challenge(self.captcha_http)
            with self.timings.measure('human_verification'):
                proof=await self.manual_captcha.solve(challenge,stage)
            if type(proof) is not Proof:raise CaptchaFailure('captcha_proof_invalid')
            return proof.checked(challenge)
        except CaptchaFailure as error:
            # A callback must not turn arbitrary exception text into a GUI log.
            safe={'captcha_response_invalid','captcha_type_unsupported','captcha_proof_invalid',
                'captcha_network_failed','captcha_network_or_protocol_failed','captcha_request_invalid',
                'captcha_cancelled','captcha_timeout'}
            raise ProtocolFailure(str(error) if str(error) in safe else 'captcha_failed') from None
        except Exception:
            raise ProtocolFailure('captcha_failed') from None

    def _check_open(self):
        if self._phase=='closed':
            self.close()
            raise ProtocolFailure('session_closed')
        if self._gateway_stop is not None and self._gateway_stop():
            raise ProtocolFailure('stopped')

    async def _auth_request(self,request,expected_viewer_id):
        from autopcr_sync.core.readonly import GameCaptchaRejected
        self._check_open()
        stage='提交游戏验证码' if getattr(request,'validate_',None) else f'游戏登录 / {type(request).__name__}'
        try:
            result=await self._timed_auth('authentication',
                asyncio.wait_for(self.auth.request(request),AUTH_REQUEST_TIMEOUT_SECONDS),stage)
        except GameCaptchaRejected:
            raise ProtocolFailure('captcha_rejected') from None
        except TimeoutError:
            self.close();raise ProtocolFailure('protocol_login_timeout') from None
        # The read-only primitive can update headers while a close is pending.
        self._check_open()
        viewer=self.auth.viewer_id
        if viewer and (not self._positive_id(viewer) or viewer!=expected_viewer_id):
            raise ProtocolFailure('account_mismatch')
        return result

    async def _login_game(self,uid,access_key,expected_viewer_id):
        from autopcr_sync.model.sdkrequests import ToolSdkLoginRequest, CheckGameStartRequest
        from autopcr_sync.model.requests import LoadIndexRequest,HomeIndexRequest
        proof=None
        try:
            if self.server.closes_client_before_login:
                if not callable(self.before_game_login):raise ProtocolFailure('channel_client_close_required')
                try:
                    closed=self.before_game_login(self.server.server_id,expected_viewer_id)
                    if hasattr(closed,'__await__'):closed=await closed
                except Exception as error:
                    from .batch import BatchStopped
                    raise ProtocolFailure('stopped' if type(error) is BatchStopped and str(error)=='stopped'
                        else 'channel_client_close_failed') from None
                self._check_open()
                if closed is not True:raise ProtocolFailure('channel_client_close_failed')
            sdk=await self._auth_request(ToolSdkLoginRequest(uid=uid,access_key=access_key,platform='2',channel_id='1'),expected_viewer_id)
            if sdk.is_risk:
                if self.server.channel:raise ProtocolFailure('channel_game_verification_required')
                proof=await self._verify_captcha('game')
                sdk=await self._auth_request(ToolSdkLoginRequest(uid=uid,access_key=access_key,
                    platform='2',channel_id='1',challenge=proof.challenge,validate=proof.validate,
                    seccode=proof.validate+'|jordan',captcha_type='1',image_token='',captcha_code=''),expected_viewer_id)
                proof=None
                if sdk.is_risk:raise ProtocolFailure('captcha_rejected')
            started=await self._auth_request(CheckGameStartRequest(apptype=0,campaign_data='',campaign_user=random.randint(0,100000)&~1),expected_viewer_id)
            if not started.now_tutorial:raise ProtocolFailure('tutorial_incomplete')
            load=await self._auth_request(LoadIndexRequest(carrier='OPPO'),expected_viewer_id)
            await self._auth_request(HomeIndexRequest(message_id=1,gold_history=0,is_first=1,tips_id_list=[]),expected_viewer_id)
            if not self._positive_id(self.auth.viewer_id) or self.auth.viewer_id!=expected_viewer_id:
                raise ProtocolFailure('account_mismatch')
            self.passports = _tickets(getattr(load, 'item_list', None))
            self._balance_day = _game_day()
            self._opening_balance = self.refund = None
            return load
        finally:proof=None

    async def _password_login(self,username,password):
        from autopcr_sync.core.readonly import login1
        from autopcr_sync.sdk.bsgamesdk import login2
        response={}
        proof=None
        try:
            response=await self._timed_auth('sdk_login',asyncio.wait_for(login1(username,password),SDK_LOGIN_TIMEOUT_SECONDS),'账号登录')
            self._check_open()
            if type(response) is not dict:raise ProtocolFailure('sdk_login_failed')
            if response.get('code')==200000:
                response.clear()
                proof=await self._verify_captcha('sdk')
                self._check_open()
                response=await self._timed_auth('sdk_login',asyncio.wait_for(login2(username,password,proof.challenge,proof.gt_user_id,proof.validate),SDK_LOGIN_TIMEOUT_SECONDS),'提交账号验证码')
                self._check_open()
                if type(response) is not dict:raise ProtocolFailure('sdk_login_failed')
                if response.get('code')==200000:raise ProtocolFailure('captcha_rejected')
            uid=response.get('uid');key=response.get('access_key')
            if (type(response.get('code')) is not int or response['code']!=0
                    or type(uid) not in (str,int) or type(uid) is int and not self._positive_id(uid)
                    or not 0<len(str(uid))<=512 or type(key) is not str or not 0<len(key)<=4096):
                raise ProtocolFailure('sdk_login_failed')
            return str(uid),key
        finally:
            if type(response) is dict:response.clear()
            proof=None
            username=password=''

    async def login(self,expected_viewer_id):
        if not self._positive_id(expected_viewer_id):
            if self._phase=='new' and not self.lock.locked():self.close()
            raise ProtocolFailure('account_identity_required')
        from autopcr_sync.core.readonly import SyncFailure,SdkSessionRejected
        from autopcr_sync.model.sdkrequests import SourceIniIndexRequest, SourceIniGetMaintenanceStatusRequest
        cache=None
        cached=None
        username=password=''
        async with self._operation('new'):
            self._session_generation=None
            self._phase='authenticating'
            self.auth.viewer_id=0
            try:
                username,password=self.auth.username,self.auth.password
                device=self._device_token
                if device is not None:
                    # Device mode: no password login and no DPAPI token cache.
                    uid,key=device.uid,device.access_key
                elif self.server.channel:
                    uid,key=username,password
                else:
                    if self.cache_root is not None:
                        from ..sdk_session_store import SdkSessionStore
                        cache=SdkSessionStore(self.cache_root,self.server.server_id,expected_viewer_id,username,password)
                        cached=cache.read()
                    uid,key=cached or await self._password_login(username,password)
                # Retain local credentials only until a cached SDK login is accepted.
                if cached is None:username=password=''
                self.auth.username=self.auth.password=''
                servers=await self._auth_request(SourceIniIndexRequest(),expected_viewer_id)
                if not servers.server:raise ProtocolFailure('server_rejected')
                self.auth.root=self.auth.validate_root('https://'+servers.server[0].replace('\t',''))
                if self.server.channel and '-prod-uo-' not in urlsplit(self.auth.root).hostname:
                    raise ProtocolFailure('server_rejected')
                for attempt in range(2):
                    try:
                        maintenance=await self._auth_request(SourceIniGetMaintenanceStatusRequest(),expected_viewer_id);break
                    except SyncFailure as error:
                        if str(error)!='app_version_changed' or attempt:raise
                version=getattr(maintenance,'required_manifest_ver',None)
                if type(version) is not str or len(version)!=12 or not version.isascii() or not version.isdecimal():
                    raise ProtocolFailure('protocol_version_invalid')
                resource_version=getattr(maintenance,'res_ver',None)
                if (type(resource_version) is not str or not 1<=len(resource_version)<=20
                    or not resource_version.isascii() or not resource_version.isdecimal()):
                    raise ProtocolFailure('protocol_version_invalid')
                self.auth.content_version=version
                self.auth.headers['MANIFEST-VER']=version
                self.auth.headers['RES-VER']=resource_version
                try:
                    load=await self._login_game(uid,key,expected_viewer_id)
                except SdkSessionRejected:
                    if device is not None:
                        # Never fall back to a password or another account row.
                        raise ProtocolFailure('device_token_rejected') from None
                    if cached is None:raise
                    self._check_open()
                    cache.clear()
                    self.auth.headers.pop('SID',None)
                    self.auth.headers.pop('REQUEST-ID',None)
                    self.auth.viewer_id=0
                    uid,key=await self._password_login(username,password)
                    username=password=''
                    load=await self._login_game(uid,key,expected_viewer_id)
                self._check_open()
                if cache is not None:cache.save(uid,key)
                if device is not None:
                    device.clear()
                    self._device_token=None
                # SID and request state are never restored from the SDK token cache.
                self._sdk_uid,self._sdk_access_key=uid,key
                self._expected_viewer_id=expected_viewer_id
                self._first_visit = True
                self.logged_in=True
                self._session_generation=object()
                self._phase='protocol'
                return load
            except ProtocolFailure:
                self.close();raise
            except SdkSessionRejected:
                self.close();raise ProtocolFailure('sdk_login_failed') from None
            except asyncio.CancelledError:
                self.close();raise
            except TimeoutError:
                self.close();raise ProtocolFailure('sdk_login_timeout') from None
            except Exception:
                self.close();raise ProtocolFailure('login_failed') from None
            finally:
                self.auth.username=self.auth.password=''
                username=password=''
                cached=None
                device=None
                uid=key=None

    async def suspend_for_game(self):
        """Stop protocol business before Maa restores the game client."""
        async with self._operation('protocol'):
            if not self.logged_in or not self._sdk_uid or not self._sdk_access_key:
                self.close();raise ProtocolFailure('session_not_resumable')
            self.logged_in=False
            self.auth.headers.pop('SID',None)
            self.auth.headers.pop('REQUEST-ID',None)
            self.auth.viewer_id=0
            self._close_session()
            self._phase='game'
            return True

    async def resume_protocol(self):
        """Explicit fresh SDK game login; never replay a labyrinth operation."""
        async with self._operation('game'):
            return await self._resume_locked()

    async def _resume_locked(self):
        self._session_generation=None
        if not self._sdk_uid or not self._sdk_access_key or not self._positive_id(self._expected_viewer_id):
            self.close();raise ProtocolFailure('session_not_resumable')
        self._phase='resuming'
        self.auth.headers.pop('SID',None)
        self.auth.headers.pop('REQUEST-ID',None)
        self.auth.viewer_id=0
        try:
            load=await self._login_game(self._sdk_uid,self._sdk_access_key,self._expected_viewer_id)
            refresh=getattr(self, 'refresh_training', None)
            if refresh:
                refresh(load)
            self._check_open()
            self.logged_in=True
            self._session_generation=object()
            self._phase='protocol'
            return True
        except ProtocolFailure:
            self.close();raise
        except asyncio.CancelledError:
            self.close();raise
        except Exception as error:
            from autopcr_sync.core.readonly import SdkSessionRejected
            self.close()
            if self._device_login and isinstance(error,SdkSessionRejected):
                raise ProtocolFailure('device_token_rejected') from None
            raise ProtocolFailure('protocol_resume_failed') from None

    @staticmethod
    def _request_fields(endpoint,fields):
        if type(endpoint) is not Endpoint:raise ProtocolFailure('endpoint_rejected')
        keys={Endpoint.TOP:set(),Endpoint.ENTER:{'guild_id','difficulty'},Endpoint.RESUME:{'enter_id'},Endpoint.RETIRE:{'enter_id'}}[endpoint]
        if type(fields) is not dict or set(fields)!=keys or any(not LabyrinthClient._positive_id(v) for v in fields.values()):
            raise ProtocolFailure('request_rejected')

    async def _request(self,endpoint,fields):
        async with self._operation():
            self._request_fields(endpoint,fields)
            return await self._request_locked(endpoint,fields)

    async def _request_locked(self,endpoint,fields):
        self.request_sequence+=1
        with self.timings.measure('protocol_request',label=endpoint.value) as sample:
            try:return await self._request_wire(endpoint,fields)
            except ProtocolFailure as error:
                sample['outcome']='unknown' if str(error) in ('network_failed','network_or_protocol_failed','session_closed') else 'failed'
                raise

    async def _request_wire(self,endpoint,fields):
        # Caller owns the one operation lock, including retire's readback.
        self._check_open()
        if not self.logged_in:raise ProtocolFailure('not_authenticated')
        import msgpack,requests
        key=secrets.token_hex(16).encode('ascii')
        data=dict(fields,viewer_id=base64.b64encode(self.auth.encrypt(str(self.auth.viewer_id).encode(),key)).decode('ascii'))
        body=self.auth.encrypt(msgpack.packb(data,use_bin_type=False),key)
        try:
            post=self._poster()
            for attempt in (1,2):
                self._check_open()
                response=await asyncio.to_thread(post,self.auth.validate_root(self.auth.root)+endpoint.value,
                    data=body,headers=dict(self.auth.headers),timeout=REQUEST_TIMEOUT_SECONDS,allow_redirects=False)
                self._check_open()
                status=response.status_code
                size=len(response.content)
                if status==200 and size<=16*1024*1024:break
                gateway=status in (502,503,504)
                retry_after=gateway and response.headers.get('Retry-After') is not None
                retry=(attempt==1 and endpoint in (Endpoint.TOP,Endpoint.RESUME)
                       and gateway and not retry_after and size<=16*1024*1024)
                decision='将重试本次读取' if retry else '已停止请求'
                if retry_after:decision='收到 Retry-After，'+decision
                if size>16*1024*1024:decision='超过 16 MiB，'+decision
                player_log.text(f'黎明界协议 {endpoint.name} 第 {attempt} 次请求失败：HTTP {status}，'
                                f'响应 {size} 字节，{decision}。')
                if (gateway and not retry_after and size <= 16*1024*1024
                        and endpoint in (Endpoint.ENTER,Endpoint.RETIRE)
                        and self._gateway_task is asyncio.current_task()):
                    raise _MutationGatewayError('network_failed')
                if not retry:raise ProtocolFailure('network_failed')
                await asyncio.sleep(.5)
            raw=self.auth.no_null_key(self.auth.unpack(response.content))
            header=raw.get('data_headers');result=raw.get('data')
            if type(header) is not dict or type(result) is not dict:raise ProtocolFailure('response_invalid')
            if header.get('result_code') not in (0,1) or result.get('server_error'):raise ProtocolFailure('request_failed')
            # Never silently switch accounts after authentication.
            viewer=header.get('viewer_id')
            if viewer:
                if type(viewer) is str and viewer.isascii() and viewer.isdecimal() and len(viewer)<=19:viewer=int(viewer)
                if not self._positive_id(viewer) or viewer!=self.auth.viewer_id:raise ProtocolFailure('account_mismatch')
            if header.get('sid'):self.auth.headers['SID']=hashlib.md5((header['sid']+'c!SID!n').encode()).hexdigest()
            if header.get('request_id'):self.auth.headers['REQUEST-ID']=header['request_id']
            return result
        except _MutationGatewayError:
            # The operation lock stays held until a new session has checked TOP.
            raise
        except ProtocolFailure:
            self.close();raise
        except asyncio.CancelledError:
            self.close();raise
        except requests.RequestException:
            player_log.text(f'黎明界协议 {endpoint.name} 第 {attempt} 次请求未取得完整响应，已停止请求。')
            self.close();raise ProtocolFailure('network_or_protocol_failed') from None
        except Exception:
            self.close();raise ProtocolFailure('network_or_protocol_failed') from None

    @staticmethod
    def _top(value):
        if type(value) is not dict:raise ProtocolFailure('top_invalid')
        if 'enter_id' in value:
            enter=value['enter_id']
            if enter is not None and (type(enter) is not int or not 0<=enter<=9223372036854775807):
                raise ProtocolFailure('top_invalid')
        else:
            # Idle TOP can omit enter_id while retaining the last guild/difficulty.
            for field in ('labyrinth_point','labyrinth_reward_received_point','labyrinth_enhance_point'):
                counter=value.get(field)
                if type(counter) is not int or not 0<=counter<=9223372036854775807:
                    raise ProtocolFailure('top_invalid')
            for field in ('guild_id','difficulty'):
                choice=value.get(field)
                if choice is not None and (type(choice) is not int or not 0<=choice<=9223372036854775807):
                    raise ProtocolFailure('top_invalid')
        return value

    async def _inventory_passports(self):
        from autopcr_sync.model.requests import LoadIndexRequest
        inventory = await self._auth_request(LoadIndexRequest(carrier='OPPO'), self._expected_viewer_id)
        return _tickets(inventory.item_list)

    async def top(self):
        async with self._operation():
            try:
                top = self._top(await self._request_locked(Endpoint.TOP, {}))
                # HOME or the first TOP can grant passes after the login snapshot.
                # Use the server's stock, never add the grant count ourselves.
                stock = _tickets(top.get('reward_list'))
                if self._first_visit and stock is None:
                    stock = await self._inventory_passports()
                    if stock is None and self.passports is not None:
                        raise ProtocolFailure('passport_unverified')
                self._first_visit = False
                if stock is not None:
                    self.passports = stock
                return top
            except (Exception, asyncio.CancelledError):
                self.close()
                raise

    async def enter(self,guild_id,difficulty):
        return await self._enter(guild_id,difficulty,check_gateway=False)

    async def enter_for_batch(self,guild_id,difficulty,*,stopped=None):
        """Only the owner with a verified idle state may request reconciliation."""
        return await self._enter(guild_id,difficulty,check_gateway=True,stopped=stopped)

    def _guard_gateway(self):
        if (self.phase=='protocol' and self.session_generation is not None
                and self._sdk_uid and self._sdk_access_key and self._positive_id(self._expected_viewer_id)
                and self.auth.viewer_id==self._expected_viewer_id):
            self._gateway_task=asyncio.current_task()

    async def _reconcile_gateway_locked(self,expected,*,retiring=None):
        self._check_open()
        old_day = self._balance_day
        # Never replay the original POST, or use its possibly stale SID. A new
        # login fences the old session. Only a screened RETIRE has an ENTER ack.
        action='筛图撤退' if retiring is not None else '开图'
        player_log.text(f'{action}回执丢失，正在重新登录并核对当前开局。不会重发原请求。')
        self.logged_in=False
        self._session_generation=None
        self.auth.headers.pop('SID',None)
        self.auth.headers.pop('REQUEST-ID',None)
        self.auth.viewer_id=0
        self._close_session()
        await asyncio.sleep(1)
        self._check_open()
        await self._resume_locked()
        generation=self.session_generation
        for delay in (0, .5):
            self._check_open()
            if delay:await asyncio.sleep(delay)
            self._check_open()
            top=self._top(await self._request_locked(Endpoint.TOP,{}))
            self._check_open()
            if (self.session_generation is not generation or self.auth.viewer_id!=self._expected_viewer_id
                    or not self.logged_in or self.phase!='protocol'):
                raise ProtocolFailure('account_mismatch')
            if top.get('enter_id') not in (None,0):
                player_log.text('重新登录后发现无法确认的活动局，已保留该局。请先在游戏里核对进度。')
                raise ProtocolFailure('gateway_active_run')
        if expected is None or self.passports != expected or self._balance_day != old_day:
            raise ProtocolFailure('passport_unverified')
        if retiring is not None:
            self.refund = dict(enter_id=retiring, expected=expected, after=self.passports, source='relogin')
        return IdleAfterGateway(top)

    async def _enter(self,guild_id,difficulty,*,check_gateway,stopped=None):
        if not valid_guild_id(guild_id) or type(difficulty) is not int or not 1<=difficulty<=5:raise ProtocolFailure('request_rejected')
        async with self._operation():
            if check_gateway:self._guard_gateway()
            try:
                try:
                    value=await self._request_locked(Endpoint.ENTER,dict(guild_id=guild_id,difficulty=difficulty))
                except _MutationGatewayError:
                    if self._gateway_task is not asyncio.current_task():raise
                    self._gateway_stop=stopped
                    return await self._reconcile_gateway_locked(self.passports)
                if not self._positive_id(value.get('enter_id')):raise ProtocolFailure('opening_invalid')
                before = self.passports
                self.passports = _tickets(value.get('item_list'))
                self.refund = None
                if before is not None:
                    if self.passports is not None and self.passports != before - 1:
                        raise ProtocolFailure('passport_unverified')
                    self._opening_balance = value['enter_id'], before
                value['map_list']=self._map(value.get('map_list'))
                return value
            except (Exception,asyncio.CancelledError):
                self.close();raise
            finally:
                self._gateway_task=None
                self._gateway_stop=None

    async def resume(self,enter_id):
        async with self._operation():
            self._request_fields(Endpoint.RESUME,dict(enter_id=enter_id))
            try:
                value=await self._request_locked(Endpoint.RESUME,dict(enter_id=enter_id))
                value['map_list']=self._map(value.get('map_list'))
                return value
            except ProtocolFailure:self.close();raise

    async def retire(self,enter_id):
        await self.retire_and_readback(enter_id)
        return True

    async def retire_and_readback(self,enter_id):
        """Return the actual immediate readback to the one transaction that requested it."""
        return await self._retire(enter_id)

    async def retire_for_screening(self,enter_id,*,stopped):
        """Only for a fresh, low-scoring opening with a persisted retry reservation."""
        return await self._retire(enter_id,stopped=stopped)

    async def _retire(self,enter_id,*,stopped=None):
        async with self._operation():
            self._request_fields(Endpoint.RETIRE,dict(enter_id=enter_id))
            # On a fresh map compare to the pre-ENTER balance, even if the
            # debit row was omitted. After re-login we only know active stock.
            self.refund = None
            if self._opening_balance and self._opening_balance[0] == enter_id:
                expected = self._opening_balance[1]
            elif self.passports is not None:
                expected = self.passports + 1
            else:
                raise ProtocolFailure('passport_unverified')
            if not 1 <= expected <= 99 or self._balance_day != _game_day():
                raise ProtocolFailure('passport_unverified')
            if stopped is not None:self._guard_gateway()
            try:
                ack = await self._request_locked(Endpoint.RETIRE,dict(enter_id=enter_id))
            except _MutationGatewayError:
                self._gateway_stop=stopped
                try:return await self._reconcile_gateway_locked(expected, retiring=enter_id)
                except (Exception,asyncio.CancelledError):
                    self.close();raise
            finally:
                self._gateway_task=None
                self._gateway_stop=None
            # This is a fresh readback, never a retry of the consuming request.
            # Any unknown readback closes the SDK session and leaves the Owner's
            # persisted intent pending, so resume_protocol cannot replay it.
            try:
                top=self._top(await self._request_locked(Endpoint.TOP,{}))
                if top.get('enter_id') not in (None,0):
                    raise ProtocolFailure('retire_result_unknown')
                after = _tickets(ack.get('reward_list'), refund=True)
                source = 'retire'
                if after is None:
                    after = await self._inventory_passports()
                    source = 'inventory'
                if (after != expected or self._balance_day != _game_day()
                        or self.auth.viewer_id != self._expected_viewer_id):
                    raise ProtocolFailure('passport_unverified')
                self.passports = after
                self._opening_balance = None
                self.refund = dict(enter_id=enter_id, expected=expected, after=after, source=source)
                return top
            except (Exception, asyncio.CancelledError):
                self.close()
                raise

    @staticmethod
    def _map(value):
        try:
            if type(value) is not list or not value or len(value)>1000:raise ValueError()
            return [Node.parse(n).payload() for n in value]
        except (ValueError,TypeError):raise ProtocolFailure('map_invalid') from None

    def close(self):
        """Terminal stop: credentials and session headers cannot be recovered."""
        self._phase='closed'
        self._session_generation=None
        self.logged_in=False
        self._sdk_uid=self._sdk_access_key=''
        if self._device_token is not None:
            self._device_token.clear()
            self._device_token=None
        self._expected_viewer_id=None
        self.auth.username=self.auth.password=''
        self.auth.viewer_id=0
        self.auth.headers.clear()
        self._close_session()
        task=self._active_task
        if task is not None and not task.done():
            try:current=asyncio.current_task()
            except RuntimeError:current=None
            if task is not current:
                try:task.get_loop().call_soon_threadsafe(task.cancel)
                except RuntimeError:pass
