# 黎明界局内耗时记录与 L1/L2/L3 优化计划

状态：计划，未实施。本文记录只读分析结论与三层优化方案。**2026-12-03 复核**：以 `main` @ `f65b963`（v0.2.13，upstream/main）和 MaaFw 5.16.1 重新核对全部代码引用与离线实测，替换初稿（v0.1.30）的数字；相对初稿的更正集中列在 §1.5。它仍不构成实机验收，也不声明整链提速；任何百分比都必须按[开发指南](DEVELOPMENT.md)的要求，在同一设备、相同设置下至少采集 3 组可比样本后才能给出。

边界：进入黎明界、初始地图可操作之后，到最终通关或回到主页为止。**不含**刷开局、登录、启动、协议建局、账本恢复。默认按难度 5 记录（35 节点 / 约 12–14 场战斗）；难度 1 为 20 节点 / 约 7 场战斗，量级不同，不能套用本文的分钟数。

非目标：不降低识别阈值、不删除同帧守卫、不改变未知结果不停止的规则、不为取证新增常驻监控或轮询抓屏。优化只允许"减少每次判断要读取的证据"，不允许减少"判断必须成立的条件"。

---

## 1. 计量口径与证据

### 1.1 代码侧口径

- `Timings` 的 8 个类别（`screenshot / recognition / strategy / input / swipe / page_wait / protocol_request / business_phase`）互相包含，**不能相加**（[timing.py:19-25](../src/pcr_maa/labyrinth/timing.py#L19-L25)）。
- `business_phase` 的 label 是阶段墙钟，最接近"一小时花在哪"：`opening / handoff / playing / moving / battle / shop / reward / team / recovering / retiring`，以及启动类的 `dependencies / ledger / adapters / connecting / authenticating / ready / ocr_warmup` 等（[timing.py:22-26](../src/pcr_maa/labyrinth/timing.py#L22-L26)）。注意战斗期间代码不发 progress 事件，**战斗动画与轮询时间会被归入进入战斗前的那一档（通常 `team`）**。
- `page_wait` 是每次 `native.run` 的整段等待（含截图、识别、输入），另外 `_poll_pause` 的 500ms 停顿也记在同一类别（[scene.py:550-568](../src/pcr_maa/labyrinth/scene.py#L550-L568)、[autoplay.py:67-83](../src/pcr_maa/labyrinth/autoplay.py#L67-L83)）；其 `count` 因此包含轮询停顿，不等同于原生任务次数。
- 每局结束（含正常与异常终止）都会在账本 `finished` 行写入 `timings`（[batch.py:346](../src/pcr_maa/labyrinth/batch.py#L346)、[batch.py:422](../src/pcr_maa/labyrinth/batch.py#L422)）。账本路径是 `.runtime/labyrinth-work/ledger/runs/<run_id>/events.jsonl`；渠道服为 `.runtime/labyrinth-work/servers/<server>/ledger`（[owned_runtime.py:596-599](../src/pcr_maa/labyrinth/owned_runtime.py#L596-L599)、[records.py:28](../src/pcr_maa/labyrinth/records.py#L28)）。初稿把渠道服路径写成 `ledger/servers/<server>`，顺序相反，已更正。
- 注意：`timing.py:100-101` 的私有 trace 正则期望 `analyze]` / `screencap]`，而 MaaFw 5.16.1 实际日志是 `VisionNS::OCRer::analyze()]` 与 `CustomControlUnitMgr::screencap(cv::Mat &)]`（本机 SavedImages 回放实测；ADB 控制器签名未复核）。因此离线回放里 `timings.screenshot` / `timings.recognition` 很可能为 `null`；需要原始识别开销时直接对 `runs/<run_id>/native/maa/maafw.log` 统计 `[cost=]` 行（[timing.py:100-101](../src/pcr_maa/labyrinth/timing.py#L100-L101)）。

### 1.2 本机离线实测

方法：Linux + MaaFw 5.16.1，`SavedImages` 回放 `tests/data` 公开原帧；每场景预热 1–2 次后重复采样 3 次取中位数；墙钟用 `perf_counter`。

**子识别计数口径**：只统计 maafw.log 中带节点名的 `VisionNS::(OCRer|TemplateMatcher|ColorMatcher|FeatureMatcher|NeuralNetworkClassifier|NeuralNetworkDetector)::analyze()] <节点名>` 行。原始 `VisionNS::` 行数还包含 `predict_det_and_rec` 等内部行，会把同一帧的全场景计数放大约 5 倍（本机 124 次节点调用对应约 390–640 行原始 `VisionNS`），不能直接对比。

限制：不是 Windows、不是真机、不包含 ADB 截图与游戏动画；墙钟只代表本机，**子识别次数与硬件无关**。本文把它当作"每次判断要读多少证据"的度量，而不是用户机器的绝对耗时。

### 1.3 仓库内已有实测（可引用）

| 数值 | 含义 | 出处 |
|---|---|---|
| 12.096 s / 123 次子识别 ≈ 98 ms/次 | 用户反馈日志里一次全场景识别的实际耗时 | [RELEASE_STATUS.md:320](RELEASE_STATUS.md#L320) |
| ~51 ms/节点 | Maa 节点级固定开销；OCR 8–9 ms/词、图标 <1 ms/个 | [LABYRINTH_INTEGRATION.md:182](LABYRINTH_INTEGRATION.md#L182) |
| P50 160–186 ms | 三节点原生读取场景的实测读取耗时 | [R53_PERFORMANCE.md:9](R53_PERFORMANCE.md#L9) |
| 10.91 s / 15.06 s | 179.7 MB 账本上一次 `events()` 深拷贝 / 每局首次全量读+校验 | [LABYRINTH_INTEGRATION.md:101](LABYRINTH_INTEGRATION.md#L101) |
| 52.923 s | 真机"点开始→ready"（含人工验证码，R44），不在本文边界内 | [RELEASE_STATUS.md:526](RELEASE_STATUS.md#L526) |
| 11:06.685 | 正式 R52 自然日常整轮，非黎明界 | [R53_PERFORMANCE.md:46](R53_PERFORMANCE.md#L46) |

白名单：上表数字、"全规则 33 页 / 全场景 124 次节点级子识别"的静态计数、场景观测预算 20 s、轮询固定 500 ms、最终结算 1.5 s×40 上限。
灰名单：一切"次数×单次成本"换算出的秒数（本机与用户机差 3–6 倍）、战斗动画时长、实际每局战斗数与真实路线组成。

### 1.4 本机实测的 scope 矩阵（v0.2.13，真实帧）

`page+canary` = 当前页 + 15 个弹层页（`_MODAL_PRIORITY`），并入 `_probe_scope` 的 5 个基础页后共 19–20 页；`page` = 当前页 + 5 个基础页（去重后 5–6 页）。数值为"节点级子识别次数 / 墙钟中位数"。

| 帧（真实） | 全场景 `None` | 全 33 页 | 当前页+弹层 canary | 仅当前页（+基础 5 页） |
|---|---|---|---|---|
| 地图 `map-ex-target` | 124 / 2.01 s | 39 / 1.01 s | 30 / 0.80 s | 14 / 0.20 s |
| 商店货架 | 124 / 3.51 s | 41 / 2.26 s | 32 / 1.76 s | 13 / 0.56 s |
| 购买确认 | 124 / 3.41 s | 39 / 1.96 s | 29 / 1.51 s | 12 / 0.40 s |
| 购买完成 | 124 / 2.76 s | 41 / 1.61 s | 29 / 1.16 s | 11 / 0.25 s |
| 遗物三选一 | 124 / 3.82 s | 37 / 1.71 s | 29 / 1.21 s | 13 / 0.20 s |
| 获得道具 | 124 / 1.56 s | 37 / 0.81 s | 28 / 0.66 s | 16 / 0.30 s |
| 免费角色奖励 | 124 / 2.51 s | 37 / 1.51 s | 28 / 1.21 s | 14 / 0.30 s |

其他单次成本（同机）：

- `NodePixels.collect`（16 模板、4 线程、纯 CPU）**1.25 s/次**（范围 1.23–1.28 s）；`locate` 与 `preview` 各调用一次。
- 遗物校准读（场景分类 + 5 个数字 OCR）**42 次 / 1.05 s**，比单纯全 33 页多 3 次数字 OCR。
- 商店 capture：货架 **19 次 / 1.26 s**；确认页 **4 次 / 0.55 s**；完成页 **4 次 / 0.35 s**（确认/完成页已按弹窗短路，货架帧仍需 18 个字段）。

**关键实测**：`page+canary` 在全部 7 帧上都保持了与全场景相同的 `kind`（地图帧 area 也一致）；但用"地图 + 弹层"这一固定 canary 去扫商店/遗物帧会得到 `unknown`（实测）。所以最小集必须是**"当前页 + 弹层"**，不能是全局固定的地图 canary。

### 1.5 本次复核相对初稿的更正

1. 规则页从 32 增至 **33**（新增 `area_transition`）；锚点 75 个、OCR 锚点 43 个；全场景节点级子识别 124 次（初稿 123，同量级）。
2. **每个地图格不是 7–9 个原生任务，而是 4–5 个**：v0.2.x 已把"遗物校准第二次读"并入 `locate(read_marks=True)`，`preview` 本身就是同帧守卫 + 点击。初稿 §2.2 把 "confirm_move guard + 点击" 也算作每格固定任务，实际上只有出现 `move_confirmation` 页时才多一次确认。7–9 高估了；这不改变 L1/L2 的方向，但缩小了部分收益。
3. 地图滚动 guard 的参数是 `dict(kind='map')` **且不带 `probe_kinds`**（[autoplay.py:691-692](../src/pcr_maa/labyrinth/autoplay.py#L691-L692)），所以它仍走 `scope=None` 全场景扫描（124 次）。初稿说它"漏传 `probe_kinds`"是对的，但引用行号与表面参数容易误读；L2-6 依然成立。
4. L2-5（商店按页拆最小集）**已部分实现**：确认/完成页现在只读 3–4 个字段（初稿时期每帧 18 个），货架帧仍读 18 个且都是业务必需。该项从计划中移除，剩余空间归入同帧复用。
5. 固定"地图 + 弹层" canary 会把商店/遗物页扫成 `unknown`（实测）；收窄 scope 必须逐调用点带上当前页。
6. `pytest -k labyrinth` 现在收集 **4083 项**（初稿约 1900）。
7. 账本渠道服路径顺序、各处行号与文档锚点已按 v0.2.13 更新。
8. 战斗侧（§2.3）没有新增实机/回放样本，仍沿用初稿的推断，未逐项复核。

---

## 2. 局内成本结构

### 2.1 现状：不是全场景，但也不是"只扫预期页"

局内有三种扫描，不能混为一谈：

1. **全 33 页扫描（37–41 次，0.8–2.3 s）**：地图定位/预览（[autoplay.py:600-655](../src/pcr_maa/labyrinth/autoplay.py#L600-L655)）、遗物校准内嵌识别（[relics.py:1143-1165](../src/pcr_maa/labyrinth/relics.py#L1143-L1165)）、战斗轮询（[autoplay.py:927](../src/pcr_maa/labyrinth/autoplay.py#L927)）、`_observe`（[autoplay.py:1059-1067](../src/pcr_maa/labyrinth/autoplay.py#L1059-L1067)）、商店离店（[shop_execution.py:904](../src/pcr_maa/labyrinth/shop_execution.py#L904)，`_EXIT_PAGES` 即全部规则）。作者注释写明目的：「retaining every overlay that can cover MAP」——即保留"可能盖在地图上的弹层"。
2. **预期页读回（去重后 6–10 页，11–25 次；带弹层 canary 时 19–20 页，28–32 次）**：`wait_for` 只扫 `allowed ∪ sources`，再并入 `_probe_scope` 强制加入的 5 条基础规则（battle/team/map/move_confirmation/home，[scene.py:323-326](../src/pcr_maa/labyrinth/scene.py#L323-L326)）。
3. **全场景 `scope=None`（124 次，1.6–3.8 s）**：只出现在两处——地图滚动 guard（[autoplay.py:691-692](../src/pcr_maa/labyrinth/autoplay.py#L691-L692)，`kind='map'` 但无 `probe_kinds`）和定位发现异常页时的回退（[autoplay.py:616-622](../src/pcr_maa/labyrinth/autoplay.py#L616-L622)）。

所以优化空间不在"把 124 砍成 10"，而在**把第 1 类的 33 页收窄成"当前页 + 弹层 canary"**，以及把第 3 类限制在真正异常的分支。

### 2.2 每个地图格的 4–5 个原生任务

| 任务 | 内容 | 是否必需 |
|---|---|---|
| 遗物校准首读 | `read_map_relic_stacks`：全 33 页 + 数字 OCR（42 次 / 1.05 s） | 双读一致性是安全项；**可条件化为单读** |
| `locate`（兼作第二次校准读） | v0.2.x 起 `locate(read_marks=True)` 同时返回地图标记，与 `calibrate_map` 的第二次读合并（[autoplay.py:739-767](../src/pcr_maa/labyrinth/autoplay.py#L739-L767)、[relics.py:1128-1140](../src/pcr_maa/labyrinth/relics.py#L1128-L1140)）；全 33 页识别 + `collect` | 决策需要；33 页分类过度 |
| `preview` | 再一次全 33 页识别 + 再一次 `collect`，命中的框就是点击目标，同帧守卫 + 点击 | 点击同帧守卫必需；33 页分类过度 |
| 转场读回 1–2 次 | 每次轮询 = 一帧观测 + 500ms 停顿 | 必需 |
| 到达读回 1–2 次 | 同上；`move_confirmation` 页另有一次确认 | 必需 |

因此每格是 **4–5 个原生任务**：校准首读 1 + locate 1（已含第二次校准读）+ preview 1 + 转场/到达读回 1–2。若 `calibrate_map` 未拿到 navigator（条件不满足），则退回"校准读 ×2 + `_move` 内再 locate + preview"，即 5–6 个任务。

关键事实：**同一个静态地图画面在一个节点内被重新分类 3–4 次**（校准首读、locate/校准次读、preview；无 navigator 时另有一次 locate），且没有任何跨决策的同帧复用（`FrameCache` 已实现但无调用者，[timing.py:91-96](../src/pcr_maa/labyrinth/timing.py#L91-L96)）。

### 2.3 每场战斗的 18–25 个原生任务（不含轮询，沿用初稿推断，本次未复核）

挑战页点击与等待 2–3；编组页稳定读 2–4 帧（每次回调 P50 277–507 ms）；改队伍时每换 1 人 = seek 滚动 + 选择 + 稳定读回；开战前逐队读回 + 开战点击 2–4；胜利补观察 1；结算/奖励读回链 6–12。战斗期间另有 300 s 预算内的持续轮询（每轮 = 一次全 33 页观测 + 500ms 停顿），与动画并行但持续占用 ADB 截图与 OCR。

### 2.4 一局规模与时间分解（推断）

| 项目 | 难度 1 | 难度 5 |
|---|---:|---:|
| 路线节点 | 20 | 35 |
| 战斗（模板口径） | 约 7 | 约 12–14 |
| 原生任务总数 | 280–420 | 450–650 |
| 每节点任务 | 4–5 | 4–5 |

按用户机 98 ms/子识别换算：全 33 页观测约 3.8–4.0 s、当前页+弹层约 2.9–3.1 s、全场景约 12–20 s；`collect` 的纯 CPU 成本按本机 1.25 s 量级单独占位。据此，难度 5 一局大致是：**战斗动画 10–20 min（不可压）+ 识别/决策 20–30 min（可压）+ 纯节奏 1–3 min（可压）+ 结算/重试 2–8 min**，合计约 35–60 min。该分解为推断，必须用 §7 的实机 A/B 核对。

---

## 3. L1：纯节奏与重复读取（低风险）

原则：不改变任何识别内容，只去掉没有信息增量的读取与纯节奏。

| 编号 | 现状 | 改动 | 保留的安全断言 | 估算收益 | 风险 |
|---|---|---|---|---|---|
| L1-1 | 每格固定两次校准读（第二次已并入 locate） | 有 navigator 时，首读可信且自上次读以来没有新增遗物/购买/换区，则只保留 `locate` 的 `read_marks` 单读；否则仍双读（无 navigator 时保持两次校准读） | 冲突/低置信仍双读；`map_relic_consensus` 语义不变；账本仍只写实际事实 | 每局约 1.5–3 min | 低 |
| L1-2 | `collect` 每格 2 次（locate + preview），本机 1.25 s/次 | 缓存 locate 的 `collect` 结果；preview 前先比对两帧像素哈希，一致才复用，否则重算 | preview 仍使用自己同帧的目标框；不一致必重算 | 每局约 1–3 min（仅地图静止时可命中） | 低 |
| L1-3 | 轮询固定 500ms（[autoplay.py:67-83](../src/pcr_maa/labyrinth/autoplay.py#L67-L83)） | 降到 150–200ms | 每轮仍是全新观测；超时预算不变 | 每局约 0.5–1.5 min（轮询次数待统计） | 低，需核对 `tests/test_public_pipeline_delays.py` 与场景预算用例 |
| L1-4 | 最终结算未知页每 1.5 s 盲点一次，上限 40 次（[scene.py:833-842](../src/pcr_maa/labyrinth/scene.py#L833-L842)） | 改成"帧像素变化即推进"，保留 40 次上限与未知即停 | 每轮仍重新观测；未知仍不停发新操作 | 每局约 20–40 s | 中低 |
| L1-5 | 300ms 观测派发间隔（[owned_runtime.py:194-219](../src/pcr_maa/labyrinth/owned_runtime.py#L194-L219)） | 复核后确认基本不触发（观测本身 1–2 s），不作为收益项 | — | 0 | — |

L1 合计约 **3–6 分钟/局**（推断）。

---

## 4. L2：收窄证据集（中等风险，收益最大）

原则：**最小充分证据集 = 当前页锚点 + DATE/DISCONNECT 中断锚点 + 可覆盖该页的弹层 canary**。`_probe_scope` 已强制并入 5 条基础规则，且 scoped 分支总会读 DATE/DISCONNECT（[scene.py:461-463](../src/pcr_maa/labyrinth/scene.py#L461-L463)），所以"中断检测"不会因为收窄而丢失。判定、拒绝、同帧语义都不变；不匹配时保留现有全量回退或零输入拒绝。

| 编号 | 位置 | 现状 | 改为 | 实测依据 |
|---|---|---|---|---|
| L2-1 | `RouteTargetRecognition.analyze`（[autoplay.py:604-655](../src/pcr_maa/labyrinth/autoplay.py#L604-L655)） | 全 33 页 | map + 弹层 canary（30 次，0.80 s）；非 map 仍回退 `scope=None` 全量 | 39→30 次；地图帧 kind/area 四种 scope 一致 |
| L2-2 | 遗物校准内嵌识别（[relics.py:1153-1156](../src/pcr_maa/labyrinth/relics.py#L1153-L1156)） | 全 33 页 | 同上；非 map 返回 None（零输入，和现在一致） | 42→约 33 次，1.05→约 0.80 s |
| L2-3 | 点击 guard（[scene.py:632](../src/pcr_maa/labyrinth/scene.py#L632)） | 沿用观测时的 scope（常为 33 页），等于每次点击再跑一次全量分类 | 被操作页 + 弹层 canary；`control_anchor` 已显式读取，逻辑键不受影响 | 商店 41→32 次、确认 39→29、地图 39→30，kind 全部一致 |
| L2-4 | 战斗轮询（[autoplay.py:927](../src/pcr_maa/labyrinth/autoplay.py#L927)） | 每轮全 33 页 | 结果页集合 + 中断锚点，每 3–5 轮补一次全量 | 见下方"必须同批处理的坑" |
| L2-6 | 地图滚动 guard（[autoplay.py:691-692](../src/pcr_maa/labyrinth/autoplay.py#L691-L692)） | 无 `probe_kinds`，`scope=None`（124 次 / 2.0 s） | `probe_kinds=('map',)`（5 页 14 次 / 0.20 s）；非 map 时 `hit=None`，不发 Swipe | 唯一不带 `probe_kinds` 的 custom recognition |

### 4.1 必须同批处理的四个坑

1. **弹层覆盖**：地图/操作页上可能叠结算、宝箱、移动确认等弹层。只扫 map 或只扫本页会"透过弹层点击"，所以合并版必须带弹层 canary；**canary 还必须包含当前页本身**——实测用固定的"地图 + 弹层"扫商店帧会得到 `unknown`。
2. **WIN 缺失的 Boss 结果页**：`analyze` 只在 `set(scope)==set(_RULES) and kind=='unknown'` 时补读 `NEXT / BOSS_SUMMARY_NEXT / BATTLE_RESULT_NEXT`（[scene.py:480-481](../src/pcr_maa/labyrinth/scene.py#L480-L481)）。收窄战斗轮询后这个条件不再成立，必须显式加入这三个锚点（或让收窄集合包含 `boss_summary` 并单独补读），否则 `_owned_boss_summary_scene` 拿不到 `BATTLE_RESULT_*` 证据，合法的 Boss 结果会被判 `battle_result_unknown`。
3. **`controls` 的跨规则依赖**：scoped 扫描按规则短路，某些只在全场景下读到的锚点会消失。实测：遗物三选一用单页 scope 时少了 `LINK_CHOICE_INSTRUCTION`，商店货架页单页/全 33 页 scope 时少了 `SHOP_BUY_BUTTON`、`SHOP_REFRESH_BUTTON`。这些键目前没有业务消费者，但同类依赖可能还有；L2 必须逐调用点做 A/B，业务依赖的 anchor 要显式加入最小集。
4. **基础页与当前页的并集**：`_probe_scope` 总会并入 battle/team/map/move_confirmation/home。传 `('shop',)` 实际扫 6 页；传 `('map',)` 实际扫 5 页。估算收益时要按并集后的页数，而不是参数里写的个数。

### 4.2 估算收益

L2 各项合计约 **4–8 分钟/局**（推断）：L2-1 约 0.5–1.5 min、L2-2 约 0.3–1 min、L2-3 约 1–3 min、L2-6 约 1–2 min、L2-4 墙钟 0–2 min（主要收益是战斗期间 CPU/截图占用与结束检测延迟）。战斗轮询与动画重叠，不能按"每次省下的秒数×轮询次数"直接换算成墙钟。

---

## 5. L3：结构改动（风险最高）

| 编号 | 改动 | 保留的断言 | 估算收益 |
|---|---|---|---|
| L3-1 | `locate` + `preview` 合并为"预览即决策"：preview 命中即点击（点击框来自同一帧），未命中返回 viewport 供滚动判断，不再先跑一次 locate | 点击仍由同帧识别框决定；未命中不发输入 | 每局约 3–6 min（每格省一次 33 页扫描 + 一次 collect） |
| L3-3 | 同帧复用：一次观测产出 state，供同一 tick 的多决策共享；`FrameCache` 已有实现但未使用 | 复用前校验帧像素 hash 一致；不一致重算 | 每局约 3–6 min |

初稿的 L3-2（每格决策数 7–9→4–5）已不适用：v0.2.x 的每格本来就是 4–5 个原生任务，其中"第二次校准读并入 locate"已经落地；剩余部分就是 L1-1。

L3 合计约 **6–12 分钟/局**（推断），需要完整回归与原帧回放，建议在 L1+L2 实机对照之后再动。

---

## 6. 收益汇总与地板

| 阶段 | 难度 5 一局（用户机，推断） |
|---|---|
| 现状 | 约 35–60 min |
| L1 | 约 31–54 min |
| L1 + L2 | 约 26–48 min |
| L1 + L2 + L3 | 约 20–38 min |
| 地板 | **约 20–28 min**（战斗动画 10–20 min + 每步最少一次同帧证据与结算/重试） |

这些是推断区间，不是实测；按[开发指南](DEVELOPMENT.md)的要求，至少 3 组可比样本前不发布整链百分比。若实际战斗动画明显短于 10 分钟，则代码侧占比更高、优化收益更大；反之优化天花板更低。

---

## 7. 验证与验收计划

### 7.1 离线 A/B（每项改动必做）

- 对 `tests/data` 每张真实帧，旧 scope / 新 scope 各跑一次识别，比较：`kind`、`payload.area`、`payload.node_type`、业务依赖的 `controls` 键、拒绝路径（是否零输入、reason 是否不变）。
- 同时统计 `maafw.log` 的**带节点名** `VisionNS::…::analyze()]` 行数与 `[cost=]` 总和，确认调用数下降目标（如 39→30、41→32、124→14）。
- 地图帧额外断言四种 scope 下 `kind` 与 `area` 一致（本机已验证 1 张地图帧的 full/all/canary/page）。
- 商店/遗物帧断言 `page+canary` 的 `kind` 与全场景一致（本机已验证 6 张非地图帧），并单独验证"缺少当前页的固定 canary 会得到 unknown"。

### 7.2 必须新增的反例测试

- 错页帧：locate/preview/guard 零输入且 reason 不变。
- 地图上叠结算/宝箱/移动确认弹层：不得被当作纯地图点击。
- 商店/遗物帧配"地图 + 弹层"canary：不得被当作地图，也不得因 `unknown` 触发输入。
- WIN 缺失的 Boss 结果页：收窄战斗轮询后仍能走 `_owned_boss_summary_scene`（三个 NEXT 锚点显式读取）。
- DATE / DISCONNECT 帧：仍停止。
- 战斗轮询遇到意外页：仍能在有界轮次内停止，不得空转到 300s。
- 遗物校准首读冲突/低置信：仍双读。
- 滚动 guard 收到非 map 帧：不发 Swipe。

### 7.3 回归命令

- `pytest -k labyrinth`（当前收集 4083 项；初稿写约 1900）。
- 重点专项：`tests/test_labyrinth_scene.py`、`tests/test_labyrinth_scene_budgets.py`、`tests/test_labyrinth_autoplay.py`、`tests/test_labyrinth_battle_recognition_performance.py`（其中 `test_battle_poll_uses_all_page_rules` 与 `global_scene_complete` 断言会随 L2-4 同步调整）、`tests/test_labyrinth_control_anchor120.py`、`tests/test_labyrinth_node_pixels.py`、`tests/test_labyrinth_relic_icon_guard_frame.py`、`tests/test_labyrinth_shop_execution.py`。
- 公开回归：`python -X utf8 -B scripts/verify.py public`。

### 7.4 实机 A/B

- 同一设备、同一设置、同一难度，改前/改后各至少 3 组可比样本；注明冷启动或预热条件，保留慢样本。
- 对比 `events.jsonl` 的 `business_phase.labels`（`moving` / `team` / `reward` / `shop`）与 `page_wait.count/mean`；同时确认业务结果、拒绝路径、未知即停完全一致。
- 未达到 3 组样本前只报告"识别调用数与阶段耗时趋势"，不报告整链提速百分比。

### 7.5 回滚

每项改动独立提交，保留"回退到全量 scope / 原轮询值"的开关（常量或配置），默认行为不变；单项无法通过 A/B 或反例时直接回退，不影响其余项。

---

## 8. 未验证与风险清单

1. 本文所有分钟数均为"次数×单次成本"的推断，未在用户 Windows 机、真机上采集整局样本。
2. 本机 scope 矩阵的墙钟只代表 Linux 测试机；初稿口径为用户机约慢 3–6 倍，但用户机截图/CPU 竞争情况未知。
3. 战斗动画时长、每局实际战斗数与路线组成无仓库记录，需用户日志确认；§2.3 的战斗侧任务数未在本次复核中重测。
4. 弹层 canary 集合的完备性未证明；遗漏的弹层可能导致"透过弹层点击"，必须由 §7.2 反例覆盖。实测还表明 canary 必须逐页构造，固定的地图 canary 会把商店/遗物页扫成 `unknown`。
5. `controls` 的跨规则依赖已实测到至少 3 个锚点差异（`LINK_CHOICE_INSTRUCTION`、`SHOP_BUY_BUTTON`、`SHOP_REFRESH_BUTTON`）；逐调用点 A/B 是硬性要求。
6. L2-4 的战斗轮询改动会改变 `global_scene_complete` 语义，现有性能用例需要同步更新，不能把它当成"只改参数"。
7. 账本恢复与启动耗时不在本文边界内；账本 `events()` 的 10.91 s/15.06 s 来自 v0.1.x 文档，当前版本未重测，若用户从"点开始"计时则会看到它，需单独归类。
8. `timing.py` 的私有 trace 正则在 MaaFw 5.16.1 上仍不匹配（`analyze()]` vs `analyze]`；自定义控制器 `screencap(cv::Mat &)]` vs `screencap]`）；在修复前不要引用 `timings.screenshot` / `timings.recognition` 作为证据。

---

## 9. 关联文档

- [开发指南](DEVELOPMENT.md)（性能样本要求、检查命令）
- [黎明界集成](LABYRINTH_INTEGRATION.md)（安全设计与历史事故记录）
- [R53 综合提速测量](R53_PERFORMANCE.md)（局部性能证据与不可相加说明）
- [验收范围](RELEASE_STATUS.md)（用户反馈日志中的 12.096 s 记录）

## 10. 变更记录

| 日期 | 内容 |
|---|---|
| 2026-11-11 | 初稿：记录局内耗时结构、scope 矩阵实测、L1/L2/L3 方案与验证计划（未实施） |
| 2026-12-03 | 按 `main` @ `f65b963`（v0.2.13）与 MaaFw 5.16.1 复核：更新 33 页/124 次全场景、每格 4–5 个原生任务、scope 矩阵与各 L 项收益；移除已实现的 L2-5，废止 L3-2；更正滚动 guard 参数形式、canary 逐页要求、账本渠道路径与测试数量（见 §1.5） |
