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
        EmulatorExtras => "emulator-extras（MuMu 直连）",
        MinicapStream => "minicap-stream（有损，仅默认屏）",
        RawNetcat => "raw-netcat（旧设置，仅默认屏）",
        Encode => "encode（ADB PNG）",
        _ => "raw-gzip（默认，无损）"
    };

    internal static string PerformanceNote(string backend) => backend switch
    {
        EmulatorExtras =>
            "仅支持本机 MuMu 12。按所选设备核对实例、游戏和显示屏，截图走原生接口，操作仍走 ADB。切换游戏或实例后需重新开始。",
        MinicapStream =>
            "仅支持默认屏。JPEG 有损压缩可能影响识别，静止画面可能返回旧帧。",
        RawNetcat =>
            "已保留旧设置，仅支持默认屏。连接不稳定时建议改用 raw-gzip。",
        Encode =>
            "使用 ADB PNG 无损截图。其他方式连接失败时可选用，通常耗时较长。",
        _ => "优先使用 ADB gzip 无损截图。若在性能设置里开启 MuMu 加速，将先核对独立游戏屏，条件不符时使用 ADB。"
    };
}
