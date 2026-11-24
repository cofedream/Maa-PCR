# scrcpy-sim：scrcpy 调研的离线证据与抓取物

本目录只放**离线资料/证据**，不连设备、不发输入。主报告：`../scrcpy-options.md`。

## 目录

- `raw/`：本次抓取的官方文档、源码、issue JSON、第三方文章快照（64 个文件），例如
  - `scrcpy-README.md`、`scrcpy-doc-video.md`、`scrcpy-doc-develop.md`、`scrcpy-FAQ.md`
  - `scrcpy-SurfaceEncoder-master.java`、`scrcpy-v1.20-SurfaceEncoder.java`
  - `pyscrcpy-core.py`（= yixinNB/pyscrcpy main，server 1.20、control/stay_awake/display 硬编码）
  - `scrcpyclient-*.py`（leng-yue/py-scrcpy-client main）
  - `mysc-video.py`、`mysc-connection.py`、`mysc-LICENSE`（MYScrcpy scrcpy 3.3.4 客户端）
  - `maa-MinicapStream.cpp`、`maa-MinicapBase.cpp`、`maa-ScreencapAgent.cpp`、`maa-MaaCustomController.h`、`maa-ControllerAgent.cpp`（MaaFramework v5.16.1）
  - `minicap-README.md`、`minicap-minicap.cpp`（minicap 帧只在变化时发送 / 默认 JPEG Q80）
  - `issue-6500*.json`、`issue-6899*.json`、`issue-6642*.json`、`pyscrcpyclient-issue-94*.json` 等
  - `pypi-*.json`（PyPI 元数据：av/adbutils/pyscrcpy/scrcpy-client/mysc/screen-buffer-mcp）
- `wheels/pyscrcpy-1.0.1-py3-none-any.whl`：pyscrcpy 发布物（48,998B；内含 `scrcpy-server.jar` 37,139B，服务端 1.20）。
- `evidence/pip-pyscrcpy-py313.txt`：本机 Python 3.13.16 下 `pip install --dry-run pyscrcpy` 的 **ResolutionImpossible** 证据（`pyscrcpy 1.0.1 depends on av<11,>=9`，3.13 无对应 av 轮子）。
- `target/`：为空（PyAV 未安装成功，见下）。

## 未完成事项（限制说明）

- PyAV (`av` 19.0.2, win_amd64 cp312-abi3, 26.8MB) 从 files.pythonhosted 直连下载被限速（13 分钟仅 3.8/26.8MB），**本机离线 H.264 解码基准未完成**；报告中的主机解码成本用 lead 的 JPEG/mp4v 实测作量级参考，标 [推测]。
- 未连接任何模拟器/游戏/ADB，**没有** scrcpy/MinicapStream 的实机延迟/静屏数据；这些在报告里标 [需实机]，并给出 AB 计划（`../scrcpy-options.md` §6.4）。
