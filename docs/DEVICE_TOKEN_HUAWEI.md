# 华为渠道服登录链路与设备令牌边界（实机复核：UO 会话不落盘，HMS 账号缓存加密）

> **状态（2026-12-20 三次复核）：游戏 UO 会话不落盘；HMS Core 自身有加密的华为账号缓存；未启用；读取器不会返回 `DeviceToken`。**
>
> 首次检查（约 14:24）时，`com.bilibili.priconne.huawei` 尚未启动，数据目录只有 `cache`/`code_cache`，
> 模拟器也未安装 HMS Core。随后用户正常登录了华为渠道。二次检查（约 14:55–15:06）时，游戏
> `11.7.2/354` 与 `com.huawei.hwid` `6.16.4.372` 均在运行，数据目录、共享配置、PlayerPrefs 和埋点库已生成。
>
> 二次只读核对：`uo_sdk_config_data.xml` 只有游戏 UID、登录标志和设备/埋点配置；
> 将 ACTk 混淆的 PlayerPrefs 全量解密并校验后，也只有 `UDID`、`VIEWER_ID`、资源/设置/通知项；
> Cookies 只有 B 站设备标识，无登录 Cookie。
>
> **落库专项复核确认：HMS Core 自己确实会保存加密的华为账号状态**——`com.huawei.hwid/files/cacheAccount.xml`
> 有 `tokenST` 等 22 个非空字段；`/data/system_ce/0/accounts_ce.db` 的 `authtokens` 有 1 条同形态的华为账号
> authtoken，`extras` 有 37 条加密值。它们都是 `{{002}}` + 密文 + IV + MAC 包络，不是明文，属于华为账号/
> Account Kit 域；**不是 UO 的 `sessionid`/`access_key`/`playerSign`，当前读取器不读取，也不能直接当作 `DeviceToken`。**
> 游戏 11.7.2/354 自身的 `playerSign`/`signTs` 和 UO 最终会话仍不落盘。
>
> `src/pcr_maa/device_token/huawei.py` 仍只做限时只读 ADB 检查；在真实已登录状态调用返回
> `device_token_channel_unsupported`，绝不发送 HTTP 请求、绝不伪造成功路径。`channels.json` 中的
> `cn-huawei` 仍为禁用；`read_device_token('cn-huawei', ...)` 仍返回 `device_token_channel_unsupported`。
> 本次没有用该读取器完成换票或游戏协议登录；只查看 HMS/系统账号存储的结构、长度和密文形态，没有解密或导出
> 真实账号值，也没有绕过 Account Kit。本文不包含任何真实账号、UID、`playerSign`、`sessionid` 或凭据。

## 1. 样本与工具

- 样本：`F:\Downloads\com.bilibili.priconne.huawei.apk`，包名 `com.bilibili.priconne.huawei`，
  versionName `11.7.2`，versionCode `354`。
- SHA-256：`F06B3A0189FDDEC26C8D232CAA2D6FA42386DD514C707C988C0FAA814F3899AC`。
- APK 共 8 个 `classes*.dex`（`classes.dex` … `classes8.dex`，合计约 15 MB），其余主要为
  `libil2cpp.so`、`libunity.so` 和资源；登录相关逻辑在 Java/dex 层。
- 工具：Python `zipfile` 列条目并提取 dex、`D:\Android\SDK\build-tools\34.0.0\dexdump.exe -d`
  反汇编（按类拆分阅读）、`aapt2 dump badging / xmltree / resources` 解析清单与资源。
  首次静态结论以 APK 的 dex、资源表和 AndroidManifest 为准；二次复核以实际已登录模拟器的数据为准，
  并据实修正落盘范围（如新增发现 `user_account_uid` 与 ACTk PlayerPrefs 内容）。三次落库复核另只读扫描
  HMS 的 18 个 SQLite 文件、HMS `files`/`shared_prefs` 与系统账号库，仅记录表/键名、行数、长度和密文形态。
  实际样本只在系统临时目录脱敏分析并删除，不复制真实凭据进仓库。
- 分析产物位于 `D:\Project\maa\Maa-PCR-analysis\huawei-11.7.2-354\`（仓库外，不属于提交）。

## 2. 真实登录 SDK 与调用链

不是“读取华为账号 shared_prefs”，也不是单独调用 HMS SDK 存 token；真实链路是
**B 站 UO SDK（`com.bsgamesdk.android.uo`）的华为渠道实现 `HuaweiGameSdkImp` +
HMS Core Account Kit / Game Service**：

1. `MainActivity.UoSdkInit` 调用 `GameSdkProxy.login`；
   `ChannelSupportImp.login` → `HuaweiGameSdkImp$9.callLoginListener` →
   `HuaweiGameSdkImp.huaweiLogin(activity)`。
2. `huaweiLogin` 调
   `HuaweiIdAuthManager.getService(activity, HuaweiIdAuthParams.DEFAULT_AUTH_REQUEST_PARAM_GAME).silentSignIn()`。
   成功后 `HuaweiGameSdkImp$11.onSuccess` 把 `AuthHuaweiId` 交给
   `SignInCenter.updateAuthHuaweiId`（仅静态单例字段 `currentAuthHuaweiId`，无落盘），再调
   `getCurrentPlayer(activity)`。
3. `getCurrentPlayer` 调
   `Games.getPlayersClient(activity, authHuaweiId).getCurrentPlayer()`
   （`PlayersClientImpl` 内部请求 HMS Core 的 `game.getCurrentPlayer`）；成功后
   `HuaweiGameSdkImp$13.onSuccess` 得到 `com.huawei.hms.jos.games.player.Player`，
   调 `huaweiLoginSuccess(activity, player)`。
4. `huaweiLoginSuccess` 读取 HMS `Player` 的 `getPlayerId()`、`getPlayerSign()`、
   `getDisplayName()`、`getSignTs()`、`getLevel()`，构造
   `UserParam("", playerId, playerSign, displayName)`，并设置
   `huawei_timestamp = signTs`、`level = String.valueOf(level)`、`auth_info_type = "3"`。
5. `getPlayerExtraInfo` 再调 `Games.getPlayersClient(activity).getPlayerExtraInfo(null)`；
   `HuaweiGameSdkImp$18.onSuccess` 设置 `auth_info = "20"`，并按
   `PlayerExtraInfo.getIsAdult()` 设 `age = 20`（成年）或 `10`（未成年），然后调
   `BSGameSdkProxyHelper.doGetBSOpenId(activity, listener, param)`。
6. `BSGameSdkProxyHelper$8.doInBackground` → `BSGameSdkProxyApi.doGetBSOpenId` →
   `BSGameSdkProxyApi$8.doRequest`：
   - URL 为 UO `Constants.httpList` 当前可用前缀 + `/api/client/bind.session`；
     `Constants.httpList` 顺序为 `https://uosdk.biligame.com`、`https://l1-uosdk-api.biligame.net`。
   - `getLoginParams(context, param)` 组装表单（见第 4 节），`BSGameSdkProxyApi.access$200`
     → `createEntity` → `SignUtils.addSign(list)` 计算签名，`UrlEncodedFormEntity(list, "utf-8")`。
   - `UONetUtil.addCommonHeaders` 加 `User-Agent: Mozilla/5.0 UO-SDK-Client`、
     `one-sdk-ver`、`X-Game-Trace-Id`、`X-Game-Request-Id`。
   - `HttpManager.executeForString` 发送 POST，再用 `parseOpenId(activity, response, param)` 解析。
7. `parseOpenId` 将响应 JSON 的 `user_id` 写入 `User.userID`、`session_id` 写入
   `User.sessionid`，并存到静态 `BSGameSdkProxyApi.mUser`；`BSGameSdkProxyApi$8.onPostExecute`
   回调 `UserListener.onLoginSuccess(User)`。
8. `AbsGameSdk.setUserListener` 会把应用 listener 包装为 `AbsGameSdk$1`。其
   `onLoginSuccess` 先更新内存 `mUser` 并回调应用 listener，随后执行
   `SPUtils.put(activity, "SP_KEY_UID", user.userID)`。
   另外 `GameSdkProxyCommonImp$16.onLoginSuccess` 还会写 `user_account_uid`（同一游戏 UID 的镜像）、
   `protocol_switch_account`、`is_new_user`，并触发 `Track.trackLogin(userID)` 与 `loginSuccess` 埋点；
   这些同样只是 UID、标志或事件记录，不是认证凭据。
9. `MainActivity.onLoginSuccess(User)` 只在内存保存 `m_user`，然后把
   `user.userID` / `user.sessionid` 作为 JSON 的 `uid` / `token`
   （另带 `packageName`、`errorCode`）经 `UnityAgent.SendMessageToUnity("Login_result", …)`
   发送给 Unity。`LoginSuccessNoLoginUI` 也是相同的内存 + 消息路径。
   `MainActivity.onLogout` 清空内存字段并通知 Unity `Back_To_Title`。

**关键点：`playerSign` 与 `signTs` 是 HMS Core 在运行时通过 `getCurrentPlayer` 返回并在
UO 本次登录请求中使用的签名材料，不是应用本地持久化的登录凭据；最终 `sessionid` 只存在于
`User` 对象/回调消息中。**

## 3. 本地存储：实际写了什么、没写什么

### 3.1 两次只读检查的模拟器事实

只读检查均通过 `adb -s 127.0.0.1:16384`（root），不启动/停止游戏，不点击、不写入。

**首次检查（约 14:24，未登录）：**

- 游戏 `11.7.2/354` 已安装但进程未运行；数据目录只有 `cache`、`code_cache`，不存在
  `shared_prefs`、`databases`、`files`。
- `pm list packages` 中没有任何 HMS/华为账号相关包，`/data/data/com.huawei.hms` 也不存在。
- 直接调用 `read_huawei_token` 返回 `device_token_database_missing`；只验证了无登录态的负向路径。

**二次检查（约 14:55–15:06，用户正常登录后）：**

- `com.bilibili.priconne.huawei` 进程运行（主进程及 `:GP7Service`）；`com.huawei.hwid`
  `6.16.4.372` 已安装并在运行，提供 Account Kit/Game Service 运行时能力。
- `/data/data/com.bilibili.priconne.huawei` 现有 `shared_prefs`（13 个 XML）、`databases`、
  `files`、`app_webview`、`cache`、`code_cache` 等目录；`/data/user_de/0/.../shared_prefs`
  只有 GRS/更新 SDK/风控配置。
- 直接调用 `read_huawei_token` 返回 `device_token_channel_unsupported`：它读到了合法
  `SP_KEY_UID`，但该值只是游戏 UID，按设计 fail-closed。
- 具体落盘内容与脱敏审核见 3.2、3.4 及 3.5。

### 3.2 `shared_prefs/uo_sdk_config_data.xml`

- 由 `com.bsgamesdk.android.uo.utils.SPUtils` 读写，SharedPreferences 名为
  `uo_sdk_config_data`，对应文件
  `/data/data/com.bilibili.priconne.huawei/shared_prefs/uo_sdk_config_data.xml`。
- 真实已登录文件（901 字节）包含 9 个键：`SP_KEY_UID`、`user_account_uid`、`udid`、`trackConfig`、
  `protocol_switch_account`、`is_new_user`、`has_agree_protocol`、`privacy_version`、`frist`。
  其中 **`SP_KEY_UID` 与 `user_account_uid` 都是 22 位纯数字、非零且彼此相等**，只是最终 UO 游戏
  `userID`/账号 UID 的两个落盘位置（`AbsGameSdk$1` 与 `GameSdkProxyCommonImp$16` 登录成功路径）。
- 其余为隐私同意、新用户/切号标记、设备 UDID 与埋点配置；没有 `sessionid`、`session_id`、
  `access_key`、`channel_token`、`playerSign`、`signTs` 或任何可换票凭据。
- 首次静态文档只列了 `SP_KEY_UID`；二次实机样本确认还写了 `user_account_uid` 等，但不是凭据，
  读取器仍只需依赖 `SP_KEY_UID` 判断曾完成 UO 登录。
- 由于该文件在初始化和支付等路径也可能创建，**文件存在不代表已登录**；只有存在合法
  非空 `SP_KEY_UID` 才表示曾经完成过一次 UO 登录。

### 3.3 `shared_prefs/user.xml`（存在定义但未使用）

- `com.bsgamesdk.android.uo.model.User` 定义了 `save(Context, User)`，会写
  SharedPreferences `user` 的 `userID`、`channelUID`、`channelToken`、`channelUName` 四个键；
  另有 `load(Context)`、`clear(Context)`。
- 在全部 8 个 dex 中检索 `Lcom/bsgamesdk/android/uo/model/User;.save/load/clear`，
  **没有任何调用点**（只有方法自身定义）。因此本版本不写 `shared_prefs/user.xml`，也不从它恢复登录。
- 即使旧版本残留该文件，它也**不包含 `sessionid`**，且 `channelToken` 是当时 HMS 签发的
  `playerSign`，是否过期不可知；本读取器不信任、不解析该文件。

### 3.4 其它被检查过的候选

| 候选 | 实际情况 | 是否存登录凭据 |
| --- | --- | --- |
| `shared_prefs/device_data.xml` | bilibili 设备 SDK（`DeviceUtil`）的设备标识缓存，含 `bd_info_cache`、buvid/bd_id/udid 等 | 否（仅作为 UO 请求的设备参数来源） |
| `shared_prefs/cache.xml` 的 `LoginState` | `MainActivity.UoSdkInit` 只对渠道 21/3/15 读取该值；华为渠道 25 不走该分支 | 否 |
| SQLite 数据库 | 真实登录后 `databases/` 仅有 `trackDatabase.db`（埋点事件表 `BaseBean`）；没有保存 token 的数据库；UO 的 `PersistentCookieStore` 是 WebView cookie 持久化，与华为登录无关 | 否（埋点中只有事件/UID 等，见 3.5） |
| `SecurePreferences`（UO utils） | 类存在（AES-CBC/PKCS5Padding + 固定 IV 常量），但全 dex 只有自身引用，未被任何登录路径使用 | 否 |
| `SignInCenter.currentAuthHuaweiId` | 静态单例字段，仅保存本次进程内 `AuthHuaweiId` | 仅内存 |
| `HuaweiGameSdkImp` 的 `player` / `playerId` / `sessionId` 字段 | 仅内存；`player` 仅在认证/支付相关回调使用 | 仅内存 |
| HMS Core 自己的数据（`com.huawei.hwid`） | 独立应用/进程，登录后实测版本 `6.16.4.372` 已安装并运行。华为账号授权与 `getCurrentPlayer` 由它运行时提供；APK 未把 token 写入本应用数据目录；本读取器不读取 HMS Core 私有账号数据，也不绕过其保护 | 运行时签发，非本应用本地文件 |
| HMS Core 的华为账号缓存 / 系统账号库（三次补查） | `files/cacheAccount.xml` 与 `accounts_ce.db.authtokens` 确有华为账号级加密缓存（`tokenST`/authtoken 等）和加密 extras；属于 Account Kit 域，`{{002}}` 密文包络，不是明文 UO 凭据，详见 3.6 | **是，但为加密华为账号缓存；非 UO 令牌** |

关于密钥与边界：**UO 侧**确实没有把 `sessionid`/`access_key`/`playerSign` 写入磁盘；游戏数据目录中没有可用的 UO 令牌。
但 **HMS Core 侧**有它自己的华为账号缓存，且这些字段被 `{{002}}` 密文包络保护；它们是账号域凭据，不是 UO 会话。
本读取器只读游戏 `uo_sdk_config_data.xml`，既不读取也不解密 HMS 账号缓存，也不绕过 Account Kit。

### 3.5 已登录实机二次复核（只读、脱敏）

以下均在系统临时目录中分析，未保存真实 UID、token、Cookie 或账号值到仓库。

**Unity PlayerPrefs（`shared_prefs/com.bilibili.priconne.huawei.v2.playerprefs.xml`）**

- 实测共有 56 个条目：50 个加密字符串值，加 6 个 Unity 明文项
  （`unity.player_sessionid`、`unity.player_session_count`、3 个 `Screenmanager...` 设置、
  `__UNITY_PLAYERPREFS_VERSION__`）。`unity.player_sessionid`（18 位纯数字）与
  `unity.player_session_count` 的字面量只存在于 `lib/x86_64/libunity.so`、不存在于游戏
  `libil2cpp.so`，是 Unity 引擎自己的 PlayerPrefs/分析会话标识，不是游戏 SDK 登录 `sessionid`。
- APK 的 Unity 元数据包含 `CodeStage.AntiCheat.Storage.ObscuredPrefs` 等类型/方法名；实际值尾部
  均为 `version=2`、`lockToDevice=0`，类型为 `int` 或 `string`。据此按 ACTk 旧格式解密：
  - 键名：URL 解码 → Base64 解码 → 与重复字节串 `e806f6` 逐字节 XOR，得到明文键名；
  - 值：去掉尾部 7 字节（类型、版本、lock、4 字节 xxHash32）后，用“明文键名 UTF-8 + `e806f6`”
    的重复序列 XOR；**50/50 个值的 xxHash32 与尾部摘要全部匹配**，证明解密与完整性判断正确。
- 50 个非明文项解出的键名范围：`UDID`/`UDID<时间戳>`/`SHORT_UDID`、`VIEWER_ID_lowBits`/
  `VIEWER_ID_highBits`，以及 `RES_VER`/`MANIFEST_VERSION`/`PATCH_VERSION`/`MOVIE_VERSION`/
  `SOUND_VERSION`/`DL_BDL_VER`/`DL_RES_VER`、维护时间/通知开关、资源缓存与声音/画面设置。
  **没有** `session`/`token`/`sign`/`access_key`/`openSession`/`playerSign`/登录密码等凭据键；
  对解密后的全部字符串值做上述关键词扫描也无命中。PlayerPrefs 中只有设置、设备标识和游戏玩家 ID。

**WebView / Cookie**

- `app_webview/Default/Cookies` 的 `cookies` 表实测 4 行，均为 `.bilibili.com` 的设备/风控标识：
  `b_nut`、`buvid3`、`buvid4`、`buvid_fp`；没有 `SESSDATA`、`DedeUserID`、`access_key` 等登录 Cookie。
- `Local Storage` 只有 `https://game.bilibili.com` 的 reporter 配置（`KV_CONFIG_SDK` 等，JSON 无 JWT）；
  `Session Storage` 仅 reporter/页签 ID，数据未发现 token/session/sign/auth/cookie/access/password/secret
  类标记（仅 LevelDB `LOG` 文件名文本含通用单词 `session`）。WebView 的 `autofill`/`autofill_profiles`
  与 `Databases.db` 均为 0 行；HTTP 缓存中未发现 token/JWT，仅一处响应头白名单含 `www-authenticate` 字样。

**埋点数据库（`databases/trackDatabase.db`）**

- 只有 `android_metadata` 与 `BaseBean` 表；检查时 `BaseBean` 66 行，事件名含 `loginStart`、
  `loginSuccess` 等，字段有 `eventId`/`trackDetail`/`user_id`/`deviceInfo`/`trace_id` 等。
- `user_id` 为 65 行占位数字加 1 行与 `SP_KEY_UID` 相等的游戏 UID；`trackDetail` 只有
  `stage_time`/`pressValue`/`gameId` 等埋点字段，没有 ≥40 字符的 token-like 值。
- 对 `trackDetail`、`deviceInfo`、`trace_id` 做关键词扫描（session/token/sign/auth/cookie/access key/
  openSession/password/secret）没有命中。`loginStart`/`loginSuccess` 是埋点事件名，不是登录材料；
  表中没有可复用的 `sessionid` 或签名。

**其它文件**

- `files/` 共 157 个文件，主要是 Unity 资源包/清单/语音、反作弊（ACE/tersafe）缓存与特性开关；
  `files/manifest.db` 是 19,060 行资源清单 `(k,v)`，未见凭据关键词；未发现 `user.xml` 或保存最终会话的 SQLite 表。
- `/data/media/0/Android/data/com.bilibili.priconne.huawei/files` 也只有 il2cpp 元数据、资源与缓存的
  HMS 安装包，没有登录凭据；`/data/user_de/0/com.bilibili.priconne.huawei/shared_prefs` 的
  `DeviceSessionUpdateSDK_V1.xml` 是 HMS Update SDK 的检查时间/包哈希/文件哈希，不是登录会话；
  其余为 GRS、aegis、MarketHomeCountry 配置，`files` 为空。
- `shared_prefs/hms_*` 是 HMS Core 的配置、隐私确认与统计缓存，`device_data.xml` 是设备/风控信息；
  均没有从本应用可读取的华为账号令牌。`app_textures`、`cache`、`code_cache` 不保存账号凭据。
- HMS Core 自己的账号数据属于独立应用 `com.huawei.hwid` 的私有目录；本读取器不读取也不解密它，
  更不尝试绕过 Account Kit。实际游戏运行已经证明 HMS 运行时登录链路可用，但不代表其 `playerSign` 可离线导出。
  三次复核确实发现了 HMS 的加密账号缓存，见 3.6。

### 3.6 落库专项复核：HMS 账号缓存与系统账号库

> 问“会不会落库”需要分两层回答：**华为账号/HMS 认证缓存确实落盘，但游戏 UO 的
> `playerSign`/`signTs` 和最终 `sessionid`/`access_key` 不落库。**

**HMS Core 自己的账号缓存（不是 SQLite）**

- `/data/data/com.huawei.hwid/files/cacheAccount.xml`：`<account>` 共 27 个字段，22 个非空。
  包括 `name`、`tokenType`、**`tokenST`**、`userId`、`siteId`、`deviceId`、`uuid`、`loginUserName`、
  `fullUserAccount`、**`totpK`**、`timestamp`、`homeZone` 等；`cookie`/`subDeviceId`/`udid`/`deviceID3`/
  `device3Type` 为空。该文件在登录过程中的 14:56 写入。
- 所有非空值都是加密包络，不是明文：`{{002}}` + 13 位 hex 标识 + `:` + hex 密文 + `:` + 24 位 hex IV +
  `:` + 64 位 hex MAC。例如 `tokenST` 总长 249 字符，其中密文部分为 138 位 hex。`tokenST`/`totpK`
  属于华为账号/Account Kit 域缓存，需要 HMS 内部密钥解析；没有明文可执行 token。
- HMS `shared_prefs` 的 `HwAccount.xml`、`Logout_Info.xml` 为空；`jos_user_*.xml` 仅登录时间戳、
  服务列表与年龄标志；`com.huawei.hms.account.info_*.xml` 只有协议/红点标志；
  `com.huawei.hms.game_game_service_protocol.xml` 只有 `signResult`（布尔）、`signTime`、`userId`
  （64 位 hex）和版本字段，**没有 `playerSign`/`signTs`**。HMS 另有 Push、SafetyDetect、IAP、Location
  等 Kit 自己的令牌/密钥缓存，同样不是 UO 凭据，也不能换游戏票。

**系统账号数据库（唯一确认的账号级 authtoken 落库点）**

- `/data/system_ce/0/accounts_ce.db`（69,632 字节，integrity 正常）：
  `accounts` 1 行（类型 `com.huawei.hwid`，`password` 为空）；`authtokens` **1 行**，其
  `authtoken` 是 TEXT、249 字符，同样为 `{{002}}` + 密文 + IV + MAC 的加密包络；`extras` **43 行**，
  其中 37 个为加密值、1 个空、5 个为短明文元数据，未发现明文 `loginUserName`/`userId`。
- `/data/system_de/0/accounts_de.db`（65,536 字节）只有 1 行账号基本信息，没有 password/token 列；
  `grants`、`shared_accounts`、`visibility` 均为 0 行。两库无 `-wal`/`-shm`，journal 为 0 字节。
- 系统库里这条 `authtoken` 是华为账号认证器的缓存，**不是 UO 的 `access_key`/`session_id`**；
  它是密文，当前只读文件读取器不能把它当明文令牌使用，也没有尝试解密或调用 AccountManager 取票。

**HMS 18 个 SQLite 数据库（没有 UO/账号 token 表）**

- 扫描 `/data/data/com.huawei.hwid` 与 `/data/user_de/0/com.huawei.hwid` 下全部 18 个 `.db`：
  无表或列保存 `playerSign`/`signTs`/`access_key`/`sessionid`/`channel_token`，也**没有华为账号 token 表**；
  账号缓存不在 SQLite 中，而在上面的 `cacheAccount.xml` 与系统 `accounts_ce.db`。
- 有数据的库是组件/模块注册（`sysDB.db` 的 626 个组件等）、广告/HA 埋点、心跳/异常/Kit 大小日志、
  通用缓存等；`com.huawei.hms.iap_iapcache.db.responses` 有 1 行 IAP 查询缓存，`continuation_token`
  为空（它是分页游标，不是登录 token）；HA `EVENT` 的 `SESSIONID`/`SESSIONNAME` 为空。
  其余下载、账号 VIP 配置、网络/定位/内存等库为空。所有 journal 为 0 字节，无 WAL/SHM。

**这些落库数据与当前读取器的关系**

1. `accounts_ce.db.authtoken` / `cacheAccount.xml.tokenST` 是**华为账号/Account Kit 域**的认证缓存；
   UO 需要的是 HMS Game Service 运行时的 `Player.getPlayerId()/getPlayerSign()/getSignTs()/getLevel()`
   再提交 `bind.session`，这些字段在所有 DB/prefs/files 中都不存在。
2. `tokenST`/authtoken 是密文包络，需要 HMS 内部密钥；即使 root 能复制文件，也不能直接读出或伪造
   HMS 对 `playerSign/signTs` 的签名。要走这条线必须通过 Account Kit/Game Service 的授权 API
   或做运行时注入/绕过，已超出当前“只读本地设置”的读取器范围，本任务没有做。
3. UO `sessionid`/`access_key` 是游戏与 UO `bind.session` 交换后的**游戏会话**；HMS Core 不知道也不保存它，
   它只在游戏进程内存与 `MainActivity` 回调里（上一轮已核对）。

因此，准确的结论是：**HMS Core 的华为账号缓存确实加密落盘在 HMS 私有文件和系统账号库中，但不能被当前
`read_huawei_token` 直接当成 UO `DeviceToken` 使用；游戏最终的 UO 会话仍没有落盘。**

## 4. UO `bind.session` 参数与签名（静态核实，仅作记录，读取器不发送）

`BSGameSdkProxyApi.getLoginParams` / `defaultQueryParams`、`SignUtils`、`MD5` 的反编译结果如下，
仅用于说明“如果运行时能拿到 HMS 的 `playerId/playerSign/signTs` 及设备信息，客户端会发什么”。
`huawei.py` 的私有纯函数 `_build_form` / `_sign` 固化了这些规则供离线测试；**`read_huawei_token`
不会调用它们，也不会发出任何 HTTP 请求。**

### 4.1 固定身份（来自本样本清单/资源）

| 字段 | 值 | 来源 |
| --- | --- | --- |
| `app_id` | `4058` | `BILIGAME_APPID` → `string/appid` |
| `cp_id` | `1` | `BILIGAME_CPID` → `string/cpid` |
| `channel_id` | `25` | `BILIGAME_CHANNELID` → `string/channelid`；`MainActivity.onLoginSuccess` 也按 `"25"` 识别华为 |
| `sdk_version` | `3.5.6` | `BSGameSdkProxyApi.defaultQueryParams` 内硬编码 |
| `channel_sdk_version` | `12.6.8` | `BILIGAME_CHANNEL_SDK_VERSION` → `string/channel_sdk_version` |
| `channel_sdk_type` | `0` | `Constants.CHANNEL_SDK_TYPE`（`<clinit>` 赋 `"0"`） |
| UO 签名 `appkey` | `9d3d0ccf7f1c4ec99e27b81cbf75a863` | `BILIGAME_APPKEY` → `string/appkey` → `BSGameInfo.appkey` |
| `BILIGAME_CHANNEL_APPID` | `101453865` | 华为渠道 APPID（与 `assets/agconnect-services.json` 的 `client.app_id` 一致）；UO 表单的 `app_id` **不是**它 |
| `BILIGAME_CHANNEL_CPID` | `40086000020151725` | 华为渠道 CPID（与 agconnect `cp_id` 一致）；UO 表单的 `cp_id` **不是**它 |
| `BILIGAME_CHANNEL_SERVERID` | `3197` | 仅记录，未进入 `bind.session` 表单 |

> 说明：`assets/agconnect-services.json` 中还有 AGC 的 `client_secret` / `api_key` 等应用级
> 配置；它们不是用户凭据，也不参与 UO 签名，本文不复制其值。

### 4.2 URL 与表单字段

- 方法：`POST`，`Content-Type: application/x-www-form-urlencoded`（`UrlEncodedFormEntity(..., "utf-8")`）。
- 路径：`/api/client/bind.session`；`Constants.httpList` 依次为
  `https://uosdk.biligame.com`、`https://l1-uosdk-api.biligame.net`。
  与其它渠道读取器一致，`huawei.py` 里的 `EXCHANGE_URL` 记录为
  `https://l1-uosdk-api.biligame.net/api/client/bind.session`，但**只作为常量，不使用**。
- 公共头（`UONetUtil.addCommonHeaders`）：`User-Agent: Mozilla/5.0 UO-SDK-Client`、
  `one-sdk-ver`、`X-Game-Trace-Id`、`X-Game-Request-Id`。

`defaultQueryParams(context, DeviceUtil.getDeviceInfo())` 产出的非空字段：

| 字段 | 来源 / 说明 |
| --- | --- |
| `oaid` | `BSGameInfo.oaid`（`DeviceUtil.getOaid` 等初始化；可为空串） |
| `cp_id` / `app_id` / `channel_id` | 见 4.1 |
| `udid` | `DeviceUtil.getUdid()`；为空或字符串 `"null"` 时客户端发空串 |
| `channel_sdk_type` / `sdk_version` | `0` / `3.5.6` |
| `bd_info` | `DeviceUtil.getDeviceInfo()` 的原始 JSON；为空时不添加（本读取器 helper 假定其来自设备 SDK 的 `bd_info_cache`，与其它渠道文档一致，但未在华为真实样本上验证） |
| `bd_id` / `oldBuvid` / `curBuvid` | `DeviceUtil` 的缓存值（`bd_info_cache` 中对应 `bd_id` / `old_buvid` / `cur_buvid`） |
| `channel_sdk_version` | `BSGameInfo.channelSdkVersion`=`12.6.8`（客户端参数列表中此键可能出现两次，值相同；helper 用单键表示） |
| `timestamp` | `System.currentTimeMillis()` 的十进制毫秒字符串 |

`getLoginParams` 追加的华为路径字段（其它渠道专用 `UserParam` 字段在华为路径为 `null`，客户端不添加）：

| 字段 | 来源 / 值 |
| --- | --- |
| `auth_info_type` | `"3"`（`HuaweiGameSdkImp.huaweiLoginSuccess`） |
| `auth_info` | `"20"`（`HuaweiGameSdkImp$18.onSuccess`） |
| `auth_stats` | `"0"`（`User.auth_stats` 默认值） |
| `channel_user_id` | `player.getPlayerId()` |
| `channel_token` | `player.getPlayerSign()` |
| `channel_username` | `player.getDisplayName()` |
| `age` | `PlayerExtraInfo.getIsAdult()` 为真时 `"20"`，否则 `"10"` |
| `huawei_timestamp` | `player.getSignTs()` |
| `level` | `String.valueOf(player.getLevel())` |

未被华为路径设置的字段（如 `oppo_ssoid`、`tencent_type`、`hf_sid`、`platformId`、
`extra`、`kaopu_*`、`temp_session_token` 等）为 `null`，`getLoginParams` 不会把它们加入表单；
`_build_form` 因此也不生成这些键。

### 4.3 签名规则（`SignUtils` / `MD5`）

1. `SignUtils.addSign(List<BasicNameValuePair>)` 先把所有键值放入 `HashMap`；
2. key 取 `BSGameInfo.appkey`（若 map 中有 `appkey` 键则取它并移除），即 4.1 的 UO appkey；
3. 对 key 做自然排序（`Collections.sort`，本表均为 ASCII）；
4. 跳过 key 忽略大小写等于 `item_name`、`item_desc`、`feign_sign`、`token`、`sign` 的项，
   以及值为 `null` 或空串的项；
5. 把剩余值按该顺序**直接拼接**（不是 `k=v&...`），再拼上 appkey；
6. `MD5.sign(content, appkey)` 实际是对 `content + appkey` 做 MD5，输出 32 位小写十六进制，
   并将结果作为 `sign` 字段追加到表单。

即：

```text
sign = md5( join(sorted_nonempty_values_excluding[item_name,item_desc,feign_sign,token,sign]) + appkey )
```

`huawei.py` 的 `_sign(form)` 实现同样的规则（`sign` 等被排除键即使出现在 `form` 中也不参与，
`None`/空串不参与）。

### 4.4 响应字段（仅记录）

`parseOpenId` 从响应 JSON 取 `user_id`、`session_id`、`channel_id` 等。最终游戏使用的
`uid` = `User.userID` = `user_id`，`access_key` = `User.sessionid` = `session_id`。
但是：**不落盘**，且读取器不发送请求，因此无法从本地生成 `DeviceToken`，也没有真实响应样本可验证。

## 5. 读取器：诚实的 fail-closed 行为

文件：[`src/pcr_maa/device_token/huawei.py`](../src/pcr_maa/device_token/huawei.py)

```python
read_huawei_token(adb_path, serial, package, *,
                 stopped=lambda: False, runner=None, post=None, now_ms=None,
                 clock=monotonic, budget=PROBE_SECONDS)
```

- 返回值**永远是固定原因码字符串**，不会返回 `DeviceToken`。
- `runner` 是 ADB 测试 seam；`post`、`now_ms` 仅为与其它渠道读取器保持签名一致而接受，
  **实际被忽略**；本模块没有任何 `requests`/`urllib`/socket 调用。
- 只做的操作：`root`（若需要）、`wait-for-device`、`shell id`，`pull`
  `/data/data/<package>/shared_prefs/uo_sdk_config_data.xml` 到私有临时目录；
  pull 失败时用 `shell ls` 区分“文件不存在”与“读取失败”。不执行 `am`、`force-stop`、
  `input`、`push`、删除或任何写设备命令；临时副本在函数返回（包括异常/中断）时由
  `TemporaryDirectory` 清理。

| 条件 | 返回的固定原因码 |
| --- | --- |
| 开始前 `stopped()` 为真 | `device_token_stopped` |
| 包名不合法 | `device_token_schema_unknown` |
| 未注入 runner 且 ADB 路径不可用 | `device_token_adb_missing` |
| 无法取得 root，或 root 过程中停止 | `device_token_root_unavailable` / `device_token_stopped` |
| 探测超出 `budget` 秒 | `device_token_timeout` |
| 文件不存在（pull 失败且 `ls` 为空返回码 1） | `device_token_database_missing` |
| pull 失败但 `ls` 不能证明文件不存在 | `device_token_unreadable` |
| 拉取到的 prefs 不是合法 XML / 不可读 | `device_token_unreadable` |
| 超过 64 KiB、根节点不是 `map`、`SP_KEY_UID` 不是 `string`、或值不是 1–32 位正整数 | `device_token_schema_unknown` |
| 没有 `SP_KEY_UID` 或值为空 | `device_token_database_missing`（尚无完成的 UO 登录记录） |
| 出现多个 `SP_KEY_UID` | `device_token_ambiguous` |
| `SP_KEY_UID` 存在且合法 | `device_token_channel_unsupported` |
| 其它未预期异常 | `device_token_unreadable`（若已请求停止则为 `device_token_stopped`） |

**为什么“有 `SP_KEY_UID`”返回 `device_token_channel_unsupported` 而不是成功：**
`SP_KEY_UID` 只证明过去完成过一次 UO `bind.session`，其值是最终游戏 `userID`，本身不是
认证凭据。UO 没有把 `sessionid`、HMS `playerSign`、`signTs` 或任何可换票材料写入本应用
文件；再次得到 `playerSign` 只能让游戏在 HMS Core 中重新执行
`silentSignIn + getCurrentPlayer + bind.session`，这不是只读 ADB 能完成的事，也不保证
免交互。因此返回“该渠道不支持设备令牌读取”的固定码，避免误导用户以为重新登录或换版本即可。

**二次实机结果（2026-12-20）：** 在用户已正常登录的模拟器上直接调用 `read_huawei_token`
返回 `device_token_channel_unsupported`。这是成功识别 `SP_KEY_UID` 后按设计拒绝，不是换票成功；
临时副本已清理。无登录态时的负向结果仍是 `device_token_database_missing`。

**调用方式（已导出，未接入统一派发）：**

```python
from pcr_maa.device_token.huawei import read_huawei_token

result = read_huawei_token(adb_path, serial, 'com.bilibili.priconne.huawei')
# 永远是 str；不是 DeviceToken，也不会向真实 UO 发请求。
```

包入口已导出 `read_huawei_token`；`cn-huawei` 仍禁用，不在 `READER_SERVERS` 中，
`read_device_token('cn-huawei', ...)` 仍直接返回 `device_token_channel_unsupported`。本模块不是可用登录路径。

`_build_form(Player…, device, oaid, now_ms)` 与 `_sign(form)` 是模块私有纯函数，仅供静态核对/测试：
不读设备、不联网、不接触真实凭据。

## 6. 测试

测试文件：[`tests/test_device_token_huawei.py`](../tests/test_device_token_huawei.py)

- 使用合成夹具：合成 `uo_sdk_config_data.xml`、合成设备信息、合成 `Player` 字段字符串；
  假 ADB（记录所有命令、可模拟缺失/失败/停止/超时）与假 HTTP `Post`（若被调用就失败），
  不使用真实账号、真实设备数据或真实 UO 响应。`signed_in_xml()` 已补充二次实机观察到的
  `user_account_uid`、登录/协议标志和隐私版本形状，但值仍是 synthetic。
- 覆盖：已登录痕迹仍 fail-closed 且不返回 `DeviceToken`；真实登录态 XML 形状（双 UID、标志）仍拒绝；
  无 prefs/无 `SP_KEY_UID`/空值；
  XML 损坏；根节点/类型/非法 UID/超长文件；重复键；root 失败；pull 失败；ADB 缺失；
  非法包名；只读命令审计；临时副本清理；停止/超时；UID 不回显；表单字段与排除项；
  签名向量与大小写排除规则；`cn-huawei` 未启用、未派发。

运行结果（2026-12-20，仓库 `.venv`）：

```powershell
.venv\Scripts\python.exe -m pytest tests/test_device_token_huawei.py -q
# 32 passed

.venv\Scripts\python.exe -m pytest tests/test_device_token.py tests/test_device_token_mumu.py `
    tests/test_device_token_oppo.py tests/test_device_token_tencent.py tests/test_device_token_huawei.py -q
# 180 passed
```

签名测试中的合成表单向量
`cc83c5e96d554e510f0043468659ab10` 另用独立 Java 程序按 `SignUtils.generateSign` /
`MD5.sign` 的排序-排除-拼接规则重算核对（临时文件在仓库外，不提交）；这仅验证静态算法，
不代表真实 UO 接受该签名。

## 7. 实机复核范围与剩余限制

1. **真实已登录态已核对，但未完成读取器换票**：在 `11.7.2/354` 上用户正常登录后，
   本读取器读取了真实 `uo_sdk_config_data.xml`，返回 `device_token_channel_unsupported`；
   未调用真实 UO 或游戏协议登录。原因是游戏本地没有可直接用于 UO 的会话凭据，而不是只缺一次重试。
2. **读取器不可能返回 `DeviceToken`**：它不是“待实机校准的成功路径”，而是基于
   “游戏 UO 侧无落盘凭据”结论的 fail-closed 检查器；即使 `SP_KEY_UID` 存在也只返回
   `device_token_channel_unsupported`。
3. **HMS Core 已安装并运行，但凭据只在运行时链路中**：实际安装包为 `com.huawei.hwid`
   `6.16.4.372`，游戏已在其中完成登录，说明本机的账号授权/`getCurrentPlayer` 路径可用。
   HMS 自己的 `cacheAccount.xml` 与系统 `accounts_ce.db` 中确有华为账号级加密缓存（`tokenST`/
   authtoken、加密 extras），但它们不是 UO 的 `playerSign`/`signTs`/`sessionid`，当前读取器不读取、
   不解密、也不把它们当 `DeviceToken`。`playerSign`/`signTs` 是否能被其它进程复用、有效期和一次性、
   UO 对真实请求的服务端校验，均没有在读取器侧独立实测。游戏能登录不等于本地文件能换票。
4. **Unity PlayerPrefs 已实机核对，仍不读取进程内存**：实际 50 个加密值全部解密并通过 xxHash，
   只有设置、UDID、VIEWER_ID 等，没有最终会话；`unity.player_sessionid` 也不是游戏凭据。
   运行中的 Unity/反作弊进程内存可能暂存最终 `uid`/`token`，但未做内存扫描或进程注入，
   本读取器不依赖它。三次复核已补查 HMS 的 18 个 SQLite、HMS `files`/`shared_prefs` 与系统账号库，
   除加密华为账号缓存外未发现其它稳定落盘的 UO 会话位置。
5. **表单 helper 的 `udid`/`bd_info` 来源**：`DeviceUtil.getUdid()` / `getDeviceInfo()` 的
   具体缓存/加密细节未用真实华为数据样本验证；helper 按其它渠道文档的 `bd_info_cache`
   结构建模，并只覆盖华为路径会发送的非空字段；未对真实 UO 发起请求验证字段接受度。
   `getUdid()` 与 `getDeviceInfo()` 在客户端的具体值可能与 helper 假设有差异，故不作为
   成功路径依据。
6. **版本范围**：结论仅针对本样本 `11.7.2/354` 的 8 个 dex 与资源表。其它版本可能修改 SDK、
   UO 参数或引入新的本地存储；`_build_form`/`_sign`/清单常量若变化需要重新反编译核对。

因此 `cn-huawei` 不应启用为设备令牌登录；若产品要支持华为渠道，需要产品层面确认华为账号在
模拟器/HMS Core 环境中的可用性，并考虑需要交互的 HMS 登录流程，或接受运行时插桩/拦截的风险；
本读取器不提供该能力。

## 8. 相关文档

- [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)：渠道配置与总览（由 lead 维护）。
- [DEVICE_TOKEN_MUMU.md](DEVICE_TOKEN_MUMU.md)：同为“静态实现、未实机验证、未启用”的渠道参考。
- [DEVICE_TOKEN_OPPO.md](DEVICE_TOKEN_OPPO.md)：本地 SDK 登录态 + UO 换票的已实机参考。
- [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md)：UO 换票的应用宝参考。
