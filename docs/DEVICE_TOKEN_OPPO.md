# OPPO 渠道服设备令牌（GCSDK ticket + UO 换票）

> 状态（2026-12-19）：**已实现读取器并接入登录策略**。`src/pcr_maa/device_token/oppo.py` 提供
> `read_oppo_token`，`channels.json` 中 `cn-oppo` 已启用且只允许设备令牌；`read_device_token('cn-oppo', ...)`
> 在模拟器上实测通过 UO `bind.session` 换票。**尚未用返回的 `user_id`/`session_id` 跑游戏协议登录到索引或整局验收。**
> 本文不包含任何真实的 ticket、tokenKey、uid、ssoid、session_id 值。
>
> 本文原为 `OPPO_TOKEN_INVESTIGATION.md`，接入实现后改名为 `DEVICE_TOKEN_OPPO.md`。渠道服公共策略见
> [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)，应用宝见 [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md)，
> B 服见 [DEVICE_TOKEN.md](DEVICE_TOKEN.md)。

## 客户端与登录栈

- 包名：`com.bilibili.priconne.nearme.gamecenter`
- 版本：11.7.2 / versionCode 354；入口 `com.bilibili.priconne.bili.SplashActivity`
- 环境：MuMu 12 / Android 12，OPPO 客户端与 `com.heytap.htms`（HeyTap 游戏服务 2.1.28）配合工作。

OPPO 的登录栈是 **HeyTap GCSDK**（`GameCenterSDK`）+ B 站 UO SDK。渠道登录需要两步：

1. 从游戏包的 GCSDK 账号文件解出 **`ticket`**、**`recentAltId`**、`username`；
2. 用这些值加游戏设备指纹、UO 配置和签名调用一次 `bind.session`，换回渠道 `user_id`（22 位数字）与
   `session_id`（32 字符），它们才是游戏协议登录使用的 `uid` / `access_key`。

| 层 | 是否落盘 | 位置/获取 |
| --- | --- | --- |
| OPPO GCSDK 的 `ticket`、`recentAltId`、`username` | 是；本地 AES 加密保存 | 游戏 `app_plugins/.Og.meta.crypt`，读取器解密得到；不需要联网 |
| UO 的 `user_id` + `session_id`（游戏 `uid`/`access_key`） | 未发现落盘；UO 配置只有 UID/account 字段 | 每次用本地 `ticket` 调一次 `bind.session` 动态换取，不长期缓存 |

## 读取步骤一：解密 GCSDK 账号文件

目标：`/data/data/<包名>/app_plugins/.Og.meta.crypt`（需 root）。
`/data/data/com.heytap.htms/app_com.heytap.htms_plugins/.Og.meta.crypt` 有同内容副本，但读取器只读前者。

格式来自 `com.nearme.gamecenter.sdk.framework.d.a`、`...d.a$a`、`...d.a$b` 与
`com.nearme.gamecenter.sdk.base.utils.c` 的反汇编：

- Java `ObjectInputStream` 序列化的 `HashMap<String,String>`；
- 每个 entry 的 value 是 **AES-CBC / NoPadding** 密文，Base64（NO_WRAP）；
- 密钥和 IV 都是 16 字节 ASCII `rt16j45t/WEtA/6T`（`CryptUtil.a` 静态字段）；
- 明文是 JSON，加密前按 block 补零；解密后与 Java `String.trim()` 一样去掉首尾 ≤0x20 的字节。

`oppo.py` 自带的 `_Wire` 只接受这个精确的 `HashMap<String,String>` 结构：校验流头、类名、serialVersionUID、
两个字段（`F loadFactor` / `I threshold`）、块数据内的 capacity/size 以及尾部 `TC_ENDBLOCKDATA`；
不支持的序列化形式（例如 `TC_REFERENCE`）直接返回 `device_token_schema_unknown`，不猜测。
每条 entry 解密后必须是 JSON 对象，并有布尔 `lastLoginUser`；**恰好一条** `lastLoginUser=true` 才被选中：
没有为 `device_token_database_missing`，多条为 `device_token_ambiguous`。其余字段只取：

| 字段 | 校验 | 用途 |
| --- | --- | --- |
| `ticket` | 1..4096 字符，ASCII 可打印字符 | UO `channel_token` |
| `recentAltId` | 1..128 字符，ASCII 可打印字符 | UO `channel_user_id` 和 `oppo_ssoid`；实际为 19 位 `g...`，不是 9 位数字的 `uid` |
| `username` | 字符串，≤512 字符，不含 CR/LF/NUL；可空 | 非空时作为 UO `channel_username` |

`tokenKey`（364 字符）在 `.Og.meta.crypt` 里与 `secondaryToken` 相同，但它是 GCSDK 自己的 token 缓存键，
**不是** UO `channel_token`；`uid`（9 位数字）也不是 UO 的 `oppo_ssoid`。用它们代替 `ticket` / `recentAltId`
会被 UO 以 `code=-400` 拒绝。

另：`com.heytap.htms` 的 `cipher_open_usercenter.db` 是 SQLCipher 4.4.3 库（WAL），`database_cipher_key`
存在 `acopen_no_cipher_data.db` 且经 Android Keystore 别名 `AcOpenAccount` 保护。本次调查时解开它做了
字段交叉核对，但**读取器不需要也不读取它**，因此运行时不依赖 SQLCipher 或 Android Keystore。

## 读取步骤二：其他本地输入

- `shared_prefs/device_data.xml` 的 `bd_info_cache` JSON：`udid`、`bd_id`、`old_buvid`、`cur_buvid`，
  以及可选的 `oaid`；`bd_info` 使用原始 JSON 串。
- `shared_prefs/com.nearme.gamecenter.open.xml` 的 `SP_KEY_ANTI_AGE`（`<int>` 或 `<string>`）：
  作为 UO `age`；本次实测为 31。字段缺失或空值按 `age=0`，非 0..150 的非法数字返回
  `device_token_schema_unknown`。

## 换票请求

端点：`https://l1-uosdk-api.biligame.net/api/client/bind.session`，表单 POST。

| 参数 | 值/来源 |
| --- | --- |
| `app_id` | `4058`（`BILIGAME_APPID` / `string/appid`） |
| `cp_id` | `1`（`BILIGAME_CPID` / `string/cpid`） |
| `channel_id` | `17`（`BILIGAME_CHANNELID` / `string/channelid`） |
| `sdk_version` | `3.5.6` |
| `channel_sdk_version` | `2.0.0.1`（`BILIGAME_CHANNEL_SDK_VERSION` / `string/channel_sdk_version`） |
| `channel_sdk_type` | `0`（该 OPPO 客户端 UO `Constants.CHANNEL_SDK_TYPE`） |
| `channel_user_id` | `recentAltId` |
| `channel_token` | `ticket` |
| `oppo_ssoid` | 同 `recentAltId` |
| `channel_username` | `username`（非空时加入） |
| `age` | 上述 `SP_KEY_ANTI_AGE` |
| `auth_stats` | `0` |
| `timestamp` | 当前毫秒时间戳（由 `now_ms` 注入，测试可冻结） |
| `udid`、`bd_id`、`oldBuvid`、`curBuvid`、`bd_info`、可选 `oaid` | 来自 `device_data.xml` |
| `sign` | 对全部非空、键名非 `item_name/item_desc/feign_sign/token/sign/appkey` 的表单值按键名排序拼接，再拼 `9d3d0ccf7f1c4ec99e27b81cbf75a863`（`BILIGAME_APPKEY`/`string/appkey`），MD5 小写 hex |

请求头：`User-Agent: Mozilla/5.0 UO-SDK-Client`、随机 `X-Game-Trace-Id`、`X-Game-Request-Id`。
响应要求 HTTP 200、JSON、`code=0`；`user_id` 为 1..32 位纯数字（实测 22 位），`session_id` 为非空
ASCII 1..4096 字符（实测 32 字符）。其他响应对应固定原因码，不重试、不猜。

对应的游戏代码链路（反汇编证据）：`OppoGameSdkImp.login` → `GameCenterSDK.doGetTokenAndSsoid`
（requestCode 7012）→ `GetTokenAndSSOIDProcess.c()` 用 `getGameLoginInfo().getTicket()` 作为 `token`、
`getAltInfo().getAltid()`（为空时用 uid）作为 `ssoid` → `OppoGameSdkImp` 构造 `UserParam("", ssoid, token, username)`
并设 `oppo_ssoid=ssoid` → `BSGameSdkProxyApi.getLoginParams` 生成上述表单 → `BSGameSdkProxyApi$8.doRequest` 发送。

## 实现与接入

- `src/pcr_maa/device_token/oppo.py`：`read_oppo_token(adb_path, serial, package, ...)`；只读拉取三个文件到
  `TemporaryDirectory`，在内存中解密/解析，随后调用一次 UO `bind.session`；返回 `DeviceToken`。
  `DeviceToken.expires` 固定为 `0`：`ticket` 没有可读的本地过期字段，不伪造时间；`0` 表示未知，当前协议层
  不拿它做过期判断，换票被拒会返回 `device_token_exchange_failed` 并提示重新登录。
- `src/pcr_maa/device_token/channels.json`：`cn-oppo` 已启用，`modes=["device_token"]`；`READER_SERVERS`
  现在为 `cn-bilibili`、`cn-tencent`、`cn-oppo`。安装之后的渠道顺序为 B 服、应用宝、OPPO，其余六个置灰禁用。
- `src/pcr_maa/device_token/__init__.py`：`read_device_token` 对 `cn-oppo` 分发到 `read_oppo_token`。
- `src/pcr_maa/labyrinth/owned_runtime.py`：OPPO 成功日志说明来源是 ticket 换票，仍不打印 token 值。
  `protocol.py` 通过通用 `DeviceToken` 路径接受 OPPO；`get_server('cn-oppo')` 的包名/网关/资源键已存在。
  **`closes_client_before_login` 目前仍为原有三渠道，不含 OPPO**：是否需要像应用宝一样在协议登录前强制
  `am force-stop` 尚未实机确认，接入整局验收时需要验证。
- GUI：`PcrLabyrinthSettings.LoginHint` 增加 OPPO 提示；`PcrLabyrinthOwner` 的原因文案改为覆盖应用宝/OPPO；
  `PcrAccountChannelCatalog` 由同一份 `channels.json` 自动渲染启用项与置灰项。
- 测试：`tests/test_device_token_oppo.py` 用合成的 Java 序列化 HashMap + AES 密文覆盖正常读取、字段/签名、
  只读 ADB 命令、root 失败、缺文件、多账号/歧义、坏密文/缺字段、设备信息/age 异常、换票失败、停止/超时、
  不泄露值与临时副本清理；`tests/test_device_login.py` 增加 OPPO 的 owner 前置停止/选路与协议构造用例。
- `docs/gui-source-files.json` 已登记 `oppo.py`，GUI 源码伴随清单测试通过。

## 原因码与安全边界

- 新增读取器复用公共固定原因码：没有本地账号/文件缺失 `device_token_database_missing`；多账号 `device_token_ambiguous`；
  密文/结构/字段异常 `device_token_schema_unknown`；换票网络、HTTP、业务码、响应结构或签名失败
  `device_token_exchange_failed`；ADB 缺失、root、超时、停止、不可读沿用既有原因码。失败不落盘、不打印敏感值。
- 只读：不写设备文件、不启动/停止游戏、不发送输入；只拉取 `app_plugins/.Og.meta.crypt`、
  `shared_prefs/device_data.xml`、`shared_prefs/com.nearme.gamecenter.open.xml` 到进程私有临时目录，解析后
  随目录清理。`.Og.meta.crypt` 含账号 ticket，属于高敏感文件；其明文 JSON、ticket、`recentAltId` 等不进入日志、
  异常、原因码或测试输出。
- 不读 B 站网页 Cookie/SESSDATA，不读 SQLCipher 用户中心库，不读账号手机号/邮箱/头像；只取换票必需的字段。

## 实测记录与边界

- 2026-12-19 在 MuMu 12 / Android 12、OPPO 客户端 11.7.2/354 上：直接 `read_oppo_token` 成功返回
  `uid` 22 位纯数字、`access_key` 32 字符、`expires=0`；UO 响应 `code=0`。测试只打印长度/格式，不输出真实值；
  验证后已 `adb unroot`、删除临时副本和临时脚本。
- 仅测试一个已登录账号；多账号选择逻辑（唯一 `lastLoginUser`）是离线测试覆盖，未做多账号实机。
- `ticket` 过期或被服务端拒绝时需要重新在游戏里登录刷新；不长期缓存本次 UO `session_id`。
- 尚未做：返回的 `user_id`/`session_id` 走 `LabyrinthClient(server='cn-oppo', sdk_token=...)` 协议登录到索引并核对
  玩家 ID、登录前关闭游戏的策略确认、整局验收。其它模拟器/客户端版本未测。

## 相关文件

- [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)：渠道服公共策略、JSON 配置、未适配渠道、GUI/原因码/安全边界。
- [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md)：应用宝 YSDK → UO 换票的渠道专文。
- [DEVICE_TOKEN.md](DEVICE_TOKEN.md)：国服 B 服设备令牌（`users.db`）。
- [tencent.py](../src/pcr_maa/device_token/tencent.py)：应用宝 YSDK → UO 换票的参考实现。
- [oppo.py](../src/pcr_maa/device_token/oppo.py)、[test_device_token_oppo.py](../tests/test_device_token_oppo.py)。
