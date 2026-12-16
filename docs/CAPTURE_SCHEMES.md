# 截图方案（MAA 控制器级公共设置）

> 范围：PCR 各配置共用的“截图方案”设置项与 MaaFramework 控制器截图后端。首个使用方是黎明界；其它配置将来需要时直接复用同一套设置与校验。
> 代码：`src/pcr_maa/capture_backend.py`（Python 校验/掩码/日志名）、`gui/MFAAvalonia/MFAAvalonia/Pcr/PcrCaptureBackends.cs`（名单、默认值与界面说明）、`PcrCaptureScheme.cs`（设置项与 extras 入口）、`PcrCaptureExtras.cs`（模拟器厂商解析）、`PcrCaptureSchemeSelector.axaml`（共享下拉框控件；当前由黎明界设置页使用，其它配置可直接复用）。

## 1. 可选方案

| 方案 | 机制 | 有损 | 实测 p50（MuMu 12） | 说明 |
|---|---|---:|---:|---|
| `raw-gzip`（默认） | `adb exec-out screencap \| gzip -1` | 否 | 171–212 ms | 兼容性最好；请求 Encode\|RawWithGzip 两个无损方法让 Maa 测速挑选 |
| `emulator-extras` | 模拟器厂商渲染接口（MuMu 12 的 `external_renderer_ipc.dll`） | 否 | 6.2–7.0 ms | 目前仅开放已验证的本机 MuMu 12；LDPlayer 9／Androws 未验证、暂不开放；需默认显示屏 |
| `minicap-stream` | minicap 流式 JPEG | **是** | 11.8–15.9 ms | 有损、静屏可能返回旧帧，会改变模板/OCR  输入，不推荐 |
| `encode` | `adb exec-out screencap -p` | 否 | 265–355 ms | 兼容兜底，最慢 |
| `raw-netcat` | adb 管道裸帧 | 否 | 176–205 ms | 与 raw-gzip 同量级且更不稳；协议层接受、界面不提供入口 |

以上数据来自本仓库打轴器性能调研阶段的同机 A/B（同设备、1280×720、`set_screenshot_target_short_side(720)`）。EmulatorExtras 与 ADB 无损方案在静态 UI ROI 逐像素一致（mean=0）；MinicapStream 有 JPEG 噪声且静屏可能返回旧帧。

## 2. 设置项

- 下拉框默认 `raw-gzip`，界面提供 `raw-gzip`／`emulator-extras`／`minicap-stream`／`encode` 四项，下方只读显示该方案的实测性能说明。
- 这是 **MAA/控制器级设置**，不属于任务文档，也不写入导出配置；改动后下次开始任务时生效。
- 各配置**各存一份**：黎明界保存在所选账号的 `capture_backend`；未知/旧值载入时回退默认，不会让账号库无法读取。
- 多个模拟器同时运行时按所选设备的 ADB 串号解析 MuMu 实例（实例 0 是 `127.0.0.1:16384`，实例 1 是 `16416`…），开着多个实例不影响 `emulator-extras`；已用两个 MuMu 实例做只读探针验证，实例 0 与非 0 的实例 2 都成功取帧。
- 多开没有启动顺序要求：只需**所选实例**在点开始前已启动（extras 要按 ADB 端口在 MuMuManager 实例表里唯一匹配并读到就绪）；游戏启动与否不影响选择（协议模式由流程启动游戏后再截图，若游戏已启动需在该实例默认显示屏（0），开启自动关闭角色加入动画时勾选“跳过…”）；其它实例运行与否、先后启动都不影响。
- 公共控件 `PcrCaptureSchemeSelector` 由设置页嵌入并通过 `Backend` 双向绑定到各自的设置对象，选项、标签与说明只有一个来源。

## 3. 黎明界接入

- 开始请求新增 `capture_backend`。选择 `emulator-extras` 时，Owner 用 `PcrCaptureExtras` 按所选设备的 adb.exe 位置识别本机 MuMu 12，解析安装根、SDK 库、实例号，把**不含游戏包名**的厂商配置作为 `capture_extras` 交给子进程。仅接受 `127.0.0.1:端口` 的本机 MuMu 串号，并须在 MuMuManager 实例表中唯一匹配到实例；LDPlayer 9／Androws 路径只做识别后拒绝，不运行厂商管理器，也不解析实例。
- Python `parse_request` 严格校验后端与 extras（厂商、`enable`、安装路径与 SDK 文件名、实例号），并把游戏包名固定为所选渠道服的包名；请求不能自带包名。随后按方案创建控制器：
  - `raw-gzip` 请求 `Encode|RawWithGzip`（6），与旧版行为一致；
  - 其它方案只请求自己那一个方法（2/8/32/64），避免 Maa 测速挑到别的后端；
  - `emulator-extras` 把校验后的 `extras` 合并进控制器选项；
  - 连接后由 `capture_performance` 侧车从原生日志记录实际选中的方法与 mask。
- 失败语义（都在创建控制器前停止，不回退、不发游戏输入）：
  - `emulator-extras` 目前只开放已验证的本机 MuMu 12 路径：非 `127.0.0.1:端口` 的地址（包括局域网地址复用本机端口，如 `192.168.1.20:5555`）在读取实例前拒绝；LDPlayer 9／Androws 设备在解析实例前拒绝；MuMu 串号未唯一匹配或实例未就绪同样停止。Python 子进程侧的 `validate_extras` 也只接受 `mumu`。
  - 非默认显示屏使用只支持默认屏的方案（`emulator-extras`／`minicap-stream`／`raw-netcat`）→ `capture_backend_display_unsupported`；按画面模式和协议模式统一由 `requires_default_display` 判定，只看**逻辑显示**是否为 0，均在创建控制器前停止。物理 viewport 的 `uniqueId` 不是 ADB 显示号，新版 MuMu/Android 对显示 0 也会报 `local:<较大数字>`，不再据此误判（错误日志会带当前输入屏/截图屏）。
  - 协议流程会自行启动游戏，因此游戏尚未启动（`screen_display_game_not_foreground`）时，需要默认屏的方案允许继续、稍后再截图；`emulator-extras` 此时按所选实例的默认显示取帧。若游戏已经在前台，必须位于默认逻辑显示屏（0）；前台/焦点/显示读取失败或无法核对时仍以 `capture_backend_display_unsupported` 停止。按画面运行本身要求游戏已在前台。

## 4. 局限与验证

- LDPlayer 9／Androws 暂不开放：其 ADB 串号与本机实例的对应关系尚未验证（`ldconsole list2` 不提供 ADB 串号，按端口推导实例号无法证明与 LAN ADB 目标相同），当前只按安装特征识别并 fail-closed；MuMu 12 是唯一开放的厂商路径。识别或解析异常一律在输入前停止。
- 黎明界的非默认截图方案仍需实机复验（连接期速度测试、默认显示屏要求、失败现场）。只读探针（InputMethod=None、两个 MuMu 实例同时运行、指向实例 0）：连接 405 ms，连续 6 帧 1280×720 成功。离线检查覆盖：请求字段与 extras 篡改拒绝、各后端 mask/选项、控制不当机、GUI 页面共享控件与按账号保存。
- `emulator-extras` 依赖玩家已安装的模拟器厂商组件；交付包不附带厂商 DLL。
