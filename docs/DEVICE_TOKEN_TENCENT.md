# 应用宝渠道服设备令牌（YSDK 登录态 + UO 换票）

> 状态（2026-12-19）：应用宝渠道服（`cn-tencent`）的读取器与登录策略已实现，只允许“从模拟器读取令牌（需 root）”。
> 2026-12-16 实机通过换票与设备令牌协议登录验证：微信账号及完成教程前置后的 QQ 测试账号均登录到索引，均未跑整局。
> 本文从 [DEVICE_TOKEN.md](DEVICE_TOKEN.md) 拆出；公共渠道策略见 [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)，
> OPPO 渠道见 [DEVICE_TOKEN_OPPO.md](DEVICE_TOKEN_OPPO.md)，B 服见 [DEVICE_TOKEN.md](DEVICE_TOKEN.md)。
> 本文不包含任何真实的 `uid`、`access_key`、Cookie、会话或截图。

## 客户端与登录栈

- 包名：`com.tencent.tmgp.bilibili.priconne`
- 版本：11.7.2 / versionCode 354
- 登录栈：腾讯 YSDK（微信或 QQ）+ B 站 UO SDK。不走 B 服 `users.db`；最终游戏渠道凭据是 UO `bind.session`
  返回的 `user_id` / `session_id`，不在本地落盘。

## 本地登录态读取

`src/pcr_maa/device_token/tencent.py` 的 `read_tencent_token` 在 root ADB 下只读拉取到私有临时副本并立即清理：

| 文件 | 只读取的用途 |
| --- | --- |
| `app_webview/Default/Cookies` | 仅 `.qq.com` / `qq.com` 的 `access_token`（恰好一行非空 ASCII）；不读 `.bilibili.com`、不读 `SESSDATA` 等其它 Cookie |
| `databases/WXUser`（表 `wx_user_info`） | `open_id`、`access_token_expire`、`nickname`、`is_active`；不读取落盘加密的 token 列 |
| `databases/QQUser`（表 `qq_user_info`） | 同上；文件缺失按空处理 |
| `shared_prefs/device_data.xml` | `bd_info_cache` 中的 `udid`、`bd_id`、`old_buvid`、`cur_buvid`、`oaid` 与原始 JSON（仅随固定 UO 登录请求发送，不写日志） |

- 合并微信、QQ 两张账户表，要求**恰好一个** `is_active=1` 行；无 active 为
  `device_token_database_missing`，多个为 `device_token_ambiguous`。任一账户库缺失按空处理；缺失必读文件
  （Cookie、`device_data.xml`）为 `device_token_database_missing`，读取/结构异常为其他固定原因码。
- 有效期取所选行的 `access_token_expire`（秒转毫秒），预留 60 秒；已过期返回 `device_token_expired`，不发送换票请求。
- 微信与 QQ 共用同一 `bind.session` 接口，只有 `tencent_type`（`weixin` / `qq`）、账户来源和 token 不同。
- 实测与反汇编（2026-12-16）：微信路径 YSDK token 114 字符；QQ 路径 32 字符且 `openkey != access_token`。
  真实 `access_token` 在同客户端 `.qq.com` 的 Cookie 中，数据库 `WXUser.access_token` / `QQUser.access_token`
  是加密值不能用。手机号登录未实现，`PhoneUser` 不读取。

## UO 换票请求

使用 APK manifest/resources 校准的固定应用身份（`app_id=4058`、`cp_id=1`、`channel_id=48`、`sdk_version=3.5.6`、
`channel_sdk_version=1.9.0` 等；客户端 UO `appkey` 见 `tencent.py` 常量），按 UO 规则对非空表单值按键名排序
直接拼接后加公开客户端 appkey 做 MD5 小写 hex 签名，向固定 HTTPS 端点
`https://l1-uosdk-api.biligame.net/api/client/bind.session` 发一次带签名的表单 POST。`tencent_type` 为
`weixin` 或 `qq`。成功后取顶层 `user_id` 作 `DeviceToken.uid`、`session_id` 作 `access_key`，
`expires` 保留所选 YSDK token 到期时间。UO 返回的 `session_id` 不是可直接复用的密码缓存；不写
`SdkSessionStore` / DPAPI 缓存。

## 实机结果

- MuMu 12 / Android 12，2026-12-16：微信登录时 `read_tencent_token` 约 0.8 秒返回 `DeviceToken`
  （uid 22 位、key 32 位），强制关闭应用宝后 `LabyrinthClient(..., server='cn-tencent', sdk_token=...)`
  约 1.5 秒通过 `ToolSdkLoginRequest`、`CheckGameStartRequest` 并登录到索引。切换到 QQ 后 provider 自动选中
  `QQUser` active 行并换票成功（uid 22 位、key 32 位、有效期约 60 天），网关接受 SDK 登录与开始校验；该测试账号
  教程未完成，停在 `tutorial_incomplete`，未继续到索引。两者均未跑整局。验证后已重新拉起游戏到 `MainActivity`、
  `adb unroot`、删除全部临时副本。
- 2026-12-16 深夜复核（提交 `6262547`，同一 MuMu 12 实例）：应用宝 `read_device_token` 约 0.6 秒完成换票，
  强制关闭应用宝后的设备令牌登录约 0.8 秒通过 `ToolSdkLoginRequest`、`CheckGameStartRequest`；随后 QQ 账号
  完成教程后于提交 `f21ebf9` 复测约 1.44 秒登录到索引，`viewer_id` 与目标一致并返回 `LoadIndexResponse`。
  同批 B 服设备令牌登录约 3.3 秒成功。两账号均未改配置、未跑整局；验证后已 `adb unroot` 并重新拉起应用宝到
  `MainActivity`，临时目录无残留；日志与命令不含真实 uid/key。

## 边界与限制

- 仅支持应用宝客户端的微信、QQ 登录；手机号登录未实现。
- `access_token` 有效期由 YSDK 维护（微信实测约 2 小时、QQ 约 60 天，以实际读取为准）；过期或换票被拒时需在游戏里
  重新登录，不静默回退密码、不猜不重试。
- 只在 MuMu 12 / Android 12、客户端 11.7.2/354 上实机验证；非 MuMu 模拟器、令牌过期/服务端立即吊销、多账号
  并发切换等场景未实机验收；未跑整局。
- `cn-tencent` 在 `closes_client_before_login` 中：协议登录前由 `before_game_login` 强制证明 `am force-stop`
  应用宝客户端；设备模式不触发 `channel_credentials_invalid` 的账密校验。
- 不读 B 站网页 Cookie / `SESSDATA`，只读换票所必需的 `.qq.com` `access_token`；其他字段按上表最小读取。

## 实现与测试

- 读取器：[tencent.py](../src/pcr_maa/device_token/tencent.py)（`read_tencent_token`）。
- 离线测试：[test_device_token_tencent.py](../tests/test_device_token_tencent.py)（假 adb + 合成 SQLite/XML +
  假 HTTP：签名、只读命令、临时副本清理、root、缺文件、过期、schema、歧义、HTTP/业务错误、停止/超时、不泄露值；
  含 QQ active 选择、QQ 过期、双平台 active 歧义、单账户库缺失回退、全 inactive 等）。
- 协议/Owner 测试：[test_device_login.py](../tests/test_device_login.py)。
- 本文是应用宝的独立调研/策略文档，取代原先只写在 `DEVICE_TOKEN.md` 4.2 节与历史记录中的内容。
