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
    // MuMu 12 route: the only EmulatorExtras variant with device evidence here.
    internal const string EmulatorExtras = "emulator-extras";
    // Pre-configured but untested routes for the other vendors MaaFramework
    // supports; the Owner resolves them best-effort and fails closed.
    internal const string EmulatorExtrasLD = "emulator-extras-ld";
    internal const string EmulatorExtrasAndrows = "emulator-extras-androws";
    internal const string Default = RawGzip;

    // Every backend the wire protocol accepts. raw-netcat stays accepted for
    // compatibility, but it showed no benefit over raw-gzip and is unstable.
    internal static readonly string[] All =
    {
        RawGzip, Encode, RawNetcat, MinicapStream,
        EmulatorExtras, EmulatorExtrasLD, EmulatorExtrasAndrows
    };

    // The subset offered in the settings dropdown, in display order.
    internal static readonly string[] Ui =
    {
        RawGzip, EmulatorExtras, EmulatorExtrasLD, EmulatorExtrasAndrows, MinicapStream, Encode
    };

    internal static readonly string[] EmulatorExtrasNames =
        { EmulatorExtras, EmulatorExtrasLD, EmulatorExtrasAndrows };

    // Backends with device evidence in docs/CAPTURE_BACKENDS.md. The LDPlayer and
    // Androws EmulatorExtras routes are configured in advance but marked untested.
    internal static readonly string[] Tested =
        { RawGzip, Encode, RawNetcat, MinicapStream, EmulatorExtras };

    internal static bool IsKnown(string? backend) => backend is not null && Array.IndexOf(All, backend) >= 0;

    internal static bool IsEmulatorExtras(string? backend)
        => backend is not null && Array.IndexOf(EmulatorExtrasNames, backend) >= 0;

    internal static AdbScreencapMethods Methods(string backend) => backend switch
    {
        Encode => AdbScreencapMethods.Encode,
        RawGzip => AdbScreencapMethods.RawWithGzip,
        RawNetcat => AdbScreencapMethods.RawByNetcat,
        MinicapStream => AdbScreencapMethods.MinicapStream,
        EmulatorExtras or EmulatorExtrasLD or EmulatorExtrasAndrows => AdbScreencapMethods.EmulatorExtras,
        _ => throw new InvalidOperationException("未知的截图方案后端。")
    };

    // Per-backend names MaaFramework's speed test may print for the one requested
    // method. The three EmulatorExtras variants share the mask but differ here.
    internal static string[] ExpectedMethodNames(string backend) => backend switch
    {
        EmulatorExtras => new[] { "MuMuPlayerExtras" },
        EmulatorExtrasLD => new[] { "LDPlayerExtras" },
        EmulatorExtrasAndrows => new[] { "AndrowsExtras" },
        _ => new[] { MethodName(Methods(backend)) }
    };

    // Name of a single, unambiguous method (used for the non-extras backends and
    // for evidence reporting where the log name is already known).
    internal static string MethodName(AdbScreencapMethods methods) => methods switch
    {
        AdbScreencapMethods.Encode => "Encode",
        AdbScreencapMethods.RawWithGzip => "RawWithGzip",
        AdbScreencapMethods.RawByNetcat => "RawByNetcat",
        AdbScreencapMethods.MinicapStream => "MinicapStream",
        AdbScreencapMethods.EmulatorExtras => "EmulatorExtras",
        _ => throw new InvalidOperationException("未知的截图方法。")
    };

    // Measured on this project's MuMu 12 baseline (see docs/CAPTURE_BACKENDS.md).
    // The LDPlayer/Androws notes must stay explicit about being untested.
    internal static string PerformanceNote(string backend) => backend switch
    {
        EmulatorExtras =>
            "模拟器原生截图（EmulatorExtras：直接向模拟器渲染进程取帧），实测 p50 约 6–7ms、无损；本版接入并验证 MuMu 12（需本机 MuMu 12 且游戏在默认显示屏（0），实例不匹配时开始前拒绝）。",
        EmulatorExtrasLD =>
            "模拟器原生截图（LDPlayer 9 的 ldopengl64 renderer）；预配置但**未经本机验证**：按实例索引/PID 取帧，解析或识别异常会在输入前停止，建议先只读观察。",
        EmulatorExtrasAndrows =>
            "模拟器原生截图（Androws 通道）；预配置但**未经本机验证**：解析或识别异常会在输入前停止，建议先只读观察。",
        MinicapStream =>
            "流式 JPEG，实测 p50 约 12–16ms；有损、静屏可能返回旧帧，会改变模板/槽位阈值判定，不推荐。",
        Encode =>
            "ADB PNG，实测 p50 约 265–355ms；无损但最慢，仅作兼容兜底。",
        _ => "ADB gzip 截图，实测 p50 约 171–212ms；无损、兼容性最好（默认）。"
    };
}
