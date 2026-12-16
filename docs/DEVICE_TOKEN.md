# 设备令牌与账号登录方式（独立模块）

> 状态（2026-12-16 深夜复核）：设备令牌读取已抽离为顶层独立包 `pcr_maa.device_token`，不再属于 `pcr_maa.labyrinth`。国服 Bilibili 已通过实机 root 设备令牌协议登录到索引（核对玩家 ID，未跑整局）；应用宝渠道服已通过实机换票与设备令牌登录验证（微信账号及完成教程前置后的 QQ 测试账号均登录到索引，均未跑整局）。小米、华为、vivo、OPPO、九游、4399、MuMu 的读取器尚未适配，在 GUI 渠道下拉中置灰禁用并显示提示。
>
> 本文原名为 `LABYRINTH_DEVICE_TOKEN.md`，现按“独立账户/设备令牌模块 → 黎明界等消费方重新接入”的结构重写。历史实施流水与旧测试回执保留在 [LABYRINTH_INTEGRATION.md](LABYRINTH_INTEGRATION.md) 对应日期的记录中；本文描述当前有效设计与边界。
>
> 本文不包含任何真实 `uid`、`access_key`、Cookie、会话或截图。

## 1. 架构定位

设备令牌读取和渠道登录方式属于账号/设备能力，不是黎明界业务规则。当前分层为：

```text
src/pcr_maa/device_token/          独立账户/设备令牌模块（唯一读取与渠道策略实现）
        │  读取器、DeviceToken、固定原因码、channels.json 策略
        ▼
src/pcr_maa/labyrinth/             黎明界协议与 Owner（消费方）
        │  parse_request / LabyrinthClient(sdk_token=...) / _prepare_device_token
        ▼
gui/MFAAvalonia/MFAAvalonia/Pcr/   GUI 账号与登录方式界面（消费方）
           PcrLabyrinthSettings / PcrLabyrinthOwner / PcrAccountChannelCatalog
```

- `pcr_maa.labyrinth.protocol` 与 `owned_runtime` 只通过公开入口调用设备令牌模块，自己不读取设备文件、不猜渠道规则。
- 单独的测试 [test_device_login.py](../tests/test_device_login.py)、[test_device_token.py](../tests/test_device_token.py)、[test_device_token_tencent.py](../tests/test_device_token_tencent.py) 验证账号/设备令牌模块及其消费契约，不挂在 `test_labyrinth_*` 命名下。
- GUI 的仓库目录与既有类名仍以 `Pcr` / `PcrLabyrinth*` 开头，因为它们是黎明界设置界面的一部分；调度、排序、禁用样式和登录方式选项由共享 JSON 驱动。

## 2. 模块结构

| 文件 | 职责 |
| --- | --- |
| `src/pcr_maa/device_token/__init__.py` | 公共导出与 `read_device_token(server_id, adb_path, serial, package, stopped=...)` 统一分发入口 |
| `src/pcr_maa/device_token/common.py` | `DeviceToken`、固定原因码集合，以及限时 ADB 探针、root 获取等公共原语 |
| `src/pcr_maa/device_token/bilibili.py` | B 服 `users.db` 读取器 `read_sdk_token` |
| `src/pcr_maa/device_token/tencent.py` | 应用宝微信/QQ 登录态读取与 UO `bind.session` 换票读取器 `read_tencent_token` |
| `src/pcr_maa/device_token/channels.py` | 读取并校验 `channels.json`；导出 `MODES`、`CHANNELS`、`SUPPORTED_SERVERS`、`READER_SERVERS`、`allowed_modes()`、`supports_account_password()`、`supports_device_token()` |
| `src/pcr_maa/device_token/channels.json` | 渠道与登录方式唯一配置源，GUI 内嵌同一文件，Python 包数据也包含它 |

- `DeviceToken(uid, access_key, expires)` 的 `repr`/`str` 为 `<redacted>`，`clear()` 清空字段。
- 读取器失败只返回固定原因码，不携带异常文本、数据库内容或凭据。
- `SUPPORTED_SERVERS` 覆盖当前全部九个游戏渠道；`READER_SERVERS` 由配置中 `enabled: true` 的渠道派生，目前只有 `cn-bilibili` 与 `cn-tencent`。

## 3. 渠道与登录方式配置（JSON 驱动）

唯一配置源是 [src/pcr_maa/device_token/channels.json](../src/pcr_maa/device_token/channels.json)，不再在 GUI/Python 中各自硬编码。

```json
{
  "schema_version": 1,
  "modes": [
    { "id": "account_password", "label": "账号密码登录", "tip": "仅国服 Bilibili 支持账号密码登录；…" },
    { "id": "device_token", "label": "从模拟器读取令牌（需 root）", "tip": "设备令牌模式不会读取或发送已保存的账号密码；…" }
  ],
  "channels": [
    { "id": "cn-bilibili", "label": "国服 B 服", "enabled": true, "modes": ["account_password", "device_token"] },
    { "id": "cn-tencent", "label": "应用宝服", "enabled": true, "modes": ["device_token"] },
    { "id": "cn-xiaomi", "label": "小米服", "enabled": false, "modes": ["device_token"], "tip": "小米渠道服尚未适配从模拟器读取令牌，暂不可选择。" }
  ]
}
```

实际文件包含全部九个渠道。规则：

- **仅国服 B 服**支持 `account_password` 与 `device_token` 两种模式。
- **其他渠道**只允许 `device_token`；`cn-tencent` 是当前唯一已适配且启用的非 B 渠道。
- `enabled: false` 的七个渠道（小米、华为、vivo、OPPO、九游、4399、MuMu）必须带 `tip`；GUI 把它们排在已适配渠道之后、降低透明度置灰、禁用选择并显示提示。
- 读取顺序与启用状态变化由 `channels.py` / `PcrAccountChannelCatalog` 校验；配置缺字段、重复、未知 mode 等直接报错，不静默猜测。
- 旧的 `token_source` 配置值 `"password"` / `"device"` 继续兼容读取；GUI 模式 ID `account_password` / `device_token` 分别映射到它们。
- 后续补齐某渠道读取器时：实现并在 `read_device_token` 注册 provider，再在 JSON 中把该渠道 `enabled` 设为 `true`、配置其 `modes` 与 `tip`。GUI 下拉与登录方式会自动按配置渲染。

## 4. 令牌读取流程

### 4.1 B 服：`users.db`

目标：`/data/data/<package>/databases/users.db`，表 `users`。

1. 校验包名与 ADB 路径，不发现或连接未授权设备。
2. `adb shell id`；非 root 时 `adb root` → `wait-for-device` → 再次 `id` 确认。只在需要时提权；实测走 `adb root`，不依赖 `su`。
3. `adb pull` 到进程私有临时目录的只读副本；`sqlite3` 以 `file:...?mode=ro` 打开副本，先 `PRAGMA integrity_check`（失败重试一次）。
4. 只选取 `uid`、`access_key`、`expires`；多账号时额外读取 `login_time`，按最近且唯一的一行选择，并列/缺失/非法返回 `device_token_ambiguous`。
5. 要求 `uid` 为纯数字且 >0（读取器最多接受 20 位，协议层按渠道限制 B 服 1..19 位、渠道服 1..32 位），`access_key` 为非空 ASCII（1..4096），`expires` 为毫秒时间戳且晚于当前时间 +60 秒。
6. 临时目录必然清理，副本不离开私有临时目录。

实测证据（2026-12-08 首次只读探针，2026-12-15 复核）：MuMu 12 上 B 服 11.7.2 的 `users.db` 中 `users` 表为单行；`access_key` 为明文 35 字符，`expires` 约 +22 天，游戏的每次登录会刷新 `login_time`/`renewal_expires`，所以不能只看 `expires` 判断是否新登录；普通 shell 无权读取，`adb root` 后只读成功，检查后已 `adb unroot` 并删除临时副本。其余字段（`uname`、`face`、`pwd`、`info` 等）不读取。

B 服读取器已完成离线测试与 GUI 契约测试，并于 2026-12-16 深夜在 MuMu 12 上通过实机 root 设备令牌协议登录到索引（玩家 ID 核对一致）；**尚未仅凭设备令牌跑完整个黎明界对局**，实机验收项见 [LABYRINTH_INTEGRATION.md](LABYRINTH_INTEGRATION.md)。

### 4.2 应用宝渠道服：YSDK 登录态 + UO 换票

应用宝（`cn-tencent`，包名 `com.tencent.tmgp.bilibili.priconne`，实测 11.7.2 / versionCode 354）不走 B 服 `users.db`，其登录栈为腾讯 YSDK（微信或 QQ）+ B 站 UO SDK。

只读临时拉取并立即清理的来源：

| 文件 | 只读取的用途 |
| --- | --- |
| `app_webview/Default/Cookies` | 仅 `.qq.com` / `qq.com` 的 `access_token`（恰好一行非空 ASCII）；不读 `.bilibili.com`、不读 `SESSDATA` 等其它 Cookie |
| `databases/WXUser`（表 `wx_user_info`） | `open_id`、`access_token_expire`、`nickname`、`is_active`；不读取落盘加密的 token 列 |
| `databases/QQUser`（表 `qq_user_info`） | 同上；文件缺失按空处理 |
| `shared_prefs/device_data.xml` | `bd_info_cache` 中的 `udid`、`bd_id`、`old_buvid`、`cur_buvid`、`oaid` 与原始 JSON（仅随固定 UO 登录请求发送，不写日志） |

- 合并微信/QQ 账户表，要求**恰好一个** `is_active=1` 行；无 active 为 `device_token_database_missing`，多个为 `device_token_ambiguous`。
- 有效期取该行 `access_token_expire`（秒转毫秒），预留 60 秒；过期不发送换票请求。
- 使用 APK manifest/resources 校准的固定应用身份（`app_id=4058`、`cp_id=1`、`channel_id=48`、`sdk_version=3.5.6`、`channel_sdk_version=1.9.0` 等），按 UO 规则对非空表单值按键排序拼接后加公开客户端 appkey 做 MD5 签名，向固定 HTTPS 端点 `https://l1-uosdk-api.biligame.net/api/client/bind.session` 发一次请求。
- `tencent_type` 为 `weixin` 或 `qq`；成功响应 `code=0` 的顶层 `user_id` 作为 `DeviceToken.uid`、`session_id` 作为 `access_key`，`expires` 保留所选 YSDK token 到期时间。
- UO 返回的 `session_id` 不是可直接复用的密码缓存；不写 `SdkSessionStore`/DPAPI。

实测与反汇编证据（2026-12-16）：微信路径中 YSDK token 114 字符，QQ 路径 32 字符且 `openkey != access_token`，两者共用同一 `bind.session` 接口，仅 `tencent_type`、账户来源与 token 不同；真实 `access_token` 在同客户端 `.qq.com` 的 Cookie 中，数据库 `WXUser.access_token`/`QQUser.access_token` 是加密值不能用。手机号登录未实现，`PhoneUser` 不读取。

实机结果（MuMu 12 / Android 12，2026-12-16）：微信登录时 `read_tencent_token` 约 0.8 秒返回 `DeviceToken`（uid 22 位、key 32 位），强制关闭应用宝后 `LabyrinthClient(..., server='cn-tencent', sdk_token=...)` 约 1.5 秒通过 `ToolSdkLoginRequest`、`CheckGameStartRequest` 并登录到索引；切换到 QQ 后 provider 自动选中 `QQUser` active 行并成功换票（uid 22 位、key 32 位、有效期约 60 天），网关接受 SDK 登录与开始校验，但该测试账号教程未完成停在 `tutorial_incomplete`，未继续到索引。两者都未跑整局。验证后已重新拉起游戏到 `MainActivity`、`adb unroot`、删除全部临时副本。

2026-12-16 深夜复核（提交 `6262547`，同一 MuMu 12 实例，B 服与应用宝服包同时在装）：B 服 `read_device_token` 约 0.17 秒返回有效令牌，`LabyrinthClient(..., server='cn-bilibili', sdk_token=...)` 约 3.5 秒登录成功并返回 `LoadIndexResponse`，`viewer_id` 与账号保存的玩家 ID 一致，登录后令牌对象已清空；应用宝 `read_device_token` 约 0.6 秒完成换票，强制关闭应用宝后的设备令牌登录约 0.8 秒通过 `ToolSdkLoginRequest`、`CheckGameStartRequest`，当时 QQ 账号教程未完成，按既有规则停在 `tutorial_incomplete`。需求方推进教程后，于提交 `f21ebf9` 复测：应用宝读取与换票约 0.7 秒，强制关闭应用宝后设备令牌协议登录约 1.44 秒成功，`viewer_id` 与目标一致并返回 `LoadIndexResponse`；B 服同批协议登录约 3.3 秒成功。两账号均未改配置、未跑整局；验证后已 `adb unroot`（shell 身份恢复），并重新拉起应用宝到 `MainActivity`，两个读取器的临时目录均无残留。日志与命令不含真实 uid/key。

### 4.3 未适配渠道

`read_device_token` 对已配置但未适配的七个渠道不触达 ADB、不申请 root，直接返回新增固定原因码 `device_token_channel_unsupported`。GUI 已在渠道下拉中禁用这些渠道并提示，通常不会到达该原因码；后端仍保持 fail-closed 供旧请求/直接调用防御。

## 5. 黎明界如何重新接入

### 5.1 请求策略（`owned_runtime.parse_request`）

- `token_source="device"`：所有已配置渠道均只允许该模式；必须不带 `credentials`，否则 `invalid_configuration`。
- `token_source="password"`（缺省值）：只有配置 `modes` 包含 `account_password` 的渠道（当前仅 `cn-bilibili`）允许；非 B 渠道或未知值一律 `invalid_configuration`，传入凭据会被清空。
- 免协议识屏模式（`access_mode="screen"`）不登录账号，保持原有约束，不受上述协议登录方式影响。
- 非 B 渠道的 `account_id` 仍是必填游戏玩家 ID，用于登录后 `viewer_id` 校验。

### 5.2 协议客户端（`LabyrinthClient`）

- 新增 `sdk_token=None`；设备模式下要求 `DeviceToken`、账号密码为空且配置允许 `device_token`，校验 UID 长度（B 服 1..19，渠道服 1..32）与 key 长度。
- `login()` 在设备分支跳过 `_password_login` 与 `SdkSessionStore`，用 `device.uid/access_key` 进入既有 `SourceIniIndexRequest → 维护状态 → _login_game → viewer_id 校验`。
- `DEVICE-ID` 在设备模式为 `md5(uid)`，同账号稳定；不再用密码派生。
- `SdkSessionRejected` → `device_token_rejected`，不回退密码/不重试其它账号；`resume_protocol()` 使用内存中的 `_sdk_uid/_sdk_access_key`，设备会话被拒同样映射为 `device_token_rejected`。
- 成功、失败、`close()` 均清理内存中的 `DeviceToken`；`cn-tencent`/`cn-4399`/`cn-mumu` 等敏感渠道仍在 `before_game_login` 强制证明 `am force-stop`；`cn-tencent` 设备模式不触发 `channel_credentials_invalid` 的账密校验。
- 非 B 渠道不带 `sdk_token` 的账密构造直接拒绝为 `channel_credentials_invalid`。

### 5.3 Owner 接入（`OwnedRuntime._prepare_device_token`）

- 仅在 `access_mode=protocol` 且 `token_source=device` 时执行，位于创建 Maa 控制器与动画设置之前；顺序为 `token_probe → animation_probe → local_cache → connecting → authenticating`。
- 通过 `pcr_maa.device_token.read_device_token(server_id, adb_path, serial, package, stopped=self.stop)` 获取令牌，不直接分支具体 provider。
- 固定原因（含 `device_token_channel_unsupported`）→ `BatchStopped`，在连接、登录、动画和任何游戏输入之前停止；`device_token_stopped` 映射为通用 `stopped`。
- 成功日志只说明来源，不包含 `uid`、`access_key` 或数据库内容；`token_probe` 已列入 `Timings` 的 `business_phase` 标签，GUI 启动阶段等待上限 45 秒（读取器自身预算 30 秒）。
- 设备请求的 `request.username/password` 为空；`OwnedRequest.clear()` 与 Owner `finally` 清理内存令牌。异常只映射为 `device_token_unreadable`，不泄露异常文本。

## 6. GUI 账号/登录方式界面

- [PcrAccountChannels.cs](../gui/MFAAvalonia/MFAAvalonia/Pcr/PcrAccountChannels.cs) 从嵌入资源解析同一份 `channels.json`，构建 `PcrAccountChannelCatalog`、`PcrLoginMode`、`PcrLabyrinthServer`；`PcrLabyrinthSettings` 的渠道列表、登录方式列表、默认模式、禁用状态、透明度与 tooltip 均由配置生成。
- **排序**：已启用渠道（B 服、应用宝）始终排在下拉最前，未适配渠道保持配置顺序排在后面。
- **禁用样式**：启用项 `DisplayOpacity=1.0`，禁用项 `DisplayOpacity=0.42`；渠道下拉 `ItemContainerTheme` 将 `Opacity`、`IsEnabled`、`ToolTip.Tip` 绑定到容器并设置 `ToolTip.ShowOnDisabled=True`。真实 Avalonia 控件测试确认禁用项置灰不可选、tip 可读取。
- **登录方式下拉**：B 服渲染“账号密码登录”和“从模拟器读取令牌（需 root）”两项；应用宝只渲染设备令牌一项并禁用切换。tooltip 来自配置中对应 mode 的 `tip`。
- **账密保护**：
  - B 服在“账号密码登录”和“设备令牌”之间切换时**不清空**内存或 DPAPI 中的玩家 ID、账号、密码，只隐藏不使用；切回账密后原凭据仍在，`BuildStartRequest` 设备分支不发送 `credentials`。
  - 加载历史账号（包括已禁用渠道的旧渠道账密）不再清空或重写凭据；密文保持原样，内存仍可解密但界面隐藏且不发送，保存/重启后仍保留。此前版本已把密文覆盖为空的账号无法从代码恢复。
  - 只有显式切换服务器沿用清空旧服务器账号/密码/玩家 ID 的规则；若当前账号有已填写的玩家 ID、账号、密码或已保存凭据，渠道选择会先弹出 `SukiMessageBox` 确认，取消则完整保留原数据并还原下拉选择，确认后才执行切换。
- **root 预检**：[PcrLabyrinthRootCheck.cs](../gui/MFAAvalonia/MFAAvalonia/Pcr/PcrLabyrinthRootCheck.cs) 在切换 B 服设备模式或应用宝渠道后立即用当前 ADB 目标执行 `id → root → wait-for-device → id`，结果写回账号区状态文字，不弹模态；worker 启动时仍会重检。未适配渠道在 GUI 中不可选，不触发无效预检。`root_check_timeout`/`root_check_failed` 等预检结果只是界面提示，不替代 worker 固定原因码。
- **账号资料读取**（`PcrGuideSyncOwner`）只支持 B 服账号密码模式：B 服设备模式提示可切回账密后读取；应用宝等仅支持设备令牌的已启用渠道会收到“本渠道暂不支持读取账号资料”的明确提示，不会进入读取；未适配渠道在渠道下拉中已禁用，不能到达该流程。
- 账号数据/凭据仍按账号加密保存；GUI 测试与文档均不含真实凭据。[gui-source-files.json](gui-source-files.json) 已登记新增的 GUI 源码、`device_token` Python 文件与共享 JSON，`scripts/build_source_candidate.py` 的源码伴随白名单也已包含它们。

## 7. 固定原因码

| 原因码 | 触发条件 | 玩家提示要点 |
| --- | --- | --- |
| `device_token_adb_missing` | ADB 路径无效或不存在 | 检查设备绑定中的 ADB 路径 |
| `device_token_root_unavailable` | `adb root` 失败或仍非 root | 在模拟器设置里开启 root 后重试 |
| `device_token_timeout` | 30 秒总预算用尽 | 模拟器无响应，稍后重试 |
| `device_token_database_missing` | 设备上没有 `users.db`、`users` 表无账号行，或没有 active 的 YSDK 账户 | 先在游戏里登录一次后再开始 |
| `device_token_schema_unknown` | 表/列/类型/值格式与预期不符 | 客户端版本可能已变化，导出日志反馈；不猜测 |
| `device_token_unreadable` | 复制、打开、完整性校验或解析失败（重试一次后） | 重试或检查模拟器状态 |
| `device_token_expired` | `expires` 已过（含 60 秒余量） | 在游戏里重新登录一次后再开始 |
| `device_token_ambiguous` | 多行无法唯一确定（B 服 `login_time` 并列/缺失，应用宝多个 active 行/Cookie 不唯一） | 只保留当前登录账号或重新登录 |
| `device_token_exchange_failed` | 应用宝 UO `bind.session` 网络失败/非 200/非 JSON/`code != 0`/缺或非法 `user_id`/`session_id`/签名失败 | 确认网络正常并在游戏里重新登录；不猜不重试 |
| `device_token_rejected` | 游戏服拒绝设备 SDK 令牌（登录或恢复阶段） | 在游戏里重新登录；本次不改用密码 |
| `device_token_channel_unsupported` | 渠道未适配读取器（后端防旧请求/直接调用） | 当前渠道仅在 GUI 中禁用并提示暂不可选 |
| `device_token_stopped` | 读取期间玩家停止 | Owner 映射为通用 `stopped`，不提示 |
| `account_mismatch` | 登录后的 `viewer_id` 与填写的玩家 ID 不符 | 沿用既有账号校验提示 |

`ALL_REASONS` 包含上述设备令牌原因全集（不含通用的 `account_mismatch`/`stopped`）；Owner 把原因加入 `BatchStopped` 前会校验是否在白名单内，其他字符串统一归一为 `device_token_unreadable`。

## 8. 安全边界

- 只读：不写设备文件、不启动/停止游戏、不发送点击滑动输入；只把必要文件拉到进程私有临时目录，解析后立即删除。
- 令牌只在内存中存活到登录成功或停止/关闭；不写 DPAPI 令牌缓存、不进入日志/异常/原因码/导出物。应用宝 UO `session_id` 不做长期缓存。
- B 服不读 WebView Cookie、不读玩家昵称/头像等隐私字段；应用宝只读换票所必需的 `.qq.com access_token`，不读 B 站网页 Cookie，其他字段按表列最小读取。
- 不做 frida/内存扫描/进程注入；设备模式失败停止并提示，不静默回退账密；仅显式选择账密模式才走 `login1/login2`。
- 设备令牌依赖 root 且需要游戏至少登录过一次；有效期不可延长，客户端更新可能改变表结构或换票参数。
- 实机验证仅使用本机、本人已登录的模拟器账号与只读数据；仓库未提交真实 `uid`、`access_key`、Cookie、会话、截图或配置密文。

## 9. 验证与已知限制

- Python 专项（当前）：`test_device_login.py`、`test_device_token.py`、`test_device_token_tencent.py` 加关联协议/启动/清单套件共 **540 passed、17 subtests passed**；覆盖账密/设备请求组合、全渠道设备令牌路径、未适配渠道零 ADB 即停、读取器只读命令/临时副本清理/超时/停止/不泄露值、UO 字段与签名、QQ active 选择、GUI 源码/伴随清单。
- GUI（当前）：`MFAAvalonia.Desktop` Release 构建 **0 错误**；`PcrLabyrinthCredentials.Tests` **259 项通过**；`PcrLabyrinthAccounts.Tests` **75 项通过**；覆盖日志脱敏、root 预检、模式切换保留账密、历史渠道账密迁移保留、确认切换渠道取消保留数据、JSON 排序与禁用项透明度/tip。
- 实机范围（2026-12-16 深夜复核，提交 `f21ebf9`）：B 服设备令牌已通过实机协议登录到索引并核对玩家 ID；应用宝已验证换票，微信账号及完成教程前置后的 QQ 测试账号均通过设备令牌协议登录到索引并核对账号；两者均未跑整局。手机号登录、其它腾讯登录方式、非 MuMu 模拟器、令牌过期/服务端立即吊销/多模拟器场景均未实机验收。
- 未适配渠道：小米、华为、vivo、OPPO、九游、4399、MuMu 没有读取器实现与实机证据，当前明确不可选择/不可登录；本地读取器不会尝试从这些渠道猜 token。
- 历史限制：若某个开发版本在修复前已把某账号的 DPAPI 密文覆盖为空，该密文无法从代码恢复；只能从其它未覆盖的备份/旧副本找回，或重新填写。当前代码保证未被覆盖的历史账密在加载、保存、重启与登录方式切换中不再被清空。
