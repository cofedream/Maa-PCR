# 小米渠道服设备令牌（静态分析：本地 MiLink 快照可解，UO 换票 fail-closed，未实机验证）

> **状态（2026-12-20）：只做了静态拆包与只读模拟器目录检查；没有登录样本，未实机验证。**
>
> - `src/pcr_maa/device_token/xiaomi.py` 只实现 APK 字节码能完全确定的部分：
>   只读 ADB 拉取小米 MiLink 本地账号快照 `files/milink_<ordinal>`、AES-ECB 解密、严格 JSON 校验。
> - `read_xiaomi_token(...)` 在本版本**不会返回 `DeviceToken`**：确认存在唯一且格式正确的本地快照后，
>   固定返回新原因码 `device_token_xiaomi_online_session_required`；不会构造或发送任何 UO 请求。
> - `cn-xiaomi` 在 `channels.json` 中仍为禁用，`read_device_token('cn-xiaomi', ...)` 仍返回
>   `device_token_channel_unsupported`。`xiaomi.py` 的公共函数与 `XiaomiAccount` 已由包入口导出，但模块未注册进
>   `read_device_token` 的统一分发，也没有被它调用。
> - 本文不包含任何真实账号、`uuid`、`serviceToken`、`securityKey`、`passToken`、`openSession`、
>   `user_id` 或 `session_id`。文中的 `waligamesdktoken`、`4058` 等均来自 APK 静态常量与清单资源。
> - 新原因码 `device_token_xiaomi_online_session_required` 已定义于 `common.py`、加入 `ALL_REASONS`，
>   `xiaomi.ONLINE_SESSION_REQUIRED` 保留同一值的模块别名。

## 1. 样本与结论

- 样本：`F:\Downloads\com.bilibili.priconne.mi_354_meng_1439_345_android.apk`
  （1,931,539,563 字节，SHA-256 `CAA19E373E051E18EA0D564C276E4BCBD07B1E82B5FF10AA8126E4552DF5A104`）。
- 包名 `com.bilibili.priconne.mi`，`versionName=11.7.2`，`versionCode=354`（`AndroidManifest` 与模拟器
  `dumpsys package` 一致）。
- 登录栈：**内嵌 MiGameSDK**（`com.xiaomi.gamecenter.sdk.*`，分布在 `classes6.dex`/`classes7.dex`，含
  `MiCommplatform`、`MiOauthProvider`、`MiGameService`）+ **MiLink 账号层**
  （`com.xiaomi.gamecenter.sdk.milink.*`，包装 `LoginThirdOauthResult` 等）+ **B 站 UO SDK 3.5.6**
  （`classes.dex`，`com.bsgamesdk.android.uo.*`，`sdk_version="3.5.6"`）。`assets/MiGameCenterSDKService.apk`
  为小米提供的服务端 APK，本读取器未使用。清单声明了 `miGameAppId/miGameAppKey/miGameEnhance` 与
  `com.xiaomi.gamecenter.sdk.*` 组件；`BILIGAME_CHANNEL_APPID="mi_2882303761518275748"`、
  `BILIGAME_CHANNEL_APPKEY="mi_5171827582748"` 是小米 SDK 侧配参，**不是** UO 的 AppKey/签名 key。
- 结论：
  1. 本地持久登录态是 **MiLink 账号快照** `/data/data/com.bilibili.priconne.mi/files/milink_<ordinal>`
     （AES-ECB 加密的 JSON），不是 B 服 `users.db`、不是 OPPO 的 `.Og.meta.crypt`、也不是
     `shared_prefs`/SQLite 表。
  2. 最终游戏凭据仍需 UO `bind.session` 换票：请求的 `channel_user_id`/`channel_token` 来自运行时
     `MiAccountInfo.getUid()`/`getSessionId()`；响应 `user_id`/`session_id` 才交给 Unity 作为 `uid`/`token`。
  3. `MiAccountInfo.sessionId` 是小米服务器在线签发的 **`openSession`**（`GameLastLoginInfo` 的
     `session` 字段），**不在** `milink_<ordinal>` 里；本地文件只有用于向小米服务器换取它的
     `serviceToken` 等字段。因此纯本地只读路径拿不到 UO `channel_token`，读取器在换票步骤前 fail-closed。

## 2. 静态证据来源与方法

- 工具：Python `zipfile` 列举/抽取（22,040 条目）；`aapt.exe dump xmltree` 解析二进制清单；
  `aapt2.exe dump resources` 解析字符串资源；Android build-tools 34.0.0 `dexdump.exe -d` 反汇编
  `classes.dex` 与 `classes2..9.dex`；自写 Python 读取 DEX 字符串表/类型表与切片 dexdump。
- 本次 jadx 未就绪，未得到完整 Java 反编译；以下结论均来自 dexdump 字节码逐方法核对
  （APK 带几维 cobbler/patch 代理，先跳过 `PatchProxy.proxy` 前置块，读真正执行路径）。
- 关键类/方法（可复现核对）：
  - `com.xiaomi.gamecenter.sdk.milink.MilinkAccount`：`b(AccountType)` 读盘解密、`b(String,AccountType)` 写盘加密、
    `c(AccountType)` 文件路径、`a(String,AccountType)` JSON→对象、`a()` 对象→JSON。
  - `com.xiaomi.gamecenter.sdk.utils.AESEncryption`：`a([B[B)[B` / `b([B[B)[B`（ECB）；
    另有 `a(String,[B)` / `b(String,[B)` 为 CBC+MD5(key) IV，**MiLink 文件用的是 byte[] 重载**。
  - `com.xiaomi.gamecenter.sdk.protocol.ProDefine.<clinit>`：`p = "waligamesdktoken"`。
  - `com.xiaomi.gamecenter.sdk.utils.AccountType.<clinit>`：枚举声明顺序。
  - `com.xiaomi.gamecenter.sdk.milink.AutoLoginForSDK.run`、`LoginForSDK.run`、`LoginBase`、
    `protocol.MessageFactory.a(Context,long,String,MiAppEntry)`、`protocol.ReqLoginAppAccount`、
    `protocol.GameLastLoginInfo(JSONObject)`。
  - `com.xiaomi.gamecenter.sdk.ui.actlayout.ViewLoginLayout` 及其内部类 `ViewLoginLayout$1.dispatchMessage`、
    `ViewLoginLayout$1$1.onSuccess`；`com.xiaomi.gamecenter.sdk.entry.MiAccountInfo`。
  - `com.bsgamesdk.android.uo.imp.MiGameSdkImpl.miLogin`、`MiGameSdkImpl$1.finishLoginProcess`、
    `MiGameSdkImpl$1$1.onLoginSuccess`；`BSGameSdkProxyHelper.doGetBSOpenId` / `$8`；
    `BSGameSdkProxyApi$8.doRequest`、`getLoginParams`、`defaultQueryParams`、`createEntity`、`parseOpenId`；
    `SignUtils.addSign/generateSign`；`MD5.sign`；`Constants.<clinit>`；`BSGameInfo`。
  - `com.bilibili.priconne.MainActivity.LoginSuccessNoLoginUI`（`classes4.dex`）。

## 3. 本地持久化：文件、加密、字段

### 3.1 文件路径

```text
/data/data/com.bilibili.priconne.mi/files/milink_<AccountType.ordinal>
```

- `MilinkAccount.c(AccountType)`：`new File(MiCommplatform.getApplicationContext().getFilesDir(), "milink_" + type.ordinal())`。
  即应用私有 `files/` 目录（不是 `shared_prefs/`、不是 `databases/`），需要 root 只读访问。
- `AccountType` 枚举声明顺序（ordinal）：

  | ordinal | 名称 | 是否作为候选读取 |
  | --- | --- | --- |
  | 0 | `NOACCOUNT` | 否（非账号） |
  | 1 | `XIAOMIClOUD` | 是 |
  | 2 | `MITALK` | 是 |
  | 3 | `LOCAL` | 是 |
  | 4 | `MI` | 是（小米账号，最可能的默认项） |
  | 5 | `WX` | 是（微信） |
  | 6 | `QQ` | 是（QQ） |
  | 7 | `WB` | 是（微博） |
  | 8 | `CANCEL` | 否（非账号） |

  读取器扫描 ordinal `1..7`，无法预知某台设备/某个登录按钮实际写到哪个文件。

### 3.2 加密

- `MilinkAccount.b(AccountType)`：`RandomAccessFile(file, "r")` 读出全部字节 →
  `AESEncryption.b(fileBytes, ProDefine.p.getBytes())` → `new String(plain, "utf-8")` → JSON 解析。
- `MilinkAccount.b(String, AccountType)` 写盘：明文 `getBytes("utf-8")` →
  `AESEncryption.a(plainBytes, ProDefine.p.getBytes())` → 写入文件。
- `ProDefine.p = "waligamesdktoken"`：16 个 ASCII 字节，固定硬编码 key，无额外 KDF/盐。
- `AESEncryption.a([B[B)[B` / `b([B[B)[B`：**AES/ECB/PKCS5Padding**（`Cipher.getInstance("AES/ECB/PKCS5Padding")`，
  `SecretKeySpec(key, "AES")`）。无 IV、无 MAC；整文件是密文，无头部/版本号。
- 易踩坑：`AESEncryption` 还有 `String` 重载用 **AES/CBC/PKCS5Padding + MD5(key) 作 IV**，但 `MilinkAccount`
  调用的是 `byte[]` 重载（ECB）。离线夹具按 ECB 生成，已用固定密文摘要锁定。

### 3.3 明文 JSON 字段

`MilinkAccount.a()` 写出的键（UTF-8 JSON 对象）：

| JSON 键 | 类型 | `a(String,AccountType)` 是否读取 | 说明 |
| --- | --- | --- | --- |
| `retCode` | int | 是 → 字段 `a` | 登录服务返回码；成功样本应为 0（读取器只校验类型，不据此判定登录） |
| `uuid` | 数字（Java 用 `optInt` 读成 int 再扩为 long）→ 字段 `b` | 是 | MiLink 数字账号 id；与在线登录 JSON 的 `uid` 同源（`LoginThirdOauthResult.b()`/`LoginBase.b`）。**不是** UO 的 `channel_token` |
| `serviceToken` | string → 字段 `c` | 是 | MiLink 服务令牌，用于向小米服务器重新换 `openSession`；**不等同于 UO `channel_token`** |
| `securityKey` | string → 字段 `d` | 是 | MiLink 凭据，本流程后续不使用；不记录、不输出 |
| `passToken` | string → 字段 `e` | 是 | MiLink 凭据，本流程后续不使用；不记录、不输出 |
| `nickname` | string → 字段 `f` | 是 | 昵称；`hasInnerNickname`(字段 k) 由“非空”推导 |
| `headimgurl` | string → 字段 `g` | 是 | 头像 URL；`hasInnerAvatar`(字段 j) 由“非空”推导 |
| `sex` | int → 字段 `h` | 是 | 性别 |
| `loginStatus` | int → 字段 `i` | 否 | 读取器不依赖，容忍其存在 |
| `hasInnerAvatar` / `hasInnerNickname` / `hasInnerSex` / `isSetGuide` | bool → 字段 `j/k/l/m` | 否 | 读取器忽略（以 SDK 解析器为准） |

- 读取器要求 JSON 对象含全部 8 个被读取键且类型严格匹配（int 不接受 bool/字符串；字符串不接受数字/null）；
  `uuid>0`、`serviceToken` 为可打印 ASCII 非空、`securityKey/passToken` 为可打印 ASCII（可空）、
  `nickname/headimgurl` 不含 NUL/换行；多余键（上面的 flags）被忽略。任何不符 → `device_token_schema_unknown`。

## 4. UO 换票：为何必需、以及为何本地文件不够

### 4.1 调用链（静态）

1. `MiGameSdkImpl.miLogin(activity)` → `MiCommplatform.getInstance().miLogin(activity, MiGameSdkImpl$1)`。
   小米 SDK 登录完成后回调 `OnLoginProcessListener.finishLoginProcess(int code, MiAccountInfo account)`。
2. `MiGameSdkImpl$1.finishLoginProcess`：`code == 0` 时取
   `uid = account.getUid()`、`sessionId = account.getSessionId()`、`nickname = account.getNikename()`，
   构造 `new UserParam(null, uid, sessionId, nickname)`，调用 `BSGameSdkProxyHelper.doGetBSOpenId(...)`；
   `sessionId == null` 抛“没有登录”。
3. `doGetBSOpenId` → `BSGameSdkProxyHelper$8.doInBackground` → `BSGameSdkProxyApi.doGetBSOpenId(activity, userParam)`
   → `new BSGameSdkProxyApi$8(activity, user).Execute(..., Constants.httpList, "doGetBSOpenId")`；
   `BSGameSdkProxyApi$8.doRequest(String)`：`HttpPost(a.a.d(baseUrl, "/api/client/bind.session"))`、
   `UONetUtil.addCommonHeaders`、表单 = `UrlEncodedFormEntity(getLoginParams(activity, userParam))`
   （`createEntity` 内调用 `SignUtils.addSign(list)` 追加 `sign`）、`HttpManager.executeForString`，
   再把响应交给 `parseOpenId(activity, response, userParam)`。
4. `parseOpenId` 读响应 JSON：`code`、`user_token`、`temp_session_token`、`age`、`auth_stats`、**`user_id` → `User.userID`**、
   **`session_id` → `User.sessionid`**、`channel_user_id`、`channel_id` 等；`code != 0` 走失败/踢出分支。
   `BSGameSdkProxyHelper$8.onPostExecute` 把填充后的 `UserParam` 交给 `MiGameSdkImpl$1$1.onLoginSuccess(User)`。
5. `MainActivity.LoginSuccessNoLoginUI(User)`：把 `uid = user.userID`、`token = user.sessionid`、`packageName`
   组装成 JSON，`UnityAgent.SendMessageToUnity("Login_result", ...)` 交给 Unity。
6. **UO 不保存最终会话**：全 dex 反汇编中 `User.save` / `User.load` / `User.clear` 没有任何调用点
   （类里虽有基于 `SharedPreferences("user")` 的定义）。因此每次都要重新换票，这与 MuMu/OPPO/应用宝的结论一致。

### 4.2 `MiAccountInfo.sessionId` 来自在线 `openSession`（决定 fail-closed 的关键）

- `GameLastLoginInfo(JSONObject)` 解析的键：`retCode`、`appAccountId`、`nickName`、`session`、`errMsg`、
  `serviceToken`、`riskCode`、`riskMsg`、`action`。
- `LoginForSDK.run` / `AutoLoginForSDK.run`：用本地快照的 `uuid`（`LoginBase.b`）与 `serviceToken`
  （`LoginBase.d`，来自 `MilinkAccount.d()`）调用
  `MessageFactory.a(context, fuid, serviceToken, MiAppEntry)` → `new ReqLoginAppAccount(context, fuid, serviceToken, appEntry)`
  → 解析响应为 `GameLastLoginInfo`，其中 **`session` 即在线签发的 openSession**。
- 之后 `LoginForSDK.a(GameLastLoginInfo)` / `AutoLoginForSDK.a(GameLastLoginInfo)` 把
  `{uid, openId, openSession, accountType, isAuto, serviceToken, nickname, sex, img}` 等 JSON 传给登录页
  （`ViewLoginLayout` 实现 `com.xiaomi.gamecenter.sdk.ui.b`）。
- `ViewLoginLayout$1.dispatchMessage`（`msg.arg1 == 8003`）：`JSONObject` 取 `getLong("uid")`、
  `getLong("openId")`、**`getString("openSession")`**、`getInt("accountType")`，构造
  `ViewLoginLayout$1$1(outer, uidLong, openSessionString, accountType, openIdLong)`；实名回调成功后
  `ViewLoginLayout.a(J uid, String session, I accountType, J openId)` →
  **`new MiAccountInfo(uid, session, null)`**（`MiAccountInfo.<init>(JLjava/lang/String;Ljava/lang/String;)V`，
  第二个 String 即 `sessionId`）。
- `MilinkAccount`/`milink_<ordinal>` 的 JSON **没有** `session`/`openSession` 键，只有 `serviceToken` 等；
  `openSession` 由小米服务器用 `serviceToken` 等在线换取。仅凭本地文件无法得到它，也就不能可靠构造
  `channel_token`。因此读取器不在本地拼造 token，也不实现小米在线登录协议，更不向真实服务发请求。

## 5. UO `bind.session` 字段与签名（供后续实机/在研参考；读取器当前未使用）

> 以下全部来自 `BSGameSdkProxyApi.defaultQueryParams` / `getLoginParams` / `createEntity` / `SignUtils` /
> `Constants` / `BSGameInfo` 与清单资源的静态读取。**没有实际调用过该接口，服务端是否接受未验证。**

### 5.1 地址与 UO 身份

- 地址：`Constants.httpList` / `BILIBILI_UO_GAMESDK_API_URLS` =
  `["https://uosdk.biligame.com", "https://l1-uosdk-api.biligame.net"]`；路径 `/api/client/bind.session`；
  `BSGameAuthOperation.Execute` 按候选列表尝试。其它已校准读取器使用 `https://l1-uosdk-api.biligame.net`。
- 清单 meta-data → 资源字符串（`aapt2 dump resources` 核对）：

  | meta-data | 资源 | 值 | UO 字段/用途 |
  | --- | --- | --- | --- |
  | `BILIGAME_APPID` | `string/appid` | `4058` | `app_id` |
  | `BILIGAME_CPID` | `string/cpid` | `1` | `cp_id` |
  | `BILIGAME_CHANNELID` | `string/channelid` | `4` | `channel_id` |
  | `BILIGAME_CHANNEL_SDK_VERSION` | `string/channel_sdk_version` | `1.9.0` | `channel_sdk_version` |
  | `BILIGAME_APPKEY` | `string/appkey` | `9d3d0ccf7f1c4ec99e27b81cbf75a863` | UO 签名 key（`BSGameInfo.appkey`） |
  | `BILIGAME_CHANNEL_APPID` / `miGameAppId` | `string/biligame_channel_appid` | `mi_2882303761518275748` | 小米 SDK 侧 appId，不进 UO 表单 |
  | `BILIGAME_CHANNEL_APPKEY` / `miGameAppKey` | `string/biligame_channel_appkey` | `mi_5171827582748` | 小米 SDK 侧 appKey，**不是** UO 签名 key |
  | `BILIGAME_SERVERID` | `string/serverid` | `3196` | 未进 `bind.session` 表单 |
  | `BILIGAME_CHANNEL_SERVERID` | `string/biligame_channel_serverid` | `3197` | 未进 `bind.session` 表单 |

- `Constants.CHANNEL_SDK_TYPE = "0"`；`sdk_version` 在 `defaultQueryParams` 中硬编码为 `"3.5.6"`。
- `MiGameSdkImpl$1$1.onLoginFailed` 对 `7.00802e-40`（位模式即错误码 `-18006`、`-104`、`-102`、`-12` 等）
  与小米登录监听器映射错误；与读取器无关，仅说明 UO 依赖小米 SDK 回调的运行时账号对象。

### 5.2 表单

`getLoginParams(Context, UserParam)` = `defaultQueryParams(...)` 的结果 + 登录字段：

- `defaultQueryParams(Context, String bdInfo)` 依次追加：
  `oaid`（`BSGameInfo.oaid`）、`cp_id`、`app_id`、`channel_id`、
  `udid`（`DeviceUtil.getUdid()`，为空或 `"null"` 时置 `""`）、`channel_sdk_type`（`"0"`）、`sdk_version`（`"3.5.6"`）、
  `bd_info`（仅当传入的 `bdInfo` 非空时追加；调用点由 `BSUploadDeviceInfoTask.BD_INFO_CALL_TIME`
  与当前时间比较决定是否用 `DeviceUtil.getDeviceInfo()` 取得它）、
  `bd_id`（`DeviceUtil.getBdid(CACHE)`）、`oldBuvid`（`getBuvidV1(CACHE)`）、`curBuvid`（`getBuvidV2(CACHE)`）、
  `channel_sdk_version`（`BSGameInfo.channelSdkVersion`，非 null 时）、`timestamp`（`System.currentTimeMillis()` 字符串）。
- 随后 `getLoginParams` 追加：
  `auth_info_type`、`auth_info`、`auth_stats`（int 字符串）、
  `channel_user_id`（`user.channelUID` 非 null 时）、`channel_token`（`user.channelToken` 非 null 时）、
  `channel_username`（`user.channelUName` 非 null 时）、`extra`、`age`（int 字符串）、
  以及大量仅当其 `UserParam` 字段非 null 才加入的渠道可选字段（腾讯 `tencent_type`、`oppo_ssoid`、`ip`、
  `machineid`、`pps_*`、`kaopu_*`、`huawei_timestamp`、`wegame_open_id` 等）。小米路径的
  `UserParam(null, uid, sessionId, nickname)` 只提供 `channelUID`/`channelToken`/`channelUName`，
  其余保持默认（`auth_stats=0`、`age=0`）。
- **小米路径实际取值**：`channel_user_id = MiAccountInfo.uid`（登录 JSON 的 `uid`），
  `channel_token = MiAccountInfo.sessionId`（即在线 `openSession`），
  `channel_username = MiAccountInfo.nikename`（自动登录路径构造时为 `null`，因此该字段可能被省略）。
- 其它运行时字段（`oaid`、`udid`、`bd_id`、`oldBuvid`、`curBuvid`、`bd_info`、`timestamp`）由 SDK 在运行时从
  `DeviceUtil`/`BSGameInfo` 读取；读取器未实现它们与 `device_data.xml` 的映射，因为换票前置条件尚不成立。

### 5.3 签名

- `BSGameSdkProxyApi.createEntity(List)` 先 `SignUtils.addSign(list)` 再构造 `UrlEncodedFormEntity`。
- `SignUtils.addSign`：把列表中 `BasicNameValuePair` 的 `name→value` 放入 `HashMap`，调用
  `generateSign(map)`，再追加 `("sign", value)`。
- `SignUtils.generateSign(Map)`：
  1. `map` 为空/null → 返回 `""`；否则若含 `"appkey"` 键则取出并从 map 移除作为 key，否则用
     `BSGameInfo.appkey`（清单 `BILIGAME_APPKEY`）；key 为空 → 返回 `""`。
  2. 键名 `Collections.sort` 升序；跳过大小写不敏感的 `item_name`、`item_desc`、`feign_sign`、`token`、`sign`；
     跳过 null 键和空值。
  3. 按顺序把非空值直接拼接成 content（无 `&`/`=` 分隔），`MD5.sign(content, appkey)` →
     `MessageDigest("MD5").digest((content + appkey).getBytes())` → 十六进制字符串。
  4. `sign` 本身是最后追加的，不参与计算；空值不参与（`timestamp`、`age`、`auth_stats` 等非空字段参与）。
- `UONetUtil.addCommonHeaders` 添加公共请求头；具体 UA/追踪头字符串读取器未逐项核对，
  也未在读取器中实现。

### 5.4 响应

`parseOpenId(Activity, String response, UserParam user)` 读取顶层 JSON：`code`（int）、`message`、
`user_token`、`age`(int)、`auth_stats`(int)、`user_id`、`channel_user_id`、`session_id`、`channel_id`、
`kupai_*`、`ali_creator` 等；并把 `user_id` → `User.userID`、`session_id` → `User.sessionid`。
`account_close_info`/`kickout` 分支用于账号注销/踢出。**没有观察到真实响应**，读取器不解析、不伪造响应。

## 6. 读取器实现与调用

文件：[`src/pcr_maa/device_token/xiaomi.py`](../src/pcr_maa/device_token/xiaomi.py)。

### 6.1 导出

| 名称 | 说明 |
| --- | --- |
| `read_xiaomi_account(adb_path, serial, package, *, stopped=lambda: False, runner=None, clock=monotonic, budget=PROBE_SECONDS)` | 只读 ADB 拉取 `files/milink_1..7` → 解密校验 → 返回唯一的 `XiaomiAccount`，否则固定原因码 |
| `read_xiaomi_token(adb_path, serial, package, *, stopped=..., runner=None, clock=monotonic, budget=PROBE_SECONDS)` | 同上校验本地快照；有效且唯一时返回固定原因码 `ONLINE_SESSION_REQUIRED`，否则原样返回失败原因码。**永不返回 `DeviceToken`、永不发起网络请求** |
| `XiaomiAccount` | 解码后的本地 MiLink 快照：`ordinal, account_type, ret_code, uuid, service_token, security_key, pass_token, nickname, headimgurl, sex, has_avatar, has_nickname`；`repr` 为 `XiaomiAccount(<redacted>)`，`clear()` 清空所有字段。**不是游戏令牌** |
| `ONLINE_SESSION_REQUIRED` | `'device_token_xiaomi_online_session_required'`（新固定原因码） |
| `ACCOUNT_KEY` / `ACCOUNT_TYPES` / `CANDIDATE_ORDINALS` / `ACCOUNT_FILE` / `REASONS` | 静态证据常量与原因码集合 |

- 测试 seam 沿用其它读取器：`runner(args, timeout=...)`（不含 adb 路径与 serial）、`stopped()`、`clock()`（单调时钟）、
  `budget`。**没有 `post`/`now_ms` 参数**——本版本不做 HTTP 换票，也不使用时间戳。
- ADB 命令仅：`shell id`、`root`、`wait-for-device`（既有 `_ensure_root`）、`pull`、拉取失败后的 `shell ls`。
  不启动/停止应用、不点击、不写设备；每个候选密文只进入 `tempfile.TemporaryDirectory(prefix='pcr_maa_xiaomi_token_')`
  下的临时副本，离开作用域无条件删除（含异常、停止、超时路径）。
- 原因码：

  | 原因码 | 触发条件 |
  | --- | --- |
  | `device_token_adb_missing` | 未注入 `runner` 且 `adb_path_supported(adb_path)` 为假 |
  | `device_token_root_unavailable` | root 获取失败 |
  | `device_token_stopped` | 入口或任一阶段 `stopped()` 为真 |
  | `device_token_timeout` | 共享 `budget` 用尽或 ADB 超时 |
  | `device_token_database_missing` | `milink_1..7` 均不存在（无本地小米账号快照） |
  | `device_token_schema_unknown` | 存在快照但解密/填充/UTF-8/JSON/字段校验失败；package 非法；或存在损坏候选（即使另有有效候选也 fail-closed） |
  | `device_token_unreadable` | 快照存在但 pull 失败、或存在性探测无结论、或本地读取异常等 |
  | `device_token_ambiguous` | 同时存在多个有效快照（如 MI 与 QQ 各有一份），无法判断当前活动账号 |
  | `device_token_xiaomi_online_session_required` | 恰好一个有效本地快照，但 UO `channel_token`（在线 openSession）不可由本地得到；**不换票** |

### 6.2 调用方式

```python
from pcr_maa.device_token import xiaomi

result = xiaomi.read_xiaomi_token(adb_path, serial, 'com.bilibili.priconne.mi')
# 当前版本：成功读到本地快照时 result == 'device_token_xiaomi_online_session_required'（固定字符串）；
# 其它情况是上表的固定原因码；不会返回 DeviceToken，也不会联网。

account = xiaomi.read_xiaomi_account(adb_path, serial, 'com.bilibili.priconne.mi')
# 成功时 isinstance(account, xiaomi.XiaomiAccount)；仅用于诊断/后续在研，repr 不泄露内容。
# 用完可 account.clear()；不要把 service_token 当作游戏令牌。
```

- 包入口已导出 `read_xiaomi_account`、`read_xiaomi_token`、`XiaomiAccount` 及 `XIAOMI_ONLINE_SESSION_REQUIRED`；
  `channels.json` 的 `cn-xiaomi` 仍 `enabled:false`，`read_device_token('cn-xiaomi', ...)` 仍返回
  `device_token_channel_unsupported`（不会触达 ADB）。
- 本模块目前只读本地快照、不联网；尚未接入统一派发或登录成功路径。若要真正启用，需补齐并实机验证在线
  `openSession` 与 UO 换票，再更新 `channels.json`、读取器分发与 GUI 文案。

## 7. 离线测试

- 文件：[`tests/test_device_token_xiaomi.py`](../tests/test_device_token_xiaomi.py)。全部为合成夹具 + 假 ADB，
  不访问真实设备/网络，不含真实凭据。
- 运行命令与结果（2026-12-20，`.venv\Scripts\python.exe -m pytest`）：

  ```text
  python -m pytest tests/test_device_token_xiaomi.py -q
  45 passed

  python -m pytest tests/test_device_token.py tests/test_device_token_mumu.py \
      tests/test_device_token_oppo.py tests/test_device_token_tencent.py -q
  148 passed
  ```

- 覆盖点：
  - 静态常量：key、`AccountType` ordinal、文件路径模板、候选 ordinal、新原因码；
  - 合成夹具 `milink_4` 加密（AES-128-ECB/PKCS5，固定密文 SHA-256 摘要锁定 key/mode/padding）与全字段解码；
  - 七种候选 ordinal 的选择；无文件 → `DATABASE_MISSING`；多份有效 → `AMBIGUOUS`；损坏候选优先 fail-closed；
  - 空/截断/非 16 倍数/非字节/超长密文、错误 key、非 JSON、数组/字符串/空对象、缺键、类型错误（bool/str/None）、
    `uuid<=0`、空 `serviceToken`、带空格/换行 token、过长 nickname/token 等 → `SCHEMA_UNKNOWN`；
  - `read_xiaomi_token` 对有效快照返回固定 `ONLINE_SESSION_REQUIRED` 而非 `DeviceToken`，且不联网、无 HTTP seam；
  - 只读性：仅 `root`/`wait-for-device`/`pull`/`shell id`/`shell ls`，无 `am`/`force-stop`/`input`/`rm` 等；
    临时文件与目录在返回后不存在；
  - root 失败 → `ROOT_UNAVAILABLE` 且不 pull；缺失 adb 路径 → `ADB_MISSING`；非法 package → `SCHEMA_UNKNOWN`；
    入口 `stopped` → `STOPPED` 且不调用 ADB；pull 后停止 → `STOPPED`；慢命令/预算耗尽/runner 超时 → `TIMEOUT`；
  - 未接线检查：`'cn-xiaomi' not in READER_SERVERS`，`read_device_token('cn-xiaomi', ...) == CHANNEL_UNSUPPORTED`。
- 这些测试只验证静态算法/表单之外的本读取器行为；**不代表**真实小米账号、MiLink 文件、UO 服务端或游戏协议登录通过。

## 8. 模拟器只读事实（2026-12-20）

- `adb connect 127.0.0.1:16384` → already connected；`adb -s 127.0.0.1:16384 shell id` → `uid=0(root)`。
- `ls -la /data/data/com.bilibili.priconne.mi/`：仅有 `cache`、`code_cache` 两个目录。
- `/data/data/com.bilibili.priconne.mi/files`、`shared_prefs`、`databases` 均 **No such file or directory**。
- `pidof com.bilibili.priconne.mi` 为空（进程未运行）；`pm path` 返回已安装的 base.apk；
  `dumpsys package` 显示 `versionName=11.7.2`、`versionCode=354`。
- 即：**当前模拟器没有任何登录态**（没有 `files/milink_*` 样本）。本次未启动游戏、未登录、未写模拟器数据、未向真实 UO
  或小米服务器发请求；没有实机验证任何真实登录后的成功/在线会话路径。仅对 `127.0.0.1:16384` 做了无登录态的只读负向冒烟：
  `read_xiaomi_account` 与 `read_xiaomi_token` 均返回 `device_token_database_missing`，调用前后应用数据目录不变。

## 9. 未验证边界与后续工作

1. **没有真实 `milink_<ordinal>` 文件**：格式/加密/字段来自字节码，尚未在真实登录后的设备上解密核对；
   实际登录会写到哪个 ordinal（MI/WX/QQ/…）、是否同时存在多份，均未知。
2. **未实机换票**：没有向 `bind.session` 发出过请求，未验证表单字段（尤其 `bd_info` 的有无、`oaid`/设备字段来源）、
   签名字符串大小写/编码与服务端接受度；读取器当前根本没有换票实现。
3. **在线 openSession 未实现**：`ReqLoginAppAccount`/MiLink 协议需要 `serviceToken` 等向小米服务器换取 `session`；
   本次未逆向其请求签名/加密，也未调用。没有这一步就拿不到 `MiAccountInfo.sessionId`，故 `read_xiaomi_token`
   对有效本地快照固定返回 `device_token_xiaomi_online_session_required`。
4. **服务模式（小米游戏中心服务）路径未覆盖**：若设备装有小米游戏中心/`MiGameService` 以 `AccountStatus.SERVICE`
   返回 `LoginResult.getAccount()`，账号可能由系统服务管理；本次只围绕本地 MiLink 快照做静态分析。
5. **字段语义的小心边界**：`uuid` 在 SDK 里以 `optInt` 读入再扩为 long（超大值可能截断）；`retCode` 语义未强制校验；
   `securityKey`/`passToken` 仅读取校验，未用于任何流程；`loginStatus` 等 flags 不被 SDK 解析器读取，读取器忽略。
6. **候选扫描策略是保守的**：任一存在的 `milink_N` 解密/校验失败即 `SCHEMA_UNKNOWN`；多份有效即 `AMBIGUOUS`；
   真实设备若保留旧账号文件可能落入这两种情况，需要实机样本后调整。
7. **建议的下一步（需用户授权实机操作）**：在模拟器里正常登录一次小米渠道后只读抓取 `files/` 下实际出现的文件，
   核对解密结果与 `uuid`/`serviceToken`；若要做自动换票，需要进一步静态/动态研究小米 `ReqLoginAppAccount` 在线换
   `openSession` 的协议与签名，然后才可在 `xiaomi.py` 中实现 UO 表单（含 `post` seam、签名与响应校验）并实机验证。
   在此之前 `cn-xiaomi` 不应启用。

## 10. 相关文档

- [DEVICE_TOKEN.md](DEVICE_TOKEN.md)：设备令牌总览。
- [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)：渠道服公共策略、配置与未启用渠道。
- [DEVICE_TOKEN_MUMU.md](DEVICE_TOKEN_MUMU.md)：同为“本地 SDK 登录态 → UO bind.session”的静态实现参考。
- [DEVICE_TOKEN_OPPO.md](DEVICE_TOKEN_OPPO.md)：已实机换票的本地 SDK 账号参考。
- [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md)：已实机验证的应用宝 UO 换票参考。
