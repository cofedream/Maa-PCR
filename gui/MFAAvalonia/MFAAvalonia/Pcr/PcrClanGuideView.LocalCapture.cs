using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Media.Imaging;
using Avalonia.Platform.Storage;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

public sealed partial class PcrClanGuideView
{
    private static bool IsLocalCapture(JToken? source) =>
        (string?)source?["kind"] is "web_capture" or "game_capture";

    private static Choice[] PageChoices(JObject material) => IsLocalCapture(material["source"]) ? Array.Empty<Choice>()
        : ((JArray)material["pages"]!).Select(p => new Choice(p["page"]!.ToString(), $"P{p["page"]} · {p["label"]}")).ToArray();

    private static Choice TeamChoice(JObject job)
    {
        var source = job["source"]!;
        var label = (string?)job["team_label"] ?? PcrText.T("pcr.clan.guide.view.local.capture.team_choice");
        var description = job["boss"]?.Type == JTokenType.Integer ? $"{label} · BOSS {job["boss"]}" : label;
        if (!IsLocalCapture(source)) description += PcrText.T("pcr.clan.guide.view.local.capture.team_choice_2", source["at_seconds"]);
        return new Choice((string)source["job_id"]!, description);
    }

    private static string RegionName(string? region) => region switch { "JP" => PcrText.T("pcr.clan.guide.view.local.capture.region_name_3"), "TW" => PcrText.T("pcr.clan.guide.view.local.capture.region_name"), _ => PcrText.T("pcr.clan.guide.view.local.capture.region_name_2") };

    private static string CaptureOrigin(JObject source) =>
        RegionName((string?)source["region"]) + ((string?)source["kind"] == "web_capture" ? PcrText.T("pcr.clan.guide.view.local.capture.capture_origin") : PcrText.T("pcr.clan.guide.view.local.capture.capture_origin_2"));

    private static string DescribeCapture(JObject source)
    {
        var origin = CaptureOrigin(source);
        if (source["url"] != null) origin += " · " + (string?)source["url"];
        var region = (string?)source["region"];
        var settings = (string?)source["settings_origin"] == "author" ? PcrText.T("pcr.clan.guide.view.local.capture.describe_capture") : PcrText.T("pcr.clan.guide.view.local.capture.describe_capture_2");
        var damage = (long?)source["reference_damage"];
        var text = PcrText.T("pcr.clan.guide.view.local.capture.describe_capture_3", origin, settings,
            damage?.ToString("N0", CultureInfo.InvariantCulture) ?? PcrText.T("pcr.clan.guide.view.local.capture.describe_capture_4"));
        if (region != "CN") text += PcrText.T("pcr.clan.guide.view.local.capture.describe_capture_5");
        return text;
    }

    private void ShowBundleStatus()
    {
        SetVideoStatus(IsLocalCapture(bundle?["source"]) ? PcrText.T("pcr.clan.guide.view.local.capture.show_bundle_status") :
            teams.SelectedItem is Choice ? PcrText.T("pcr.clan.guide.view.local.capture.show_bundle_status_2") : PcrText.T("pcr.clan.guide.view.local.capture.show_bundle_status_3"));
    }

    private Control CreateLocalCaptureControls()
    {
        var kind = new ComboBox { ItemsSource = new[] { new Choice("web_capture", PcrText.T("pcr.clan.guide.view.local.capture.capture_origin")), new Choice("game_capture", PcrText.T("pcr.clan.guide.view.local.capture.capture_origin_2")) }, SelectedIndex = 0 };
        var region = new ComboBox { ItemsSource = new[] { new Choice("CN", PcrText.T("pcr.clan.guide.view.local.capture.region_name_2")), new Choice("JP", PcrText.T("pcr.clan.guide.view.local.capture.region_name_3")), new Choice("TW", PcrText.T("pcr.clan.guide.view.local.capture.region_name")) }, SelectedIndex = 0 };
        var settings = new ComboBox { ItemsSource = new[] { new Choice("author", PcrText.T("pcr.clan.guide.view.local.capture.describe_capture")), new Choice("player_trial", PcrText.T("pcr.clan.guide.view.local.capture.describe_capture_2")) }, PlaceholderText = PcrText.T("pcr.clan.guide.view.local.capture.create_local_capture_controls") };
        var url = new TextBox { Watermark = PcrText.T("pcr.clan.guide.view.local.capture.create_local_capture_controls_2"), MinWidth = 280 };
        var damage = new TextBox { Watermark = PcrText.T("pcr.clan.guide.view.local.capture.create_local_capture_controls_3"), MinWidth = 240 };
        AutomationProperties.SetName(kind, PcrText.T("pcr.clan.guide.view.local.capture.create_local_capture_controls_4")); AutomationProperties.SetName(region, PcrText.T("pcr.clan.guide.view.local.capture.create_local_capture_controls_5"));
        AutomationProperties.SetName(settings, PcrText.T("pcr.clan.guide.view.local.capture.create_local_capture_controls_7")); AutomationProperties.SetName(url, PcrText.T("pcr.clan.guide.view.local.capture.create_local_capture_controls_6"));
        AutomationProperties.SetName(damage, PcrText.T("pcr.clan.guide.view.local.capture.create_local_capture_controls_8"));
        kind.SelectionChanged += (_, _) => url.IsVisible = (kind.SelectedItem as Choice)?.Value == "web_capture";

        async void Pick()
        {
            try
            {
                if (kind.SelectedItem is not Choice origin || region.SelectedItem is not Choice server || settings.SelectedItem is not Choice selectedSettings)
                    throw new InvalidDataException("请选择截图来源、来源服务器和开场设置来源。");
                var raw = damage.Text?.Trim();
                long? reference = null;
                if (!string.IsNullOrEmpty(raw))
                {
                    if (!long.TryParse(raw, NumberStyles.None, CultureInfo.InvariantCulture, out var number) || number <= 0)
                        throw new InvalidDataException("原件参考伤害须填写正整数，未提供时留空。");
                    reference = number;
                }
                var address = origin.Value == "web_capture" ? url.Text?.Trim() : null;
                var top = TopLevel.GetTopLevel(this);
                if (top == null) return;
                var files = await top.StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions {
                    Title = PcrText.T("pcr.clan.guide.view.local.capture.pick"), AllowMultiple = false,
                    FileTypeFilter = new[] { new FilePickerFileType(PcrText.T("pcr.clan.guide.view.local.capture.pick_2")) { Patterns = new[] { "*.png" } } }
                });
                if (files.Count == 1)
                    await ImportLocalCaptureAsync(files[0].TryGetLocalPath() ?? throw new InvalidDataException("请选择本机原图。"),
                        origin.Value, server.Value, address, reference, selectedSettings.Value);
            }
            catch (Exception ex) { SetVideoStatus(PcrText.T("pcr.clan.guide.view.pick_bundle_2", ex.Message)); }
        }
        var panel = new StackPanel { Spacing = 6 };
        panel.Children.Add(Buttons(kind, region, settings)); panel.Children.Add(url); panel.Children.Add(damage);
        panel.Children.Add(Button(PcrText.T("pcr.clan.guide.view.local.capture.create_local_capture_controls_9"), Pick));
        return new Expander { Header = PcrText.T("pcr.clan.guide.view.local.capture.create_local_capture_controls_10"), Content = panel };
    }

    public Task ImportLocalCaptureAsync(string imagePath, string kind, string region, string? url, long? referenceDamage, string settingsOrigin)
    {
        var value = Clone(document);
        return QueueDisplay(() =>
        {
            var source = CopyCaptureImage(configDirectory, imagePath, kind, region, url, referenceDamage, settingsOrigin);
            value.BundlePath = value.BundleSha256 = "";
            value.ConfirmedFor = null;
            value.SelectedJobId = (string)source["job_id"]!;
            value.Job = new JObject { ["source"] = source, ["reference_damage"] = referenceDamage };
            return PrepareDisplay(value, true);
        }, data =>
        {
            cacheNotice.Text = ""; bundle = null;
            ApplyDisplay(data);
            displaying = true;
            try { page.ItemsSource = package.ItemsSource = teams.ItemsSource = null; page.IsVisible = false; }
            finally { displaying = false; }
            sourceDetails.IsExpanded = true;
            SetVideoStatus(PcrText.T("pcr.clan.guide.view.local.capture.import_local_capture_async"));
        }, PcrText.T("pcr.clan.guide.view.local.capture.import_local_capture_async_2"));
    }

    private static JObject CopyCaptureImage(string configDirectory, string imagePath, string kind, string region, string? url,
        long? referenceDamage, string settingsOrigin)
    {
        var bytes = PcrGuideData.ReadLocal(imagePath);
        if (!bytes.AsSpan().StartsWith(new byte[] { 137, 80, 78, 71, 13, 10, 26, 10 }))
            throw new InvalidDataException("作业原图须为 PNG 截图。");
        using (var stream = new MemoryStream(bytes))
        using (var image = new Bitmap(stream)) { }
        var id = Guid.NewGuid().ToString("N");
        var directory = Path.GetFullPath(Path.Combine(configDirectory, "clan-guide-captures", id));
        var original = Path.Combine(directory, "original.png");
        var source = new JObject {
            ["kind"] = kind, ["region"] = region, ["job_id"] = id,
            ["image_path"] = original, ["image_sha256"] = PcrClanGuide.Hash(bytes),
            ["reference_damage"] = referenceDamage, ["settings_origin"] = settingsOrigin
        };
        if (url != null) source["url"] = url;
        PcrClanGuide.ValidateCaptureSource(source);
        Directory.CreateDirectory(directory);
        File.WriteAllBytes(original, bytes);
        return source;
    }

    private JObject? CreateReviewedCapture(PcrClanGuideDocument value)
    {
        if (value.BundlePath.Length != 0 || value.Job["source"] is not JObject source || !IsLocalCapture(source)) return null;
        PcrClanGuide.ValidateCaptureSource(source);
        var id = value.SelectedJobId;
        if (id != (string?)source["job_id"] || !Guid.TryParseExact(id, "N", out _))
            throw new InvalidDataException("截图与作业草稿标识不一致。");
        var directory = Path.GetFullPath(Path.Combine(configDirectory, "clan-guide-captures", id));
        var original = Path.Combine(directory, "original.png");
        if (!string.Equals(original, (string?)source["image_path"], StringComparison.Ordinal)
            || PcrClanGuide.Stamp(original) != (string?)source["image_sha256"])
            throw new InvalidDataException("原始截图已变化，请重新导入。");
        var title = (string?)value.Job["team_label"];
        var material = new JObject {
            ["version"] = 1, ["source"] = new JObject { ["kind"] = (string?)source["kind"], ["title"] = title },
            ["jobs"] = new JArray(value.Job.DeepClone())
        };
        PcrClanGuide.ValidateBundle(material);
        var bytes = Encoding.UTF8.GetBytes(material.ToString(Formatting.Indented));
        var hash = PcrClanGuide.Hash(bytes);
        var path = Path.Combine(directory, hash + ".json");
        if (!File.Exists(path))
        {
            var temporary = Path.Combine(directory, Guid.NewGuid().ToString("N") + ".tmp");
            try
            {
                File.WriteAllBytes(temporary, bytes);
                try { File.Move(temporary, path); }
                catch (IOException) when (File.Exists(path)) { }
            }
            finally { File.Delete(temporary); }
        }
        if (PcrClanGuide.Stamp(path) != hash) throw new IOException("作业包保存后核对失败。");
        value.BundlePath = path; value.BundleSha256 = hash;
        return material;
    }
}
