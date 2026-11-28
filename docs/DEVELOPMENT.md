# 开发与验证

在包含 `pyproject.toml`、`src/`、`gui/` 和 `.github/` 的 Git checkout 根目录工作；所有命令的工作目录均为该目录。不要在安装目录开发，也不要把不同历史源码树的文件直接覆盖到一起。

## 正式发布验收

发布前，用上一正式版的独立安装分别测试增量包和完整包，核对数据保留和回滚结果。将验收过的 CI 候选包记录在 `delivery/acceptance.json`，再推送正式标签。GitHub Actions 接手后本机即可关机，云端检查通过后会自动发布。

### 常规发布后的核对

1. GitHub Releases 的最新稳定版标签与本次发布的标签一致。
2. `SHA256SUMS.txt` 列出的附件齐全，GitHub 显示的附件 SHA-256 与清单一致。
3. 从公开的 `releases/latest/download/update-index.json` 读取更新索引，用上一正式版的安装清单核对选包结果。目标版本应为本次发布，选中的应是从上一正式版升级的增量包。

以上三项通过即完成常规核对。只有更新器、打包逻辑或下载流程有改动，或者玩家反馈升级失败时，才用上一正式版的独立安装从公开入口完整升级一次，验证下载、安装、重启和数据保留。

## 版本与发布边界

从 v0.2.0 起，客户端、发布标题和下载文件名统一使用公开版本号。后续修复依次发布为 v0.2.1、v0.2.2。Git 标签沿用 `v` 前缀。每次发布仍须递增清单中的整数 `revision`，供已安装的客户端检查更新和校验补丁。

v0.2.2 使用内部修订号 90。正式 v0.2.1 使用增量包 `Maa-PCR-v0.2.1-to-v0.2.2.patch.zip`。其他受支持的旧版由更新器选择完整包。

`scripts/release_baselines.py` 记录当前发布版本、上一版修订号和正式清单的 SHA-256。构建和封版使用 `--release-baseline` 读取同一份配置。Windows 工作流先核对源码版本和基线，再安装构建依赖、运行测试。

- `pyproject.toml` 是 Python 项目的版本元数据。
- `scripts/build_release.py` 的 `--version`、`--revision` 决定候选包身份；当前默认值对应上述源码版本，不代表修改后的源码已经正式验收。
- `package-manifest.json` 的 `update.version` / `update.revision` 决定玩家实际安装版本；MFAAvalonia 的 2.16.x 是上游 GUI 组件版本。
- `delivery/acceptance.json` 只证明其中修订号对应的精确提交和载荷。新改动不得借用旧验收晋级；后续正式发行需要新的修订号、候选及受影响验证。
- 已发布范围见 [发布说明](RELEASE_STATUS.md)，历史记录保留当时的版本，不批量替换。

R67 整合半截卡片、开局衔接修复和全部 11 组上游功能。新包绑定本版 CI 和升级验收；已有真实游戏验证边界保持，旧验收和跳过项不能代替本版结果。

## 当前整合范围

2026-10-22 的公会战候选已接入当前主线源码，保留 R62 启动、更新器与极难节点修复，以及 R63 运行反馈、目标摘要和保存状态。界面入口显示“公会战”，内部配置标识仍为 `pcr-agent-v1`。作业和图片首次进入或展开时才加载，切页复用已有控件。

本次发行验证使用离线夹具和隔离安装，不覆盖现用 R63 测试版或操作游戏。真实校准清单仍为空，单次模拟在执行前停止，正式出刀和补偿生产入口继续关闭。当前操作流程与待验范围见[公会战作业](PCR_AGENT_CLAN.md)。

2026-11-21 新增第四个固定配置“打轴器”，内部标识为 `pcr-axis-v1`：从训练场“魔物详情”页挑战→按保存的五人重建编队→战斗开始→暂停菜单设置开局 SET/倍速/AUTO→读回后返回战斗。2026-11-22 开放第二期战斗内轴执行：连续轮询战斗 HUD，按轴表逐行确认记录秒数上该角色的 UB 已由 AUTO／SET 自动释放（程序不点按 UB 卡片），再经暂停菜单整页读回应用该行 SET／AUTO；BOSS 行到秒后延迟约 100ms 再应用状态；轴走完后读 RESULT 页并点“下一步”返回训练场列表。战斗内执行只允许 1x／2x，4x 与剩余秒数超过 85 的步在开始前拒绝；没看到 UB 释放、读回不明或战斗提前结束都会立即暂停战斗并弹窗通知，不补点。断线恢复仍未开放；配置、校准资源、执行边界和验证见[打轴器](PCR_AXIS_RUNNER.md)，校准结论、时序测量与实机记录见[第二期记录](PCR_AXIS_RUNNER_STAGE2.md)。

2026-11-23 打轴器战斗监测热读链路提速（离线验证，待实机复验）：`native.run` 的作业完成轮询由 50ms 改为 5ms（保留 90 秒预算、检查截止时间与 stop 检查）；`MONITOR_SLEEP` 由 50ms 改为 5ms；战斗 tick 的页面标签改为 `AxisCharacters._battle_page` 用同一校准模板／ROI／阈值本地匹配，不再每次 tick 嵌套一次原生识别（结果页检查仍走原生 OCR）。UB 判定阈值、失败即停、证据字段、4x 拒绝与 85 秒上限均不变。离线回放与验证边界见[第二期记录](PCR_AXIS_RUNNER_STAGE2.md)「热读链路提速」。

2026-11-24 打轴器战斗时钟增加 NCC 灰度相关门控（`AxisCharacters._clock_seconds`）：缓存上次成功 OCR 的读数与校准时钟 ROI 内缩区域的灰度裁剪，归一化互相关 ≥0.9 时复用读数，否则重新 OCR，读取失败不写入缓存；`axis_evidence` 增加 `clock_reads.hits/misses` 计数。同日 GUI Owner 2x 四次实机跑通 12/12 步（19:12：322 ticks、平均 376.3ms、读数间隔 p50 386ms、此前 510ms；19:52 与本地公开回归并发，不能直接比较，其日志显示整 ROI 像素门控只跳过 ~4%；20:18：字形掩码门控跳过 20%；20:47：NCC 门控命中 270/375 = 72%，平均 313.9ms、读数间隔 p50 303ms、时钟 OCR 339→110 次）；dev 1x／2x 复验仍待做，详见[第二期记录](PCR_AXIS_RUNNER_STAGE2.md)「热读链路提速后的实机记录」。

2026-11-26 打轴器起始页扩展为“目标 BOSS 的魔物详情页（有‘挑战’按钮）”，训练场与公会战模拟战均可开始（离线验证，待实机复验）：起始页判定不再依赖训练场才有的“第 N 阶段”标签，改为“魔物详情”标题＋“挑战”按钮；识别到“行会模式”即走会战模拟战链路，要求编队页确认是模拟战编队后才继续——警告行“！设定为模拟战。”（允许前导警告符号并扩大 ROI）或“模拟战开始／开始模拟战”按钮任一命中即可（正式战／实战编队两个标记都读不到，直接拒绝且不发开战输入）；编队页开始按钮同时接受“战斗开始”“模拟战开始”“开始模拟战”；结果页沿用原 RESULT 页字段（会战模拟战结果页实测同版式）；点“下一步”后训练场确认训练场列表、会战模拟战确认会战页面（会战页面用会战校准的只读标签识别，点击仍只用打轴器校准）。检查覆盖真实会战模拟战保存帧上的起始页／编队页／结果页识别、会战模拟战完整流程与会战正式战拒绝；见[打轴器](PCR_AXIS_RUNNER.md)「起始页与会战模拟战」与[第二期记录](PCR_AXIS_RUNNER_STAGE2.md)「起始页扩展」。

2026-11-25 打轴器支持多配置（离线验证，待 GUI 实机核对）：页面顶部新增“配置”栏，可下拉选择、新建、重命名和确认删除；配置列表保存在 `config/axis-runner/library.json`，每个配置仍是原有的轴文档格式，位于 `config/axis-runner/<16 位编号>.json`，最多 50 个。切换配置时当前未保存的修改自动暂存为草稿（草稿不满足开始确认）；开始任务只读取当前选中的配置。旧版单个 `config/axis-runner.json` 在首次修改时原样导入为“默认配置”，旧文件保留作回滚副本。读取配置列表不写盘；保存、新建、重命名、删除和切换都沿用原摘要核对、原子替换与写后读回，其他窗口并发修改时拒绝覆盖。检查覆盖新建/重命名/切换/删除、旧文件导入、别名与编号校验、并发修改拒绝、缺失/草稿配置拒绝开始，以及页面顶部配置栏和切换自动暂存；见[打轴器](PCR_AXIS_RUNNER.md)「多配置存储」。

2026-11-27 打轴器轴表改为触发列与跳秒行（离线验证，待实机）：轴顺序编辑器改为“剩余 | UB/跳秒（触发列）| ⑤④③②① | AUTO | 操作”，每行触发格二选一——弹窗选本队五人之一（记录角色，不是号位），或选“跳秒”并填延迟毫秒（默认 200，范围 200～1000，步进 50）；开局行触发格固定“---”。号位格只显示 ○／×（SET ON／OFF，本步执行后的状态），AUTO 开/关，操作列只剩“删除”（开局行“固定项”），角色身份只在表头出现，BOSS 概念从界面移除。保存格式升为 `version: 2`：`axis` 每步新增 `delay_ms`（角色行 `null`，跳秒行 200～1000 整数）；读取旧 `version: 1` 文档时自动迁移——`unit_id` 为 0 的 BOSS 行补 `delay_ms: 200`、版本升 2，原确认摘要失效需重新“核对并保存”，旧实现固定约 100 ms 延迟改为默认 200 ms 属轻微行为变化；`library.json` 多配置结构不变。执行上跳秒行（`unit_id` 为 0 + `delay_ms`）不核对 UB，到记录秒后等待 `delay_ms`（墙钟毫秒）再暂停应用 SET／AUTO，取代原 BOSS 标记行；执行请求的轴步同步新增 `delay_ms`，执行摘要 `boss_steps` 改名 `delay_steps`；失败即停、4x 拒绝与 85 秒上限不变。延迟是墙钟时间，2x 下 1000 ms 约等于 2 游戏秒，同秒后续行可能被越过，仍按“越过即停、不补点”，建议跳秒行放在该秒最后一行。检查覆盖轴契约的 `delay_ms` 规则与 v1→v2 迁移、请求摘要 `delay_steps`、跳秒行延迟后应用状态与界面结构（触发列、○／×、开局行“---”、无 BOSS 列）；仅离线验证与 GUI 构建，未实机。见[打轴器](PCR_AXIS_RUNNER.md)「界面与保存」「保存格式」与[第二期记录](PCR_AXIS_RUNNER_STAGE2.md)「轴表改为触发列与跳秒行」。

2026-11-27 打轴器战斗内超时改为按读秒判断（离线验证，待实机）：删除 `BATTLE_BUDGET_SECONDS = 300` 墙钟预算。实机 19 步轴（每步都改 SET／AUTO）在 0:34 被该预算打断——8 次暂停占 90.3 秒、非暂停的 209.5 秒里读秒只推进 52 游戏秒（UB／技能演出停表叠加，最长一次停在 0:37 约 17 秒），而下一步正是 33 秒②号位的 UB；预算无法覆盖“每步暂停 + 演出停表”的轴。现在战斗内不设总时长上限，读秒连续 `BATTLE_STALL_SECONDS = 60` 秒没有新秒才以 `axis_runner_axis_stalled` 停止（疑似卡住或掉线），整次任务仍由 Owner 授权时限（打轴器 1800 秒）兜底；失败现场（暂停 + 弹窗）与其它失败语义不变。检查覆盖慢轴墙钟跨过旧 300 秒仍继续、读秒停滞 60 秒停止（角色行与跳秒行），以及新停止原因的玩家文案。见[打轴器](PCR_AXIS_RUNNER.md)「战斗内轴执行」与[第二期记录](PCR_AXIS_RUNNER_STAGE2.md)「关键技术事实与风险」。

2026-11-28 打轴器 UB 发动确认改为“槽清零 + 落点重读秒 + 前 1 秒延迟接受”（实机两轮 2x 通过）：实跑出现两种被漏判的发动。其一是发动那一帧的右上角读秒来自 NCC 缓存：2026-11-28 00:09 第 6 行（45 秒、碧 134601）的槽在两次都读到 `0:46` 的帧上 `0.504→0.000`，轴记录 45 秒，程序按“两次读数必须包住记录秒”丢弃并在 44 秒停止；同一轴 00:02 那次同一序列跨 `46→45` 即通过，底层日志（`debug/maafw.log`）里 00:09 的 `0:46` 确是上一次真实 OCR 的沿用。其二是一次 31 秒行的发动跌幅小于阈值：2026-11-28 01:47／01:51 两次 2x 实跑都在第 10 行（31 秒、格蕾丝 133001）停止，两次读数逐位一致（确定性模拟）——`0:32` 时槽为 `0.218`，进入 `0:31` 的那一帧直接 `0.000` 并保持整个冻结秒，`0:30` 回充；同一帧其余槽同时抬升（TP 回复效果的形状），采样跌幅只有 0.218 < `GAUGE_RELEASE_DROP` 0.25，因此从未被当作发动。修正：`AxisCharacters.read_tick` 在任意槽位满足发动签名时绕过 NCC 缓存对同一帧重读时钟（`clock_fresh`／`drop_slot`／证据 `clock_reads.fresh`）；`_gauge_released` 新增“空槽复位”签名（当前 ≤0.08 且相对上一 tick 仍下降 ≥0.12 也算发动，原 ≥0.25 判据保留，闪光确认不变）；`_monitor_row` 把“记录秒前 1 秒、已确认、且记录秒内没有新发动”的一次接受为发动并记入 `axis_evidence.early_releases`（不是无条件放宽 `target±1`）。另新增只读探针 `scripts/axis-capture-backends.py`（输入方式 `None`，不发点击）对 Encode／RawWithGzip／RawByNetcat／MinicapStream／EmulatorExtras 做截图后端 A/B，输出每帧耗时、速度测试选中的后端、帧与时钟裁切，`--ocr` 时还用离线回放跑同一帧的 `AXBattleClock`／`AXBattleTick`。检查覆盖记录秒前 1 秒接受、记录秒内优先记录秒、落点强制重读秒、空槽复位被接受与小幅非空下降不算发动；263 个轴相关离线用例通过。实机 2x 两轮 19/19 步 complete、平均 tick 约 302 ms（`run-72926541f5a3421fac25a1e2c1c77541`、`run-08656206241e42a98d6c4a5988976bc4`），其中第一轮第 10 行的 `0.218→0.000` 在 `0:31` 被正常接受。见[打轴器](PCR_AXIS_RUNNER.md)「战斗内轴执行」与[第二期记录](PCR_AXIS_RUNNER_STAGE2.md)「记录秒前 1 秒的发动确认」。

2026-11-28 打轴器移除渠道选择并改为按输入焦点识别前台（离线验证，待 GUI 核对）：打轴器只从游戏内魔物详情页开始，不启动或导航游戏，登录界面和渠道与执行无关，因此不再判断服务器。打轴器页只保留“多显示屏映射校验”和“保存设置”；导出配置里的 `app_package` 只保留草稿值以通过格式校验，不再用于识别前台。启动时的映射读取改为从 `dumpsys activity`／`dumpsys input` 的当前输入焦点反推前台组件，再复用原有严格的前台记录、输入焦点、物理显示屏校验；日常、黎明界和公会战的渠道选择与固定包名校验不变。检查覆盖任意包名（含渠道服全限定 Activity）的前台组件反推、焦点缺失或歧义时拒绝，以及打轴器导出不带渠道历史身份；同页重复说明也已压缩：顶部设置卡不再重复操作流程，页面只保留一行用法（选择五人和轴表、核对保存后开始、开始前停在魔物详情页），载入/保存状态不再复述流程。仅离线验证与 GUI 构建，未实机。

2026-11-28 截图后端 A/B 实机完成（只读探针，未发输入；六轮覆盖 1x／2x／4x 与 cut-in 全屏闪光）：同一台 MuMu 12（实例 0、1280×720）上逐后端单独请求 Encode／RawWithGzip／RawByNetcat／MinicapStream／EmulatorExtras，并把抓到的帧交给生产打轴 pipeline（`AXBattleClock`／`AXBattleTick`）离线读数。结论：**EmulatorExtras（MuMuPlayerExtras）p50 6.2–7.0ms、无损**（与 ADB 截图在静态 UI ROI 逐像素一致，mean=0／max=0），且暂停 HUD、1x cut-in 闪光、2x、4x 下时钟与 HUD 读数全部正常；RawWithGzip 仍是 p50 171–212ms（当前产品默认），RawByNetcat 同量级且更不稳（单轮 max 695ms），MinicapStream 11.8–15.9ms 但为有损 JPEG 且有静屏旧帧风险（同区域 mean 5–7、UB 槽差 ≤0.009），Encode 最慢（265–355ms）。按 2x／4x 采样换算，换 EmulatorExtras 后 tick 可降到约 100–110ms，是 4x 的现实前提；生产入口、extras 配置与证据口径仍需另行落地。探针（`scripts/axis-capture-backends.py`）本轮修正了三处：新增 `--mumu-*` 让 EmulatorExtras 能带上厂商配置、把 50ms 轮询换成 1ms 有界轮询（否则快后端被压到 50ms 地板）、`--ocr` 改为绑定生产 axis pipeline 后再读（此前普通 resource 没有轴节点，读数恒为空）。代表性帧归档到 `tests/data/axis-capture-backends-20261128.json` 及其 PNG，完整数据与各后端说明见[截图后端 A/B](CAPTURE_BACKENDS.md)。

2026-11-28 打轴器新增 MAA 级截图方案（GUI 离线验证 + 玩家实机切换方案跑通）：截图方案属于 MAA/控制器配置，放在打轴器页面顶部的 MAA 设置卡（与“多显示屏映射校验”“保存设置”同一张卡），**不再写入轴文档**——轴文档保持 `version: 2`、执行请求不变；设置保存在 `PcrPlayerSettings` 的 `screenshotBackend`（默认 `raw-gzip`），改完点“保存设置”生效，Owner 在创建控制器前读取。四个模式：`raw-gzip` 保持原 Encode|RawWithGzip 兼容对；`emulator-extras` 是模拟器原生截图，按所选设备 adb.exe 位置与配套文件自动识别 MuMu 12／LDPlayer 9／Androws（MuMu 12 已验证；LDPlayer 9／Androws 预配置但未经本机验证），识别或解析异常在输入前停止且不回退到其它后端；`minicap-stream`／`raw-netcat` 用单方法 mask 并要求默认显示屏；`encode` 作兼容兜底。开发中间格式 `version: 3` 的旧轴文档读取时降级到 `version: 2` 并作废旧确认。截图性能 sidecar 改为记录实际请求 mask、允许方法和实际后端。后端名单、默认值、设置下拉顺序与 MaaFramework 截图掩码集中在 `src/pcr_maa/capture_backend.py` 与 `PcrCaptureBackends.cs`，后续其它配置验证后可复用同一设置。方案的后端实测与风险见[截图后端 A/B](CAPTURE_BACKENDS.md)。检查：Python 轴契约/执行器/入口 271 项通过；GUI 构建通过，`PcrProfileSwitch.Tests --axis-only` 轴执行契约 142 项、方案库 72 项、页面 122 项通过，捕获性能检查 44 项、渠道配置检查 139 项通过；完整 GUI 套件在把开发 Python 指向真实解释器时通过（`.venv/Scripts/python.exe` 的 venv 启动器会让 Agent TCP 归属检查因 PID/作业归属误判而失败，属本机环境问题）。玩家随后在实机上切换不同截图方案跑了几轮轴，未发现问题。

2026-11-28 打轴器 `axis_request_fields_invalid` 实机报错排查（构建错位 + 测试回归修复）：玩家在 14:45／14:46 连续启动打轴器，Agent 在进入任何设备输入前拒绝请求（`.runtime/alpha-agent/entry-*.json` 记录 `axis_request_fields_invalid`；`.runtime/alpha-agent/server-*/maafw.log` 里 `custom_action_param` 多出 `capture_backend`，该次只有截图读取、没有点击或滑动）。原因是正在运行的 GUI 还是 14:32 构建，它按已被撤销的“截图方案写入轴文档／执行请求”契约发送请求；14:43 的源码已把截图方案移到 MAA 设置卡、执行请求不再携带该字段，而 Python 契约要求字段集合完全一致，因此拒绝。修复：关闭旧窗口后用当前源码重建 `gui/MFAAvalonia/bin/x64/Release`（旧实例锁定该输出目录，官方 `scripts/verify.py gui` 也确实先失败在 `MFAAvalonia.Desktop-build`），并补齐上一提交遗漏的回归——`PcrAlphaOwner.Session` 新增的截图方案构造参数没有同步到 7 处测试反射构造（`PcrUpdate.Tests` 玩家日志 3 处，`PcrProfileSwitch.Tests` 的 owner／profile／shutdown／connection-monitor 4 处），测试夹具的合成 `MaaProcessor` 也缺少 `InstanceConfiguration`（`vm.PcrSettings` 懒加载时空引用，`stop_activity_reaches_real_mapping` 报“拒绝启动”）。新增检查：v3 开发期轴文档读取时降级到 v2 并清空旧确认、执行请求继续拒绝 `capture_backend`，Python 额外字段用例加入 `capture_backend`。检查：Python 轴契约／执行器／入口／截图后端 272 项通过；`scripts/verify.py gui` 通过（记录 `20261128T065902.768473Z`：轴执行契约 144、方案库 72、页面 122、通知 14，profile switch 全体 275，玩家日志 222，启动／完成动作 167，其余各组均通过）。玩家侧：旧 v3 轴配置在新构建中读成 v2 草稿，重新打开打轴器页点“核对并保存轴”后即可开始；截图方案改在页面顶部 MAA 设置卡选择并“保存设置”，本次失败没有发出游戏输入，不需要删账或换日。

2026-11-28 打轴器实时日志补全（离线验证，待实机）：玩家反馈打轴器日志几乎没有输出——18:56 两次实跑的 `events.log` 只有 8 行，编队阶段失败时只留下诊断码（`axis_runner_edit_readback_unknown`、`axis_runner_list_unchanged_no_retry`），而“自动选人”（编队页按保存的五人重建）没有任何过程记录。现在 `NativeAxisRunner` 在真实节点写入 `player_log.text`：起始页／挑战／编队页、编队复用或清空与逐号位“正在查找／已加入 ①～⑤号位角色「名称」”、五人重建完成、开战与开局暂停读回、开局设置变更项与读回、战斗内每步 `[i/总] 第 N 秒 角色「名称」UB；⑤④③②① ○××××，AUTO 开`（跳秒行为 `第 N 秒 跳秒 Nms`）、确认发动／跳秒到点、`已应用：…；读回 …`、结果页与“下一步”返回页，以及未确认到发动、错过目标秒、读秒停滞、HUD 读取失败、编队人数／列表位置／滚动／站位读回异常等停止上下文；`axis_runner.run_owned` 删除了任务结束后才打印的阶段汇总行，改由上述实时行代替。`supported_daily._axis_reason` 补充了编队修改读回、列表滚动、列表位置、候选识别、页面识别等错误码的玩家文案，成功摘要里的“BOSS 标记”改为“跳秒行”。玩家随后明确“自动选人”指开始任务时编队页判断角色是否符合、不符合则自动选人，因此再补选人识别失败的日志：`_read_team` 读不到站位角色、`_click_edit` 点选头像未识别、列表滑动未发出、查找时确认不到编组页、头像出现多个候选或被边缘截断，都会先写明号位／角色和识别原因再停止；新增 `axis_runner_team_recognition_failed` 错误码与摘要文案“编队选人时无法识别角色”（用“无法识别”而不是“失败”，避免与战败混淆）。日志只用于显示，不参与页面、UB、SET／AUTO 或结果判定，失败即停／不补点语义不变。检查：新增离线用例覆盖逐步日志（秒数、角色、○／× 模式、AUTO、应用与读回）、编队复用／逐人选择／找不到角色、编队读取与点选头像的识别失败、起始阶段与结果／返回页文案、错误码摘要映射；轴契约／执行器／入口 168 项通过，`scripts/verify.py public` 通过（记录 `20261128T115330.860912Z`：8110 passed、404 skipped、215 deselected）。见[打轴器](PCR_AXIS_RUNNER.md)「实时日志」与[日志与问题反馈](PLAYER_LOGS_AND_FEEDBACK.md)。

## 日常核销证据的保留

深渊和深域的维护核销会在写入终态前，将步骤报告、关联截图和原生日志一起保存到对应账本的 `result-evidence` 目录。文件按内容摘要命名，写入后刷盘；读取副本时继续核对摘要。普通 `debug` 日志和截图可以过期清理，账本及其证据目录应随私有数据保留。

历史记录和当前操作分别校验。账本顺序、前缀摘要、终态绑定和未知操作保护始终有效；当天已核销记录缺少证据时仍停止。只有早于当前游戏日的已核销记录，在原附件和长期副本均缺失时，才记录 `historical_evidence_unavailable` 并继续读取当前画面。可用附件内容变化、非法路径或恢复清单损坏仍停止，不归入附件缺失。完整历史审计仍要求全部证据，缺失文件不视为已恢复。

继续执行还须通过当前游戏日、活动身份、当前次数、报价和最终确认检查。新一期测试应覆盖旧附件缺失、当前画面读取失败、同日再次消费、旧操作仍为 `in_flight` 和证据篡改；不能靠删除账本或补成功状态恢复。

## 本地检查

使用完整的 **CPython 3.13**（CI 为 3.13.16）和 `global.json` 固定的 .NET SDK。Python 开发依赖按 `requirements-dev.txt` 校验哈希安装；GUI 依赖预先准备到本地 NuGet 缓存。不要使用玩家的嵌入式 Python 做完整开发测试，它可能缺少 `venv` 或忽略子进程的 `PYTHONPATH`。首次准备环境（Python 与 .NET SDK 安装、NuGet 缓存、GUI 本地启动）见[本地开发环境初始化](DEVELOPMENT_SETUP.md)。

统一入口为 `scripts/verify.py`，默认执行公开 Python 回归：

```powershell
python -X utf8 -B scripts/verify.py public
python -X utf8 -B scripts/verify.py gui
python -X utf8 -B scripts/verify.py all
```

- `public` 使用 `scripts.public_test_policy`，明确排除 `private_replay`，不要求 .NET。
- `gui` 校验 SDK 精确版本，依次离线锁定恢复、Release 构建桌面程序，运行 `PcrUpdate.Tests`、`PcrProfileSwitch.Tests`（包括 owner 契约）、`PcrLabyrinthCredentials.Tests`、`PcrLabyrinthAccounts.Tests` 和 `PcrLabyrinthRatings.Tests`。后两组覆盖账号迁移、隔离保存及评分窗口。每组检查使用的 Core 哈希必须与桌面构建一致。
- `all` 执行上述两组；前置条件或任一步失败就停止并返回非零退出码。`passed` 只表示所选范围的命令成功，不把跳过、未选中或缺失的私有回放计作通过。

`public` 是全量公开回归（本机最近记录约 33 分钟），入口刻意清除 `PYTEST_ADDOPTS`、不接受收窄参数，提交前必须跑完整一组。开发时可先按模块直接运行 pytest 取得快速反馈，再跑全量入口：

```powershell
python -X utf8 -B -m pytest tests/test_axis_runner.py tests/test_axis_agent_entry.py -q
python -X utf8 -B -m pytest tests/test_axis_runner.py -k "log or form_team" -q
python -X utf8 -B -m pytest tests/test_axis_runner.py::test_form_team_reuses_a_matching_team -q
```

`pyproject.toml` 的 pytest 配置已把 `src` 放进 `pythonpath`，可以直接按文件、`-k` 关键字或节点选择。这些窄范围结果只作开发反馈，不产生 `verify.py` 的整组记录，也不能代替全量 `passed` 结论；涉及 `private_replay` 标记的模块按全量入口的同一过滤运行。GUI 的轴执行契约另有 `PcrProfileSwitch.Tests --axis-only`（`verify.py gui` 会附带运行该模式）。

入口固定使用所在 checkout 作为源码根目录，不依赖调用方当前目录。通过 `--dotnet` 指定 SDK 可执行文件，通过 `--nuget-cache` 指定已有包缓存；不指定时分别使用 PATH 和 `NUGET_PACKAGES`（未设置则为用户 `.nuget/packages`）。入口不安装依赖、不联网恢复、不打包、不连接设备、不复制到玩家安装。缺依赖时先按锁文件单独准备环境，再重新运行。

每次运行的命令、退出码、日志、公开测试 XML 和 `result.json` 保存在 `.runtime/verification/<UTC时间>/`；入口创建的合成配置和临时环境也在该目录；现有 Python 夹具仍复用 `.runtime/confirmation-timing-work` 保存原生日志和部分临时文件。GUI 编译产物使用源码工程已忽略的 `bin/obj`。凭据检查需要当前 Windows 用户的 DPAPI，使用合成凭据；若运行权限环境不支持 DPAPI，保留失败日志并在正常用户上下文重跑，不能标成通过。

启动边界测试调用真实 RequestStartAsync 和 Toggle 停止入口，覆盖映射读取期间的停止、设备/配置切换阻止、目标或配置漂移拒绝、取消后重启；断言控制器、Agent 和授权均未创建。它使用合成显示信息与配置，不覆盖已运行任务的后台 StopInternal 清理。

连接回归调用真实 ConnectPcrAdb 和 StopTask，使用合成 MaaCustomController 阻塞连接、首帧和旧预览清理。测试覆盖停止后的迟到返回、重复停止、超时、清理阻塞或异常、渲染等待、直接启动拒绝和后续重连。日志回归通过实际导出入口验证超过旧分卷阈值仍只生成一个 ZIP，并逐项核对包内字节。轮换回归调用真实界面日志入口，覆盖 64 MiB 阈值、重启后的轮换和两份保留上限；导出并发互斥及原分卷底层的文件保护检查继续保留。

测试禁止发现或构造真实 ADB 控制器。GUI 构建、离线契约检查和真实游戏验收是不同证据。此入口覆盖前两者；发行候选、内置运行时检查和实机验收仍按 [Windows 检查工作流](../.github/workflows/ci.yml) 及发行流程执行。

## 多 worktree 并行开发与 GUI 核对

同一台机器可以同时检出多个 worktree。每个 worktree 的 `gui\MFAAvalonia\bin\x64\Release` 都是独立的程序目录，配置、日志和 `pcr-alpha-v1` 都落在各自目录，不会覆盖 main 或其他 worktree 的账号与设置。开发模式下窗口标题和可见标题栏会追加 ` · <分支名>`；没有可读分支时使用 HEAD 短提交号或 checkout 目录名，因此 main 与各 worktree 的窗口可以直接区分。

### 首次准备 worktree 程序目录

在 **worktree 根目录**执行：

```powershell
$root = (Get-Location).Path
$app = Join-Path $root 'gui\MFAAvalonia\bin\x64\Release'
Set-Content (Join-Path $app 'pcr-repository.txt') $root -NoNewline
Copy-Item (Join-Path $root 'interface.json') (Join-Path $app 'interface.json') -Force
if (-not (Test-Path (Join-Path $app 'assets'))) {
    New-Item -ItemType Junction -Path (Join-Path $app 'assets') -Target (Join-Path $root 'assets') | Out-Null
}
```

`pcr-repository.txt` 决定开发模式读取哪个 checkout；`interface.json` 提供任务列表；`assets` junction 让 worktree 实时使用自己的资源。不要从 main 复制 `config`、`pcr-alpha-v1` 或 `logs`，否则会串用账号、策略和日志。

### 构建与启动

```powershell
dotnet build gui\MFAAvalonia\MFAAvalonia.Desktop\MFAAvalonia.Desktop.csproj -c Release -r win-x64 -p:Platform=x64 -p:UsedAvaloniaProducts= --no-restore
Start-Process (Join-Path $app 'MFAAvalonia.exe')
```

成功时标题形如 `MFA 任务管理器 Maa-PCR（开发模式） | ... · <分支名>`。编译前先关闭当前 checkout 的 GUI，否则 DLL 被占用。

### 并行运行限制

- 普通模式有单实例互斥锁 `PCRAlphaV1.FixedDeviceOwner`，同一 Windows 用户会话只能有一个完整 GUI；启动第二个会直接退出、不显示窗口。需要切换 worktree 时，先在正在运行的窗口中停止任务并正常关闭，再启动另一个。不要强杀正在执行任务的实例。
- 只想并行核对**设置界面**（不改 main、不跑任务）时，可用零设备的设置隔离诊断模式：
  1. 把 worktree 的 Release 输出复制到 `<worktree>\.runtime\player-win32-20260929\count-restore-fix\formal-settings\app`，再把 `assets` 作为真实目录复制进去（不能是 junction）；该目录树及其所有父目录都不能含 reparse point。
  2. 确保 app 目录有指向 worktree 根目录的 `pcr-repository.txt` 和 `interface.json`。
  3. 在 app 目录写入 `player-settings.ready`，内容严格为 `PCR PLAYER SETTINGS COUNT RESTORE WIN32 ONLY` 加一个 LF，不能带 CRLF 或 BOM。
  4. 启动：`dotnet <app>\MFAAvalonia.dll --pcr-settings-diagnostic`。该模式使用独立互斥锁 `PCRAlphaV1.PlayerSettingsDiagnostic`，可以和 main 同时运行；标题会追加 `— PCR 玩家设置隔离验收（零设备）`，只能编辑设置，不能开始任务，同一时间只允许一个诊断窗口。
  5. 检查完成后关闭窗口；隔离副本只用于界面核对，可随时删除。

  ```powershell
  $app = Join-Path (Get-Location) '.runtime\player-win32-20260929\count-restore-fix\formal-settings\app'
  robocopy 'gui\MFAAvalonia\bin\x64\Release' $app /E /XJ /NFL /NDL /NJH /NJS /NP
  robocopy 'assets' (Join-Path $app 'assets') /E /XJ /NFL /NDL /NJH /NJS /NP
  [IO.File]::WriteAllText((Join-Path $app 'player-settings.ready'),
      "PCR PLAYER SETTINGS COUNT RESTORE WIN32 ONLY`n", [Text.UTF8Encoding]::new($false))
  ```
- 不要同时在两个窗口对同一模拟器执行任务；ADB、控制器和 Agent 会话不属于并行开发支持范围。
- 仅核对 GUI 不需要 worktree 的 `.venv`；要从 worktree 真正跑任务，先按[本地开发环境初始化](DEVELOPMENT_SETUP.md)为该 worktree 准备 Python 环境，并确认没有其他实例占用同一设备。

## 性能与场景验收

性能分析复用 `src/pcr_maa/labyrinth/timing.py` 的 `Timings` 和 `PcrCapturePerformance` 报告。分别记录启动、连接准备、识别和任务执行耗时，在同一设备、相同设置与相近任务量下比较。至少收集 3 组可比样本再报告整体提速，注明冷启动或预热条件，保留慢样本。局部识别或缓存耗时不能换算成整局提速；不为取证新增常驻监控、轮询抓屏或全目录扫描。

近期识别故障优先保留修复所需且获准使用的脱敏原图和路线，补能在旧代码上失败的回归。真实使用验收关注触发场景、完整后继及新增失败；未变更的已通过检查不无故重跑。反馈内容见[贡献与反馈](../CONTRIBUTING.md)。

公会战的首个真实验收目标为：已核对的纯 AUTO 作业完成一次模拟，读到实际伤害并返回。随后分别验收正式出刀和补偿。页面整理、离线业务测试和三刀预设均不能证明真实执行可用；游戏操作仍须在明确授权的验收阶段进行。

## R58 识别、导出与版本显示边界

开局及奖励共用加入读回，原生任务、头像和姓名证据由上层同步核验。冷 OCR 在 Owner 登录和业务前准备，原 3 秒业务预算保持；Stop、超时及失败均不继续登录。规范失败证据导出只生成脱敏副本。具体实现、保存帧与压力边界见 [OCR 稳定性](OCR_STABILITY.md)。

标题与更新显示统一读取实际安装清单。发布测试应在精确候选包与隔离升级后确认新版本显示，不能仅检查 interface.json 的旧资源字段或本地编译 DLL。日常／黎明界日志按档案提供选项，全部导出继续保持文件白名单和未知记录。

## R57 整合与修复边界（历史）

本版保留 PR #3 的贡献历史，增加黎明界脱敏业务日志和五公会预置队伍界面。选人先判断是否已选：已选旧 ID 和占位项允许移除，未选占位项禁止新增。三个槽位逐项绑定移除命令；旧 `opening_rosters` 格式、未知 ID 和多候选顺序保持，全部清空后使用默认方案。占位项标为“未列入预置名单”。

普通日志目录与黎明界业务目录分别传入占用统计和导出入口，普通占用继续包含诊断截图，业务账本完整导出，链接路径继续拒绝。开发启动脚本在写入、构建及启动前检查当前 checkout 的准确程序路径；当前实例运行中或路径不可读时停止，不提权、不强杀，`-NoBuild` 同样检查。

回归覆盖有效旧 ID `1801`、未知 ID、旧候选顺序、图鉴缺失、移除后保存重载、清空恢复默认，以及虚构进程和分离日志目录。公开回归、桌面构建和离线 GUI 契约必须绑定最终源码及 CI 载荷；原生检查限时运行并确认释放后以 0 退出。本轮不操作真实安装、账号、设备或游戏。

## R56 测试修复边界（历史）

导出窗口与“关于”页共用单包导出入口，一次只写入用户选定的 ZIP。界面日志沿用 Serilog 按天分文件，单份达到 64 MiB 时轮换，最多保留两份（含当前文件）。约 128 MiB 是正常界面日志的容量规模，不是整个程序的硬上限；单条超长记录、占用导致无法删除的旧文件及独立运行记录不受这个估算保证。

取消一键清理及应用额外的按天清理。发行包由 `requirements-runtime.lock` 统一锁定 Python 和 GUI 使用的 MaaFramework 运行库；开发 GUI 的 `Maa.Framework.Runtimes`、各 `packages.lock.json` 都必须与该锁文件一致，否则 Agent 与客户端协议不匹配（`tests/test_gui_dependency_pins.py` 校验）。运行库自带日志轮换及初始化时的过期文件清理。日志规则须以最终包的原生 DLL 在隔离目录中验证。应用保留 `.runtime` 下的历史运行目录、业务账本和检查点。日志占用统计包含 `debug/on_error` 和 `debug/vision` 图片。长期排错材料需提前导出。

已有实例配置读取失败或不是 JSON 对象时，加载直接报错，保留原文件；只有文件确实不存在时才允许创建空配置。全局配置损坏时，保存和删除报告错误并保留原字节；有效配置改用已有原子写入逻辑，避免中途写断。原配置修好或占用解除后可重新加载。

Python 和 GUI 的 OCR 取证锁由操作系统持有，进程退出后自动释放。锁文件保留在原处，因此看到 `.quota-lock` 不代表仍被占用。活跃写入仍互斥，截图配额、业务输入和未知结果不重发规则保持。

回归使用合成配置、凭据字段和运行记录，覆盖文件占用、损坏 JSON、正常恢复、原子替换失败，以及子进程在持锁时直接退出。它们不替代真实设备、真实账号或游戏验收。

## R55 修复边界（历史）

黎明界导航记录同时写入相同的 `enter_id` 和 `protocol_enter_id`，恢复逻辑兼容旧字段。只有明确列出的纯客户端导航允许局号为 0；消费和协议创建后的 Stop/Start 仍要求正局号。冲突、缺失或非法字段继续阻断。程序先认证并核对同账号、同设备的服务器状态，再按原策略处理旧局；历史未知记录保留原字段和未知结果，不补成功，不重发旧操作。

日志分卷导出先检查全部目标，再独占创建新文件。同名文件或目录会使本次导出失败。Windows 导出期间持有新文件句柄，失败时只标记本次确实新建的文件删除，避免按路径误删外部替换文件。

连接与首帧准备的界面等待预算为 30 秒。停止或超时只取消等待和后续工作，原生调用没有可用的中断接口。连接会话继续监督原生调用和资源清理，全部完成后才解除隔离；清理结果无法确认时，保留资源和隔离，提示重启软件。旧会话不能发布迟到画面、复用控制器或影响新会话。真实 ADB 卡死和实机资源回收尚未验证。

## 核心职责

- `schedule_onekey.py`：公开入口、当前会话观察、输入守卫与原子账本生命周期。
- `onekey_page.py`：同帧页面识别、行与设置标签、一次性输入守卫；日期校验继续使用调度模块的同一历史上下文。旧模块的类与常量导入保持兼容。
- `onekey_flow.py`：九行清点及正常日程后继顺序；只通过调用方的受保护 `send` 执行。
- `schedule_recovery.py`：历史未知状态、受限结果关闭、新周期证明；不把旧未知改成已结算。
- `PcrAlphaOwner.cs`：唯一启动 owner 与权限生命周期。
- `PcrAlphaOwner.Session.cs`：同一 owner 内的会话与子进程协议；保留原锁和释放顺序。
- `PcrStartConsent.cs`：本次启动许可的数据与校验；不创建控制器或派发输入。当前界面继续使用原有配置控件，移除的两个旧私有弹窗没有调用入口。
- `PcrPreviewConnection.cs`：独立连接的原生调用、取消和资源所有权；原生调用或清理未完成时持续隔离。

重构保持公开入口、错误码、等待预算、阈值、账本格式和停止/未知结果不重发语义。先运行受影响的错误、停止、重复启动与恢复反例，再运行公开回归和 GUI 契约检查。
