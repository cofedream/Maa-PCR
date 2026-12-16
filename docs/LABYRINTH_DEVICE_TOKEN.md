# 黎明界：从模拟器读取登录令牌（方案与实测证据）

> 状态：B 服 **已实现（离线验证），实机待验收**（2026-12-15）；应用宝渠道服（`cn-tencent`）**已实现并完成实机登录验证**（2026-12-16，仅登录到索引，未跑整局，见第 9 节）。2026-12-08 先形成本文方案；2026-12-15 在 `docs/labyrinth-device-token` 分支按方案完成 B 服 Python、GUI、测试与文档。B 服实机验收步骤见 5.5，尚未在实机执行。
>
> 决定（2026-12-08，需求方确认）：
> - 按“设备令牌模式”全套实现推进：B 服协议模式可选“从模拟器读取登录令牌（需 root）”，密码模式保留为另一种显式选择。
> - 设备模式下**完全不保存密码、不做静默回退**；令牌失效时提示玩家去游戏里重新登录。
> - 首版范围只做国服 Bilibili（`cn-bilibili`），渠道服后续单独支持。
> - 2026-12-16 追加：应用宝渠道服（`cn-tencent`，微信或 QQ 登录）接入同一“从模拟器读取令牌（需 root）”入口：读取模拟器里的微信/QQ（YSDK）登录态，向 UO `bind.session` 换取渠道 `user_id`/`session_id` 后走现有游戏登录；范围、数据与安全边界见第 9 节。其它渠道服仍只用账号密码/UID+access_key。
>
> 本文不包含任何真实 `uid`、`access_key`、cookie、会话或截图。实测中读到的敏感值一律省略，只记录位置、结构、类型、长度与时间关系。

## 1. 背景与动机

现状（协议模式，B 服）：

- 请求必须带 `credentials={username,password}`，见 [owned_runtime.py](../src/pcr_maa/labyrinth/owned_runtime.py) 的 `parse_request`。
- `LabyrinthClient.login()` 用密码走 `login1/login2` 换取 `uid + access_key`，再拿它做 `ToolSdkLoginRequest` 和 `_login_game`，见 [protocol.py](../src/pcr_maa/labyrinth/protocol.py)。
- 玩家 ID、用户名和密码用当前 Windows 用户的 DPAPI 加密保存在本机（[README](../README.md)），成功登录后 `uid + access_key` 也会被 DPAPI 缓存（[sdk_session_store.py](../src/pcr_maa/sdk_session_store.py)、[SDK_SESSION_CACHE.md](SDK_SESSION_CACHE.md)）。
- 服务器要求验证码时，玩家必须在“人工安全验证”窗口手动完成极验。
- 渠道服本来就只传 `uid + access_key`（`username` 字段放 UID、`password` 字段放 access_key），见 [protocol.py](../src/pcr_maa/labyrinth/protocol.py) 的 `login()` 分支；B 服支持同样的“只给令牌”通道即可。

目标：

1. B 服协议模式不再要求玩家输入 B 站账号密码，也不再需要人工验证码。
2. 设备模式下账号密码不进入 PC、不落盘、不进日志和诊断包。
3. 令牌仍然通过同一条 `ToolSdkLoginRequest` 游戏登录和玩家 ID 校验，不新增协议能力、不改变任何游戏请求的语义。

相关现状与边界：

- 协议模式执行期间与游戏客户端交替使用同一账号：`suspend_for_game()` / `resume_protocol()` 只保留内存里的 `uid + access_key`，不重放任何局内操作。
- v0.2.10 起已有“免协议识屏”模式，常规局完全不填账号密码（[PLAYER_GUIDE.md](PLAYER_GUIDE.md)）。本方案只解决**协议模式**（指定 Boss、指定公会与难度、协议开局）的凭据问题，不替代识屏模式。

## 2. 实测验证（2026-12-08，只读）

### 2.0 2026-12-15 复核

同一台 MuMu 12 实例再次只读确认：`adb root` 后 `users` 表仍是 1 条账号记录，`access_key` 仍为 35 字符明文；`expires` 仍是 2026-12-30 18:52:02 +08，但 `renewal_expires` 已更新为 2026-12-25 19:41:29 +08、`login_time` 更新为 2026-12-15 21:20:24 +08——**打开游戏登录确实会刷新本地账号库**，读取时不能只看 `expires` 是否变化。该实例上 `su -c id`、`su 0 id` 都返回 1，可靠路径仍是 `adb root` 后直接读文件；`HeartDatabase.db` 复核只是埋点（`HeartBean`），不是玩家存档。检查后已 `adb unroot`，普通 shell 再次读取被拒，临时副本已删除。

### 2.1 环境

- Windows 本机 MuMu 12，设备 `127.0.0.1:16384`（实例 0），`InputMethod` 未启用，未发送任何点击/滑动/按键。
- 国服 Bilibili 客户端 `com.bilibili.priconne`，游戏版本 11.7.2（`appVerName`）。
- 只做 `adb shell cat/ls/find`、`adb pull` 到临时目录、`adb root`/`adb unroot`；没有写设备文件、没有启动或停止游戏。
- 探针结束后执行 `adb unroot`，设备恢复为普通 `shell`；临时目录中的所有副本已删除。

### 2.2 令牌位置与结构

位置：`/data/data/com.bilibili.priconne/databases/users.db`（SQLite，20,480 字节）。

表 `users` 的列（按设备上的实际 schema 记录）：

```
uid, access_key, expires, renewal_expires,
h5_paid_download, h5_paid_download_sign,
uname, face, s_face, sex, sign, tel_status, answer_status, realname_verified,
login_type, last_login, username, login_time, pwd, recode_state, info
```

只读观察结果：

| 项 | 观察 |
| --- | --- |
| 行数 | 1 行（单账号；多账号见 4.6） |
| `uid` | B 站数字 UID（与游戏心跳库中记录的当前 UID 一致） |
| `access_key` | 明文 ASCII，35 字符；不是密码、不是游戏 SID |
| `expires` / `renewal_expires` | 毫秒时间戳；读取时分别约为“读取时刻 +22 天”和“+14 天” |
| `pwd` | `NULL`（客户端本身不保存密码） |
| `username` / `uname` / `face` | 账号标识与昵称/头像，属隐私，不读取 |
| `info` | 完整登录 JSON，`access_key` 在里面又出现一次，另有 `uname`、有效期、`requestId` 等 |

这就是 `login1/login2` 返回的同一种凭据（`uid + access_key`）。`expires`/`renewal_expires` 与游戏启动/登录时间同步：本次读取时 `users.db` 的修改时间与当天最后一次启动游戏的时间一致，说明客户端每次登录都会刷新这一行。

### 2.3 权限：需要 root

| 身份 | 命令 | 结果 |
| --- | --- | --- |
| 普通 `shell`（uid=2000） | `adb shell cat users.db` | `Permission denied` |
| 普通 `shell` | `adb pull users.db` | `failed to stat remote object ... Permission denied` |
| `adb root` 后（uid=0） | `adb shell cat users.db \| wc -c` | 20,480（可读） |

`adb root` 在 MuMu 12 上直接成功（模拟器设置里已允许 root）。项目里已有同类路径：黎明界“角色加入动画”就是 root + ADB 读写游戏 `shared_prefs`，见 [animation_setting.py](../src/pcr_maa/labyrinth/animation_setting.py)。

### 2.4 其他位置的核查（都不采用）

| 位置 | 结果 | 结论 |
| --- | --- | --- |
| `shared_prefs/*.xml` | 未发现明文 `access_key`；`com.bilibili.priconne.v2.playerprefs.xml` 是 Unity PlayerPrefs，键值都是游戏自己的混淆格式 | 不采用：需要逆向混淆格式，脆弱 |
| `files/*`、`files/a,b,s,v,m` | SDK 配置、设备信息、资源缓存、反作弊临时文件；无令牌 | 不采用 |
| `databases/HeartDatabase.db` | 心跳表里有 B 站 UID 和客户端版本，无令牌 | 只能用于“当前登录账号”辅助判断 |
| `app_webview/Default/Cookies` | 有 B 站网页登录态（`SESSDATA`、`bili_jct`、`DedeUserID`） | **明确禁止使用**：权限远大于游戏令牌（相当于整个 B 站账号网页登录） |
| `/sdcard/Android/data/com.bilibili.priconne`、`/data/user_de/0/...` | Unity 缓存与缓存目录，无令牌 | 不采用 |

结论：`databases/users.db` 的 `users` 表是设备上唯一可用的、结构稳定的明文 B 服 SDK 登录令牌来源。

### 2.5 与现有行为的一致性

- 现有 R72 的 `SdkSessionStore` 已经证明“同一个 `uid + access_key` 可以在 PC 侧复用进游戏登录”，设备令牌只是换了令牌来源，不改变使用方式。
- `_login_game()` 之后仍然用玩家 ID 做 `viewer_id` 校验（`account_mismatch` 保护不变）。
- 读取发生在创建 Maa 控制器之前（与动画设置同阶段），避免 `adb root` 重启 adbd 影响已经建立的控制器连接；读取失败在连接前停止，不发出任何游戏输入。

## 3. 安全评估

### 3.1 确实更安全的部分

| 项 | 现状（密码模式） | 设备令牌模式 |
| --- | --- | --- |
| B 站密码 | 玩家输入，DPAPI 加密保存在本机 | 不需要输入，不存在于 PC |
| 玩家 ID / 账号绑定 | 密码 + 玩家 ID | 令牌 + 玩家 ID（校验逻辑不变） |
| 极验验证码 | 可能要求人工完成 | 不需要（令牌已由客户端取得） |
| 本机持有的凭据 | 密码（长期）+ 令牌缓存 | 只在内存里持有令牌 |
| 凭据可撤销性 | 密码不能按设备撤销 | 令牌有期限、可被服务器吊销 |

### 3.2 没有变好、需要接受的代价

- **令牌本身仍是活凭据**，能调游戏的登录接口；PC 上被读走后可用到过期（约 22 天）。它比密码窄（不能用于 B 站网页登录、不可跨站复用），但并非无价值。
- **需要模拟器 root**。root 是设备级信任：能读游戏数据目录的程序本来就能改游戏配置。现有动画功能已走 root，但那是可选项；本方案若设为默认，未 root 的玩家会开始不了，因此必须保留密码模式并给出明确提示。
- 读文件不注入游戏进程、不改内存、不改设备文件；风险类别与现在的协议登录相同（ToS/风控风险不变）。
- 设备令牌模式要求玩家**至少在这台模拟器上登录过一次游戏**；令牌过期后需要再登录一次。这不是新增负担（识屏模式和 Maa 截图本来就要求游戏已登录），但要在文案里说清楚。

### 3.3 明确不做

- 不读 `app_webview/Default/Cookies`（`SESSDATA` 等），即使它也能换到令牌。
- 不整库拷贝到仓库、日志、诊断包或反馈 ZIP；只在内存临时目录读需要的列。
- 不把令牌写进 `player_log`、异常文本、原因码、timing、`ocr-failures` 或任何导出物。
- 不做 frida/内存扫描、不注入游戏进程、不读取 `HeartDatabase.db` 以外的玩家隐私字段。
- 不把设备令牌作为 `SdkSessionStore` 的输入（避免令牌落盘）；设备模式不写 DPAPI 缓存。
- 不因为设备令牌失败而静默改用密码；失败必须是可见的停止，并给出可操作提示。

### 3.4 残余风险与开放问题

1. 模拟器 root 门槛：未开 root 的玩家必须能用密码模式（默认建议保持密码模式，设备模式为显式选项）。
2. 多账号登录同一模拟器时 `users` 表有多行，需要确定选择策略（见 4.6）。
3. 游戏客户端下次启动刷新令牌后，PC 侧旧令牌是否仍然有效需要实机确认；若旧令牌被立即吊销，需要在每次运行重读（本方案已按“每次运行重读、不缓存”设计）。
4. B 服 SDK 数据库 schema 可能随版本变化，必须 fail-closed，不做猜测。
5. 实机验收必须在 MuMu 12 之外的至少一种模拟器上复核（可按仓库惯例列为未测）。

## 4. 设计

### 4.1 请求与状态

- 请求新增 `token_source`：`"password"`（默认，保持旧行为）或 `"device"`。
- `token_source="device"` 时：
  - 必须**不带** `credentials`；带了就是 `invalid_configuration`。
  - `access_mode` 只能是 `protocol`（`screen` 不需要账号）。
  - `server` 只能是 `cn-bilibili`；其它服务器在 GUI 侧直接不提供该选项，Python 侧同样拒绝。
  - `account_id`（玩家 ID）仍然是必填，用于 `viewer_id` 校验。
- 旧请求（无 `token_source`）行为完全不变；未知取值一律 `invalid_configuration`。

### 4.2 新模块 `src/pcr_maa/labyrinth/device_token.py`

职责：只读地取出 `uid + access_key + expires`，其余全部 fail-closed。

接口（示意）：

```python
class DeviceToken:
    uid: str          # 只允许数字
    access_key: str   # 只允许 ASCII，长度受限
    expires: int      # 毫秒时间戳
    # __repr__ 不含任何字段值

def read_sdk_token(adb_path, serial, package, *, stopped, log=lambda text: None) -> DeviceToken | str: ...
```

流程：

1. 校验 `adb_path`（复用 [device.py](../src/pcr_maa/device.py) 的 `adb_path_supported`）与 `serial`，不做设备发现。
2. 30 秒总预算，支持停止；每次子进程调用都受剩余预算约束（与 [animation_setting.py](../src/pcr_maa/labyrinth/animation_setting.py) 的 `_ProbeTimeout` 模式一致）。
3. `adb shell id`；不是 root 时 `adb root` + `wait-for-device` 再确认一次。只在需要时请求 root。
4. `adb pull /data/data/<package>/databases/users.db` 到进程私有的临时目录（`tempfile.TemporaryDirectory`），全程二进制、不经过文本解码。
5. 用 `sqlite3` 以只读 URI 打开副本（`file:...?mode=ro`），**只** `SELECT uid, access_key, expires FROM users`；同时校验表存在、列存在、行数与类型；`PRAGMA integrity_check` 失败则重试一次。
6. 校验并返回：`uid` 纯数字 1..19 位且 >0；`access_key` 非空 ASCII、长度 1..4096；`expires` 可解析且大于“当前时刻 + 60 秒”。
7. `finally`：无论成功失败都删除临时目录；错误只转换为固定原因码，不携带数据库内容或异常文本。

### 4.3 协议接入（`protocol.py`）

- `LabyrinthClient.__init__` 新增 `sdk_token=None`（`DeviceToken`）。
- `login()`：
  - `sdk_token` 存在时跳过 `SdkSessionStore` 和 `_password_login`，直接用它进入已有的 `SourceIniIndexRequest → 维护状态 → _login_game(uid, access_key) → viewer_id 校验` 流程。
  - `SdkSessionRejected` 映射为固定的 `device_token_rejected`（不再回退密码），其余错误沿用现有固定原因码。
  - 不写 `SdkSessionStore`；`suspend_for_game()` / `resume_protocol()` 继续只用内存里的 `_sdk_uid/_sdk_access_key`。
  - `ReadOnlyClient` 的构造只为请求机器服务；`DEVICE-ID` 在设备模式下改为 `md5(str(uid))`，保持同账号稳定（密码模式仍为 `md5(username)`）。
- `ProtocolFailure` 新增固定原因码（见 4.5），不改变任何现有原因码含义。

### 4.4 Owner 接入（`owned_runtime.py`）

- 在“动画设置”同一阶段、创建 Maa 控制器之前新增 `_prepare_device_token(server)`：
  - 只在 `access_mode=protocol` 且 `token_source=device` 时执行；
  - 输入 `self.request.connection['adb_path'/'serial']` 与 `server.package`；
  - 成功把 `DeviceToken` 存到 Owner 内存，构造 `LabyrinthClient(..., sdk_token=...)` 时传入；
  - 失败抛 `BatchStopped(原因码)`，在连接、登录和任何输入之前停止。
- 玩家可见日志只写一行固定说明（例如“已从模拟器读取登录令牌，有效期至 …（日期）”），不写令牌、UID 或数据库内容；日期可以写，UID 不写。
- 设备模式下 `request.username/password` 为空，`request.clear()` 行为不变。

### 4.5 失败原因码与玩家文案

| 原因码 | 触发条件 | 建议提示 |
| --- | --- | --- |
| `device_token_adb_missing` | ADB 路径无效或不存在 | 检查设备绑定中的 ADB 路径 |
| `device_token_root_unavailable` | `adb root` 失败或仍非 root | 在模拟器设置里开启 root，或改回账号密码模式 |
| `device_token_stopped` | 玩家停止 | （停止，不提示） |
| `device_token_timeout` | 30 秒预算用尽 | 模拟器无响应，稍后重试 |
| `device_token_database_missing` | 设备上没有 `users.db`，或 `users` 表没有账号行 | 先在这台模拟器打开游戏并完成一次登录 |
| `device_token_stopped` | 读取期间玩家停止（Owner 映射为通用的 `stopped` 结果） | （停止，不提示） |
| `device_token_schema_unknown` | 表/列/类型与预期不符 | 客户端版本可能已变化，请导出日志反馈；本次不猜 |
| `device_token_unreadable` | 复制、打开或完整性校验失败（重试一次后） | 无法读取登录数据，请重试或改用账号密码 |
| `device_token_expired` | `expires` 已过（含 60 秒余量） | 请在模拟器里打开游戏重新登录一次再开始 |
| `device_token_ambiguous` | 多行且无法唯一确定 | 在模拟器里只保留一个已登录账号，或改用账号密码 |
| `device_token_rejected` | 游戏服明确拒绝该令牌 | 请在模拟器里重新登录游戏；本次不会改用密码 |
| `account_mismatch` | 登录后 `viewer_id` 与玩家 ID 不符 | 沿用现有文案（检查玩家 ID 和所选账号） |

### 4.6 多账号选择

`users` 表以 `uid` 为主键，多账号时会多行。首版策略：

1. 1 行：直接使用。
2. 多行：按 `login_time` 取最近一行（实测 `last_login` 是标记位而非时间，因此不使用它）；`login_time` 缺失、不是数字或并列时返回 `device_token_ambiguous`，不逐行试探（避免用错账号触发风控）。
3. 选中后仍由既有 `viewer_id` 校验兜底；不符只报 `account_mismatch`，不重试其它行。
4. 表存在但没有任何账号行（0 行）与没有数据库同样处理，返回 `device_token_database_missing`。

该策略待评审；替代方案是读取 `HeartDatabase.db` 的最新心跳 UID 辅助选择，但会引入额外的隐私字段读取，首版不采用。

### 4.7 GUI（C#，已实现）

- `PcrLabyrinthSettings` 增加按账号保存的设置 `token_source`（默认 `password`，旧配置缺省即密码模式）；`TokenSources` 下拉实际为 `账号密码登录` / `从模拟器读取令牌（需 root）`。
- `PcrLabyrinthView.axaml` 的“账号与服务器”区域新增“登录方式”下拉；设备模式下隐藏账号/密码输入，只保留玩家 ID 输入。
- 切换到设备模式时：清空内存里的账号/密码，并立即重新加密保存凭据（只保留玩家 ID，旧的加密密码被替换为空）；切回密码模式后需重新填写账号和密码。设备模式下不再发送、也不再保存密码。
- `PcrLabyrinthOwner`：请求只在密码模式带 `credentials`；设备模式请求带 `token_source="device"`，不带 `credentials`。新增 `token_probe` 进度（等待上限 45 秒），并把 4.5 的原因码映射为中文提示。CPU 重试条件也认可设备模式。
- 渠道服：`CanUseDeviceToken` 仅为 `cn-bilibili`；切换到其他服务器时自动回到账号密码登录，`BuildStartRequest` 也会拒绝设备模式 + 其他服务器。
- 相关功能限于黎明界协议登录。账号资料读取（`PcrGuideSyncOwner`）仍只走账号密码，设备模式下会明确提示“当前使用从模拟器读取令牌，账号资料读取只支持账号密码登录”，不会静默失败或回退密码。
- 账号库格式与 `docs/gui-source-files.json` 无需新增登记（没有新增 GUI 文件）。

### 4.8 不缓存令牌

每次启动黎明界任务时重新读取一次 `users.db`（20 KB 量级，成本可忽略），令牌只在进程内存里存活到任务结束或 `suspend_for_game()` 之后按现有逻辑复用。这样：

- 不需要新增 DPAPI 缓存格式或迁移逻辑；
- 令牌过期时行为确定（读出来就能看到 `expires`）；
- 不会在 PC 上留下新的令牌副本。

## 5. 测试与验收计划

### 5.1 Python 单测（新增 `tests/test_labyrinth_device_token.py`）

- 假 `runner`（不连真实 ADB）覆盖：root 一次成功、需要 `adb root`、`adb root` 失败、`pull` 失败、超时、停止。
- 合成 SQLite 夹具覆盖：1 行有效、过期、多行（最近登录选中 / 平局 ambiguous）、缺表、缺列、类型错、字节损坏、超大文件、`access_key` 非 ASCII。
- 断言：返回值不含不需要的列；`repr`/日志/原因码不含 `uid`、`access_key`、`expires` 原值；临时目录被删除。
- 断言只读：runner 记录到的命令里没有写文件、`am force-stop`、`start`、`input`、`tap`、`swipe`。

### 5.2 请求与协议单测

- `parse_request`：`device` 不带 credentials 通过；`device` + credentials 拒绝；`device` + 非 B 服拒绝；`device` + `screen` 拒绝；未知 `token_source` 拒绝；旧请求行为不变。
- `LabyrinthClient`：设备令牌路径不调用 `login1/login2`、不读写 `SdkSessionStore`；`SdkSessionRejected` → `device_token_rejected`；`suspend_for_game`/`resume_protocol` 使用内存令牌；`viewer_id` 不符仍为 `account_mismatch`。
- Owner 启动顺序：读取失败发生在控制器连接、登录和任何输入之前；停止原因只出现固定原因码。

### 5.3 GUI 契约测试（C#）

- `token_source` 默认值、按账号保存与回退；设备模式请求不带 `credentials`；密码字段不发送、不重新保存。
- 原因码到中文文案的映射完整（与 4.5 表一致）。
- `docs/gui-source-files.json` 登记新增/修改的 GUI 文件。

### 5.4 离线检查

- 受影响专项：`tests/test_labyrinth_device_token.py`、`test_labyrinth_owned_startup.py`、`test_labyrinth_animation_setting.py`、`test_sdk_session_store.py`、请求解析相关套件。
- 仓库要求：`scripts/verify.py public --jobs 4`、`scripts/verify.py gui`；按 [TESTING_POLICY.md](TESTING_POLICY.md) 只使用合成控制器/假 runner，不发现或连接真实 ADB。

已执行的离线结果（2026-12-15）：

- 新增 `tests/test_labyrinth_device_token.py`（32 项）与 `tests/test_labyrinth_device_login.py`（34 项）；配合 `test_labyrinth_owned_startup.py`、`test_labyrinth_parity_integration.py`、`test_sdk_session_store.py`、`test_labyrinth_restart_policy.py`、`test_labyrinth_screen_run.py` 共 310 项通过。
- 全量公开回归 `scripts/verify.py public --jobs 4`：**通过**（10273 passed、463 skipped、0 failed；回执 `.runtime/verification/20261215T134156.906128Z/result.json`）。
- GUI：`MFAAvalonia.Desktop` 构建通过；`PcrUpdate.Tests` 通过；`PcrLabyrinthCredentials.Tests` 224 项（含新增 10 项设备令牌检查）、`PcrLabyrinthAccounts.Tests` 68 项、`PcrLabyrinthRatings.Tests` 28 项通过。`PcrProfileSwitch.Tests` 在本机停在既有的 `AgentShutdownChecks`（`Owned Agent TCP connection is absent`，本机 TCP 所有者表未列出子进程连接）；主检出旧回执 `rerun-venv-1/2` 同样复现该失败，与本次改动无关，其余项目已手动补跑通过。

### 5.5 实机验收（实施后）

1. MuMu 12 已 root：设备模式读出令牌 → 协议登录 → 核对玩家 ID → 完成一局黎明界；确认全程没有密码输入、没有验证码。
2. 游戏重启刷新令牌后再跑一局，确认“每次重读”能得到新令牌且旧流程不中断（同时记录旧令牌是否仍有效，决定是否需要额外提示）。
3. 未开启 root 的模拟器：用设备模式开始，必须得到 `device_token_root_unavailable` 并在连接前停止；改用密码模式仍可正常开始。
4. 游戏从未在该模拟器登录（`users.db` 不存在）：必须得到 `device_token_database_missing`，不启动游戏、不输入。
5. 令牌过期场景：得到 `device_token_expired`，提示重新登录；重新登录后再开始成功。
6. 证据与验收范围写入 [LABYRINTH_INTEGRATION.md](LABYRINTH_INTEGRATION.md)，发布验收按 `delivery/acceptance.json` 规则执行；不能由离线检查推定实机通过。

## 6. 变更清单（已实现）

| 文件 | 变更 |
| --- | --- |
| `src/pcr_maa/labyrinth/device_token.py` | 新增：root 检测 + 临时副本 + SQLite 只读白名单取值 + 过期/格式校验 + 固定原因码 + `DeviceToken.clear()` |
| `src/pcr_maa/labyrinth/protocol.py` | `LabyrinthClient(..., sdk_token=...)`；设备分支跳过 `_password_login` 与 `SdkSessionStore`；拒绝时 `device_token_rejected` 不回退；`close()` 清除令牌；`DEVICE-ID=md5(uid)` |
| `src/pcr_maa/labyrinth/owned_runtime.py` | `OwnedRequest.token_source`；`parse_request` 校验组合；`_prepare_device_token()` 在控制器前执行；`sdk_token` 传给客户端；日志与清理 |
| `src/pcr_maa/labyrinth/timing.py` | `business_phase` 增加 `token_probe`（否则该进度会被计时过滤而不发出） |
| `tests/test_labyrinth_device_token.py` | 新增 32 项：假 adb runner + 合成 SQLite（可靠/过期/多行/缺表缺列/损坏重试/超时/停止/只读命令/临时副本清理/不泄露） |
| `tests/test_labyrinth_device_login.py` | 新增 34 项：请求组合校验、协议令牌登录/拒绝/恢复、Owner 顺序与失败原因、令牌清理与日志不含令牌 |
| `gui/.../Pcr/PcrLabyrinthSettings.cs` | `TokenSources`/`TokenSource` 按账号保存；`UseDeviceToken`/`UsePasswordLogin`/`CanUseDeviceToken`；切换时清空并重写加密凭据（只留玩家 ID）；请求与校验 |
| `gui/.../Pcr/PcrLabyrinthView.axaml` | “登录方式”下拉；设备模式隐藏账号/密码输入 |
| `gui/.../Pcr/PcrLabyrinthOwner.cs` | 设备请求字段；`token_probe` 阶段与进度；新原因码中文文案；CPU 重试条件 |
| `gui/.../Pcr/PcrGuideSyncOwner.cs` | 设备模式下账号资料读取给出明确不支持提示（不静默失败、不回退密码） |
| `docs/SDK_SESSION_CACHE.md`、`docs/PLAYER_GUIDE.md`、`README.md`、`docs/LABYRINTH_INTEGRATION.md` | 玩家说明与实现记录（未新增 GUI 文件，`docs/gui-source-files.json` 无需改动） |

## 7. 复现与安全提醒

只在本机、本人设备上做只读核查，且先得到设备所有者许可：

```text
adb -s <serial> shell id                          # 应为 uid=2000(shell)
adb -s <serial> root                              # 会重启 adbd；需要模拟器允许 root
adb -s <serial> shell "ls -l /data/data/com.bilibili.priconne/databases/users.db"
adb -s <serial> shell "cat /data/data/com.bilibili.priconne/databases/users.db | wc -c"
adb -s <serial> unroot                            # 恢复
```

注意：

- 不要用 `adb pull` 把数据库留在磁盘上；如果用了，必须立即删除，并在安全的位置删除临时目录（本次探针已按此处理）。
- 不要把 `users.db`、`access_key`、`UID`、`SESSDATA` 或 Cookie 贴进 Issue、日志包或截图；反馈前按 [PLAYER_LOGS_AND_FEEDBACK.md](PLAYER_LOGS_AND_FEEDBACK.md) 检查。
- 未经设备所有者同意，不要在他人的模拟器上执行上述命令。

## 8. 结论

- 技术可行：B 服客户端的 SDK 登录令牌以明文存在 `databases/users.db` 的 `users` 表里，root 后 ADB 只读即可取得；位置、结构、权限、有效期和刷新时机都已在 MuMu 12 上实测确认。
- 改动可控：协议层只需要一个“令牌来源”分支；请求校验、GUI 选项、失败文案和测试是主要工作量；不需要改任何游戏协议语义。
- 安全上确实减少了 PC 侧的密码存储与验证码环节，代价是模拟器 root 门槛和“仍需玩家 ID”的要求；令牌本身仍是有期限的活凭据。
- 已落地（2026-12-15）：Python 读取/协议/Owner、GUI 选项与文案、离线单测与文档；尚未在实机上以设备令牌完成一次协议登录/整局。按仓库规则，实机验收（5.5）完成前不宣称实机通过，也不把它写入发行验收。
- 已知限制：仅 B 服（`cn-bilibili`）；需要模拟器 root（实测走 `adb root`，不是 `su`）；玩家必须已在该模拟器上登录过游戏，令牌过期需重新登录；账号资料读取功能（`PcrGuideSyncOwner`）暂只支持账号密码模式并会明确提示。

## 9. 应用宝渠道服（cn-tencent）设备令牌（2026-12-16）

### 9.1 背景与已证实的链路

应用宝客户端（`com.tencent.tmgp.bilibili.priconne`，11.7.2 / versionCode 354）不走 B 服 `users.db`。它的登录栈是腾讯 YSDK + B 站 UO SDK；微信与 QQ 两条登录路径共用同一 UO `bind.session` 换票，只有 `tencent_type`、账户来源和 token 不同。实测与 APK 反汇编确认：

1. 微信登录完成后，YSDK 的 `UserLoginRet.getAccessToken()`（微信平台取 token type 3）返回 114 字符的真实 `access_token`；`WXUser.access_token` 列是 YSDK 落盘的**加密值**（175 字符，Base64 带换行；解码后 128 字节密文），不能直接当 token 用。真实 token 存在同客户端 `app_webview/Default/Cookies` 的 `.qq.com` `access_token` Cookie 中（与 `openkey` 相同，114 字符）。`UserLoginRet.getPayToken()` 在此路径不参与 UO 换票。
2. 切换到 QQ 登录后（2026-12-16 实测）：`WXUser` 旧行仍在但 `is_active=0`、`access_token/refresh_token` 为空；`QQUser` 的 `qq_user_info` 新增一行 `is_active=1`。YSDK `UserLoginRet.platform=1`，`getAccessToken()` 取 token type 1（对应日志 `Token_QQ_Access`，32 字符，到期时间 1802563936 与 `QQUser.access_token_expire` 一致）；`QQUser.access_token` 列为 65 字符的落盘加密值，不可直接使用。真实 QQ token 同样是 `.qq.com` 的 `access_token` Cookie（32 字符）；此时 `openkey`（32 字符）**不等于** `access_token`，`openid`（32 字符）等于 `QQUser.open_id`。`QQUser.pay_token`/`pay_token_expire` 不用于 UO 换票。切换回微信时反向同理。
3. `WGGameYSdkImp.bindSession` 以当前账户的 `open_id` 为 `channel_user_id`、真实 `access_token` 为 `channel_token`、`tencent_type=weixin|qq`，加 `pf`/`pf_key`（由 `User` 内存对象携带，不进入该请求表单）调用 `BSGameSdkProxyHelper.doGetBSOpenId` → `BSGameSdkProxyApi$8.doRequest`：`POST https://l1-uosdk-api.biligame.net/api/client/bind.session`。
4. 请求表单由 `defaultQueryParams()` 与 `getLoginParams()` 组成（`app_id`、`cp_id`、`channel_id`、`oaid`、`udid`、`channel_sdk_type=udid`、`sdk_version=3.5.6`、`bd_info`、`bd_id`、`oldBuvid`、`curBuvid`、`channel_sdk_version=1.9.0`、`timestamp`、`auth_stats`、`channel_user_id`、`channel_token`、`channel_username`、`tencent_type`、`age`），另由 `SignUtils.addSign` 对非空值按键名排序、拼接所有值后接 `BSGameInfo.appkey`（manifest `BILIGAME_APPKEY` → `appkey`）做 MD5 得 `sign`。签名排除 `item_name`、`item_desc`、`feign_sign`、`token`、`sign`、`appkey`。请求头 `User-Agent: Mozilla/5.0 UO-SDK-Client`、`X-Game-Trace-Id`、`X-Game-Request-Id`。
5. 成功响应 `code=0`，顶层 `user_id` 是 22 位数字（与 `uo_sdk_config_data.xml` 的 `user_account_uid`/`SP_KEY_UID` 一致），`session_id` 是 32 字符 ASCII。`parseOpenId` 把 `session_id` 写入 `User.sessionid`；`MainActivity.onLoginSuccess` 把 `{"uid": User.userID, "token": User.sessionid}` 内存传给 Unity，即游戏的 `uid`/`access_key`。
6. 实测：微信登录时用这两个值走 `ToolSdkLoginRequest` 及后续 `CheckGameStartRequest`/`LoadIndexRequest`/`HomeIndexRequest` 成功；QQ 登录同样通过 `ToolSdkLoginRequest`（uid/session 被接受）和 `CheckGameStartRequest` 的登录校验，但该测试 QQ 账号尚未完成教程，停在既有的 `tutorial_incomplete` 规则，未继续到索引（见 9.6）。

### 9.2 数据来源与最小读取

新增模块 `src/pcr_maa/labyrinth/tencent_token.py`。root 后只拉取以下文件到进程私有临时副本，解析后立即删除，全程不写设备文件、不启动或停止游戏、不发送输入：

| 文件 | 只读取的字段/用途 |
| --- | --- |
| `app_webview/Default/Cookies` | 只查询 `host_key IN ('.qq.com','qq.com') AND name='access_token'` 的 `value`，要求恰好一行且为非空 ASCII；**不读** `.bilibili.com` 的任何 Cookie（含 `SESSDATA`、`buvid`），也不读其它域名。 |
| `databases/WXUser`（表 `wx_user_info`） | `open_id`、`access_token_expire`（秒，转毫秒）、`nickname`、`is_active`；不读取 `access_token`/`refresh_token`/`pf`/`pf_key` 等列。文件不存在按空处理。 |
| `databases/QQUser`（表 `qq_user_info`） | 同上的 `open_id`、`access_token_expire`、`nickname`、`is_active`；不读取 `access_token`/`pay_token`/`pay_token_expire`/`pf`/`pf_key` 等列。文件不存在按空处理。 |
| `shared_prefs/device_data.xml`（`bd_info_cache` JSON） | `udid`、`bd_id`、`old_buvid`、`cur_buvid`、`oaid`，以及原始 JSON 字符串作为 UO 的 `bd_info`。这些是设备指纹信息，只随登录请求发给固定 UO 域名，不写入日志或诊断包。 |

两张账户表合并后，只在**恰好一个** `is_active=1` 行时选中它（当前平台决定 `tencent_type=weixin|qq`）；没有 active 行返回 `device_token_database_missing`，多于一个返回 `device_token_ambiguous`。有效期取选中账户的 `access_token_expire`（YSDK token 到期时间，扣减 60 秒余量）；过期直接返回 `device_token_expired`，不发送换票请求。返回的 `DeviceToken`：`uid`=响应 `user_id`（1..32 位纯数字，本客户端实测 22 位），`access_key`=响应 `session_id`（非空 ASCII，1..4096），`expires`=上述毫秒时间戳。

固定请求身份来自应用宝 11.7.2（354）manifest/resources：`app_id=4058`、`cp_id=1`、`channel_id=48`、`sdk_version=3.5.6`、`channel_sdk_version=1.9.0`、`BILIGAME_APPKEY`（见模块常量）。客户端升级改变这些值或签名规则时，换票会失败为 `device_token_exchange_failed`，不猜测重试；仍可显式改用账号密码或 UID+access_key 登录。

安全边界：

- 应用宝微信（`tencent_type=weixin`）与 QQ（`tencent_type=qq`）登录路径均已校准（2026-12-16 实测）；手机号登录/其它腾讯登录方式未实现，`PhoneUser` 不读取。没有 active 的 `WXUser`/`QQUser` 行时按未登录处理。
- Cookie 中只有 `.qq.com` 的真实 YSDK `access_token` 被读取；微信场景它与 `WXUser.access_token` 的关系已由 YSDK 反汇编（`zm.e`：DB 的 `b` 字段解密后为 type 3 token）与游戏日志（`Token_WX_Access` 114 字符）交叉确认；QQ 场景以日志 `Token_QQ_Access`（32 字符）、`access_token_expire` 与成功换票实测确认，不能改读 `openkey`（QQ 下二者不同）。
- 模块不记录 `open_id`、Cookie token、`session_id`、`user_id` 或响应正文；所有失败仅返回固定原因码；`repr(DeviceToken)` 为 `<redacted>`；临时目录由 `TemporaryDirectory` 必然清理。
- 不写 `SdkSessionStore`/DPAPI，不缓存到本机；令牌只在 Owner 内存中活到任务结束或登录成功即清除。
- 与 B 服共用 `DeviceToken` 与“一次读取、失败即停、密码模式下显式回退”的规则；本渠道设备模式失败不静默改用密码。

### 9.3 失败原因码

沿用 B 服原因码 `device_token_adb_missing`、`device_token_root_unavailable`、`device_token_stopped`、`device_token_timeout`、`device_token_database_missing`、`device_token_schema_unknown`、`device_token_unreadable`、`device_token_expired`、`device_token_ambiguous`、`device_token_rejected`（网关拒绝最终 session_id/令牌）；新增：

| 原因码 | 触发条件 | GUI/玩家提示要点 |
| --- | --- | --- |
| `device_token_exchange_failed` | UO `bind.session` 网络失败/非 200/非 JSON/`code != 0`/缺或非法 `user_id`/`session_id`（包括签名错误、token 被 UO 拒绝） | 未能用模拟器里的微信或 QQ 登录状态换取应用宝渠道登录令牌；请确认网络正常、在游戏里重新登录一次后再开始，或改用账号密码登录。 |

原因码到中文提示的映射在 `PcrLabyrinthOwner.cs`；GUI 的 `token_probe` 阶段仍为 45 秒等待上限，模块默认总预算 30 秒（其中 HTTP 最长 15 秒）。

### 9.4 代码接入

- `protocol.py`：`LabyrinthClient(..., sdk_token=...)` 允许 `cn-bilibili`（UID 1..19 位）与 `cn-tencent`（UID 1..32 位）且只允许空账号/密码；`cn-tencent` 设备模式跳过 `channel_credentials_invalid` 校验；`login()` 优先使用 `device.uid/access_key`，再走 `SourceIniIndexRequest → 维护状态 → _login_game → viewer_id 校验`；`_login_game` 对 `cn-tencent` 仍强制 `before_game_login` 的 `am force-stop` 证明；`DEVICE-ID=md5(uid)`；设备令牌被拒时 `device_token_rejected`，不回退密码或缓存；`close()`/成功后清除令牌。
- `owned_runtime.py`：`parse_request` 的 `token_source=device` 接受 `cn-bilibili` 与 `cn-tencent`（仍拒绝带 `credentials`、`screen` 与其它渠道）；`_prepare_device_token(server)` 在控制器前按 `server.server_id` 选择 `device_token.read_sdk_token`（B 服）或 `tencent_token.read_tencent_token`（应用宝）；任一固定原因失败以 `BatchStopped(code)` 在连接/动画/登录前停止；成功日志仅说明来源，不含值。
- GUI：`PcrLabyrinthSettings.SupportsDeviceToken` 支持 `cn-bilibili` 与 `cn-tencent`；登录方式下拉保留两项，切换到应用宝且选择设备模式时清空并只持久化玩家 ID，请求为 `token_source=device`、不带 `credentials`；切到不支持渠道自动回密码模式；`LoginHint`/下拉提示说明应用宝会读取微信或 QQ 登录态并向渠道换取令牌。`PcrLabyrinthOwner.cs` 增加 `device_token_exchange_failed` 文案。切换到设备令牌模式（以及设备模式保持时切换服务器/账号）后，GUI 立即用当前所选 ADB 目标做一次 root 预检：与 worker 相同的 `adb shell id → adb root → wait-for-device → adb shell id`；检查中/成功/失败结果写在该区域的登录凭据状态文字里（不弹模态框），未选择有效 ADB 目标时提示先选择设备，切回账号密码或更改目标后丢弃过期结果。无论预检结果如何，开始任务时 worker 仍执行原检查。账号资料读取（`PcrGuideSyncOwner`）仍只支持账号密码模式并明确提示。

### 9.5 离线检查

- 新增 `tests/test_labyrinth_tencent_token.py`（32 项）：假 adb `runner` + 临时目录合成 SQLite/XML 夹具 + 假 HTTP `post`；覆盖成功读取与签名、只读命令与临时副本清理、root 失败、缺文件/缺 Cookie/无账号、过期/非法有效期、schema 异常、多账号歧义、HTTP/业务码/响应结构失败、停止与超时、无 ADB 路径、非法包名，以及 `repr` 不泄露值；另有 QQ 激活态选择、QQ 过期、双平台同时 active 歧义、单个账户库缺失可回退另一平台、全部 inactive 等用例。
- 更新 `tests/test_labyrinth_device_login.py`（52 项）：请求解析允许 `cn-tencent` 设备模式；协议层 22 位 uid 通道设备登录、跳过密码/缓存、清理令牌、`DEVICE-ID=md5(uid)`、非法 uid 拒绝；Owner 对应用宝选择 `read_tencent_token`（不调用 B 服读取器）、前置停止顺序、全部 `TENCENT_REASONS` 的提前停止、日志不含值。
- 离线回归（2026-12-16，含 QQ 支持复跑）：`tests/test_labyrinth_tencent_token.py`、`test_labyrinth_device_login.py`、`test_labyrinth_device_token.py`（32 项）共 116 项通过；加 `test_labyrinth_channels_parity.py`、`test_labyrinth_owned_startup.py`、`test_labyrinth_animation_setting.py`、`test_sdk_session_store.py`、`test_labyrinth_restart_policy.py`、`test_labyrinth_screen_run.py` 共 425 项通过。
- GUI `PcrLabyrinthCredentials.Tests` 增加：`cn-tencent` 可启用设备令牌、设备请求不带凭据且保留玩家 ID、选择与玩家 ID 跨重启保留、切到不支持的渠道自动回密码模式；以及切换设备令牌模式时立即 root 预检（假 runner 注入，验证无 ADB 目标提示、失败/成功状态、切换服务器复检、切回密码后丢弃过期结果）；本轮通过 248 项。实机辅助函数 `PcrLabyrinthRootCheck.RunAsync` 另行在 MuMu 12 上验证：从普通 shell 自动 `adb root` 后返回 rooted；无效 ADB 目标返回连接失败提示，缺失 adb.exe 返回 ADB 缺失提示。`MFAAvalonia.Desktop` 构建、`PcrUpdate.Tests`（含 startup-actions）、`PcrLabyrinthAccounts.Tests` 68 项、`PcrLabyrinthRatings.Tests` 28 项通过。`scripts/verify.py gui` 在本机仍在既有的 `PcrProfileSwitch.Tests` → `AgentShutdownChecks`（`Owned Agent TCP connection is absent`）处中止，与本次改动无关（2026-12-15 记录同样失败）；其余上述项目已手动补跑通过。
- 全量公开回归 `scripts/verify.py public --jobs 4`（QQ 支持复跑）：**通过**（4 个分片合计 10715 passed、463 skipped、0 failed；回执 `.runtime/verification/20261216T035701.258414Z/result.json`）。

### 9.6 实机验证（2026-12-16，MuMu 12 / Android 12）

仅本地 ADB 与模拟器上已登录的微信/QQ 游戏账号；不写设备文件、不输入点击、不把任何真实凭据写入仓库或文档：

1. 设备 `127.0.0.1:16384` 上 `adb root` 后，`tencent_token.read_tencent_token(...)`（新实现）返回 `DeviceToken`：`uid` 长度 22、`access_key` 长度 32、`expires` 在当前有效期内，耗时约 0.8 秒；`repr` 为 `<redacted>`。
2. 以该 `DeviceToken` 构造 `LabyrinthClient('', '', server='cn-tencent', sdk_token=..., before_game_login=...)`；登录前回调先用 `am force-stop` 关闭应用宝并确认进程已退出；随后 `login(expected_viewer_id)` 返回 `LOGIN_OK`，耗时约 1.5 秒，`phase=protocol`、`viewer_id` 与期望玩家 ID 一致、返回 `LoadIndexResponse`。
3. 实现前的一次性探针先复现了同一链路（见 9.1）；实现后的模块复测同样成功。最终登录只使用 UO 换得的 `uid`/`session_id`；腾讯 `access_token` 只用于 UO `bind.session` 换票，不直接提交给游戏网关。
4. 验证后已重新拉起游戏到 `MainActivity`、`adb unroot` 回到普通 shell、删除全部临时副本；仓库无真实凭据。
5. **QQ 登录复核（2026-12-16 08:16 之后）**：模拟器上切换为 QQ 登录后，`WXUser` 旧行变为 `is_active=0`/空 token，`QQUser` 的 `qq_user_info` 有唯一 active 行（`access_token_expire` 约 60 天后）；Cookie `.qq.com access_token` 为 32 字符且不再等于 `openkey`。实现后的 `read_tencent_token` 自动选中 QQ 行，返回 `DeviceToken`（uid_len=22、key_len=32、expires 约 60 天后，耗时约 1.5 秒）；调用 `LabyrinthClient('', '', server='cn-tencent', sdk_token=...)` 并在 `before_game_login` 中 `am force-stop` 后，`ToolSdkLoginRequest` 与 `CheckGameStartRequest` 均被游戏网关接受，随后返回既有的 `tutorial_incomplete`——该测试 QQ 账号尚未完成教程，因此本次没有继续到 `LoadIndexRequest`/索引。这个结果不是 token 被拒（`device_token_rejected`）或换票失败。验证后已再次把游戏拉起到 `MainActivity`、`adb unroot` 并删除临时副本。

**验证范围**：微信登录验证到游戏服务器登录并返回索引；QQ 登录验证到网关接受 `ToolSdkLoginRequest` 并通过 `CheckGameStartRequest`，因测试账号教程未完成停在 `tutorial_incomplete`。两者都未跑一整局黎明界，也未覆盖游戏重启后的自动刷新/旧 session 是否立即失效、手机号登录、非 MuMu 模拟器、未 root/未登录/过期/换票失败等实机场景。这些按 9.3 的固定原因码与 5.5 的实机验收清单单独验收；离线测试不代替实机整局验收。

### 9.7 已知限制

- 仅应用宝 11.7.2（354）+ 微信或 QQ 登录已校准；手机号登录未实现；客户端更新可能改变 app 标识/签名或登录态保存方式。失败即停止并提示，不静默回退密码。
- 依赖 YSDK `access_token` 有效期（微信实测约 2 小时，QQ 实测约 60 天；游戏运行时可能自动刷新）；过期需先在游戏里重新登录/刷新。UO `session_id` 的实际到期与是否能代替游戏内登录会有服务端策略变化，本次未测长期复用或整局。
- 读 Cookie 仅限 `.qq.com` 的 `access_token`（为换票所必需）；与 B 服文档“不读 WebView Cookie”的边界不同，应用宝只读此一项、绝不读 `.bilibili.com`/SESSDATA。若玩家不接受读取该 Cookie，使用账号密码或 UID+access_key 模式。
- 账号资料读取（`PcrGuideSyncOwner`）与其它渠道服仍不支持设备令牌；`cn-tencent` 设备模式下需先关闭并重启游戏后由程序在登录时再次强制关闭（与其它敏感渠道相同）。
