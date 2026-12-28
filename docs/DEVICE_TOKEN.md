# 国服 B 服设备令牌（`users.db`）

> 状态（2026-12-19）：国服 Bilibili（`cn-bilibili`）的 root 设备令牌已通过实机协议登录到索引（2026-12-16，核对玩家 ID 一致），
> **尚未仅凭设备令牌跑完整局**。B 服读取器已完成离线测试与 GUI 契约测试。
>
> 本文只描述 **B 服**。渠道服（应用宝、OPPO 及未适配渠道）已拆分为
> [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)（公共策略与未适配渠道）、
> [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md)（应用宝）、
> [DEVICE_TOKEN_OPPO.md](DEVICE_TOKEN_OPPO.md)（OPPO）；请在渠道服文档中查看渠道配置、读取器、UO 换票、GUI 与原因码。
> 本文由原 `DEVICE_TOKEN.md` 拆分而来，原名 `LABYRINTH_DEVICE_TOKEN.md`；历史实施流水与旧测试回执保留在
> [LABYRINTH_INTEGRATION.md](LABYRINTH_INTEGRATION.md) 对应日期的记录中。
>
> 本文不包含任何真实 `uid`、`access_key`、Cookie、会话或截图。

## 1. 范围与模块关系

设备令牌读取和渠道登录方式属于账号/设备能力，不是黎明界业务规则。B 服使用独立的 `users.db` 读取器；
`pcr_maa.device_token` 的 `read_device_token('cn-bilibili', ...)` 分发到 `bilibili.read_sdk_token`。
公共的 `DeviceToken`、原因码与限时 ADB 探针在 [common.py](../src/pcr_maa/device_token/common.py)；
渠道与登录方式的共享配置和总览见 [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)。

B 服在 [channels.json](../src/pcr_maa/device_token/channels.json) 中启用 `account_password` 与 `device_token` 两种模式，
是当前唯一仍支持账号密码登录的渠道；设备模式与账号密码模式互斥但切换时保留原有账密。

`pcr_maa.labyrinth.protocol` 与 `owned_runtime` 只通过公开入口调用设备令牌模块，自己不读取设备文件、不猜渠道规则。
B 服相关测试为 [test_device_token.py](../tests/test_device_token.py) 与 [test_device_login.py](../tests/test_device_login.py)
（另有与渠道共用的模块/协议测试，见渠道总览）。

## 2. 本地令牌读取（`users.db`）

目标：`/data/data/<package>/databases/users.db`，表 `users`。

1. 校验包名与 ADB 路径，不发现或连接未授权设备。
2. `adb shell id`；非 root 时 `adb root` → `wait-for-device` → 再次 `id` 确认。只在需要时提权；实测走 `adb root`，不依赖 `su`。
3. `adb pull` 到进程私有临时目录的只读副本；`sqlite3` 以 `file:...?mode=ro` 打开副本，先 `PRAGMA integrity_check`（失败重试一次）。
4. 只选取 `uid`、`access_key`、`expires`；多账号时额外读取 `login_time`，按最近且唯一的一行选择，并列/缺失/非法返回
   `device_token_ambiguous`。
5. 要求 `uid` 为纯数字且 >0（读取器最多接受 20 位，协议层对 B 服限制 1..19 位），`access_key` 为非空 ASCII
   （1..4096），`expires` 为毫秒时间戳且晚于当前时间 +60 秒。
6. 临时目录必然清理，副本不离开私有临时目录；读取失败只返回固定原因码，不打印、不记录凭据。

实测证据（2026-12-08 首次只读探针，2026-12-15 复核）：MuMu 12 上 B 服 11.7.2 的 `users.db` 中 `users` 表为单行；
`access_key` 为明文 35 字符，`expires` 约 +22 天，游戏的每次登录会刷新 `login_time`/`renewal_expires`，所以不能
只看 `expires` 判断是否新登录；普通 shell 无权读取，`adb root` 后只读成功，检查后已 `adb unroot` 并删除临时副本。
其余字段（`uname`、`face`、`pwd`、`info` 等）不读取。

B 服读取器已于 2026-12-16 深夜在 MuMu 12 上通过实机 root 设备令牌协议登录到索引（玩家 ID 核对一致）；
**尚未仅凭设备令牌跑完整个黎明界对局**，实机验收项见 [LABYRINTH_INTEGRATION.md](LABYRINTH_INTEGRATION.md)。
B 服设备令牌模式下的 `expires` 来自 `users.db` 的 `expires`，过期（含 60 秒余量）返回 `device_token_expired`，
不发送登录请求，需要先在游戏里重新登录刷新。

## 3. 黎明界接入（B 服）

### 3.1 请求策略（`owned_runtime.parse_request`）

- `token_source="device"`：允许 B 服，必须不带 `credentials`；只使用设备令牌，不发送、不保存账号密码。
- `token_source="password"`（缺省值）：B 服允许 `account_password`；走既有 `login1/login2`，可继续使用 DPAPI 缓存的
  账密或令牌。黎明界仅接受 `access_mode="protocol"`，旧识屏配置需要重新选择登录方式。
- B 服 `account_id` 仍是必填游戏玩家 ID，用于登录后 `viewer_id` 校验。
- 切换登录方式不会清空原有账密、玩家 ID 或缓存；只有显式切换服务器才沿用清空旧服务器凭据并要求重填玩家 ID 的规则
  （若当前账号已填写内容会先弹出确认，取消则保留原数据）。

### 3.2 协议客户端（`LabyrinthClient`）

- `sdk_token=None` 为原有路径；设备模式要求 `DeviceToken`、账号密码为空且配置允许 `device_token`，校验 UID 长度
  （B 服 1..19）与 key 长度。
- `login()` 在设备分支跳过 `_password_login` 与 `SdkSessionStore`，用 `device.uid/access_key` 进入既有
  `SourceIniIndexRequest → 维护状态 → _login_game → viewer_id 校验`。
- `DEVICE-ID` 在设备模式为 `md5(uid)`，同账号稳定；不再用密码派生。
- `SdkSessionRejected` → `device_token_rejected`，不回退密码/不重试其它账号；`resume_protocol()` 使用内存中的
  `_sdk_uid/_sdk_access_key`，设备会话被拒同样映射为 `device_token_rejected`。
- 成功、失败、`close()` 均清理协议客户端持有的 `DeviceToken` 副本。B 服不在 `closes_client_before_login` 列表中，协议登录前不要求
  先 `am force-stop` 游戏；渠道服的关闭客户端策略见 [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)。

### 3.3 Owner 接入（`OwnedRuntime._prepare_device_token`）

- 仅在 `access_mode=protocol` 且 `token_source=device` 时执行，位于创建 Maa 控制器与动画设置之前；顺序为
  `token_probe → animation_probe → local_cache → connecting → authenticating`。
- 通过 `pcr_maa.device_token.read_device_token('cn-bilibili', adb_path, serial, package, stopped=self.stop)` 获取令牌，
  不直接分支具体 provider。
- 固定原因 → `BatchStopped`，在连接、登录、动画和任何游戏输入之前停止；`device_token_stopped` 映射为通用 `stopped`。
- 成功日志只说明来源，不包含 `uid`、`access_key` 或数据库内容；`token_probe` 已列入 `Timings` 的 `business_phase`
  标签，GUI 启动阶段等待上限 45 秒（读取器自身预算 30 秒）。
- 设备请求的 `request.username/password` 为空；`OwnedRequest.clear()` 与 Owner `finally` 清理内存令牌。异常只映射为
  `device_token_unreadable`，不泄露异常文本。
- 主线会在开局前出现瞬态网络失败时自动重试；Owner 只在尚未产生游戏动作时保留主令牌，每次登录尝试传入新的
  `DeviceToken` 副本。主令牌在首次实际动作开始时或任何退出路径清空，不写盘、不进入日志或结果。

## 4. GUI 账号/登录方式界面（B 服）

- 共享渠道目录由 [channels.json](../src/pcr_maa/device_token/channels.json) 驱动，由
  [PcrAccountChannels.cs](../gui/MFAAvalonia/MFAAvalonia/Pcr/PcrAccountChannels.cs) 构建并渲染；渠道排序、禁用样式与
  渠道服的登录提示见 [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)。
- **登录方式下拉**：B 服渲染“账号密码登录”和“从模拟器读取令牌（需 root）”两项；tooltip 来自配置中对应 mode 的 `tip`。
- **账密保护**：B 服在“账号密码登录”和“设备令牌”之间切换时**不清空**内存或 DPAPI 中的玩家 ID、账号、密码，只隐藏
  不使用；切回账密后原凭据仍在，`BuildStartRequest` 设备分支不发送 `credentials`。历史账号的密文保持原样；只有显式
  切换服务器才清空并要求重填。
- **root 预检**：[PcrLabyrinthRootCheck.cs](../gui/MFAAvalonia/MFAAvalonia/Pcr/PcrLabyrinthRootCheck.cs) 在切换到
  B 服设备模式后立即用当前 ADB 目标执行 `id → root → wait-for-device → id`，结果写回账号区状态文字，不弹模态；
  worker 启动时仍会重检。`root_check_timeout`/`root_check_failed` 等预检结果只是界面提示，不替代 worker 固定原因码。
- **账号资料读取**（`PcrGuideSyncOwner`）：只支持 B 服账号密码模式；B 服设备模式会提示可切回账号密码后读取。

## 5. B 服固定原因码

B 服读取器使用以下固定原因；其中 ADB/root/超时/格式/不可读/停止等公共原因码同样适用于渠道服，完整渠道服表见
[DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)。

| 原因码 | 触发条件 | 玩家提示要点 |
| --- | --- | --- |
| `device_token_adb_missing` | ADB 路径无效或不存在 | 检查设备绑定中的 ADB 路径 |
| `device_token_root_unavailable` | `adb root` 失败或仍非 root | 在模拟器设置里开启 root 后重试 |
| `device_token_timeout` | 30 秒总预算用尽 | 模拟器无响应，稍后重试 |
| `device_token_database_missing` | 没有 `users.db` 或 `users` 表无账号行 | 先在游戏里登录一次后再开始 |
| `device_token_schema_unknown` | 表/列/类型/值格式与预期不符 | 客户端版本可能已变化，导出日志反馈；不猜测 |
| `device_token_unreadable` | 复制、打开、完整性校验或解析失败（重试一次后） | 重试或检查模拟器状态 |
| `device_token_expired` | `expires` 已过（含 60 秒余量） | 在游戏里重新登录一次后再开始 |
| `device_token_ambiguous` | 多行无法唯一确定（`login_time` 并列/缺失/非法） | 只保留当前登录账号或重新登录 |
| `device_token_rejected` | 游戏服拒绝设备 SDK 令牌（登录或恢复阶段） | 在游戏里重新登录；本次不改用密码 |
| `device_token_stopped` | 读取期间玩家停止 | Owner 映射为通用 `stopped`，不提示 |
| `account_mismatch` | 登录后的 `viewer_id` 与填写的玩家 ID 不符 | 沿用既有账号校验提示 |

`ALL_REASONS` 包含上述设备令牌原因全集（不含通用的 `account_mismatch`/`stopped`）；Owner 把原因加入 `BatchStopped`
前会校验是否在白名单内，其他字符串统一归一为 `device_token_unreadable`。

## 6. 安全边界（B 服）

- 只读：不写设备文件、不启动/停止游戏、不发送点击滑动输入；只把 `users.db` 拉到进程私有临时目录，解析后立即删除。
- 令牌只在内存中；协议客户端副本在登录成功/失败/`close()` 时清空，Owner 主令牌在实际动作开始或停止/结束时清空。
  设备模式不写 DPAPI 令牌缓存、不进入日志/异常/原因码/导出物。
- B 服不读 WebView Cookie、不读玩家昵称/头像等隐私字段；只取 `uid`、`access_key`、`expires`，多账号时读 `login_time`。
- 不做 frida/内存扫描/进程注入；设备模式失败停止并提示，不静默回退账密；仅显式选择账密模式才走 `login1/login2`。
- 设备令牌依赖 root 且需要游戏至少登录过一次；有效期不可延长，客户端更新可能改变表结构或字段格式。
- 实机验证仅使用本机、本人已登录的模拟器账号与只读数据；仓库未提交真实 `uid`、`access_key`、Cookie、会话、截图或配置密文。

## 7. 验证与已知限制（B 服）

- 离线：B 服读取器/登录契约在 [test_device_token.py](../tests/test_device_token.py) 与部分
  [test_device_login.py](../tests/test_device_login.py) 中；覆盖表结构/完整性/过期/多账号歧义、只读命令、临时副本清理、
  超时/停止、不泄露值、请求解析、设备令牌协议路径与 Owner 前置停止等。2026-12-19 当前相关套件整体结果见渠道总览
  [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md) 第 8 节。
- 实机（2026-12-16 深夜复核，提交 `f21ebf9`，MuMu 12）：B 服 root 设备令牌读取约 0.17 秒返回有效令牌，
  `LabyrinthClient(..., server='cn-bilibili', sdk_token=...)` 约 3.5 秒登录成功并返回 `LoadIndexResponse`，`viewer_id`
  与保存的玩家 ID 一致；同批复测约 3.3 秒成功。读取后令牌对象已清空，日志与命令不含真实 uid/key。**尚未仅凭设备
  令牌跑完整局黎明界**，实机验收项见 [LABYRINTH_INTEGRATION.md](LABYRINTH_INTEGRATION.md)。
- 已知限制：只在 MuMu 12 / Android 12、B 服 11.7.2 上实机验证；其它模拟器/客户端版本、令牌被服务端提前吊销、
  多账号并列、跨设备等场景未实机验收。通道异常时固定原因停机，不猜、不重试。
- 历史限制：若某个开发版本在修复前已把某账号的 DPAPI 密文覆盖为空，该密文无法从代码恢复；只能从其它未覆盖的
  备份/旧副本找回，或重新填写。当前代码保证未被覆盖的历史账密在加载、保存、重启与登录方式切换中不再被清空。

## 8. 相关文档

- [DEVICE_TOKEN_CHANNELS.md](DEVICE_TOKEN_CHANNELS.md)：渠道服公共策略、JSON 配置、未适配渠道、公共原因码/GUI/安全边界/验证。
- [DEVICE_TOKEN_TENCENT.md](DEVICE_TOKEN_TENCENT.md)：应用宝渠道服（YSDK 登录态 + UO 换票）。
- [DEVICE_TOKEN_OPPO.md](DEVICE_TOKEN_OPPO.md)：OPPO 渠道服（GCSDK ticket + UO 换票）。
- [LABYRINTH_INTEGRATION.md](LABYRINTH_INTEGRATION.md)：历史实施流水与实机记录。
