using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.LogicalTree;
using Avalonia.Threading;
using MFAAvalonia.Pcr;
using Newtonsoft.Json.Linq;

// The hand-off must survive confirmation, a restart, and the real simulation-plan
// loader. It must never create formal slots or inherit another account's review.
internal static class ClanManualDraftChecks
{
    internal static void Run(string repository, string parent, string sourceConfig, string sourceBundle, string sourceSnapshot)
    {
        var root = Path.Combine(parent, "manual-draft");
        var config = Path.Combine(root, "config");
        var guide = Path.Combine(config, "agent-guide-review.json");
        var modePath = PcrClanDailyExecution.PathFor(config);
        var bundle = Path.Combine(root, "bundle.json");
        var cache = Path.Combine(config, Path.GetRelativePath(sourceConfig, sourceSnapshot));
        Directory.CreateDirectory(Path.GetDirectoryName(cache)!);
        File.Copy(sourceSnapshot, cache);
        File.Copy(Path.Combine(sourceConfig, "guide-review.json"), Path.Combine(config, "guide-review.json"));
        var snapshot = PcrClanGuide.ReadJson(cache);
        var package = PcrClanGuide.ReadJson(sourceBundle);
        var job = (JObject)package["jobs"]![0]!;
        var image = Path.Combine(root, "source.png");
        File.Copy((string)job["source"]!["image_path"]!, image);
        job["source"]!["image_path"] = image;
        var ids = job["members"]!.Select(m => (int)m["proposal_unit_id"]!).ToArray();
        package["source"]!["period"] = job["period"] = PcrClanManualQuery.PeriodAt(DateTimeOffset.Now);
        job["phase"] = "BC";
        job["round_min"] = 1;
        job["round_max"] = 22;
        job["boss"] = JValue.CreateNull();
        job["boss_name"] = "";
        job["team_label"] = "通用队1";
        job["warnings"] = new JArray("原图声明通用队伍，BOSS须明确选择。");
        job["stars"]![0] = 3;
        job["support_mode"] = "qsjs";
        // Position 1 is a proposed SET. The other four are explicit, including OFF.
        job["set_by_unit"] = new JObject(ids.Skip(1).Select((id, i) => new JProperty(id.ToString(), i % 2 != 0)));
        package["jobs"] = new JArray(job);
        File.WriteAllText(bundle, package.ToString());
        var originalHash = PcrClanGuide.Stamp(bundle);
        var cacheHash = PcrClanGuide.Stamp(cache)!;
        var count = 0;
        void Check(bool condition, string label)
        {
            if (!condition) throw new InvalidOperationException("clan_manual_draft_" + label);
            count++;
        }
        void Reject<T>(Action action, string label) where T : Exception
        {
            try { action(); }
            catch (T) { count++; return; }
            throw new InvalidOperationException("clan_manual_draft_expected_rejection_" + label);
        }
        void Changed(string file, Action test)
        {
            var before = File.ReadAllBytes(file);
            try { File.AppendAllText(file, " "); test(); }
            finally { File.WriteAllBytes(file, before); }
        }
        PcrClanManualTeam Match(PcrClanGuideDocument selected, string phase, int mask)
        {
            var result = PcrClanDailyPlan.MatchManual(selected, Array.Empty<string>(), new(phase, 10, mask),
                guide, config, repository, DateTimeOffset.Now);
            if (result.Teams.Length != 1) throw new InvalidDataException("clan_manual_draft_match " + result.Exclusions);
            return result.Teams.Single();
        }
        PcrClanGuideDocument Draft(PcrClanGuideDocument selected, PcrClanManualTeam team, string? stamp)
        {
            var inputs = new PcrClanGuide.PlanInputs();
            var value = PcrClanDailyPlan.ManualDraft(selected, team, guide, stamp, inputs);
            inputs.Verify();
            return value;
        }
        static void Complete(Task task)
        {
            var clock = Stopwatch.StartNew();
            while (!task.IsCompleted && clock.Elapsed < TimeSpan.FromSeconds(20))
            {
                Dispatcher.UIThread.RunJobs();
                Thread.Sleep(5);
            }
            if (!task.IsCompleted) throw new TimeoutException("clan_manual_draft_timeout");
            task.GetAwaiter().GetResult();
        }

        var view = new PcrClanGuideView(repository, guide, config);
        view.LoadBundle(bundle);
        view.UseAccountSnapshot(new((string)snapshot["account_id"]!, (string)snapshot["server"]!,
            (string)snapshot["content_version"]!, (string)snapshot["observed_at"]!, cacheHash, "synthetic.json"));
        var selected = view.Capture();
        if (OperatingSystem.IsWindows())
        {
            var cased = view.Capture();
            cased.SnapshotPath = cased.SnapshotPath.Replace("manual-draft", "MANUAL-DRAFT", StringComparison.Ordinal);
            Check(cased.SnapshotPath != selected.SnapshotPath, "test_exercises_path_case");
            view.Display(cased);
            var context = typeof(PcrClanGuideView).GetMethod("CaptureRecommendationContext",
                System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic)!;
            var current = (PcrClanGuideDocument)context.Invoke(view, null)!;
            Check(current.SnapshotPath == cased.SnapshotPath && current.SnapshotSha256 == cacheHash
                && (string?)current.Job["phase"] == "BC" && current.Job["boss"]!.Type == JTokenType.Null,
                "windows_path_case_same_account_and_phase");
            view.RefreshAccounts();
            var refreshed = (PcrClanGuideDocument)context.Invoke(view, null)!;
            Check(refreshed.SnapshotPath == cased.SnapshotPath && refreshed.SnapshotSha256 == cacheHash,
                "windows_path_case_after_refresh");
            view.Display(selected);
        }
        var team = Match(selected, "C", 17);
        Check(team.Generic && team.Boss == null && team.HasStarMismatch && team.Roster[0].SetProposal, "proposals");
        Reject<InvalidDataException>(() => Draft(selected, team, null), "unbound");
        Reject<InvalidDataException>(() => Draft(selected, team with { Boss = 2 }, null), "outside_mask");
        var bound = team.BoundTo(5);
        Changed(bundle, () => Reject<IOException>(() => Draft(selected, bound, null), "bundle_digest"));
        Changed(image, () => Reject<InvalidDataException>(() => Draft(selected, bound, null), "image_digest"));
        Changed(cache, () => Reject<InvalidDataException>(() =>
            Complete(view.LoadManualDraftAsync(selected, bound, () => true)), "cache_digest"));
        var valid = true;
        Complete(view.LoadManualDraftAsync(selected, bound, () => { var old = valid; valid = false; return old; }));
        Check(view.Capture().Job["boss"]!.Type == JTokenType.Null && !File.Exists(guide), "expired_handoff");

        view.ChangeExecutionMode(PcrClanDailyExecution.FormalDaily);
        var formalHash = PcrClanGuide.Stamp(modePath);
        Complete(view.LoadManualDraftAsync(selected, bound, () => true));
        var pending = view.Capture();
        Check((int?)pending.Job["boss"] == 5 && (string?)pending.Job["phase"] == "C"
            && (string?)pending.Job["support_mode"] == "none" && pending.Job["support_unit_id"]!.Type == JTokenType.Null,
            "target_and_no_support");
        Check(pending.Job["unit_ids"]!.Values<int>().SequenceEqual(ids) && pending.Job["stars"]!.Values<int>().All(s => s == 5)
            && ids.Select(id => (bool)pending.Job["set_by_unit"]![id.ToString()]!).SequenceEqual(new[] { true, false, true, false, true }),
            "account_stars_and_member_sets");
        Check(!view.HasCurrentConfirmation && view.ExecutionConfirmationForStart == null && !File.Exists(guide)
            && view.StartHint.Contains("切换到单次模拟") && PcrClanGuide.Stamp(modePath) == formalHash, "no_implicit_mode_or_save");
        view.ConfirmAndSave();
        Check(view.HasCurrentConfirmation && view.ExecutionConfirmationForStart == null && view.StartHint.Contains("切换到单次模拟")
            && PcrClanGuide.Stamp(modePath) == formalHash, "single_confirmation_not_formal");
        Reject<InvalidOperationException>(() => PcrClanDailyExecution.CreatePlan(config, repository, DateTimeOffset.Now), "formal_blocked");
        view.ChangeExecutionMode(PcrClanDailyExecution.Simulation);
        var confirmed = PcrClanGuide.CreatePlan(guide, config, repository, DateTimeOffset.Now);
        Check(view.ExecutionConfirmationForStart == (string?)confirmed["confirmed_for"] && view.ExecutionConfirmationForStart != null
            && (int?)confirmed["boss"] == 5 && (string?)confirmed["phase"] == "C"
            && confirmed["unit_ids"]!.Values<int>().SequenceEqual(ids) && JToken.DeepEquals(pending.Job["set_by_unit"], confirmed["set_by_unit"])
            && JToken.DeepEquals(pending.Job["stars"], confirmed["stars"]), "visible_controls_equal_start");
        var reopened = new PcrClanGuideView(repository, guide, config);
        Check(reopened.ExecutionMode == PcrClanDailyExecution.Simulation && reopened.ExecutionConfirmationForStart == view.ExecutionConfirmationForStart,
            "restart_restores_same_confirmation");
        Reject<InvalidDataException>(() => PcrClanGuide.CreatePlan(guide, config, repository, DateTimeOffset.Now.AddHours(25)), "expired_before_start");
        Changed(image, () => Check(reopened.ExecutionConfirmationForStart == null, "changed_image_before_start"));

        // A saved adjustment belongs only to this account and this target.
        var adjusted = reopened.Capture();
        adjusted.Job["auto"] = false;
        reopened.Display(adjusted);
        reopened.ConfirmAndSave();
        var saved = PcrClanGuide.Read(guide, out var stamp);
        var fixedTeam = Match(saved, "C", 16);
        Check(fixedTeam.FromSavedJob && !fixedTeam.Generic && fixedTeam.Boss == 5, "uses_matching_review");
        Reject<IOException>(() => Draft(saved, fixedTeam, null), "concurrent_save");
        var same = Draft(saved, fixedTeam, stamp);
        Check(same.ConfirmedFor == null && (bool?)same.Job["auto"] == false, "reviewed_settings_without_confirmation");
        var beforeRefresh = File.ReadAllBytes(cache);
        try
        {
            var refreshed = (JObject)snapshot.DeepClone();
            refreshed["units"]![0]!["battle_rarity"] = 4;
            File.WriteAllText(cache, refreshed.ToString());
            var current = PcrClanGuide.Read(guide);
            current.SnapshotSha256 = PcrClanGuide.Stamp(cache)!;
            var changed = Match(current, "C", 16);
            Check(changed.FromSavedJob && changed.HasStarMismatch && string.IsNullOrEmpty(changed.Source.ConfirmedFor),
                "refresh_drops_consent_not_reviewed_source");
            var revised = Draft(current, changed, stamp);
            Check(revised.ConfirmedFor == null && (bool?)revised.Job["auto"] == false && (int?)revised.Job["stars"]![0] == 4
                && revised.SnapshotSha256 == current.SnapshotSha256, "refreshed_stars_keep_reviewed_controls");
        }
        finally { File.WriteAllBytes(cache, beforeRefresh); }
        var otherPhase = Match(saved, "B", 1);
        var retargeted = Draft(saved, otherPhase.BoundTo(1), stamp);
        Check(otherPhase.Generic && !otherPhase.FromSavedJob && (int?)retargeted.Job["boss"] == 1
            && (string?)retargeted.Job["phase"] == "B" && (bool?)retargeted.Job["auto"] == true && retargeted.ConfirmedFor == null,
            "new_target_uses_original");

        var second = (JObject)snapshot.DeepClone();
        second["account_id"] = "999000002";
        second["units"]![0]!["battle_rarity"] = 4;
        var secondPath = Path.Combine(config, "guide-accounts", "cn-bilibili", (string)second["account_id"]!, Path.GetFileName(cache));
        Directory.CreateDirectory(Path.GetDirectoryName(secondPath)!);
        File.WriteAllText(secondPath, second.ToString());
        var another = new PcrClanGuideDocument
        {
            BundlePath = bundle, BundleSha256 = originalHash!, SnapshotPath = secondPath,
            SnapshotSha256 = PcrClanGuide.Stamp(secondPath)!
        };
        Reject<InvalidDataException>(() => Draft(another, fixedTeam, stamp), "saved_account_mismatch");
        var other = Match(another, "C", 16);
        var fresh = Draft(another, other.BoundTo(5), stamp);
        Check(other.Generic && !other.FromSavedJob && fresh.ConfirmedFor == null && (int?)fresh.Job["stars"]![0] == 4
            && (bool?)fresh.Job["auto"] == true,
            "other_account_uses_original_and_current_stars");
        Reject<IOException>(() => Complete(reopened.LoadManualDraftAsync(another, other.BoundTo(5), () => true)), "picker_changed");
        Check(reopened.Capture().SnapshotPath == cache && reopened.ExecutionConfirmationForStart == saved.ConfirmedFor
            && saved.ConfirmedFor != null,
            "failed_handoff_keeps_selection");

        // A mark contradictory to the raw SET must stay unresolved even after UI display.
        var conflictPath = Path.Combine(root, "conflict.json");
        package["jobs"]![0]!["set_by_unit"]![ids[0].ToString()] = false;
        File.WriteAllText(conflictPath, package.ToString());
        another.BundlePath = conflictPath;
        another.BundleSha256 = PcrClanGuide.Stamp(conflictPath)!;
        var conflict = PcrClanDailyPlan.MatchManual(another, Array.Empty<string>(), new("C", 10, 1),
            Path.Combine(root, "empty-guide.json"), config, repository, DateTimeOffset.Now).Teams.Single();
        var uncertain = Draft(another, conflict.BoundTo(1), stamp);
        reopened.Display(uncertain);
        Check(reopened.Capture().Job["set_by_unit"]![ids[0].ToString()]!.Type == JTokenType.Null, "ambiguous_set_stays_unknown");
        Reject<InvalidDataException>(reopened.ConfirmAndSave, "unresolved_set_blocks_save");
        Check(PcrClanGuide.Stamp(guide) == stamp && PcrClanGuide.Stamp(bundle) == originalHash && PcrClanGuide.Stamp(cache) == cacheHash
            && !File.Exists(PcrClanDailyPlan.PathFor(config)), "no_formal_slots_or_source_edits");

        // The editor keeps one current team separately from the reviewed library entry.
        // A retargeted team must not displace that entry, even after an application restart.
        var originalRow = JObject.FromObject(saved.SavedJobs[fixedTeam.Key]);
        bool LibraryUnchanged() => JToken.DeepEquals(originalRow,
            JObject.FromObject(PcrClanGuide.Read(guide).SavedJobs[fixedTeam.Key]));
        var editor = new PcrClanGuideView(repository, guide, config);
        T ByName<T>(string name) where T : Control => editor.GetLogicalDescendants().OfType<T>()
            .Single(t => AutomationProperties.GetName(t) == name);
        CheckBox Replace() => ByName<CheckBox>("替换原作业");
        void Click(string label)
        {
            var button = editor.GetLogicalDescendants().OfType<Button>().Single(b => Equals(b.Content, label));
            button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            ClanGuideChecks.CompleteLoading(editor);
        }
        editor.Display(retargeted);
        Check(Replace().IsChecked != true && ByName<TextBlock>("模拟队保存提示").Text!.Contains("C5")
            && PcrClanGuide.Stamp(guide) == stamp, "conflict_shows_original_target");
        Replace().IsChecked = true;
        ByName<TextBox>("BOSS 序号（1～5）").Text = "2";
        Check(Replace().IsChecked != true, "changing_target_clears_replace");
        Replace().IsChecked = true;
        ByName<ComboBox>("开场 AUTO").SelectedIndex = 2;
        Check(Replace().IsChecked != true, "changing_settings_clears_replace");
        Replace().IsChecked = true;
        Click("放弃编辑并重开");
        Check(PcrClanGuide.Stamp(guide) == stamp && (int?)editor.Capture().Job["boss"] == 5
            && Replace().IsChecked != true, "cancel_keeps_saved_review");
        editor.Display(retargeted);
        editor.SaveDraft();
        var scratch = PcrClanGuide.Read(guide);
        Check(LibraryUnchanged() && scratch.ConfirmedFor == null && (int?)scratch.Job["boss"] == 1,
            "sync_draft_preserves_old_target");
        editor = new PcrClanGuideView(repository, guide, config);
        Check(editor.ExecutionConfirmationForStart == null && (int?)editor.Capture().Job["boss"] == 1, "reopen_unconfirmed_current");
        editor.ConfirmAndSave();
        Check(LibraryUnchanged() && editor.ExecutionConfirmationForStart != null
            && (int?)PcrClanGuide.CreatePlan(guide, config, repository, DateTimeOffset.Now)["boss"] == 1,
            "sync_save_current_plan");
        editor.Display(fresh);
        Replace().IsChecked = true;
        editor.UseAccountSnapshot(new((string)snapshot["account_id"]!, (string)snapshot["server"]!,
            (string)snapshot["content_version"]!, (string)snapshot["observed_at"]!, cacheHash, "synthetic.json"));
        Check(Replace().IsChecked != true, "account_switch_clears_replace");
        editor.Display(fresh);
        Check(ByName<TextBlock>("模拟队保存提示").Text!.Contains("其他账号"), "different_account_warning");
        Click("暂存草稿");
        Check(LibraryUnchanged() && PcrClanGuide.Read(guide).ConfirmedFor == null, "async_draft_preserves_other_account");
        Click("核对五人和操作并保存");
        editor = new PcrClanGuideView(repository, guide, config);
        Check(LibraryUnchanged() && editor.ExecutionConfirmationForStart != null
            && PcrClanGuide.CreatePlan(guide, config, repository, DateTimeOffset.Now)["account_id"]!.ToString() == "999000002"
            && (int?)editor.Capture().Job["stars"]![0] == 4, "async_reopen_second_account");
        Complete(editor.SelectJobAsync(saved.SelectedJobId));
        Check(editor.Capture().Job["boss"]?.Type == JTokenType.Null && (bool?)editor.Capture().Job["auto"] == true
            && !editor.HasCurrentConfirmation, "select_does_not_copy_other_account_edits");
        editor.UseAccountSnapshot(new((string)snapshot["account_id"]!, (string)snapshot["server"]!,
            (string)snapshot["content_version"]!, (string)snapshot["observed_at"]!, cacheHash, "synthetic.json"));
        editor.SelectJob(saved.SelectedJobId);
        Check(editor.Capture().ConfirmedFor == saved.ConfirmedFor && (int?)editor.Capture().Job["boss"] == 5
            && (bool?)editor.Capture().Job["auto"] == false, "original_account_recovers_edits");
        editor.Display(fresh);
        Replace().IsChecked = true;
        Changed(guide, () => Reject<IOException>(editor.ConfirmAndSave, "concurrent_save_even_after_replace"));
        Check(Replace().IsChecked != true && LibraryUnchanged(), "failed_replace_is_not_sticky");
        Replace().IsChecked = true;
        Click("核对五人和操作并保存");
        var revisedRow = PcrClanGuide.Read(guide).SavedJobs[fixedTeam.Key];
        Check(!LibraryUnchanged() && revisedRow.SnapshotPath == secondPath && revisedRow.ConfirmedFor != null
            && (bool?)revisedRow.Job["auto"] == true && Replace().IsChecked != true, "explicit_replacement_only");
        var unbound = PcrClanGuide.Read(guide);
        unbound.SnapshotPath = unbound.SnapshotSha256 = "";
        unbound.Job["team_label"] = "先填的无账号草稿";
        PcrClanGuide.Save(unbound, Path.Combine(config, "unbound.json"), null, config, repository, DateTimeOffset.Now, false);
        unbound.SnapshotPath = cache;
        unbound.SnapshotSha256 = cacheHash;
        PcrClanGuide.Select(unbound, bundle, saved.SelectedJobId);
        Check((string?)unbound.Job["team_label"] == "先填的无账号草稿" && unbound.ConfirmedFor == null,
            "unbound_draft_survives_first_account");
        Console.WriteLine($"PCR clan manual draft checks passed: {count}; synthetic simulation plans only, no battle.");
    }
}
