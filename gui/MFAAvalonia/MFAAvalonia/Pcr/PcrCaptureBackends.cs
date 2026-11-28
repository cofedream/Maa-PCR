using System;
using MaaFramework.Binding;

namespace MFAAvalonia.Pcr;

// Single source for screenshot backend names, the settings dropdown order, the
// MaaFramework screencap-mask mapping and the read-only performance note.
//
// The axis runner is the first consumer. Once another configuration (for example
// the labyrinth flow) has been validated with a non-default backend, this can back
// a global settings entry without touching each business module.
internal static class PcrCaptureBackends
{
    internal const string RawGzip = "raw-gzip";
    internal const string Encode = "encode";
    internal const string RawNetcat = "raw-netcat";
    internal const string MinicapStream = "minicap-stream";
    internal const string EmulatorExtras = "emulator-extras";
    internal const string Default = RawGzip;

    // Every backend the wire protocol accepts. raw-netcat stays accepted for
    // compatibility, but it showed no benefit over raw-gzip and is unstable.
    internal static readonly string[] All = { RawGzip, Encode, RawNetcat, MinicapStream, EmulatorExtras };

    // The subset offered in the settings dropdown, in display order.
    internal static readonly string[] Ui = { RawGzip, EmulatorExtras, MinicapStream, Encode };

    internal static bool IsKnown(string? backend) => backend is not null && Array.IndexOf(All, backend) >= 0;

    internal static AdbScreencapMethods Methods(string backend) => backend switch
    {
        Encode => AdbScreencapMethods.Encode,
        RawGzip => AdbScreencapMethods.RawWithGzip,
        RawNetcat => AdbScreencapMethods.RawByNetcat,
        MinicapStream => AdbScreencapMethods.MinicapStream,
        EmulatorExtras => AdbScreencapMethods.EmulatorExtras,
        _ => throw new InvalidOperationException("未知的截图方案后端。")
    };

    // Name MaaFramework's speed test prints for the methods this project allows.
    internal static string MethodName(AdbScreencapMethods methods) => methods switch
    {
        AdbScreencapMethods.Encode => "Encode",
        AdbScreencapMethods.RawWithGzip => "RawWithGzip",
        AdbScreencapMethods.RawByNetcat => "RawByNetcat",
        AdbScreencapMethods.MinicapStream => "MinicapStream",
        AdbScreencapMethods.EmulatorExtras => "MuMuPlayerExtras",
        _ => throw new InvalidOperationException("未知的截图方法。")
    };

    // Measured on this project's MuMu 12 baseline (see docs/CAPTURE_BACKENDS.md).
    internal static string PerformanceNote(string backend) => backend switch
    {
        // EmulatorExtras is the emulator-native path (MuMu 12, LDPlayer 9, Androws
        // and other vendor renderers); this build only wires the MuMu 12 route.
        EmulatorExtras =>
            "模拟器原生截图（EmulatorExtras：直接向模拟器渲染进程取帧），实测 p50 约 6–7ms、无损；MaaFramework 支持 MuMu 12／LDPlayer 9／Androws 等，本版仅接入并验证 MuMu 12（需本机 MuMu 12 且游戏在默认显示屏（0），实例不匹配时开始前拒绝）。",
        MinicapStream =>
            "流式 JPEG，实测 p50 约 12–16ms；有损、静屏可能返回旧帧，会改变模板/槽位阈值判定，不推荐。",
        Encode =>
            "ADB PNG，实测 p50 约 265–355ms；无损但最慢，仅作兼容兜底。",
        _ => "ADB gzip 截图，实测 p50 约 171–212ms；无损、兼容性最好（默认）。"
    };
}
