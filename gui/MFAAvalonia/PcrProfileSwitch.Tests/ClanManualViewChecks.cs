using System;
using System.IO;
using System.Linq;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.LogicalTree;
using MFAAvalonia.Pcr;
using Newtonsoft.Json.Linq;

internal static class ClanManualViewChecks
{
    internal static void Run(string repository, string parent, string sourceConfig, string sourceBundle, string sourceSnapshot)
    {
        var root = Path.Combine(parent, "manual-binding");
        var config = Path.Combine(root, "config");
        var state = Path.Combine(config, "agent-guide-review.json");
        var bundle = Path.Combine(root, "jobs.json");
        var cache = Path.Combine(config, Path.GetRelativePath(sourceConfig, sourceSnapshot));
        Directory.CreateDirectory(Path.GetDirectoryName(cache)!);
        File.Copy(sourceSnapshot, cache);
        File.Copy(Path.Combine(sourceConfig, "guide-review.json"), Path.Combine(config, "guide-review.json"));
        var snapshot = PcrClanGuide.ReadJson(cache);
        var input = PcrClanGuide.ReadJson(sourceBundle);
        var period = PcrClanManualQuery.PeriodAt(DateTimeOffset.Now);
        input["source"]!["period"] = period;
        var units = ((JArray)snapshot["units"]!).OfType<JObject>().ToArray();
        var jobs = ((JArray)input["jobs"]!).OfType<JObject>().Take(3).ToArray();
        for (var i = 0; i < jobs.Length; i++)
        {
            var job = jobs[i];
            var ids = units.Skip(i * 5).Take(5).Select(u => (int)u["unit_id"]!).ToArray();
            job["period"] = period;
            job["phase"] = "BC";
            job["round_min"] = 1;
            job["round_max"] = 22;
            job["boss"] = JValue.CreateNull();
            job["boss_name"] = "";
            job["team_label"] = $"通用队{i + 1}";
            job["warnings"] = new JArray("原图声明通用队伍，BOSS须明确选择。");
            job["support_mode"] = "none";
            job["unit_ids"] = new JArray(ids);
            job["stars"] = new JArray(ids.Select(_ => 5));
            // A mismatch must be visible and keep its account value in any draft.
            job["stars"]![0] = 3;
            job["set_by_unit"] = new JObject(ids.Select(id => new JProperty(id.ToString(), true)));
            job["reference_damage"] = 120_000_000 - i;
        }
        // An alternative split of the first two lineups. Filtering out just one
        // five-member combination must still allow all five characters elsewhere.
        var alternatives = new JArray(jobs);
        for (var i = 0; i < 2; i++)
        {
            var split = (JObject)jobs[i].DeepClone();
            var members = (JArray)split["unit_ids"]!;
            members[i == 0 ? 4 : 0] = jobs[1 - i]["unit_ids"]![i == 0 ? 0 : 4]!.DeepClone();
            split["source"]!["job_id"] = $"alternate-{i}";
            split["team_label"] = $"通用队{i + 4}";
            split["reference_damage"] = 100_000_000 - i;
            split["set_by_unit"] = new JObject(members.Select(id => new JProperty(id.ToString(), true)));
            alternatives.Add(split);
        }
        input["jobs"] = alternatives;
        File.WriteAllText(bundle, input.ToString());
        var original = PcrClanGuide.Stamp(bundle);
        var snapshotHash = PcrClanGuide.Stamp(cache)!;
        var view = new PcrClanGuideView(repository, state, config);
        view.LoadBundle(bundle);
        var account = new PcrGuideSnapshot((string)snapshot["account_id"]!, (string)snapshot["server"]!,
            (string)snapshot["content_version"]!, (string)snapshot["observed_at"]!, snapshotHash, "synthetic.json");
        var daily = view.GetLogicalDescendants().OfType<PcrClanDailyPlanView>().Single();
        var tabs = view.GetLogicalDescendants().OfType<TabControl>().Single(t => t.Name == "ClanWorkspaceTabs");
        var count = 0;
        void Check(bool valid, string reason)
        {
            if (!valid) throw new InvalidOperationException($"clan_manual_binding_{reason} {view.StatusText}");
            count++;
        }
        bool Unchanged() => !File.Exists(state) && !File.Exists(PcrClanDailyPlan.PathFor(config))
            && !File.Exists(PcrClanDailyExecution.PathFor(config)) && PcrClanGuide.Stamp(bundle) == original
            && PcrClanGuide.Stamp(cache) == snapshotHash;
        T Control<T>(string name) where T : Avalonia.Controls.Control => daily.GetLogicalDescendants().OfType<T>()
            .Single(c => AutomationProperties.GetName(c) == name);
        ComboBox Target(int i) => Control<ComboBox>($"第 {i} 刀目标 BOSS");
        Button Draft(int i) => Control<Button>($"载入第 {i} 刀模拟草稿");
        CheckBox Review(int i) => daily.GetLogicalDescendants().OfType<CheckBox>().Single(c =>
            c.Content?.ToString()?.StartsWith($"已核实第 {i} 刀", StringComparison.Ordinal) == true);
        const string confirm = "确认三刀，我自己出刀";
        void Click(Button button) => ClanRecommendationViewChecks.Click(daily, button);
        void Find() => Click(Control<Button>("帮我配三刀"));

        tabs.SelectedIndex = 2;
        var phase = Control<ComboBox>("手动配刀阶段");
        var hint = Control<TextBlock>("手动配刀提示");
        Check(Equals(phase.SelectedItem, "C") && hint.Text!.Contains("重新选择账号"), "bc_defaults_to_c_no_account");
        phase.SelectedItem = "B";
        view.UseAccountSnapshot(account);
        Check(Equals(phase.SelectedItem, "B") && hint.Text!.Contains("只用本号角色") && !hint.Text.Contains("重新选择"),
            "account_refresh_preserves_phase");
        Find();
        Check(Target(1).Items.Cast<string>().SequenceEqual(new[] { "B1", "B2", "B3", "B4", "B5" })
            && Target(1).MaxDropDownHeight >= 260 && Target(1).SelectedIndex == -1, "all_five_targets_unselected");
        Click(Control<Button>("返回三刀预设"));
        Check(Equals(phase.SelectedItem, "B") && Unchanged(), "same_visit_keeps_choice");
        var editorPhase = view.GetLogicalDescendants().OfType<TextBox>()
            .Single(field => AutomationProperties.GetName(field)?.StartsWith("阶段（", StringComparison.Ordinal) == true);
        foreach (var next in new[] { "E", "B", "C", "D", "BC" })
        {
            tabs.SelectedIndex = 0;
            editorPhase.Text = next;
            tabs.SelectedIndex = 2;
            Check(Equals(phase.SelectedItem, next == "BC" ? "C" : next), "phase_from_visible_job_" + next);
        }
        tabs.SelectedIndex = 0;
        daily.SetGuideLoading(true);
        tabs.SelectedIndex = 2;
        phase.SelectedItem = "E";
        daily.SetGuideLoading(false);
        Check(Equals(phase.SelectedItem, "E"), "late_load_keeps_manual_choice");
        tabs.SelectedIndex = 0;
        tabs.SelectedIndex = 2;
        Check(Equals(phase.SelectedItem, "C") && Unchanged(), "reenter_uses_current_job");
        Control<TextBox>("手动配刀周目").Text = "9";
        foreach (var box in daily.GetLogicalDescendants().OfType<CheckBox>().Where(c =>
            c.Content?.ToString() is "BOSS 2" or "BOSS 3" or "BOSS 4")) box.IsChecked = false;
        Find();
        Check(view.ManualMatchActive && view.ExecutionConfirmationForStart == null && Unchanged()
            && ClanRecommendationViewChecks.Text(daily).Contains("星级不同")
            && !daily.GetLogicalDescendants().OfType<Expander>().Any(x => Equals(x.Header, "第 1 刀 · 原队补偿建议")),
            "visible_mismatch_no_consent");
        bool Shown(string text) => ClanRecommendationViewChecks.Text(daily).Contains(text, StringComparison.Ordinal);
        void ReplaceFirst() => Click(Control<Button>("换掉第 1 刀"));
        Check(Shown("通用队1") && !Shown("通用队4"), "initial_trio");
        ReplaceFirst();
        Check(!Shown("通用队1") && Shown("通用队4") && Shown("通用队5") && Shown("本次已排除 1 套"),
            "replace_allows_reuse_in_other_lineups");
        Click(Control<Button>("撤销上次换队"));
        Check(Shown("通用队1") && !Shown("通用队4") && !Shown("本次已排除"), "undo_without_writing");
        ReplaceFirst();
        ReplaceFirst();
        Check(Shown("本次已排除 2 套") && !daily.GetLogicalDescendants().OfType<Button>()
            .Any(b => Equals(b.Content, confirm)), "exclusions_can_leave_partial_plan");
        Click(Control<Button>("全部恢复"));
        Check(Shown("通用队1") && !Shown("本次已排除") && Unchanged(), "restore_all");
        ReplaceFirst();
        Control<TextBox>("手动配刀周目").Text = "10";
        Find();
        Check(Shown("通用队1") && !Shown("本次已排除"), "filter_clears_exclusions");
        ReplaceFirst();
        for (var i = 1; i <= 3; i++)
        {
            var target = Target(i);
            Check(target.SelectedIndex == -1 && target.Items.Cast<string>().SequenceEqual(new[] { "C1", "C5" })
                && !Review(i).IsEnabled && !Draft(i).IsEnabled && !Control<Button>(confirm).IsEnabled,
                "no_default_or_excluded_target_" + i);
            target.SelectedIndex = i % 2;
            Check(Review(i).IsEnabled && !Draft(i).IsEnabled, "individual_review_required_" + i);
            Review(i).IsChecked = true;
            Check(Draft(i).IsEnabled && Control<Button>(confirm).IsEnabled == (i == 3), "individual_review_" + i);
        }
        Target(1).SelectedIndex = 0;
        Check(Review(1).IsChecked == false && Review(2).IsChecked == true && !Draft(1).IsEnabled
            && !Control<Button>(confirm).IsEnabled, "retarget_invalidates_only_this_row");
        Review(1).IsChecked = true;
        Click(Control<Button>(confirm));
        Check(view.StatusText.Contains("已确认手动方案") && view.ExecutionConfirmationForStart == null
            && Shown("C1") && Shown("通用队4") && !Shown("通用队1") && Unchanged(), "bound_after_revalidation");
        var carry = daily.GetLogicalDescendants().OfType<Expander>().Single(x => Equals(x.Header, "第 1 刀 · 原队补偿建议"));
        carry.IsExpanded = true;
        Control<TextBox>("游戏实际返还时间").Text = "1:07";
        Control<CheckBox>("核对延长时间和原队五人").IsChecked = true;
        Control<CheckBox>("C2 可挑战").IsChecked = true;
        Check(Control<TextBlock>("原队补偿推荐结果").Text!.Contains("67 秒补偿打 C2") && Unchanged()
            && view.ExecutionConfirmationForStart == null, "carry_uses_bound_target_without_execution");
        Click(Draft(1));
        ClanGuideChecks.CompleteLoading(view);
        var draft = view.Capture();
        Check(!view.ManualMatchActive && !view.HasCurrentConfirmation && view.ExecutionConfirmationForStart == null
            && (int?)draft.Job["boss"] == 1 && (string?)draft.Job["phase"] == "C" && (int?)draft.Job["stars"]?[0] == 5
            && (string?)draft.Job["support_mode"] == "none" && draft.SnapshotSha256 == snapshotHash && Unchanged(),
            "editable_only_account_stars");
        tabs.SelectedIndex = 2;
        Find();
        Target(1).SelectedIndex = 1;
        Review(1).IsChecked = true;
        Check(Draft(1).IsEnabled && !Control<Button>(confirm).IsEnabled, "one_draft_without_other_reviews");
        var before = File.ReadAllBytes(bundle);
        try
        {
            File.AppendAllText(bundle, " ");
            Click(Draft(1));
            Check(view.ManualMatchActive && view.StatusText.Contains("已改变") && view.ExecutionConfirmationForStart == null,
                "changed_bundle_must_not_transfer");
        }
        finally { File.WriteAllBytes(bundle, before); }
        Find();
        Target(1).SelectedIndex = 1;
        Review(1).IsChecked = true;
        Click(Draft(1));
        ClanGuideChecks.CompleteLoading(view);
        Check(!view.ManualMatchActive && !view.HasCurrentConfirmation && view.ExecutionConfirmationForStart == null
            && (int?)view.Capture().Job["boss"] == 5 && Unchanged(), "only_reviewed_row_handed_off");
        Check(Unchanged(), "untouched_inputs_and_execution");
        // A C5 simulation can be saved with edited settings. Reopening the
        // original must drop both the edits and the prior consent, even when C5
        // remains in the selected boss filter.
        var edited = view.Capture();
        var originalIds = edited.Job["unit_ids"]!.Values<int>().ToArray();
        edited.Job["unit_ids"] = new JArray(originalIds.Reverse());
        edited.Job["auto"] = false;
        view.Display(edited);
        view.ConfirmAndSave();
        var stamp = PcrClanGuide.Stamp(state);
        bool Preserved() => stamp != null && PcrClanGuide.Stamp(state) == stamp && !File.Exists(PcrClanDailyPlan.PathFor(config))
            && !File.Exists(PcrClanDailyExecution.PathFor(config)) && PcrClanGuide.Stamp(bundle) == original
            && PcrClanGuide.Stamp(cache) == snapshotHash && view.ExecutionConfirmationForStart == null;
        Button RestoreOriginal() => Control<Button>("第 1 刀按原图重选 BOSS");
        Expander? FirstCarry() => daily.GetLogicalDescendants().OfType<Expander>()
            .SingleOrDefault(x => Equals(x.Header, "第 1 刀 · 原队补偿建议"));
        tabs.SelectedIndex = 2;
        Find();
        Check(Shown("C5") && Shown("原图阵容和设置") && RestoreOriginal().IsEnabled && Preserved(), "saved_generic_on_c5");
        for (var i = 2; i <= 3; i++)
        {
            Target(i).SelectedIndex = 0;
            Review(i).IsChecked = true;
        }
        Click(Control<Button>(confirm));
        FirstCarry()!.IsExpanded = true;
        Control<TextBox>("游戏实际返还时间").Text = "33";
        Control<CheckBox>("核对延长时间和原队五人").IsChecked = true;
        Check(Shown("主刀 C5") && Preserved(), "saved_c5_carry_context");
        Click(RestoreOriginal());
        Check(Target(1).SelectedIndex == -1 && Target(1).Items.Cast<string>().SequenceEqual(new[] { "C1", "C5" })
            && !Review(1).IsEnabled && !Draft(1).IsEnabled && !Control<Button>(confirm).IsEnabled
            && FirstCarry() == null && !Shown("正在核对本号记录") && Preserved(), "original_unbound_no_consent_or_record");
        Click(Control<Button>("恢复使用已保存作业"));
        Check(Shown("C5") && RestoreOriginal().IsEnabled && Preserved(), "undo_original_matches_saved");
        Click(RestoreOriginal());
        Control<TextBox>("手动配刀周目").Text = "11";
        Find();
        Check(RestoreOriginal().IsEnabled && Preserved(), "changed_filters_forget_original_overrides");
        Click(RestoreOriginal());
        ReplaceFirst();
        Click(Control<Button>("撤销上次换队"));
        Check(Target(1).SelectedIndex == -1 && !Draft(1).IsEnabled && Preserved(), "replace_preserves_original_overrides");
        for (var i = 1; i <= 3; i++)
        {
            Target(i).SelectedIndex = 0;
            Review(i).IsChecked = true;
        }
        Click(Control<Button>(confirm));
        FirstCarry()!.IsExpanded = true;
        Check(view.StatusText.Contains("已确认手动方案") && Shown("主刀 C1") && Preserved()
            && string.IsNullOrEmpty(Control<TextBox>("游戏实际返还时间").Text)
            && Control<CheckBox>("核对延长时间和原队五人").IsChecked != true,
            "reconfirmed_original_has_current_target");
        Click(Draft(1));
        ClanGuideChecks.CompleteLoading(view);
        var restored = view.Capture();
        Check(!view.ManualMatchActive && !view.HasCurrentConfirmation && Preserved()
            && (int?)restored.Job["boss"] == 1 && (bool?)restored.Job["auto"] == true
            && restored.Job["unit_ids"]!.Values<int>().SequenceEqual(originalIds), "draft_uses_original_roster_and_auto");
        daily.CloseManual();

        var midnight = new DateTimeOffset(2026, 12, 26, 4, 59, 59, TimeSpan.FromHours(8));
        var expiry = midnight.AddHours(12);
        Check(PcrClanDailyPlanView.ManualValidUntil(expiry, midnight, true) == midnight.AddSeconds(1)
            && PcrClanDailyPlanView.ManualValidUntil(expiry, midnight, false) == expiry
            && PcrClanDailyPlanView.ManualValidUntil(expiry, midnight.AddSeconds(1), true) == expiry, "reset_at_china_05");
        Console.WriteLine($"PCR clan manual view checks passed: {count}; local draft only.");
    }
}
