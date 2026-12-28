# 渠道服设备令牌与登录策略（总览）

> 范围：本项目所有非 B 服渠道的令牌读取与登录策略。国服 B 服（`cn-bilibili`）的 `users.db` 读取与接入见
> [DEVICE_TOKEN.md](DEVICE_TOKEN.md)；各渠道的具体数据来源与换票字段见
> [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md)（应用宝）、[DEVICE_TOKEN_OPPO.md](DEVICE_TOKEN_OPPO.md)（OPPO）、
> [DEVICE_TOKEN_MUMU.md](DEVICE_TOKEN_MUMU.md)（MuMu，静态换票实现，未实机测试）、
> [DEVICE_TOKEN_XIAOMI.md](DEVICE_TOKEN_XIAOMI.md)（小米，本地快照可解但在线会话缺失，fail-closed）与
> [DEVICE_TOKEN_HUAWEI.md](DEVICE_TOKEN_HUAWEI.md)（华为，UO 会话不落盘；HMS 账号缓存加密但非 UO 令牌，fail-closed）。
> 本文从原 `DEVICE_TOKEN.md` 拆出，只描述渠道服；不包含任何真实 `uid`、`access_key`、Cookie、ticket、会话或截图。
>
> 状态（2026-12-20 更新）：应用宝已通过实机换票与设备令牌登录到索引（未跑整局）；OPPO 已通过实机换票（未做游戏协议登录/整局）。
> 小米、华为、MuMu 已按 APK 静态实现独立脚本，尚未启用，仍在 GUI 渠道下拉中置灰禁用并显示提示：
> 小米本地 MiLink 快照可解但没有在线 `openSession`；华为已在用户实机登录后只读复核，游戏自身落盘只有 UID、设置、设备标识与埋点，进一步查得 HMS Core 把自己的华为账号缓存加密落盘在自身 `files` 与系统账号库，但不是 UO 会话，脚本按证据 fail-closed；MuMu 的换票实现仍待实机校准。
> vivo、九游、4399 尚未适配。

## 1. 模块结构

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

| 文件 | 职责 |
| --- | --- |
| `src/pcr_maa/device_token/__init__.py` | 公共导出与 `read_device_token(server_id, adb_path, serial, package, stopped=...)` 统一分发入口 |
| `src/pcr_maa/device_token/common.py` | `DeviceToken`、固定原因码集合，以及限时 ADB 探针、root 获取等公共原语 |
| `src/pcr_maa/device_token/bilibili.py` | B 服 `users.db` 读取器 `read_sdk_token`（详见 [DEVICE_TOKEN.md](DEVICE_TOKEN.md)） |
| `src/pcr_maa/device_token/tencent.py` | 应用宝微信/QQ 登录态读取与 UO `bind.session` 换票 `read_tencent_token`（详见 [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md)） |
| `src/pcr_maa/device_token/oppo.py` | OPPO GCSDK 加密账号 ticket 读取与 UO `bind.session` 换票 `read_oppo_token`（详见 [DEVICE_TOKEN_OPPO.md](DEVICE_TOKEN_OPPO.md)） |
| `src/pcr_maa/device_token/mumu.py` | MuMu 加密 SQLite 登录态读取与 UO `bind.session` 换票 `read_mumu_token`；**仅静态实现，未实机测试，未注册到 `read_device_token`**（详见 [DEVICE_TOKEN_MUMU.md](DEVICE_TOKEN_MUMU.md)） |
| `src/pcr_maa/device_token/xiaomi.py` | 小米 MiLink 本地快照只读拉取、AES-ECB 解密与严格校验 `read_xiaomi_account`；`read_xiaomi_token` 确认快照后固定返回在线会话缺失原因码，**不换票、未实机测试、未注册到 `read_device_token`**（详见 [DEVICE_TOKEN_XIAOMI.md](DEVICE_TOKEN_XIAOMI.md)） |
| `src/pcr_maa/device_token/huawei.py` | 华为 `uo_sdk_config_data.xml` 的 `SP_KEY_UID` 只读登录痕迹检查 `read_huawei_token`；**永远返回固定失败码、不发 HTTP、已按真实登录态只读复核、未注册到 `read_device_token`**（详见 [DEVICE_TOKEN_HUAWEI.md](DEVICE_TOKEN_HUAWEI.md)） |
| `src/pcr_maa/device_token/channels.py` | 读取并校验 `channels.json`；导出 `MODES`、`CHANNELS`、`SUPPORTED_SERVERS`、`READER_SERVERS`、`allowed_modes()`、`supports_account_password()`、`supports_device_token()` |
| `src/pcr_maa/device_token/channels.json` | 渠道与登录方式唯一配置源，GUI 内嵌同一文件，Python 包数据也包含它 |

- `DeviceToken(uid, access_key, expires)` 的 `repr`/`str` 为 `<redacted>`，`clear()` 清空字段；读取器失败只返回固定原因码，
  不携带异常文本、数据库内容或凭据。
- 单独的测试 [test_device_login.py](../tests/test_device_login.py)、[test_device_token.py](../tests/test_device_token.py)、
  [test_device_token_tencent.py](../tests/test_device_token_tencent.py)、[test_device_token_oppo.py](../tests/test_device_token_oppo.py)、
  [test_device_token_mumu.py](../tests/test_device_token_mumu.py)、[test_device_token_xiaomi.py](../tests/test_device_token_xiaomi.py)、
  [test_device_token_huawei.py](../tests/test_device_token_huawei.py)
  验证账号/设备令牌模块及其消费契约，不挂在 `test_labyrinth_*` 命名下。
- `SUPPORTED_SERVERS` 覆盖当前全部九个游戏渠道；`READER_SERVERS` 由配置中 `enabled: true` 的渠道派生，目前为
  `cn-bilibili`、`cn-tencent` 与 `cn-oppo`。`mumu` 模块虽已导出 `read_mumu_token`，但不在
  `READER_SERVERS` 和统一分发中；`xiaomi`、`huawei` 模块也已从包入口导出（`read_xiaomi_account`、
  `read_xiaomi_token`、`read_huawei_token`、`XiaomiAccount` 及 `XIAOMI_ONLINE_SESSION_REQUIRED`），
  但同样未注册到统一分发，且对应渠道在 `channels.json` 中保持禁用。

## 2. 渠道与登录方式配置（JSON 驱动）

唯一配置源是 [src/pcr_maa/device_token/channels.json](../src/pcr_maa/device_token/channels.json)，
不再在 GUI/Python 中各自硬编码。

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
    { "id": "cn-oppo", "label": "OPPO 服", "enabled": true, "modes": ["device_token"] },
    { "id": "cn-xiaomi", "label": "小米服", "enabled": false, "modes": ["device_token"], "tip": "小米渠道服尚未适配从模拟器读取令牌，暂不可选择。" }
  ]
}
```

实际文件包含全部九个渠道。规则：

- **仅国服 B 服**支持 `account_password` 与 `device_token` 两种模式。
- **其他渠道**只允许 `device_token`；当前已适配且启用的非 B 渠道为 `cn-tencent` 与 `cn-oppo`。
- `enabled: false` 的六个渠道（小米、华为、vivo、九游、4399、MuMu）必须带 `tip`；GUI 把它们排在已适配渠道之后、
  降低透明度置灰、禁用选择并显示提示。
- 小米、华为与 MuMu 的脚本不改变启用策略：小米、MuMu 还需真实登录材料与实机校准；华为已按真实登录态复核，
  游戏本地没有可复用的 UO 会话，HMS 的账号缓存是加密的账号域数据，不能走设备令牌读取路径。三者都保持 `enabled: false`，不接入 `read_device_token` 或登录成功路径。
- 读取顺序与启用状态变化由 `channels.py` / `PcrAccountChannelCatalog` 校验；配置缺字段、重复、未知 mode 等直接报错，
  不静默猜测。
- 旧的 `token_source` 配置值 `"password"` / `"device"` 继续兼容读取；GUI 模式 ID `account_password` / `device_token`
  分别映射到它们。非 B 渠道省略/显式 `password` 或携带 `credentials` 一律拒绝。
- 后续补齐某渠道读取器时：实现并在 `read_device_token` 注册 provider，再在 JSON 中把该渠道 `enabled` 设为 `true`、
  配置其 `modes` 与 `tip`。GUI 下拉与登录方式会自动按配置渲染。

## 3. 渠道读取器与换票规则

| 渠道 | 读取器 | 本地登录态 | 最终游戏凭据 |
| --- | --- | --- | --- |
| 应用宝 `cn-tencent` | `tencent.read_tencent_token` | YSDK 微信/QQ 登录态（`.qq.com access_token` Cookie + `WXUser`/`QQUser` active 行）+ `device_data.xml` | UO `bind.session` 的 `user_id`/`session_id`；详见 [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md) |
| OPPO `cn-oppo` | `oppo.read_oppo_token` | GCSDK 加密账号文件 `app_plugins/.Og.meta.crypt` 的 `ticket`/`recentAltId`/`username` + `device_data.xml` + `SP_KEY_ANTI_AGE` | UO `bind.session` 的 `user_id`/`session_id`；详见 [DEVICE_TOKEN_OPPO.md](DEVICE_TOKEN_OPPO.md) |
| MuMu `cn-mumu`（仅静态，未启用） | `mumu.read_mumu_token` | `databases/mumu_sdk.db` 的 `MUMU_SDK_1` active 行中 AES 加密的 Java 序列化 `t1` 的 `gameUid`/`gameToken`；应用 scoped `android_id` 派生密钥 + `device_data.xml` | UO `bind.session` 的 `user_id`/`session_id`；详见 [DEVICE_TOKEN_MUMU.md](DEVICE_TOKEN_MUMU.md) |
| 小米 `cn-xiaomi`（仅静态，未启用） | `xiaomi.read_xiaomi_account` / `read_xiaomi_token` | `files/milink_<ordinal>`：固定 16 字节 key 的 AES-128-ECB/PKCS5 密文，明文 JSON 只有 `serviceToken` 等本地快照字段；UO `channel_token` 所需的 `openSession` 由小米服务器在线签发、不落盘 | 在线换 `openSession` 后还需 UO `bind.session`；当前 `read_xiaomi_token` 对有效快照固定返回 `device_token_xiaomi_online_session_required`，不换票；详见 [DEVICE_TOKEN_XIAOMI.md](DEVICE_TOKEN_XIAOMI.md) |
| 华为 `cn-huawei`（静态实现 + 实机登录态/落库复核，未启用） | `huawei.read_huawei_token` | 真实登录后游戏 `shared_prefs/uo_sdk_config_data.xml` 只有 `SP_KEY_UID`、`user_account_uid`（同为最终游戏 UID）等标记/配置；PlayerPrefs 经 ACTk 解密仅有设置/UDID/VIEWER_ID，Cookies 仅 B 站设备标识，埋点库无凭据；HMS Core 运行时的 `PlayerSign`/`signTs` 不落盘。另查得 HMS `files/cacheAccount.xml` 与系统 `accounts_ce.db` 有加密的华为账号缓存（`{{002}}` 包络），但非 UO 令牌 | 需要 HMS Core 运行时授权并换票；当前脚本仅只读检查 `SP_KEY_UID`，实际已登录态返回 `device_token_channel_unsupported`，不发 HTTP，不产出 `DeviceToken`；详见 [DEVICE_TOKEN_HUAWEI.md](DEVICE_TOKEN_HUAWEI.md) |

- 已实现换票的应用宝、OPPO（以及仅静态、未启用的 MuMu）通过 `https://l1-uosdk-api.biligame.net/api/client/bind.session` 的表单 POST 换票；签名规则统一为：
  取表单中非空、键名非 `item_name/item_desc/feign_sign/token/sign/appkey`（大小写不敏感）的值，按键名排序后直接拼接，
  再加对应客户端的公开 `BILIGAME_APPKEY` 做 MD5 小写 hex。各自的 `app_id`、`cp_id`、`channel_id`、
  `channel_sdk_version`、`channel_sdk_type` 与账户字段见各渠道专文。
- 小米与华为的专文同样记录了静态核对的 UO 字段与签名规则，但它们当前的脚本**不构造、不发送任何 HTTP 请求**，也不产出 `DeviceToken`；不要把静态参数表当成可用登录方式。
- UO 返回的 `session_id` 不是可直接复用的密码缓存；不写 `SdkSessionStore` / DPAPI，不长期缓存。读取器只在本次任务内存中
  持有 `DeviceToken`，登录成功/失败/`close()` 时清理。
- **未启用渠道**（小米、华为、vivo、九游、4399、MuMu）：`read_device_token` 不触达 ADB、不申请 root，直接返回
  `device_token_channel_unsupported`。MuMu 的 `mumu.read_mumu_token` 已单独静态实现；小米的
  `read_xiaomi_account` / `read_xiaomi_token` 与华为的 `read_huawei_token` 也已导出，但只做本地检查/解密并按证据 fail-closed；
  它们都未实机验证、未注册到统一分发。vivo、九游、4399 没有读取器。GUI 已在渠道下拉中禁用这些渠道并提示，通常不会到达该原因码；后端仍保持 fail-closed 供旧请求/直接调用防御。
- 读取器预算为 30 秒（`common.PROBE_SECONDS`）；只需要 root ADB 和游戏至少登录过一次。`ticket` / YSDK token
  过期或被服务端拒绝时要先在游戏里重新登录，不静默回退账号密码。

## 4. 黎明界接入（消费方）

### 4.1 请求策略（`owned_runtime.parse_request`）

- `token_source="device"`：所有已配置渠道均只允许该模式；必须不带 `credentials`，否则 `invalid_configuration`。
- `token_source="password"`（缺省值）：只有配置 `modes` 包含 `account_password` 的渠道（当前仅 `cn-bilibili`）允许；
  非 B 渠道或未知值一律 `invalid_configuration`，传入凭据会被清空。
- 两种登录方式共用黎明界协议入口和同一套决策。旧 `access_mode="screen"` 配置必须由玩家重新选择协议登录方式。
- 非 B 渠道的 `account_id` 仍是必填游戏玩家 ID，用于登录后 `viewer_id` 校验。

### 4.2 协议客户端（`LabyrinthClient`）

- `sdk_token=None` 为原有路径；设备模式下要求 `DeviceToken`、账号密码为空且配置允许 `device_token`，校验 UID 长度
  （B 服 1..19，渠道服 1..32）与 key 长度，并设置 `DEVICE-ID=md5(uid)`（同账号稳定）。
- `login()` 在设备分支跳过 `_password_login` 与 `SdkSessionStore`，用 `device.uid/access_key` 进入既有
  `SourceIniIndexRequest → 维护状态 → _login_game → viewer_id 校验`。
- `SdkSessionRejected` → `device_token_rejected`，不回退密码/不重试其它账号；`resume_protocol()` 使用内存中的
  `_sdk_uid/_sdk_access_key`，设备会话被拒同样映射为 `device_token_rejected`。
- 渠道服仍按既有 `closes_client_before_login` 策略在 `before_game_login` 强制证明 `am force-stop`（当前包含
  `cn-tencent`、`cn-4399`、`cn-mumu` 等）；**`cn-oppo` 尚未加入，是否需要在协议登录前强制关闭客户端未实机确认**。
- 非 B 渠道不带 `sdk_token` 的账密构造直接拒绝为 `channel_credentials_invalid`。

### 4.3 Owner 接入（`OwnedRuntime._prepare_device_token`）

- 仅在 `access_mode=protocol` 且 `token_source=device` 时执行，位于创建 Maa 控制器与动画设置之前；顺序为
  `token_probe → animation_probe → local_cache → connecting → authenticating`。
- 通过 `pcr_maa.device_token.read_device_token(server_id, adb_path, serial, package, stopped=self.stop)` 获取令牌，
  不直接分支具体 provider。
- 固定原因（含 `device_token_channel_unsupported`）→ `BatchStopped`，在连接、登录、动画和任何游戏输入之前停止；
  `device_token_stopped` 映射为通用 `stopped`。
- 成功日志只说明来源，不包含 `uid`、`access_key` 或数据库/账号文件内容；`token_probe` 已列入 `Timings` 的
  `business_phase` 标签，GUI 启动阶段等待上限 45 秒（读取器自身预算 30 秒）。
- 设备请求的 `request.username/password` 为空；`OwnedRequest.clear()` 与 Owner `finally` 清理内存令牌。异常只映射为
  `device_token_unreadable`，不泄露异常文本。
- 主线会在开局前出现瞬态网络失败时自动重试；Owner 只在尚未产生游戏动作时保留主令牌，每次登录尝试传入新的
  `DeviceToken` 副本。主令牌在首次实际动作开始时或任何退出路径清空，不写盘、不进入日志或结果。

## 5. GUI 账号/登录方式界面（渠道相关）

- [PcrAccountChannels.cs](../gui/MFAAvalonia/MFAAvalonia/Pcr/PcrAccountChannels.cs) 从嵌入资源解析同一份
  `channels.json`，构建 `PcrAccountChannelCatalog`、`PcrLoginMode`、`PcrLabyrinthServer`；`PcrLabyrinthSettings`
  的渠道列表、登录方式列表、默认模式、禁用状态、透明度与 tooltip 均由配置生成。
- **排序**：已启用渠道（B 服、应用宝、OPPO）始终排在下拉最前，未适配渠道保持配置顺序排在后面。
- **禁用样式**：启用项 `DisplayOpacity=1.0`，禁用项 `DisplayOpacity=0.42`；渠道下拉 `ItemContainerTheme` 将
  `Opacity`、`IsEnabled`、`ToolTip.Tip` 绑定到容器并设置 `ToolTip.ShowOnDisabled=True`。真实 Avalonia 控件测试确认
  禁用项置灰不可选、tip 可读取。
- **登录方式下拉**：B 服渲染“账号密码登录”和“从模拟器读取令牌（需 root）”两项；应用宝、OPPO 只渲染设备令牌一项
  并禁用切换。tooltip 来自配置中对应 mode 的 `tip`。
- **root 预检**：[PcrLabyrinthRootCheck.cs](../gui/MFAAvalonia/MFAAvalonia/Pcr/PcrLabyrinthRootCheck.cs) 在切换
  B 服设备模式或应用宝、OPPO 渠道后立即用当前 ADB 目标执行 `id → root → wait-for-device → id`，结果写回账号区
  状态文字，不弹模态；worker 启动时仍会重检。未适配渠道在 GUI 中不可选，不触发无效预检。
- **账号资料读取**（`PcrGuideSyncOwner`）只支持 B 服账号密码模式：应用宝、OPPO 等仅支持设备令牌的已启用渠道会收到
  “本渠道暂不支持读取账号资料”的明确提示，不会进入读取；未适配渠道在渠道下拉中已禁用，不能到达该流程。
- 渠道账密：加载历史账号（包括已禁用渠道的旧渠道账密）不再清空或重写凭据；密文保持原样，内存仍可解密但界面隐藏
  且不发送，保存/重启后仍保留。只有显式切换服务器沿用清空旧服务器账号/密码/玩家 ID 的规则；若当前账号有已填写
  的玩家 ID、账号、密码或已保存凭据，渠道选择会先弹出 `SukiMessageBox` 确认，取消则完整保留原数据并还原下拉选择，
  确认后才执行切换。具体 B 服登录方式切换的账密保留规则见 [DEVICE_TOKEN.md](DEVICE_TOKEN.md)。
- 账号数据/凭据仍按账号加密保存；GUI 测试与文档均不含真实凭据。[gui-source-files.json](gui-source-files.json) 已登记
  GUI 源码、`device_token` Python 文件与共享 JSON，`scripts/build_source_candidate.py` 的源码伴随白名单也已包含它们。

## 6. 固定原因码

| 原因码 | 触发条件 | 玩家提示要点 |
| --- | --- | --- |
| `device_token_adb_missing` | ADB 路径无效或不存在 | 检查设备绑定中的 ADB 路径 |
| `device_token_root_unavailable` | `adb root` 失败或仍非 root | 在模拟器设置里开启 root 后重试 |
| `device_token_timeout` | 30 秒总预算用尽 | 模拟器无响应，稍后重试 |
| `device_token_database_missing` | 没有 `users.db`/账号行，没有 active 的 YSDK 账户，或没有 OPPO 的 GCSDK 登录账号/必需文件 | 先在游戏里登录一次后再开始 |
| `device_token_schema_unknown` | 表/列/类型/值格式，OPPO 密文/HashMap/字段格式与预期不符 | 客户端版本可能已变化，导出日志反馈；不猜测 |
| `device_token_unreadable` | 复制、打开、完整性校验或解析失败 | 重试或检查模拟器状态 |
| `device_token_expired` | YSDK token 的 `expires` 已过（含 60 秒余量）；OPPO ticket 无可读本地有效期 | 在游戏里重新登录一次后再开始 |
| `device_token_ambiguous` | 多行/多账号无法唯一确定（B 服 `login_time` 并列，应用宝多个 active 行/Cookie 不唯一，OPPO GCSDK 多个 `lastLoginUser=true`） | 只保留当前登录账号或重新登录 |
| `device_token_exchange_failed` | 应用宝或 OPPO UO `bind.session` 网络失败/非 200/非 JSON/`code != 0`/缺或非法 `user_id`/`session_id`/签名失败 | 确认网络正常并在游戏里重新登录；不猜不重试 |
| `device_token_xiaomi_online_session_required` | 仅由 `xiaomi.read_xiaomi_token` 在本地 MiLink 快照有效且唯一时返回：本地缺在线签发的 `openSession`，无法产出 UO `channel_token`；该渠道未启用、统一分发不会调用 | 当前只是静态诊断结论，不是可用登录方式；不要反复重试或误以为版本不匹配 |
| `device_token_rejected` | 游戏服拒绝设备 SDK 令牌（登录或恢复阶段） | 在游戏里重新登录；本次不改用密码 |
| `device_token_channel_unsupported` | 渠道未适配读取器（后端防旧请求/直接调用） | 当前渠道仅在 GUI 中禁用并提示暂不可选 |
| `device_token_stopped` | 读取期间玩家停止 | Owner 映射为通用 `stopped`，不提示 |
| `account_mismatch` | 登录后的 `viewer_id` 与填写的玩家 ID 不符 | 沿用既有账号校验提示 |

`ALL_REASONS` 包含上述设备令牌原因全集（不含通用的 `account_mismatch`/`stopped`）；Owner 把原因加入 `BatchStopped`
前会校验是否在白名单内，其他字符串统一归一为 `device_token_unreadable`。B 服相关原因与读取流程见
[DEVICE_TOKEN.md](DEVICE_TOKEN.md)。

## 7. 安全边界

- 只读：不写设备文件、不启动/停止游戏、不发送点击滑动输入；只把必要文件拉到进程私有临时目录，解析后立即删除。
- 令牌只在内存中；协议客户端副本在登录成功/失败/`close()` 时清空，Owner 主令牌在实际动作开始或停止/结束时清空。
  不写 DPAPI 令牌缓存、不进入日志/异常/原因码/导出物。应用宝、OPPO 的
  UO `session_id` 均不做长期缓存；OPPO 本地加密账号文件中的 `ticket` 也只保存在临时目录并在解析后清理。
  小米 `XiaomiAccount` 可能含 `service_token`/`security_key`/`pass_token`，`repr` 固定脱敏、`clear()` 清空字段，
  `read_xiaomi_token` 在返回固定原因码前清空对象；华为读取器只内部校验 `SP_KEY_UID`，不把它返回、记录或发送。
- 应用宝只读换票所必需的 `.qq.com access_token`，不读 B 站网页 Cookie；OPPO 只从 GCSDK 加密账号文件取 `ticket`、
  `recentAltId`、`username` 三个换票字段并读安全相关的 `SP_KEY_ANTI_AGE`，不读 SQLCipher 用户中心库、手机号、邮箱或
  头像；其他字段按各自专文表列最小读取。B 服不读 WebView Cookie、不读玩家昵称/头像等隐私字段。
- 不做 frida/内存扫描/进程注入；设备模式失败停止并提示，不静默回退账密；仅显式选择账密模式才走 `login1/login2`。
- 设备令牌依赖 root 且需要游戏至少登录过一次；有效期不可延长，客户端更新可能改变表结构、密文/签名参数。
- 实机验证仅使用本机、本人已登录的模拟器账号与只读数据；仓库未提交真实 `uid`、`access_key`、Cookie、ticket、
  会话、截图或配置密文。

## 8. 验证与已知限制

- Python 专项（2026-12-19 本次新增/受影响套件）：11 个相关文件共 **500 passed**（含 `test_device_token_oppo.py`、
  更新 `test_device_login.py`，以及通道/协议启动/清单/渠道配置回归）；覆盖账密/设备请求组合、全渠道设备令牌路径、
  未适配渠道零 ADB 即停、读取器只读命令/临时副本清理/超时/停止/不泄露值、OPPO GCSDK 密文解密与 UO 字段/签名、
  应用宝 QQ active 选择、GUI 源码/伴随清单。此前 2026-12-16 的较宽套件回归为 540 passed、17 subtests passed。
- 2026-12-20 MuMu 静态实现：新增 `mumu.py` 与 `test_device_token_mumu.py`，MuMu 离线套件 **47 passed**；
  覆盖合成 AES/Java 序列化账号、key 派生向量、UO 表单与签名、active 行选择、只读 ADB、临时文件清理、
  固定失败原因。全部为合成夹具，**没有实机换票或游戏协议登录验证**。
- 2026-12-20 小米、华为静态适配：新增 `xiaomi.py`、`huawei.py` 及各自专文与离线套件，小米 **45 passed**、华为 **32 passed**；
  device_token/设备登录/源码清单及渠道、协议启动、网络检查相关回归 **447 passed**。小米覆盖合成 AES-ECB/PKCS5 快照、字段校验、候选 ordinal、只读 ADB、临时清理、停止/超时与固定 `device_token_xiaomi_online_session_required`；华为覆盖合成 `SP_KEY_UID`/`user_account_uid` 真实形状、缺失/损坏/歧义、只读 ADB、临时清理、停止/超时、静态表单签名与恒不返回令牌。
- 2026-12-20 华为二次实机只读复核（用户正常登录后）：实际游戏 `uo_sdk_config_data.xml` 有两个同值的游戏 UID 标记，无 UO 会话凭据；PlayerPrefs 的 50 个 ACTk 加密值全部解密并通过 xxHash，只有设置/UDID/VIEWER_ID；Cookies 仅 `b_nut`/`buvid*`，埋点库无凭据；`read_huawei_token` 返回 `device_token_channel_unsupported`。无登录态时此前已观察到 `device_token_database_missing`。
- 2026-12-20 华为落库专项复核：HMS Core 私有 `files/cacheAccount.xml` 有 `tokenST` 等 22 个非空加密字段，系统 `/data/system_ce/0/accounts_ce.db` 有 1 条 249 字符的华为 `authtoken` 和 37 条加密 extras，均为 `{{002}}` 密文+IV+MAC 包络；HMS 的 18 个 SQLite 没有账号 token/UO 凭据表。**这些是加密的华为账号域缓存，不是 UO `sessionid`/`playerSign`，当前读取器不读取也无法直接当作 `DeviceToken`；均未解密或绕过 Account Kit。上述实机核对不是小米/MuMu 的实机验证，也没有由这些静态脚本完成真实 UO 换票或游戏协议登录。**
- GUI（当前）：`MFAAvalonia.Desktop` Release 构建 **0 错误**；`PcrLabyrinthCredentials.Tests` **259 项通过**；
  `PcrLabyrinthAccounts.Tests` **75 项通过**；覆盖日志脱敏、root 预检、模式切换保留账密、历史渠道账密迁移保留、
  确认切换渠道取消保留数据、JSON 排序与禁用项透明度/tip。
- 实机范围：2026-12-16 应用宝已验证换票，微信账号及完成教程前置后的 QQ 测试账号均通过设备令牌协议登录到索引并
  核对账号，未跑整局；手机号登录、其它腾讯登录方式、非 MuMu 模拟器、令牌过期/服务端立即吊销/多模拟器场景未实机验收。
- 2026-12-19 OPPO 在 MuMu 12 上通过 `read_oppo_token`/`read_device_token('cn-oppo', ...)` 换票，返回 `user_id`
  22 位、`session_id` 32 字符；**尚未**用该结果走游戏协议登录到索引、核对玩家 ID 或整局验收，也未确认 OPPO 是否
  需要在协议登录前强制关闭客户端（`closes_client_before_login` 目前不含 `cn-oppo`）。OPPO 仅一个实机账号，
  多账号（唯一 `lastLoginUser=true`）选择为离线测试覆盖。
- 未启用渠道的验证状态：vivo、九游、4399 没有读取器实现；MuMu 已有静态换票实现但无实机证据；小米已有本地解密与 fail-closed 静态脚本但无真实登录样本；
  华为已在真实登录态只读复核，确认游戏本地没有可复用的 UO 会话，HMS 的账号缓存是加密的账号域数据。它们当前仍不可选择/不可登录，统一读取器不会尝试。MuMu 仅在实机换票与协议登录都通过后
  才可讨论启用；小米还需补齐在线 `openSession` 换票并验证；华为不能靠调整本地读取器启用，需要基于 HMS Core 运行时的登录方案。
- 历史限制：若某个开发版本在修复前已把某账号的 DPAPI 密文覆盖为空，该密文无法从代码恢复；只能从其它未覆盖的
  备份/旧副本找回，或重新填写。当前代码保证未被覆盖的历史账密在加载、保存、重启与登录方式切换中不再被清空。

## 9. 相关文档

- [DEVICE_TOKEN.md](DEVICE_TOKEN.md)：国服 B 服设备令牌（`users.db`、B 服协议登录、B 服 GUI/原因码/安全边界/验证）。
- [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md)：应用宝渠道服（YSDK 登录态 + UO 换票）。
- [DEVICE_TOKEN_OPPO.md](DEVICE_TOKEN_OPPO.md)：OPPO 渠道服（GCSDK ticket + UO 换票）。
- [DEVICE_TOKEN_MUMU.md](DEVICE_TOKEN_MUMU.md)：MuMu 渠道服（SQLite + AES/Java 序列化登录态；**未实机测试**）。
- [DEVICE_TOKEN_XIAOMI.md](DEVICE_TOKEN_XIAOMI.md)：小米渠道服（MiLink AES-ECB 本地快照可解，但缺在线 `openSession`；**未实机测试、fail-closed**）。
- [DEVICE_TOKEN_HUAWEI.md](DEVICE_TOKEN_HUAWEI.md)：华为渠道服（游戏 UO 会话不落盘；HMS 账号缓存加密且非 UO 令牌；**未启用、fail-closed**）。
- [LABYRINTH_INTEGRATION.md](LABYRINTH_INTEGRATION.md)：历史实施流水与实机记录；[SDK_SESSION_CACHE.md](SDK_SESSION_CACHE.md)：本机凭据复用与设备令牌边界。
