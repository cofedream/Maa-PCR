using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

// One selectable screenshot scheme for a MAA/controller-level settings card.
public sealed record PcrScreenshotBackendOption(string Value, string Label);

// Shared screenshot-scheme module: the settings dropdown entries, the validation
// used when a saved value is loaded, the read-only performance note and the
// emulator-native extras the Labyrinth Owner hands to the Python child. Each
// profile saves its own value; only this module decides what a value means.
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

    // Older/Labyrinth account data may hold a value this build no longer offers;
    // fall back to the default instead of making the whole account unreadable.
    internal static string Normalize(string? backend) => IsKnown(backend) ? backend! : Default;

    internal static string Note(string backend) => PcrCaptureBackends.PerformanceNote(Require(backend));

    // Labyrinth builds its Maa controller inside the Python child, so the Owner
    // only resolves the emulator-native vendor config here. The child injects the
    // game package from the selected server and validates the whole structure.
    internal static void BindLabExtras(JObject request)
    {
        if (Require((string?)request["capture_backend"]) != PcrCaptureBackends.EmulatorExtras) return;
        var connection = request["connection"] ?? throw new InvalidOperationException("缺少 ADB 设备设置。");
        request["capture_extras"] = PcrCaptureExtras.Resolve(new JObject { ["connection"] = connection.DeepClone() });
    }
}
