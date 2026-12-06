using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Xml.Linq;
using Avalonia.Controls;
using MFAAvalonia.Configuration;
using MFAAvalonia.Pcr;
using MFAAvalonia.ViewModels.Pages;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

// The screenshot scheme is a shared module: the Labyrinth page embeds its selector,
// the profile saves its own value, and the start request carries it to the Python
// child. No device, controller or network is used here.
internal static class CaptureSchemeChecks
{
    private const string DefaultBackend = "raw-gzip";
    private static readonly XNamespace Xaml = "http://schemas.microsoft.com/winfx/2006/xaml";

    internal static void Run(string sourceRoot, Func<InstanceConfiguration, TaskQueueViewModel> owner,
        Action<bool, string> require)
    {
        var gui = Path.Combine(sourceRoot, "gui", "MFAAvalonia", "MFAAvalonia");
        XElement Labyrinth(string name) => XDocument.Load(Path.Combine(gui, "Pcr", "PcrLabyrinthView.axaml"))
            .Descendants().Single(node => ((string?)node.Attribute(Xaml + "Name") ?? (string?)node.Attribute("Name")) == name);

        require(Labyrinth("CaptureSchemeSettings").Name.LocalName == "StackPanel", "labyrinth_capture_section_present");
        var labyrinthSelector = Labyrinth("LabyrinthCaptureSchemeSelector");
        require(labyrinthSelector.Name.LocalName == "PcrCaptureSchemeSelector"
            && ((string?)labyrinthSelector.Attribute("Backend"))?.Contains("LabyrinthSettings.CaptureBackend",
                StringComparison.Ordinal) == true,
            "labyrinth_page_embeds_shared_capture_selector");

        // The shared selector must show the player-facing label and note, not the
        // option record's ToString().
        var selectorControl = new PcrCaptureSchemeSelector();
        var combo = selectorControl.FindControl<ComboBox>("Selector")!;
        require(combo.ItemsSource is { } source && source.Cast<object>().Count() == 4
            && combo.ItemTemplate != null
            && combo.SelectedItem is PcrScreenshotBackendOption { Value: DefaultBackend } defaultOption
            && defaultOption.Label.Contains(DefaultBackend, StringComparison.Ordinal),
            "capture_selector_renders_four_labelled_options");
        require(selectorControl.FindControl<TextBlock>("Note")!.Text!.Contains("ADB gzip", StringComparison.Ordinal),
            "capture_selector_shows_the_performance_note");

        // The emulator-native extras instance is matched from the selected ADB
        // port, so a non-zero MuMu instance (for example index 2) works the same
        // as index 0. Missing or ambiguous matches still fail closed.
        var extrasType = typeof(PcrLabyrinthSettings).Assembly.GetType("MFAAvalonia.Pcr.PcrCaptureExtras")!;
        var match = extrasType.GetMethod("MuMuInstance", BindingFlags.Static | BindingFlags.NonPublic)!;
        JObject Instance(string index, int port) => new() {
            ["index"] = index, ["adb_host_ip"] = "127.0.0.1", ["adb_port"] = port,
            ["is_process_started"] = true, ["is_android_started"] = true, ["player_state"] = "start_finished" };
        var inventory = new JObject { ["0"] = Instance("0", 16384), ["2"] = Instance("2", 16448) };
        JObject Match(int port) => (JObject)match.Invoke(null, [inventory, port])!;
        require((string?)Match(16384)["index"] == "0" && (string?)Match(16448)["index"] == "2",
            "mumu_instance_matched_by_selected_adb_port");
        require((string?)((JObject)match.Invoke(null, [Instance("2", 16448), 16448])!)["index"] == "2",
            "single_instance_inventory_supported");
        bool Refused(object value, int port)
        {
            try { match.Invoke(null, [value, port]); return false; }
            catch (TargetInvocationException ex) when (ex.InnerException is InvalidOperationException) { return true; }
        }
        require(Refused(inventory, 16000), "unmatched_instance_rejected");
        require(Refused(new JObject { ["0"] = Instance("0", 16448), ["2"] = Instance("2", 16448) }, 16448),
            "ambiguous_instance_rejected");

        const string id = "pcr-capture-scheme";
        const string adbPath = @"C:\fixture\adb.exe";
        const string serial = "127.0.0.1:16384";
        var settings = new PcrLabyrinthSettings(owner(new InstanceConfiguration(id)));
        require(settings.CaptureBackend == DefaultBackend, "labyrinth_capture_defaults_to_raw_gzip");
        settings.ExpectedPlayerId = "123456789";
        settings.Username = "fixture-user";
        settings.Password = "fixture-password";
        var request = settings.BuildStartRequest(adbPath, serial, false, true);
        require((string?)request["capture_backend"] == DefaultBackend
            && !request.ContainsKey("capture_extras"), "labyrinth_start_request_defaults_to_raw_gzip");

        settings.CaptureBackend = "encode";
        require(settings.Status.StartsWith("已自动保存", StringComparison.Ordinal),
            "labyrinth_capture_change_saves_automatically");
        var reopened = new PcrLabyrinthSettings(owner(new InstanceConfiguration(id)));
        require(reopened.CaptureBackend == "encode", "labyrinth_capture_persists_per_profile");
        var encodeRequest = settings.BuildStartRequest(adbPath, serial, false, true);
        require((string?)encodeRequest["capture_backend"] == "encode"
            && !encodeRequest.ContainsKey("capture_extras"), "labyrinth_start_request_carries_the_scheme");

        // A value from a newer/older build must not brick the account.
        var stale = new InstanceConfiguration("pcr-capture-scheme-stale");
        stale.SetValueAndPersist(PcrLabyrinthSettings.Key, new JObject {
            ["goals"] = new JArray(new JObject { ["guild_id"] = 1, ["clears"] = 1 }),
            ["capture_backend"] = "bogus" }.ToString(Formatting.None));
        require(new PcrLabyrinthSettings(owner(stale)).CaptureBackend == DefaultBackend,
            "labyrinth_capture_unknown_saved_value_falls_back");

        // emulator-extras needs a resolved vendor; without one Start refuses before
        // any device work instead of silently falling back to another scheme.
        var extras = new PcrLabyrinthSettings(owner(new InstanceConfiguration("pcr-capture-scheme-extras")));
        extras.ExpectedPlayerId = "123456789";
        extras.Username = "fixture-user";
        extras.Password = "fixture-password";
        extras.CaptureBackend = "emulator-extras";
        var refused = false;
        try { extras.BuildStartRequest(adbPath, serial, false, true); }
        catch (InvalidOperationException) { refused = true; }
        require(refused, "labyrinth_emulator_extras_fails_closed_before_start");
    }
}
