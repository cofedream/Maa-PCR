using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using Avalonia;
using Avalonia.Controls;
using Avalonia.LogicalTree;
using Avalonia.Markup.Xaml.MarkupExtensions;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Styling;
using Avalonia.Threading;
using MFAAvalonia.Pcr;
using Newtonsoft.Json.Linq;

internal static class ClanManualMatchChecks
{
    private const string Confirm = "确认三刀，我自己出刀";

    public static void Run(string repository, string parent, string sourceConfig, string sourceGuide,
        string sourceBundle, string sourceSnapshot)
    {
        var count = 0;
        void Check(bool valid, string reason)
        {
            if (!valid) throw new InvalidOperationException("clan_manual_match_" + reason);
            count++;
        }
        var root = Path.Combine(parent, "manual");
        var config = Path.Combine(root, "config");
        var state = Path.Combine(config, "agent-guide-review.json");
        var path = Path.Combine(root, "jobs.json");
        var cache = Path.Combine(config, Path.GetRelativePath(sourceConfig, sourceSnapshot));
        Directory.CreateDirectory(Path.GetDirectoryName(cache)!);
        File.Copy(sourceSnapshot, cache);
        File.Copy(Path.Combine(sourceConfig, "guide-review.json"), Path.Combine(config, "guide-review.json"));
        var snapshot = PcrClanGuide.ReadJson(cache);
        var now = DateTimeOffset.Now;
        var period = PcrClanManualQuery.PeriodAt(now);
        var material = PcrClanGuide.ReadJson(sourceBundle);
        var originals = (JArray)material["jobs"]!;
        material["source"]!["period"] = period;
        var ids = ((JArray)snapshot["units"]!).Select(row => (int)row["unit_id"]!).ToArray();
        JObject Team(int index, int boss, string key, long? damage, int[]? members = null)
        {
            var row = (JObject)originals[index].DeepClone();
            members ??= ids.Skip(5 * index).Take(5).ToArray();
            row["source"]!["job_id"] = key;
            row["period"] = period;
            row["boss"] = boss;
            row["support_mode"] = index == 1 ? "qsjs" : "none";
            row["unit_ids"] = new JArray(members);
            row["stars"] = new JArray(members.Select(_ => 5));
            row["set_by_unit"] = new JObject(members.Select((id, pos) => new JProperty(id.ToString(), pos % 2 == 0)));
            row["reference_damage"] = damage;
            return row;
        }
        var first = Team(0, 1, "first", 310_000_000);
        first["switches"] = new JArray(new JObject { ["remaining_seconds"] = 67, ["auto"] = false, ["set_by_unit"] = new JObject() });
        var second = Team(1, 3, "second", 280_000_000);
        var third = Team(2, 5, "third", null);
        var greedy = Team(0, 2, "blocks-three", 999_999_999, new[] { ids[0], ids[1], ids[5], ids[6], ids[10] });
        var specified = Team(2, 5, "borrow", 999_999_999);
        specified["support_mode"] = "specified"; specified["support_unit_id"] = ids[10];
        var mismatch = Team(2, 5, "lower-star", 999_999_999);
        mismatch["stars"]![0] = 3;
        var wrong = Team(2, 5, "other-period", 999_999_999);
        wrong["period"] = "2001-01";
        var early = Team(2, 5, "early", 999_999_999);
        early["round_min"] = 1; early["round_max"] = 22;
        material["jobs"] = new JArray(first, second, third, greedy, specified, mismatch, wrong, early);
        File.WriteAllText(path, material.ToString());
        var selected = new PcrClanGuideDocument
        {
            BundlePath = path, BundleSha256 = PcrClanGuide.Stamp(path)!,
            SnapshotPath = cache, SnapshotSha256 = PcrClanGuide.Stamp(cache)!
        };
        PcrClanManualMatch Match(PcrClanManualQuery? filter = null, PcrClanGuideDocument? input = null,
            string[]? additional = null, DateTimeOffset? time = null) =>
            PcrClanDailyPlan.MatchManual(input ?? selected, additional ?? Array.Empty<string>(),
                filter ?? new("D", null, 31), state, config, repository, time ?? now);
        var result = Match();
        Check(result.Teams.Select(t => t.Source.JobId).SequenceEqual(new[] { "first", "second", "third" })
            && result.Teams.All(t => !t.NeedsReview && t.Source.ConfirmedFor == "")
            && result.Teams.SelectMany(t => t.Units).Distinct().Count() == 15,
            "no_saved_jobs_or_trials_needed__" + result.Summary + result.Exclusions);
        Check(result.Exclusions.Contains("支援") && result.Exclusions.Contains("星") && result.Exclusions.Contains("期次")
            && result.Teams[0].Operations.Contains("67 秒") && result.Teams[2].Damage == null,
            "no_support_or_mismatch_preserves_author_switches");
        var summary = result.TeamText(false);
        Check(summary.Contains("合成角色100101 5★ · SET 开 / 合成角色100201 5★ · SET 关") && summary.Contains("67 秒")
            && !summary.Contains(result.Account) && !summary.Contains(root) && !summary.Contains("BV1") && !summary.Contains("http"),
            "copy_team_in_author_order_without_account_or_file");
        Check(Match(new("D", 35, 5)).Teams.Length == 2 && Match(new("D", 4, 31)).Teams.Single().Source.JobId == "early"
            && Match(new("B", null, 31)).Teams.Length == 0, "boss_round_and_phase");
        var noBundle = new PcrClanGuideDocument { SnapshotPath = cache, SnapshotSha256 = selected.SnapshotSha256 };
        Check(Match(input: noBundle, additional: new[] { path, path }).Teams.Length == 3, "manual_bundles_without_selection");
        try { Match(time: now.AddHours(25)); throw new Exception("expired_account_accepted"); }
        catch (InvalidDataException) { count++; }
        var changedAccount = (JObject)snapshot.DeepClone();
        changedAccount["account_id"] = "999000002";
        var otherCache = Path.Combine(Path.GetDirectoryName(Path.GetDirectoryName(cache))!, "999000002", Path.GetFileName(cache));
        Directory.CreateDirectory(Path.GetDirectoryName(otherCache)!);
        File.WriteAllText(otherCache, changedAccount.ToString());
        var other = new PcrClanGuideDocument { SnapshotPath = otherCache, SnapshotSha256 = PcrClanGuide.Stamp(otherCache)!,
            BundlePath = path, BundleSha256 = selected.BundleSha256 };
        Check(Match(input: other).Fingerprint != result.Fingerprint, "account_part_of_confirmation");
        ((JArray)changedAccount["units"]!).RemoveAt(14);
        File.WriteAllText(otherCache, changedAccount.ToString());
        other.SnapshotSha256 = PcrClanGuide.Stamp(otherCache)!;
        var shortResult = Match(input: other);
        Check(shortResult.Teams.Length == 2 && shortResult.Exclusions.Contains("本号缺少") && shortResult.Summary.Contains("还差 1 队"),
            "incomplete_roster_explained");
        var incomplete = (JObject)material.DeepClone();
        var warned = (JObject)third.DeepClone();
        warned["warnings"] = new JArray("导入为识别候选，须核对原图后保存确认。");
        incomplete["jobs"] = new JArray(first, second, warned);
        var warnedPath = Path.Combine(root, "warned.json");
        File.WriteAllText(warnedPath, incomplete.ToString());
        var warnedResult = Match(input: noBundle, additional: new[] { warnedPath });
        Check(warnedResult.Teams[2].NeedsReview && warnedResult.TeamText(false).Contains("待核对原图"), "ocr_warning_requires_review");
        incomplete["jobs"]![2]!["source"]!["image_path"] = Path.Combine(root, "unavailable.png");
        File.WriteAllText(warnedPath, incomplete.ToString());
        Check(Match(input: noBundle, additional: new[] { warnedPath }).Teams.Length == 2, "without_original_no_proposal");
        CheckSavedReader(repository, config, selected, now, Check);
        CheckPortraits(root, result, Check);
        // The isolated test bootstrap does not run App.axaml's ThemeColor setter.
        // Load its palette so primary actions and check marks render as they do in the product.
        var theme = SukiUI.SukiTheme.GetInstance();
        if (theme.ActiveColorTheme == null) theme.ChangeColorTheme(SukiUI.Enums.SukiColor.Blue);
        var view = new PcrClanGuideView(repository, state, config) { Background = Brushes.White };
        view.LoadBundle(path);
        view.UseAccountSnapshot(new PcrGuideSnapshot((string)snapshot["account_id"]!, (string)snapshot["server"]!,
            (string)snapshot["content_version"]!, (string)snapshot["observed_at"]!, selected.SnapshotSha256, "synthetic.json"));
        var daily = view.GetLogicalDescendants().OfType<PcrClanDailyPlanView>().Single();
        var pages = view.GetLogicalDescendants().OfType<TabControl>().Single(t => t.Name == "ClanWorkspaceTabs");
        Button? Find(string label) => view.GetLogicalDescendants().OfType<Button>().SingleOrDefault(b => Equals(b.Content, label));
        void Click(string label) => ClanRecommendationViewChecks.Click(daily, Find(label) ?? throw new Exception("missing_button_" + label));
        bool Unchanged() => !File.Exists(state) && !File.Exists(PcrClanDailyPlan.PathFor(config))
            && !File.Exists(PcrClanDailyExecution.PathFor(config)) && PcrClanGuide.Stamp(path) == selected.BundleSha256
            && PcrClanGuide.Stamp(cache) == selected.SnapshotSha256;
        var host = new Window { Content = new Canvas { Children = { view } }, Width = 1040, Height = 1080, RequestedThemeVariant = ThemeVariant.Light,
            ShowInTaskbar = false, ShowActivated = false, Opacity = 0 };
        // SukiWindow.axaml sets this inherited foreground on the real task page.
        host.Bind(Window.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        host.Show();
        try
        {
            ClanGuideChecks.CompleteLoading(view);
            pages.SelectedIndex = 2;
            Click("帮我配三刀");
            Check(view.ManualMatchActive && view.StatusText.Contains("匹配 3/3") && Find(Confirm)?.IsEnabled == true
                && ClanRecommendationViewChecks.Text(daily).Contains("建议模拟") && view.ExecutionConfirmationForStart == null
                && Unchanged(), "manual_preview_and_unchanged_files__" + view.StatusText);
            void Screenshot(string file, bool dark = false, int width = 1040, int height = 1090)
            {
                view.Width = width;
                view.Height = height;
                host.RequestedThemeVariant = dark ? ThemeVariant.Dark : ThemeVariant.Light;
                view.Background = dark ? new SolidColorBrush(Color.Parse("#202020")) : Brushes.White;
                // SukiUI interpolates foreground and opacity for up to 350 ms after a theme change.
                var elapsed = System.Diagnostics.Stopwatch.StartNew();
                while (elapsed.ElapsedMilliseconds < 400) { Dispatcher.UIThread.RunJobs(); Thread.Sleep(10); }
                Dispatcher.UIThread.RunJobs();
                view.Measure(new Size(width, height)); view.Arrange(new Rect(0, 0, width, height)); view.UpdateLayout();
                Check(Math.Abs(view.Bounds.Width - width) < 1 && Math.Abs(view.Bounds.Height - height) < 1,
                    "screenshot_uses_requested_size_" + file);
                if (width < 600)
                {
                    var roleRows = daily.GetLogicalDescendants().OfType<WrapPanel>()
                        .Where(panel => panel.ItemWidth == 170 && panel.Children.Count == 5).ToArray();
                    Check(roleRows.Length == 3 && roleRows.All(panel => panel.Children[4].Bounds.Y > panel.Children[0].Bounds.Y
                        && panel.Children.All(child => child.Bounds.Right <= panel.Bounds.Width + 1)), "narrow_wraps_all_three_lineups");
                }
                using var frame = new RenderTargetBitmap(new PixelSize(width, height), new Vector(96, 96));
                frame.Render(view); frame.Save(Path.Combine(root, file));
            }
            Screenshot("manual-preview.png");
            Screenshot("manual-preview-narrow.png", width: 566, height: 1480);
            Screenshot("manual-preview-dark.png", dark: true);
            Click(Confirm);
            Check(view.ManualMatchActive && view.StatusText.Contains("已确认手动方案") && view.StatusText.Contains("第 23 周目起") && Find(Confirm) == null
                && !view.HasCurrentConfirmation && view.ExecutionConfirmationForStart == null && Unchanged(), "confirmation_is_not_consent");
            Screenshot("manual-confirmed.png");
            var boss = daily.GetLogicalDescendants().OfType<CheckBox>().Single(c => Equals(c.Content, "BOSS 5"));
            boss.IsChecked = false;
            Check(view.StatusText.Contains("筛选") && !ClanRecommendationViewChecks.Text(daily).Contains("67 秒"), "filters_clear_confirmation");
            Click("帮我配三刀");
            Check(Find(Confirm) == null && view.StatusText.Contains("还差 1 队"), "partial_cannot_confirm");
            boss.IsChecked = true;
            pages.SelectedIndex = 0;
            Check(!view.ManualMatchActive && !daily.ManualActive, "switching_tabs_closes_manual");
            Click("按账号配三刀");
            Check(pages.SelectedIndex == 2 && view.ManualMatchActive && Find(Confirm)?.IsEnabled == true, "library_shortcut");
            File.AppendAllText(cache, " ");
            try
            {
                Click(Confirm);
                Check(view.StatusText.Contains("已改变") && Find(Confirm) == null && view.ExecutionConfirmationForStart == null,
                    "account_file_changed_blocks_confirmation__" + view.StatusText);
            }
            finally { File.Copy(sourceSnapshot, cache, true); }
            var accounts = view.GetLogicalDescendants().OfType<ComboBox>()
                .Single(box => box.SelectedItem?.ToString()?.Contains("账号 999000001") == true);
            var accountA = accounts.SelectedItem;
            var accountB = accounts.Items.Cast<object>().Single(item => item.ToString()!.Contains("999000002"));
            var before = File.ReadAllBytes(path);
            try
            {
                File.AppendAllText(path, " ");
                accounts.SelectedItem = accountB;
                ClanGuideChecks.CompleteLoading(view);
                Check(view.StatusText.Contains("未载入"), "account_load_failure_visible_in_manual_mode");
            }
            finally { File.WriteAllBytes(path, before); }
            Click("帮我配三刀");
            Check(view.StatusText.Contains("请先选用") && Find(Confirm) == null && view.ExecutionConfirmationForStart == null,
                "failed_account_switch_never_matches_previous_account");
            accounts.SelectedItem = accountA;
            ClanGuideChecks.CompleteLoading(view);
            Click("返回三刀预设");
            Screenshot("presets.png");
            Screenshot("presets-dark.png", dark: true);
            var provisional = (JObject)third.DeepClone();
            provisional["unit_ids"]![0] = JValue.CreateNull();
            provisional["support_mode"] = JValue.CreateNull();
            provisional["set_by_unit"] = new JObject();
            var raw = (JObject)material.DeepClone();
            raw["jobs"] = new JArray(first, second, provisional);
            var rawPath = Path.Combine(root, "review.json");
            File.WriteAllText(rawPath, raw.ToString());
            view.LoadBundle(rawPath);
            Click("帮我配三刀");
            Check(view.StatusText.Contains("匹配 2/3") && Find(Confirm)?.IsEnabled == false
                && ClanRecommendationViewChecks.Text(daily).Contains("待核对作业"), "proposal_needs_individual_review__" + view.StatusText);
            Screenshot("manual-review.png", height: 1200);
            var review = daily.GetLogicalDescendants().OfType<CheckBox>().Single(check => check.Content?.ToString()?.Contains("核实第 3 刀") == true);
            review.IsChecked = true;
            Click(Confirm);
            Check(view.StatusText.Contains("已确认手动方案") && view.ExecutionConfirmationForStart == null && Unchanged(),
                "checked_proposal_not_automatic");
            Click("返回三刀预设");
            view.LoadBundle(path);
            Click("帮我配三刀");
            PcrClanRecommendationRequirements.Save(config, snapshot, result.Teams[0].Source, PcrClanGuide.Material(first),
                new(null, new[] { new PcrClanGearRequirement(ids[0], 2, 1) }), null);
            Click(Confirm);
            Check(view.StatusText.Contains("已改变") && Match().Exclusions.Contains("专武") && Find(Confirm) == null && Unchanged(),
                "gear_editor_invalidates_preview__" + view.StatusText);
        }
        finally { host.Content = null; host.Close(); Dispatcher.UIThread.RunJobs(); }

        var previous = new PcrClanGuideView(repository, sourceGuide, sourceConfig);
        var preset = previous.GetLogicalDescendants().OfType<PcrClanDailyPlanView>().Single();
        var consent = previous.ExecutionConfirmationForStart;
        var saved = PcrClanGuide.Stamp(sourceGuide);
        var plan = PcrClanGuide.Stamp(PcrClanDailyPlan.PathFor(sourceConfig));
        void Switch(string label) => ClanRecommendationViewChecks.Click(preset, previous.GetLogicalDescendants().OfType<Button>()
            .Single(b => Equals(b.Content, label)));
        Switch("按账号配三刀");
        Check(previous.ManualMatchActive && consent != null && previous.ExecutionConfirmationForStart == null, "hide_saved_start");
        Switch("返回三刀预设");
        Check(!previous.ManualMatchActive && previous.ExecutionConfirmationForStart == consent && PcrClanGuide.Stamp(sourceGuide) == saved
            && PcrClanGuide.Stamp(PcrClanDailyPlan.PathFor(sourceConfig)) == plan, "restore_saved_start_without_changes");
        CheckSearch(result.Teams[0], Check);
        Console.WriteLine($"PCR clan manual match checks passed: {count}; synthetic only, no trial, no battle. Screenshots: {root}");
    }

    private static void CheckPortraits(string root, PcrClanManualMatch match, Action<bool, string> check)
    {
        var pack = Path.Combine(root, "assets", "character-pack");
        var folder = Directory.CreateDirectory(Path.Combine(pack, "icons", "characters")).FullName;
        var members = match.Teams[0].Roster.Take(3).ToArray();
        var names = new JArray();
        var icons = new JArray();
        for (var i = 0; i < members.Length; i++)
        {
            var owner = (members[i].UnitId / 100).ToString();
            var variant = i == 2 ? "61" : "31";
            var file = $"icon_unit_{owner}{variant}.png";
            var path = Path.Combine(folder, file);
            File.Copy(match.Teams[0].ImagePath, path);
            names.Add(new JObject { ["id"] = owner, ["name"] = i == 1 ? "另一形态" : members[i].Name });
            icons.Add(new JObject { ["ownerId"] = owner, ["variant"] = variant, ["file"] = "icons/characters/" + file,
                ["format"] = "png", ["sha256"] = PcrClanGuide.Stamp(path) });
        }
        File.WriteAllText(Path.Combine(pack, "characters.json"), new JObject { ["characters"] = names }.ToString());
        File.WriteAllText(Path.Combine(pack, "icons.json"), new JObject { ["characterIcons"] = icons }.ToString());
        var portraits = new Dictionary<int, Bitmap>();
        try
        {
            PcrClanDailyPlanView.LoadManualPortraits(root, match, portraits, CancellationToken.None);
            check(portraits.Count == 1 && portraits.ContainsKey(members[0].UnitId), "portraits_respect_form_name_and_stars");
        }
        finally { foreach (var bitmap in portraits.Values) bitmap.Dispose(); }
    }

    private static void CheckSavedReader(string repository, string config, PcrClanGuideDocument input,
        DateTimeOffset now, Action<bool, string> check)
    {
        var library = Path.Combine(config, "manual-reader.json");
        var selected = new PcrClanGuideDocument { SnapshotPath = input.SnapshotPath, SnapshotSha256 = input.SnapshotSha256 };
        PcrClanGuide.Select(selected, input.BundlePath, "second");
        PcrClanGuide.Save(selected, library, null, config, repository, now, true);
        var originalHash = PcrClanGuide.Stamp(library);
        using var entered = new ManualResetEventSlim();
        using var release = new ManualResetEventSlim();
        var daily = new PcrClanDailyPlanView(repository, PcrClanDailyPlan.PathFor(config), config, library, () => selected, () => false)
        {
            ProofReader = (_, plans, _) =>
            {
                entered.Set();
                if (!release.Wait(TimeSpan.FromSeconds(8))) throw new TimeoutException("manual_test_reader_not_released");
                return plans.Keys.ToDictionary(key => key, _ => new PcrClanTrialResult(280_000_000, "simulation", "synthetic", 400_000_000));
            }
        };
        void Click(string label) => ClanRecommendationViewChecks.Click(daily, daily.GetLogicalDescendants().OfType<Button>()
            .Single(button => Equals(button.Content, label)));
        void FinishReader()
        {
            var clock = System.Diagnostics.Stopwatch.StartNew();
            while (!daily.PendingManualProof.IsCompleted && clock.Elapsed < TimeSpan.FromSeconds(10))
            { Dispatcher.UIThread.RunJobs(); Thread.Sleep(1); }
            if (!daily.PendingManualProof.IsCompleted) throw new TimeoutException("manual_test_reader_did_not_exit");
            daily.PendingManualProof.GetAwaiter().GetResult();
        }
        try
        {
            Click("帮我配三刀");
            check(entered.Wait(TimeSpan.FromSeconds(5)) && !daily.PendingManualProof.IsCompleted && !daily.IsLoading
                && daily.StatusText.Contains("匹配 3/3"), "slow_receipt_reader_does_not_block_preview__" + daily.StatusText);
            Click(Confirm);
            check(daily.StatusText.Contains("已确认手动方案") && !release.IsSet, "slow_reader_does_not_block_confirm");
        }
        finally { release.Set(); FinishReader(); }
        check(!ClanRecommendationViewChecks.Text(daily).Contains("本号实测达标"), "stale_receipt_ignored");
        Click("帮我配三刀");
        FinishReader();
        check(ClanRecommendationViewChecks.Text(daily).Contains("本号实测达标"), "optional_receipt_fills_live_preview");
        Click(Confirm);
        check(ClanRecommendationViewChecks.Text(daily).Contains("本号实测达标") && PcrClanGuide.Stamp(library) == originalHash
            && !File.Exists(PcrClanDailyPlan.PathFor(config)), "manual_keeps_verified_label_without_saving");
        daily.CloseManual();
        var saved = PcrClanGuide.Read(library);
        saved.SavedJobs.Values.Single().Job["auto"] = false;
        File.WriteAllText(library, JObject.FromObject(saved).ToString());
        var changed = PcrClanDailyPlan.MatchManual(input, Array.Empty<string>(), new("D", null, 31), library, config, repository, now);
        check(changed.Teams.Length == 2 && changed.Exclusions.Contains("核对记录"), "edited_saved_job_loses_review");
    }

    private static void CheckSearch(PcrClanManualTeam seed, Action<bool, string> check)
    {
        var random = new Random(347);
        for (var round = 0; round < 80; round++)
        {
            var teams = Enumerable.Range(0, 12).Select(i => seed with
            {
                Units = Enumerable.Range(0, 32).OrderBy(_ => random.Next()).Take(5).ToArray(),
                First = random.Next(1, 8), Last = random.Next(7, 14),
                Review = random.Next(3) == 0 ? new[] { "待核对" } : Array.Empty<string>(),
                Damage = random.Next(0, 100) * 100_000_000L
            }).ToArray();
            for (var i = 0; i < teams.Length; i++) teams[i] = teams[i] with { Last = teams[i].First + random.Next(0, 6) };
            static (int, int, decimal) Score(PcrClanManualTeam[] chosen) =>
                (chosen.Length, chosen.Count(t => !t.NeedsReview), chosen.Sum(t => (decimal)(t.Damage ?? 0)));
            var best = (0, 0, 0m);
            for (var i = 0; i < teams.Length; i++)
                for (var j = i; j < teams.Length; j++)
                    for (var k = j; k < teams.Length; k++)
                    {
                        var chosen = new[] { teams[i], teams[j], teams[k] }.Distinct().ToArray();
                        if (chosen.SelectMany(t => t.Units).Distinct().Count() != chosen.Length * 5
                            || chosen.Max(t => t.First) > chosen.Min(t => t.Last)) continue;
                        if (Score(chosen).CompareTo(best) > 0) best = Score(chosen);
                    }
            var actual = PcrClanDailyPlan.ChooseManual(teams, CancellationToken.None);
            check(Score(actual) == best, "search_matches_exhaustive_" + round);
        }
        var many = Enumerable.Range(0, 4097).Select(i => seed with { Units = Enumerable.Range(i * 5, 5).ToArray() }).ToArray();
        check(PcrClanDailyPlan.ChooseManual(many.Take(4096), CancellationToken.None).Length == 3, "search_limit_inclusive");
        try { PcrClanDailyPlan.ChooseManual(many, CancellationToken.None); throw new Exception("search_truncated"); }
        catch (InvalidDataException ex) { check(ex.Message.Contains("4096"), "no_silent_limit"); }
        try { PcrClanDailyPlan.ChooseManual(many, new CancellationToken(true)); throw new Exception("search_not_cancelled"); }
        catch (OperationCanceledException) { check(true, "cancelled"); }
    }
}
