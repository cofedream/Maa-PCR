using System;
using MaaFramework.Binding;

namespace MFAAvalonia.Pcr;

// Single source for screenshot backend names, the settings dropdown order,
// labels, the MaaFramework screencap-mask mapping and the read-only
// performance note.
//
// The Labyrinth child builds its controller in Python, so the MaaFramework
// method mask and speed-test log names live in src/pcr_maa/capture_backend.py
// as well; both lists must stay in step. The axis profile builds its controller
// here and reads the mask mapping from this class.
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

    // Log names MaaFramework may print for the emulator-native mask; the actual
    // vendor name is only known after the controller connects.
    internal static readonly string[] EmulatorExtrasLogNames =
        { "MuMuPlayerExtras", "LDPlayerExtras", "AndrowsExtras" };

    internal static bool IsKnown(string? backend) => backend is not null && Array.IndexOf(All, backend) >= 0;

    // Settings dropdown label for one backend.
    internal static string UiLabel(string backend) => backend switch
    {
        EmulatorExtras => PcrText.T("emulator-extras（MuMu 直连）"),
        MinicapStream => PcrText.T("minicap-stream（有损，仅默认屏）"),
        RawNetcat => PcrText.T("raw-netcat（旧设置，仅默认屏）"),
        Encode => "encode（ADB PNG）",
        _ => PcrText.T("raw-gzip（默认，无损）")
    };

    internal static AdbScreencapMethods Methods(string backend) => backend switch
    {
        Encode => AdbScreencapMethods.Encode,
        RawGzip => AdbScreencapMethods.RawWithGzip,
        RawNetcat => AdbScreencapMethods.RawByNetcat,
        MinicapStream => AdbScreencapMethods.MinicapStream,
        EmulatorExtras => AdbScreencapMethods.EmulatorExtras,
        _ => throw new InvalidOperationException("未知的截图方案后端。")
    };

    // Names MaaFramework's speed test may print for the requested method. Only the
    // emulator-native mask has more than one possible vendor name.
    internal static string[] ExpectedMethodNames(string backend) => backend switch
    {
        EmulatorExtras => EmulatorExtrasLogNames,
        _ => new[] { MethodName(Methods(backend)) }
    };

    // Name of a single, unambiguous method (used for the non-extras backends).
    internal static string MethodName(AdbScreencapMethods methods) => methods switch
    {
        AdbScreencapMethods.Encode => "Encode",
        AdbScreencapMethods.RawWithGzip => "RawWithGzip",
        AdbScreencapMethods.RawByNetcat => "RawByNetcat",
        AdbScreencapMethods.MinicapStream => "MinicapStream",
        AdbScreencapMethods.EmulatorExtras => "MuMuPlayerExtras",
        _ => throw new InvalidOperationException("未知的截图方法。")
    };

    internal static string PerformanceNote(string backend) => backend switch
    {
        EmulatorExtras =>
            PcrText.T("仅支持本机 MuMu 12。按所选设备核对实例、游戏和显示屏，截图走原生接口，操作仍走 ADB。切换游戏或实例后需重新开始。"),
        MinicapStream =>
            PcrText.T("仅支持默认屏。JPEG 有损压缩可能影响识别，静止画面可能返回旧帧。"),
        RawNetcat =>
            PcrText.T("已保留旧设置，仅支持默认屏。连接不稳定时建议改用 raw-gzip。"),
        Encode =>
            PcrText.T("使用 ADB PNG 无损截图。其他方式连接失败时可选用，通常耗时较长。"),
        _ => PcrText.T("优先使用 ADB gzip 无损截图。若在性能设置里开启 MuMu 加速，将先核对独立游戏屏，条件不符时使用 ADB。")
    };
}
