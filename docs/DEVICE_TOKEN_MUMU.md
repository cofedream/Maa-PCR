# MuMu 渠道服设备令牌（静态实现，未实机测试）

> **状态（2026-12-20）：未实机测试，尚未启用。**
>
> `src/pcr_maa/device_token/mumu.py` 已按 APK 静态反编译结果实现；输入、密钥派生、
> Java 序列化结构和 UO 字段均来自代码，而不是登录样本。当前没有 MuMu 渠道的真实
> `mumu_sdk.db`，也没有实际调用过 `bind.session` 或游戏协议登录。
> `channels.json` 中的 `cn-mumu` 仍为禁用，`read_device_token('cn-mumu', ...)` 仍返回
> `device_token_channel_unsupported`；不要把它当作已经支持的渠道。
>
> 本文不包含任何真实 `android_id`、账号 ID、`userToken`、`gameToken`、`user_id` 或
> `session_id`。

## 客户端与结论

- 样本：`com.bilibili.priconne.yofun.mumu` 11.7.2 / versionCode 354。
- 登录栈：MuMu SDK 3.2.42 + YOFUN bridge 2.0.0 + B 站 UO SDK（`channel_id=65`）。
- 结论：MuMu 的本地凭据不是 B 服明文 `users.db`，也不是 OPPO 的
  `app_plugins/.Og.meta.crypt`。它在 MuMu SDK 自己的 SQLite 数据库中，需先解密并
  反序列化，再与 OPPO/应用宝一样通过 UO `bind.session` 换取最终游戏会话。

## 本地数据

需要 root 只读访问：

```text
/data/data/com.bilibili.priconne.yofun.mumu/databases/mumu_sdk.db
/data/data/com.bilibili.priconne.yofun.mumu/shared_prefs/device_data.xml
```

必要时还会拉取同目录下的 `mumu_sdk.db-wal`、`mumu_sdk.db-shm`、`mumu_sdk.db-journal`。

### 账号表

`mumu_sdk.db` 的 `MUMU_SDK_1` 表由 MuMu SDK `c2` 创建：

```sql
create table MUMU_SDK_1(
  _id integer primary key autoincrement,
  sdk_flag INTEGER,
  sdk_key TEXT,
  sdk_info TEXT
)
```

- `sdk_flag=1` 表示 SDK 记录的当前优先登录账号；`sdk_flag=0` 是其它账号。
- `sdk_info` 列声明为 `TEXT`，但 SDK 实际写入的是 `byte[]`，读取时必须按 BLOB 处理。
- `sdk_key` 只是账号数字 UID 的哈希字符串，不是加密密钥。

### 解密与字段

`sdk_info` 是 **AES-CBC/PKCS5Padding** 密文，解密后是 Java 原生序列化的
`com.mumu.services.external.hex.t1` 对象，IV 为 16 个零字节。

AES key 的静态还原过程：

1. 取**目标应用可见**的 `ANDROID_ID`，计算 `md5("ANDROID_ID_4_LOGIN:" + android_id)`；
2. 将 32 位小写 hex 解码为 16 字节；
3. 以 `state=0x7f` 开始，逐字节做 `state = state ^ (byte * 60863847)`（只保留低 8 位），
   用 `state` 替换该字节，得到 16 字节 AES key。

**Android ID 必须从目标包自己的 `shared_prefs/device_data.xml` 的
`bd_info_cache.android_id` 读取。** Android 8+ 的该值按签名 key 隔离；当前模拟器上
它与 `adb shell settings` 看到的值不同，不能用后者代替。若该值无效，原 SDK 会走
`Build.SERIAL` 回退分支，本读取器暂不支持该回退，会返回 `device_token_schema_unknown`。

`t1` 的反编译字段（混淆名为实际序列化字段名）：

| 语义 | 字段 | 用途 |
| --- | --- | --- |
| MuMu 数字账号 UID | `a` | **不是** UO `channel_user_id` |
| MuMu 用户 token | `b` | SDK 自动续登用，**不是** UO `channel_token` |
| 昵称 | `c` | UO `channel_username` |
| 游戏 token | `d` | **UO `channel_token`** |
| platform token | `e` | 本流程未使用 |
| 游戏 UID | `f` | **UO `channel_user_id`** |
| 手机号 | `g` | 不读取 |
| 登录标记 | `h`(priorLogin)、`i`(login) | 校验活动账号 |
| 其它绑定标记 | `j..n` | 不读取 |
| matrix token | `o` | 本流程未使用 |

`mumu.py` 只接受固定类名、`serialVersionUID=2138614225190320778`、固定 15 个字段
（含类型和字段名）以及完整的序列化结束位置；该结构由反编译的 `t1` 重新编译后用
JDK 21 序列化核对。若客户端修改类结构，读取器返回 `device_token_schema_unknown`。

活动账号要求：`sdk_flag=1` 恰好一行、`priorLogin` 为真、`login` 为真、
MuMu `userToken`/`gameUid`/`gameToken` 非空；否则返回固定的缺账号、歧义或结构错误码。

## UO 换票

`shared_prefs/device_data.xml` 的 `bd_info_cache` 原始 JSON 用作 `bd_info`，另取
`bd_id`、`old_buvid`、`cur_buvid` 和可选 `oaid`。YOFUN 最终把
`gameUid`/`gameToken`/昵称分别放到 `channel_user_id`/`channel_token`/`channel_username`。

读取器使用 UO `bind.session`：

- 地址：`https://l1-uosdk-api.biligame.net/api/client/bind.session`；APK 的
  `Constants.httpList` 还包含 `https://uosdk.biligame.com`。
- `app_id=4058`、`cp_id=1`、`channel_id=65`、`channel_sdk_type=0`、
  `sdk_version=3.5.6`、`channel_sdk_version=1.9.0`。
- `channel_user_id = gameUid`，`channel_token = gameToken`，`channel_username = 昵称`。
- 此客户端把 `udid` 固定为空串；`oaid`、`auth_info_type`、`auth_info` 可为空串；
  `auth_stats=0`、`age=0`；`timestamp` 为当前毫秒时间戳。
- `sign = MD5(按键名排序后的全部非空有效值直接拼接 + BILIGAME_APPKEY)`，
  排除 `item_name`、`item_desc`、`feign_sign`、`token`、`sign`；UO appkey 为
  `9d3d0ccf7f1c4ec99e27b81cbf75a863`。这与应用宝/OPPO 的 UO 签名规则一致。
- 响应 `code=0` 的 `user_id` 作为游戏 `uid`、`session_id` 作为游戏
  `access_key`；二者才进入 `DeviceToken`。`t1` 没有可读过期时间，`expires` 记为 0。

`MainActivity` 登录成功后把 `user.userID` / `user.sessionid` 以 `uid` / `token`
发送给 Unity；已检查的 UO/Java 层没有把最终会话保存到本地，`User.save` 虽有定义但
未被调用。因此当前做法是每次按需读取本地 `gameUid/gameToken` 再换票。

## 脚本与测试

- 读取器：[`src/pcr_maa/device_token/mumu.py`](../src/pcr_maa/device_token/mumu.py)
  中的 `read_mumu_token`，由 `pcr_maa.device_token` 导出，但**未**注册到
  `read_device_token`，也没有启用 `cn-mumu`。
- 直接试跑方式：

  ```python
  from pcr_maa.device_token import DeviceToken, read_mumu_token

  result = read_mumu_token(adb_path, serial, 'com.bilibili.priconne.yofun.mumu')
  # 成功时 isinstance(result, DeviceToken)；失败时是固定原因码字符串。
  ```

  它只会 root、只读拉取上述文件并 POST 固定的 UO 换票地址；不会启动/关闭游戏或写入设备。
- 离线测试：[`tests/test_device_token_mumu.py`](../tests/test_device_token_mumu.py)，
  使用合成的 SQLite 密文、合成的 `t1` 序列化对象与假的 ADB/HTTP；**2026-12-20 本地
  47 passed**。其中 key 向量和序列化字节摘要用独立 Java 程序核对了静态算法/格式，
  但不代表真实 MuMu 账号或服务端验证通过。

## 尚未测试 / 失败风险

1. **没有真实 MuMu 登录样本**：未解出真实 `mumu_sdk.db`，未真实请求 UO，未走游戏协议登录到索引。
2. **`gameToken` 有效期/可复用性未知**：它可能在游戏重登/退出后失效或被服务端拒绝；失败时会返回
   `device_token_exchange_failed`，需要在游戏内重新登录刷新本地状态。代码里可见的 `login/to_game`
   刷新路径尚未在本读取器中实现或验证。
3. **SQLite 快照未实机验证**：读取器会尝试拉取 `-wal` / `-shm` / `-journal`，但没有真实 WAL 样本，
   不保证并发写入时快照严格一致。
4. **可选字段/服务端要求未验证**：`oaid` 为空、`bd_info` 原始 JSON、`udid` 空串等组合尚未实际被 UO 接受过。
5. **安装/版本差异**：只在给定的 MuMu 11.7.2/354 APK 上做了静态核对；其它客户端版本或共享库模式未验证。

验证通过前，这些限制都保留；`cn-mumu` 不应启用，后续实机成功后再讨论 GUI 和渠道策略接入。

## 相关文档

- [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)：渠道服公共策略、配置和未启用渠道。
- [DEVICE_TOKEN_OPPO.md](DEVICE_TOKEN_OPPO.md)：同为“本地 SDK 登录态 + UO 换票”的已实机换票参考。
- [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md)：同为 UO 换票的应用宝参考。
