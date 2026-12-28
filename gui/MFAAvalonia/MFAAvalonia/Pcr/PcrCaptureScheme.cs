using System;
using System.Collections.Generic;
using System.Linq;
using MaaFramework.Binding;
using MFAAvalonia.Configuration;
using MFAAvalonia.Helper.Converters;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

// One selectable screenshot scheme for a MAA/controller-level settings card.
public sealed record PcrScreenshotBackendOption(string Value, string Label);

// The axis editor has a selector. Labyrinth follows the active connection.
internal static class PcrCaptureScheme
{
    internal static string Default => PcrCaptureBackends.Default;

    internal static IReadOnlyList<PcrScreenshotBackendOption> Options { get; } =
        PcrCaptureBackends.Ui.Select(backend =>
            new PcrScreenshotBackendOption(backend, PcrCaptureBackends.UiLabel(backend))).ToList();

    internal static bool IsKnown(string? backend) => PcrCaptureBackends.IsKnown(backend);

    // Saved settings must round-trip exactly; an unknown value is a settings error.
    internal static string Require(string? backend) => IsKnown(backend)
        ? backend!
        : throw new InvalidOperationException("截图方案设置无效");

    internal static string Normalize(string? backend) => IsKnown(backend) ? backend! : Default;

    internal static string Note(string backend) => PcrCaptureBackends.PerformanceNote(Require(backend));

    // Read the same per-instance value as the connection page, once at start.
    internal static string ConnectionBackend(InstanceConfiguration config)
    {
        var method = config.GetValue(ConfigurationKeys.AdbControlScreenCapType, AdbScreencapMethods.None,
            [AdbScreencapMethods.All, AdbScreencapMethods.Default], new UniversalEnumConverter<AdbScreencapMethods>());
        return method switch
        {
            AdbScreencapMethods.RawWithGzip => "raw-gzip-only",
            AdbScreencapMethods.EncodeToFileAndPull => "encode-pull",
            AdbScreencapMethods.Encode => PcrCaptureBackends.Encode,
            AdbScreencapMethods.RawByNetcat => PcrCaptureBackends.RawNetcat,
            AdbScreencapMethods.MinicapDirect => "minicap-direct",
            AdbScreencapMethods.MinicapStream => PcrCaptureBackends.MinicapStream,
            AdbScreencapMethods.EmulatorExtras => PcrCaptureBackends.EmulatorExtras,
            _ => Default
        };
    }

    // Labyrinth builds its Maa controller inside the Python child, so the Owner
    // only resolves the emulator-native vendor config here. The child injects the
    // game package from the selected server and validates the whole structure.
    internal static void BindLabExtras(JObject request)
    {
        if ((string?)request["capture_backend"] != PcrCaptureBackends.EmulatorExtras) return;
        var connection = request["connection"] ?? throw new InvalidOperationException("缺少 ADB 设备设置。");
        request["capture_extras"] = PcrCaptureExtras.Resolve(new JObject { ["connection"] = connection.DeepClone() });
    }
}
