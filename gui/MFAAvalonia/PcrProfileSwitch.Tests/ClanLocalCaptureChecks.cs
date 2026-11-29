using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.LogicalTree;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using MFAAvalonia.Pcr;
using Newtonsoft.Json.Linq;

internal static class ClanLocalCaptureChecks
{
    internal static void Run(string root, string config, string imagePath, string snapshotPath, PcrGuideCatalog catalog)
    {
        CheckImport("web_capture", "JP", "https://example.org/clan-guide", 162_000_000L, "author", "网页");
        CheckImport("game_capture", "CN", null, null, "player_trial", "游戏");

        void CheckImport(string kind, string region, string? url, long? reference, string settingsOrigin, string sourceLabel)
        {
            void Require(bool value, string name)
            {
                if (!value) throw new InvalidOperationException($"clan_local_capture_{kind}_{name}");
            }

            var statePath = Path.Combine(config, $"local-guide-{kind}.json");
            var selectedPng = Path.Combine(root, $"{kind}-to-import.png");
            File.Copy(imagePath, selectedPng, overwrite: true);
            var view = new PcrClanGuideView(root, statePath, config);
            view.Display(new PcrClanGuideDocument { SnapshotPath = snapshotPath, SnapshotSha256 = PcrClanGuide.Stamp(snapshotPath)! });
            var import = view.ImportLocalCaptureAsync(selectedPng, kind, region, url, reference, settingsOrigin);
            var clock = Stopwatch.StartNew();
            while (!import.IsCompleted && clock.Elapsed < TimeSpan.FromSeconds(20))
            {
                Dispatcher.UIThread.RunJobs();
                Thread.Sleep(5);
            }
            Require(import.IsCompleted, "import_finished");
            import.GetAwaiter().GetResult();
            ClanGuideChecks.CompleteLoading(view);
            var draft = view.Capture();
            Require(draft.Job["source"] is JObject, "source_loaded_" + view.StatusText);
            var source = (JObject)draft.Job["source"]!;
            Require(draft.ConfirmedFor == null && !view.HasCurrentConfirmation, "imported_as_draft");
            Require((string?)source["kind"] == kind && (string?)source["region"] == region && (string?)source["settings_origin"] == settingsOrigin, "source_identity");
            Require((url == null ? source["url"] == null : (string?)source["url"] == url) && source["bvid"] == null && source["cid"] == null && source["page"] == null, "original_source_only");
            Require(!string.IsNullOrWhiteSpace((string?)source["job_id"]), "original_job_id");
            Require(source.ContainsKey("reference_damage") && (long?)source["reference_damage"] == reference && (long?)draft.Job["reference_damage"] == reference, "original_reference");
            Require((string?)source["image_sha256"] == PcrClanGuide.Stamp(imagePath), "original_image_hash");
            File.Move(selectedPng, selectedPng + ".moved", overwrite: true);

            var fields = Field<Dictionary<string, TextBox>>(view, "fields");
            Require(fields["reference_damage"].IsReadOnly, "original_reference_read_only");
            fields["period"].Text = "2026-11";
            fields["phase"].Text = "D";
            fields["round_min"].Text = "23";
            fields["boss"].Text = "4";
            fields["boss_name"].Text = "合成 BOSS";
            fields["package"].Text = "本机截图";
            fields["team_label"].Text = "核对五人";
            Field<ComboBox>(view, "auto").SelectedIndex = 1;
            Field<ComboBox>(view, "support").SelectedIndex = 0;
            Field<TextBox>(view, "switches").Text = "无切换";
            var rows = Field<Array>(view, "members");
            var ids = catalog.Units.Take(5).Select(unit => unit.UnitId).ToArray();
            for (var i = 0; i < rows.Length; i++)
            {
                var row = rows.GetValue(i)!;
                ((TextBox)row.GetType().GetProperty("Role")!.GetValue(row)!).Text = ids[i].ToString();
                ((TextBox)row.GetType().GetProperty("Star")!.GetValue(row)!).Text = "5";
                ((ComboBox)row.GetType().GetProperty("Set")!.GetValue(row)!).SelectedIndex = i % 2 == 0 ? 1 : 2;
            }
            ClickAndWait(view, "暂存草稿");
            var staged = new PcrClanGuideView(root, statePath, config);
            ClanGuideChecks.CompleteLoading(staged);
            Require(staged.Capture().Job["unit_ids"]!.Values<int>().SequenceEqual(ids) && !staged.HasCurrentConfirmation, "draft_reopens_for_review");
            ClickAndWait(staged, "核对五人和操作并保存");
            Require(staged.HasCurrentConfirmation, "confirmation_saved_" + staged.StatusText);

            var reopened = new PcrClanGuideView(root, statePath, config);
            var details = Field<Expander>(reopened, "sourceDetails");
            details.IsExpanded = true;
            try
            {
                ClanGuideChecks.CompleteLoading(reopened);
                var saved = reopened.Capture();
                var plan = PcrClanGuide.CreatePlan(statePath, config, root, DateTimeOffset.Now);
                Require(reopened.HasCurrentConfirmation && !string.IsNullOrEmpty(saved.ConfirmedFor), "reviewed_after_reopen");
                Require(saved.SelectedJobId == (string?)source["job_id"] && JToken.DeepEquals(saved.Job["source"], source), "source_unchanged_on_reopen");
                Require(!string.IsNullOrWhiteSpace(saved.BundleSha256) && PcrClanGuide.Stamp(saved.BundlePath) == saved.BundleSha256, "reviewed_bundle_hash");
                var bundle = PcrClanGuide.Bundle(saved.BundlePath);
                var original = (JObject)((JArray)bundle["jobs"]!).Single();
                Require(JToken.DeepEquals(original["source"], source) && original["unit_ids"]!.Values<int>().SequenceEqual(ids) &&
                    JToken.DeepEquals(original["set_by_unit"], saved.Job["set_by_unit"]), "original_contains_reviewed_lineup");
                Require(plan["unit_ids"]!.Values<int>().SequenceEqual(ids) && ids.Select(id => (bool)plan["set_by_unit"]![id.ToString()]!).SequenceEqual(new[] { true, false, true, false, true }), "reviewed_roles_and_sets");
                Require((bool)plan["auto"]! && plan["switches"] is JArray { Count: 0 } && (long?)plan["reference_damage"] == reference, "reviewed_opening_and_reference");
                Require(Field<Image>(reopened, "image").Source is Bitmap bitmap && bitmap.PixelSize.Width == 8 && bitmap.PixelSize.Height == 8, "original_image_displayed");
                Require(Field<TextBlock>(reopened, "imageNote").Text?.Contains(sourceLabel) == true, "source_displayed");
                var originLabel = region == "JP" ? "日服作者网页" : "国服游戏内推荐";
                Require(Field<TextBlock>(reopened, "selectionSummary").Text?.Contains(originLabel) == true, "origin_in_team_summary");
            }
            finally { details.IsExpanded = false; }
        }
    }

    private static T Field<T>(PcrClanGuideView view, string name) =>
        (T)typeof(PcrClanGuideView).GetField(name, BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(view)!;

    private static void ClickAndWait(PcrClanGuideView view, string label)
    {
        var button = view.GetLogicalDescendants().OfType<Button>().Single(button => Equals(button.Content, label));
        button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        ClanGuideChecks.CompleteLoading(view);
    }
}
