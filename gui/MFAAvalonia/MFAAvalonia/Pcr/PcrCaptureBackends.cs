using System;

namespace MFAAvalonia.Pcr;

// Single source for screenshot backend names, the settings dropdown order,
// labels and the read-only performance note.
//
// The Labyrinth child builds its controller in Python, so the MaaFramework
// method mask and speed-test log names live in src/pcr_maa/capture_backend.py.
// Adding a backend means updating this list and that Python contract together.
internal static class PcrCaptureBackends
{
    internal const string RawGzip = "raw-gzip";
    internal const string Encode = "encode";
    internal const string RawNetcat = "raw-netcat";
    internal const string MinicapStream = "minicap-stream";
    // One backend for the emulator-native path. Only the verified local MuMu 12
    // route is open; LDPlayer 9 / Androws are not enabled until their ADB serial
    // has a verified correspondence to a local emulator instance.
    internal const string EmulatorExtras = "emulator-extras";
    internal const string Default = RawGzip;

    // Every backend the wire protocol accepts. raw-netcat stays accepted for
    // compatibility, but it showed no benefit over raw-gzip and is unstable.
    internal static readonly string[] All = { RawGzip, Encode, RawNetcat, MinicapStream, EmulatorExtras };

    // The subset offered in the settings dropdown, in display order.
    internal static readonly string[] Ui = { RawGzip, EmulatorExtras, MinicapStream, Encode };

    internal static bool IsKnown(string? backend) => backend is not null && Array.IndexOf(All, backend) >= 0;

    // Settings dropdown label for one backend.
    internal static string UiLabel(string backend) => backend switch
    {
        EmulatorExtras => "emulator-extras（模拟器原生截图，自动识别）",
        MinicapStream => "minicap-stream（快速，有损）",
        Encode => "encode（ADB PNG，最慢）",
        _ => "raw-gzip（默认，ADB 无损）"
    };

    // Measured on this project's MuMu 12 baseline (see docs/CAPTURE_SCHEMES.md).
    // Only the verified MuMu 12 route is open; state the closed routes plainly.
    internal static string PerformanceNote(string backend) => backend switch
    {
        EmulatorExtras =>
            "模拟器原生截图（EmulatorExtras），目前仅开放已验证的本机 MuMu 12：按设备栏所选实例的 ADB 端口唯一匹配，实测 p50 约 6–7ms、无损；LDPlayer 9／Androws 尚未验证、暂不开放，识别或读取异常在输入前停止；需游戏在默认显示屏（0）。",
        MinicapStream =>
            "流式 JPEG，实测 p50 约 12–16ms；有损、静屏可能返回旧帧，会改变模板/槽位阈值判定，不推荐。",
        Encode =>
            "ADB PNG，实测 p50 约 265–355ms；无损但最慢，仅作兼容兜底。",
        _ => "ADB gzip 截图，实测 p50 约 171–212ms；无损、兼容性最好（默认）。"
    };
}
