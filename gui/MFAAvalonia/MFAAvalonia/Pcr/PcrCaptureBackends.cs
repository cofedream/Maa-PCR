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
        EmulatorExtras => PcrText.T("pcr.capture.backends.ui_label"),
        MinicapStream => PcrText.T("pcr.capture.backends.ui_label_2"),
        RawNetcat => PcrText.T("pcr.capture.backends.ui_label_3"),
        Encode => "encode（ADB PNG）",
        _ => PcrText.T("pcr.capture.backends.text")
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
            PcrText.T("pcr.capture.backends.performance_note"),
        MinicapStream =>
            PcrText.T("pcr.capture.backends.performance_note_2"),
        RawNetcat =>
            PcrText.T("pcr.capture.backends.performance_note_3"),
        Encode =>
            PcrText.T("pcr.capture.backends.performance_note_4"),
        _ => PcrText.T("pcr.capture.backends.performance_note_5")
    };
}
