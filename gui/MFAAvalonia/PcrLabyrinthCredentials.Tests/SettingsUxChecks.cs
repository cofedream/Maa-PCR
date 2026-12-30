using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Xml.Linq;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.LogicalTree;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using Avalonia.VisualTree;
using MFAAvalonia.Configuration;
using MFAAvalonia.Pcr;
using MFAAvalonia.ViewModels.Pages;
using Newtonsoft.Json.Linq;

internal static class SettingsUxChecks
{
    internal static void Run(string sourceRoot, string fixtureRoot,
        Func<InstanceConfiguration, TaskQueueViewModel> owner, Action<bool, string> require)
    {
        PcrLabyrinthEventCatalog.UseRepositoryRoot(sourceRoot);
        var markup = XDocument.Load(Path.Combine(sourceRoot, "gui", "MFAAvalonia", "MFAAvalonia", "Pcr", "PcrLabyrinthView.axaml"));
        var nodes = markup.Descendants().ToArray();
        XElement Named(string name) => nodes.Single(node => (string?)node.Attribute("Name") == name);
        // 界面文案用 {pcr:T 'messageKey'} 标记接入翻译；原始 XAML 断言经 zh-CN 基准词表比较简体文案。
        var baseCatalog = Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(
            Path.Combine(sourceRoot, "assets", "i18n", "zh-CN.json")));
        string Visible(string? value)
        {
            const string prefix = "{pcr:T '";
            if (value is null) return "";
            if (value.StartsWith(prefix, StringComparison.Ordinal) && value.EndsWith("'}", StringComparison.Ordinal))
            {
                var key = value[prefix.Length..^2];
                return (string?)baseCatalog[key] ?? key;
            }
            return value;
        }
        require(Array.IndexOf(nodes, Named("AccountSettings")) < Array.IndexOf(nodes, Named("GoalsInput")),
            "settings_account_entry_precedes_task_goals");
        require(Visible((string?)Named("BasicSettings").Attribute("Text")).Contains("目标通关次数", StringComparison.Ordinal)
            && !Named("GoalsInput").Descendants().Any(node => node.Name.LocalName == "ComboBox"),
            "settings_goal_editor_offers_only_clear_count");
        require(Named("MaxAttemptsInput").Ancestors().Contains(Named("RouteSettings"))
            && (string?)Named("MaxAttemptsInput").Attribute("Minimum") == "0"
            && (string?)Named("MaxAttemptsInput").Attribute("Maximum") == "9999",
            "legacy_routes_allow_zero_to_9999_additional_attempts");
        require(!nodes.Any(node => (string?)node.Attribute("Name") is "MaxMinutesInput" or "ScoreTimeLimitInput"
            or "ScoreTicketLimitInput" or "ScorePresetSelector" or "ScoreActionSelector" or "ScoreLimits"
            or "UpgradeScreeningButton" or "ShopRefreshToggle")
            && !nodes.Any(node => Visible((string?)node.Attribute("Content")).StartsWith("启用刷开局")),
            "retired_limits_presets_reroll_and_refresh_toggles_are_absent");
        var rootMarkup = XDocument.Load(Path.Combine(sourceRoot, "gui", "MFAAvalonia", "MFAAvalonia",
            "Views", "Windows", "RootView.axaml"));
        require(rootMarkup.Descendants().Any(node => node.Name.LocalName == "TextBlock"
                && (string?)node.Attribute("Text") == "{Binding DevelopmentIdentitySuffix}"),
            "settings_window_title_shows_development_identity");
        require(nodes.Count(node => node.Name.LocalName == "PcrCountInput") == 7
            && nodes.Where(node => node.Name.LocalName == "PcrCountInput")
                .All(node => (string?)node.Attribute("ClipValueToMinMax") == "False"), "settings_numeric_inputs_preserve_invalid_drafts");
        require(new[] { "TargetScoreInput", "MinExBattlesInput", "AllowanceInput", "ScoreScreeningSelector",
                "ScoreMinProbabilityInput", "ScoreEstimateFilterToggle" }.All(name => nodes.All(node => (string?)node.Attribute("Name") != name))
            && !nodes.Any(node => Visible((string?)node.Attribute("Content")) == "固定模板要求完美开局"),
            "retired_route_and_probability_inputs_are_absent");
        require(Named("ScoreMaxRerollsInput").Ancestors().Contains(Named("SmartScoreOptions"))
            && Named("Area3BossInput").Ancestors().Contains(Named("RouteAdvancedSettings"))
            && Named("Area5BossInput").Ancestors().Contains(Named("RouteAdvancedSettings")),
            "boss_filters_are_separate_from_the_opening_count");
        foreach (var (name, low, high) in new[] {
            ("SmartTargetScoreInput", "1", "999999"),
            ("OpeningMinScoreInput", "1", "999999"),
            ("ScoreMaxRestartsInput", "0", "9999"),
            ("ScoreMaxRerollsInput", "0", "9999") })
            require(Named(name).Ancestors().Contains(Named("SmartScoreOptions"))
                && (string?)Named(name).Attribute("Minimum") == low && (string?)Named(name).Attribute("Maximum") == high,
                "smart_route_bounds_" + name);
        require(Visible((string?)Named("EventSettings").Attribute("Header")) == "事件策略"
            && Visible((string?)Named("RelicSettings").Attribute("Header")) == "遗物与商店策略", "settings_event_strategy_is_independent_section");
        require(new[] { "NormalWinRateInput", "ExtremeWinRateInput" }.All(name => Named(name).Ancestors().Contains(Named("EventSettings")))
            && !new[] { "NormalWinRateInput", "ExtremeWinRateInput" }.Any(name => Named(name).Ancestors().Contains(Named("RelicSettings"))),
            "settings_win_rates_live_in_event_section");
        require(Named("EventChainPolicySelector").Ancestors().Contains(Named("EventSettings")),
            "settings_event_chain_policy_is_in_event_section");
        require(Named("EventChoicesInput").Ancestors().Contains(Named("EventSettings")),
            "settings_event_choice_list_is_in_event_section");
        var relicPriorityNodes = nodes.Where(node => node.Name.LocalName == "PcrMarkPriorityList").ToArray();
        require(relicPriorityNodes.Length == 1 && (string?)relicPriorityNodes[0].Attribute("Name") == "RelicPriorityInput"
            && relicPriorityNodes[0].Ancestors().Contains(Named("RelicSettings")),
            "settings_relic_priority_blocks_live_in_relic_section");
        require(!nodes.Where(node => node.Name.LocalName == "TextBox")
                .Any(node => ((string?)node.Attribute("Text") ?? "").Contains("RelicMarkPriority", StringComparison.Ordinal))
            && !nodes.Any(node => (string?)node.Attribute("Watermark") == "加速,会心,守备,强化,弱体"),
            "settings_relic_priority_free_text_entry_removed");
        require(nodes.Any(node => node.Name.LocalName == "TextBlock" && Visible((string?)node.Attribute("Text")) == "遗物印记优先级"),
            "settings_relic_priority_title");

        var removedInputs = new[] { "BaselineLastArea", "BaselineTarget", "DebuffPivotMinimum", "DebuffPivotTolerance" };
        require(!nodes.Attributes().Any(attribute => removedInputs.Any(key => attribute.Value.Contains(key)))
            && !nodes.Attributes().Any(attribute => new[] { "事件估值", "层数目标", "弱体落后", "转追弱体", "基础目标层数" }
                .Any(term => attribute.Value.Contains(term))),
            "retired_stack_and_debuff_inputs_and_obsolete_event_claims_are_absent");
        require(Array.IndexOf(nodes, Named("FreeRelicTierHint")) < Array.IndexOf(nodes, Named("RelicPriorityInput"))
            && Array.IndexOf(nodes, Named("RelicPriorityInput")) < Array.IndexOf(nodes, Named("ShopPurchasesToggle"))
            && Named("FreeRelicPriorityHint").Ancestors().Contains(Named("RelicSettings")),
            "mark_order_is_grouped_with_free_relics_above_shop_options");

        const string id = "pcr-settings-ux";
        var config = new InstanceConfiguration(id);
        var vm = owner(config);
        var settings = vm.LabyrinthSettings;
        require(settings.AccountSummary.Contains("待填写") && !settings.Status.StartsWith("已自动保存"),
            "settings_empty_account_and_unsaved_initial_state_are_explicit");
        require(settings.IsSmartScoreRoute && settings.Difficulty == "5" && settings.TargetScore == "50000"
            && settings.ScoreMaxRerolls == "9999" && settings.Reroll && (bool)settings.Snapshot()["reroll"]!
            && (string?)settings.Snapshot()["route"]?["score_screening"] == "smart"
            && (string?)settings.Snapshot()["route"]?["score_action"] == "continuous"
            && settings.AdaptiveShop && settings.AutoEquip,
            "fresh_profile_defaults_to_difficulty_five_with_independent_limits");
        require(settings.Snapshot()["max_seconds"] == null && settings.Snapshot()["max_attempts"] == null,
            "smart_profile_has_no_secondary_limits");
        var legacyConfig = new InstanceConfiguration("pcr-settings-legacy-no-reroll");
        legacyConfig.SetValueAndPersist(PcrLabyrinthSettings.Key,
            new JObject { ["version"] = 1, ["goals"] = new JArray(new JObject { ["guild_id"] = 1, ["clears"] = 1 }) }
                .ToString(Newtonsoft.Json.Formatting.None));
        require(owner(legacyConfig).LabyrinthSettings.Reroll, "settings_missing_reroll_defaults_on");
        settings.Difficulty = "3";
        require(settings.Status == "已自动保存黎明界设置。" && settings.SaveButtonText == "重新保存",
            "settings_automatic_save_is_visible");
        var path = config.GetConfigFilePath();
        var before = File.ReadAllBytes(path);
        using (var locked = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            settings.Difficulty = "4";
            require(settings.Status.StartsWith("保存失败：") && settings.SaveButtonText == "重试保存", "settings_failed_save_offers_retry");
            require(File.ReadAllBytes(path).SequenceEqual(before)
                && owner(new InstanceConfiguration(id)).LabyrinthSettings.Difficulty == "3", "settings_failed_save_keeps_previous_value");
        }
        settings.SaveCommand.Execute(null);
        require(settings.Status == "黎明界设置已保存。" && settings.SaveButtonText == "重新保存"
            && owner(new InstanceConfiguration(id)).LabyrinthSettings.Difficulty == "4", "settings_manual_retry_persists_and_reopens");
        using (var locked = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            settings.Username = "fixture-ui-save-retry";
            settings.SaveCommand.Execute(null);
            require(settings.SaveButtonText == "重试保存" && settings.AccountSummary.Contains("未保存")
                && settings.Status.Contains("账号尚未保存"), "settings_credential_failure_is_not_hidden_by_unchanged_task");
        }
        settings.SaveCommand.Execute(null);
        require(settings.SaveButtonText == "重新保存" && !settings.AccountSummary.Contains("未保存")
            && owner(new InstanceConfiguration(id)).LabyrinthSettings.Username == "fixture-ui-save-retry", "settings_credential_retry_clears_failure_and_reopens");
        require(settings.EventChainPolicy == "自动（按预计收益）"
            && settings.EventChainPolicies.SequenceEqual(new[] { "自动（按预计收益）", "优先继续", "优先停止" })
            && (string?)settings.Snapshot()["strategy"]?["event_chain_policy"] == "auto",
            "settings_event_chain_policy_defaults_auto");
        foreach (var (policy, label) in new[] { ("auto", "自动（按预计收益）"), ("continue", "优先继续"), ("stop", "优先停止") })
        {
            var legacyId = "pcr-legacy-events-" + policy;
            var old = new InstanceConfiguration(legacyId);
            var originalStrategy = new JObject {
                ["normal_win_rate"] = 83, ["extreme_win_rate"] = 37,
                ["baseline_last_area"] = 5, ["baseline_target"] = 2,
                ["debuff_pivot_minimum"] = 13, ["debuff_pivot_tolerance"] = 0,
                ["event_chain_policy"] = policy,
                ["event_choice_overrides"] = new JObject { ["1105"] = 11052, ["2315"] = 23151 }
            };
            old.SetValueAndPersist(PcrLabyrinthSettings.Key, new JObject {
                ["version"] = 1, ["goals"] = new JArray(new JObject { ["guild_id"] = 1, ["clears"] = 1 }),
                ["strategy"] = originalStrategy
            }.ToString(Newtonsoft.Json.Formatting.None));
            var priorSettings = owner(old).LabyrinthSettings;
            require(priorSettings.EventChainPolicy == label && priorSettings.NormalWinRate == "83"
                && priorSettings.ExtremeWinRate == "37" && priorSettings.Overview.Events.Contains(label)
                && priorSettings.Overview.Events.Contains("已指定 2 个事件")
                && priorSettings.EventChoiceItems.Single(item => item.EventId == "2315").SelectedChoiceId == 23151,
                "old_event_ids_and_rates_reopen_with_current_labels_" + policy);
            priorSettings.SaveCommand.Execute(null);
            var current = owner(new InstanceConfiguration(legacyId)).LabyrinthSettings;
            var serialized = current.Snapshot()["strategy"]!;
            require((int?)serialized["baseline_last_area"] == 5 && (int?)serialized["baseline_target"] == 2
                && (int?)serialized["debuff_pivot_minimum"] == 13 && (int?)serialized["debuff_pivot_tolerance"] == 0,
                "removed_inputs_keep_legacy_values_after_save_" + policy);
            require(originalStrategy.Properties().All(pair => JToken.DeepEquals(pair.Value, serialized[pair.Name]))
                && !serialized.ToString().Contains("按预计收益"), "event_wire_keys_are_independent_of_display_text_" + policy);
        }
        settings.EventChainPolicy = settings.EventChainPolicies[1];
        require(settings.Snapshot()["strategy"]?["event_chain_policy"]?.ToString() == "continue"
            && owner(new InstanceConfiguration(id)).LabyrinthSettings.EventChainPolicy == settings.EventChainPolicies[1],
            "settings_event_chain_policy_persists_continue");
        var singleOptionEvents = new[] { "1314", "1315", "1316", "2314", "3314" };
        require(settings.EventChoiceItems.Count == 17
            && settings.EventChoiceItems.All(item => item.Choices.Length >= 3)
            && !settings.EventChoiceItems.Any(item => singleOptionEvents.Contains(item.EventId)),
            "settings_event_choice_catalogue_lists_only_multi_option_events");
        var battleEvent = settings.EventChoiceItems.Single(item => item.EventId == "1105");
        require(battleEvent.Choices.Length == 3 && settings.EventChoiceItems.All(item =>
                item.Selected == "自动（按预计收益）" && item.Selected == item.Choices[0] && item.Hint.Contains("预计收益")),
            "settings_event_choice_defaults_auto");
        battleEvent.Selected = battleEvent.Choices[2];
        require((settings.Snapshot()["strategy"]?["event_choice_overrides"] as JObject)?["1105"]?.Value<int>() == 11052,
            "settings_event_choice_override_persists");
        require(owner(new InstanceConfiguration(id)).LabyrinthSettings
                .EventChoiceItems.Single(item => item.EventId == "1105").Selected == battleEvent.Choices[2],
            "settings_event_choice_override_reopens");
        battleEvent.Selected = battleEvent.Choices[0];
        require(((settings.Snapshot()["strategy"]?["event_choice_overrides"]) as JObject)?.ContainsKey("1105") == false,
            "settings_event_choice_override_can_be_cleared");

        const string legacyPriorityId = "pcr-settings-legacy-relic-priority";
        var legacyPriorityConfig = new InstanceConfiguration(legacyPriorityId);
        legacyPriorityConfig.SetValueAndPersist(PcrLabyrinthSettings.Key,
            new JObject
            {
                ["version"] = 1,
                ["goals"] = new JArray(new JObject { ["guild_id"] = 1, ["clears"] = 1 }),
                ["strategy"] = new JObject { ["relic_mark_priority"] = new JArray("会心", "加速") },
            }.ToString(Newtonsoft.Json.Formatting.None));
        var migrated = owner(legacyPriorityConfig).LabyrinthSettings;
        require(migrated.RelicMarkPriority == "会心,加速,守备,强化,弱体" && migrated.HasRelicPriorityNotice
            && migrated.RelicPriorityNotice.Contains("会心，加速", StringComparison.Ordinal),
            "settings_legacy_relic_subset_expands_with_notice");
        var reopened = owner(new InstanceConfiguration(legacyPriorityId)).LabyrinthSettings;
        require(reopened.RelicMarkPriority == "会心,加速,守备,强化,弱体" && !reopened.HasRelicPriorityNotice,
            "settings_legacy_relic_subset_migrates_once");
        migrated.AddAccount();
        require(migrated.Accounts.Count == 2 && !migrated.HasRelicPriorityNotice && migrated.RelicMarkPriority == "",
            "settings_legacy_relic_notice_is_scoped_to_the_migrated_account");
        var invalidConfig = new InstanceConfiguration("pcr-settings-incomplete-relic-migration");
        var invalid = new JObject { ["strategy"] = new JObject {
            ["relic_mark_priority"] = new JArray("会心"), ["response_interval_ms"] = "invalid" } };
        invalidConfig.SetValueAndPersist(PcrLabyrinthSettings.Key, invalid.ToString(Newtonsoft.Json.Formatting.None));
        var original = File.ReadAllBytes(invalidConfig.GetConfigFilePath());
        var incomplete = owner(invalidConfig).LabyrinthSettings;
        require(incomplete.Status.Contains("无法读取") && original.SequenceEqual(File.ReadAllBytes(invalidConfig.GetConfigFilePath())),
            "settings_partial_account_load_does_not_persist_relic_migration");

        PcrLabyrinthCharacterCatalog.UseRepositoryRoot(sourceRoot);
        var view = new PcrLabyrinthView { DataContext = vm, Background = Brushes.White };
        var window = new Window { Content = view, Width = 960, Height = 900, ShowActivated = false,
            ShowInTaskbar = false, Position = new PixelPoint(-12000, -12000) };
        try
        {
            window.Show();
            Dispatcher.UIThread.RunJobs();
            CheckGoalModeSettings(view, vm, owner, require);
            CheckRouteCompatibility(view, vm, owner, require);
            CheckOpeningBudget(view, vm, owner, require, fixtureRoot);
            CheckEventChoices(view, window, settings, require, fixtureRoot);
            var reroll = view.FindControl<PcrCountInput>("MaxAttemptsInput")!;
            var selector = view.FindControl<ComboBox>("RouteModeSelector")!;
            require(!reroll.IsEffectivelyVisible && selector.SelectedItem as string == "智能冲分"
                && !view.FindControl<StackPanel>("LegacyRouteNotice")!.IsVisible,
                "new_settings_do_not_offer_legacy_screening");
            selector.SetCurrentValue(ComboBox.SelectedItemProperty, "稳定通关");
            Dispatcher.UIThread.RunJobs();
            require(settings.LegacyMaxRerolls == "0" && !owner(new InstanceConfiguration(id)).LabyrinthSettings.Reroll,
                "stable_route_does_not_inherit_reroll_permission");
            reroll.SetCurrentValue(NumericUpDown.TextProperty, "9999");
            Dispatcher.UIThread.RunJobs();
            var savedLegacy = owner(new InstanceConfiguration(id)).LabyrinthSettings;
            require(savedLegacy.LegacyMaxRerolls == "9999" && savedLegacy.Reroll
                && (int?)savedLegacy.Snapshot()["max_attempts"] == 10000 && savedLegacy.Snapshot()["max_seconds"] == null,
                "last_valid_legacy_limit_counts_the_first_opening_on_wire");
            reroll.SetCurrentValue(NumericUpDown.TextProperty, "10000");
            Dispatcher.UIThread.RunJobs();
            require(settings.Status.StartsWith("保存失败") && owner(new InstanceConfiguration(id)).LabyrinthSettings.LegacyMaxRerolls == "9999",
                "legacy_reroll_upper_bound_rejects_invalid_draft");
            reroll.SetCurrentValue(NumericUpDown.TextProperty, "0");
            Dispatcher.UIThread.RunJobs();
            require(!settings.Reroll && !(bool)settings.Snapshot()["reroll"]! && (int?)settings.Snapshot()["max_attempts"] == 1
                && !owner(new InstanceConfiguration(id)).LabyrinthSettings.Reroll,
                "settings_explicit_zero_persists_and_reopens");
            reroll.SetCurrentValue(NumericUpDown.TextProperty, "99");
            Dispatcher.UIThread.RunJobs();
            require(settings.Reroll && owner(new InstanceConfiguration(id)).LabyrinthSettings.Reroll,
                "settings_reroll_can_be_reenabled_and_saved");
            var priority = view.FindControl<PcrMarkPriorityList>("RelicPriorityInput")!;
            var priorityToggle = priority.FindControl<CheckBox>("EnableToggle")!;
            JArray PriorityArray() => (JArray)settings.Snapshot()["strategy"]!["relic_mark_priority"]!;
            require(priorityToggle.IsChecked == false && PriorityArray().Count == 0,
                "settings_relic_priority_starts_builtin");
            priorityToggle.SetCurrentValue(CheckBox.IsCheckedProperty, true);
            Dispatcher.UIThread.RunJobs();
            require(settings.RelicMarkPriority == "加速,会心,守备,强化,弱体"
                && PriorityArray().Select(token => (string)token!).SequenceEqual(PcrMarkPriorityList.Marks),
                "settings_relic_priority_enable_writes_five");
            require(owner(new InstanceConfiguration(id)).LabyrinthSettings.RelicMarkPriority == "加速,会心,守备,强化,弱体",
                "settings_relic_priority_enable_persists");
            priority.Move(0, 2);
            Dispatcher.UIThread.RunJobs();
            require(settings.RelicMarkPriority == "会心,守备,加速,强化,弱体"
                && PriorityArray().Select(token => (string)token!).SequenceEqual(new[] { "会心", "守备", "加速", "强化", "弱体" })
                && owner(new InstanceConfiguration(id)).LabyrinthSettings.RelicMarkPriority == "会心,守备,加速,强化,弱体",
                "settings_relic_priority_reorder_persists");
            priorityToggle.SetCurrentValue(CheckBox.IsCheckedProperty, false);
            Dispatcher.UIThread.RunJobs();
            require(priorityToggle.IsChecked == false && PriorityArray().Count == 0 && settings.RelicMarkPriority == ""
                && owner(new InstanceConfiguration(id)).LabyrinthSettings.RelicMarkPriority == "",
                "settings_relic_priority_disable_clears");
            priorityToggle.SetCurrentValue(CheckBox.IsCheckedProperty, true);
            Dispatcher.UIThread.RunJobs();
            var accountA = settings.SelectedAccount!;
            const string orderA = "会心,守备,加速,强化,弱体";
            require(settings.RelicMarkPriority == orderA, "settings_relic_same_account_remembers_disabled_order");
            settings.AddAccount();
            Dispatcher.UIThread.RunJobs();
            var accountB = settings.SelectedAccount!;
            require(accountB.Id != accountA.Id && priorityToggle.IsChecked == false
                && priority.DisplayOrder.SequenceEqual(PcrMarkPriorityList.Marks), "settings_relic_new_account_starts_with_default_order");
            priorityToggle.SetCurrentValue(CheckBox.IsCheckedProperty, true);
            Dispatcher.UIThread.RunJobs();
            var orderB = string.Join(",", PcrMarkPriorityList.Marks);
            require(owner(new InstanceConfiguration(id)).LabyrinthSettings.RelicMarkPriority == orderB,
                "settings_relic_enabling_new_account_persists_its_own_order");
            settings.SelectedAccount = accountA;
            Dispatcher.UIThread.RunJobs();
            require(settings.RelicMarkPriority == orderA && string.Join(",", priority.DisplayOrder) == orderA,
                "settings_relic_switch_back_restores_first_account_order");
            priorityToggle.SetCurrentValue(CheckBox.IsCheckedProperty, false);
            settings.SelectedAccount = accountB;
            Dispatcher.UIThread.RunJobs();
            require(settings.RelicMarkPriority == orderB, "settings_relic_switch_back_restores_second_account_order");
            priority.Move(4, 0);
            priorityToggle.SetCurrentValue(CheckBox.IsCheckedProperty, false);
            Dispatcher.UIThread.RunJobs();
            require(priority.DisplayOrder[0] == "弱体", "settings_relic_second_account_remembers_its_disabled_order");
            settings.SelectedAccount = accountA;
            Dispatcher.UIThread.RunJobs();
            require(priorityToggle.IsChecked == false && priority.DisplayOrder.SequenceEqual(PcrMarkPriorityList.Marks),
                "settings_relic_switch_between_disabled_accounts_resets_transient_order");
            priorityToggle.SetCurrentValue(CheckBox.IsCheckedProperty, true);
            Dispatcher.UIThread.RunJobs();
            var relicSettings = view.FindControl<Expander>("RelicSettings")!;
            relicSettings.IsExpanded = true;
            Dispatcher.UIThread.RunJobs();
            Thread.Sleep(500);
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            var tierHint = view.FindControl<TextBlock>("FreeRelicTierHint")!;
            var priorityHint = view.FindControl<TextBlock>("FreeRelicPriorityHint")!;
            require(tierHint.IsEffectivelyVisible && tierHint.Text!.Contains("4、9、15 层")
                && priorityHint.IsEffectivelyVisible && priorityHint.Text!.Contains("收益和层数效果相近")
                && priorityHint.Text.Contains("不影响事件选择和商店购买")
                && ToolTip.GetTip(priorityToggle) is string tip && tip.Contains("收益相近") && tip.Contains("拖动印记"),
                "free_relics_mark_order_breaks_ties_after_effects");
            var chipTops = priority.GetVisualDescendants().OfType<Border>()
                .Where(chip => chip.Classes.Contains("MarkChip"))
                .Select(chip => Math.Round(chip.TranslatePoint(new Point(0, 0), priority)?.Y ?? double.NaN, 1))
                .Distinct().ToArray();
            require(chipTops.Length == 1 && !double.IsNaN(chipTops[0]), "settings_relic_priority_blocks_share_one_row");
            var priorityOutput = Path.Combine(fixtureRoot, "settings-ux");
            Directory.CreateDirectory(priorityOutput);
            var settingsScroll = view.FindControl<ScrollViewer>("SettingsScroll")!;
            foreach (var width in new[] { 390, 960 })
            {
                window.Width = width;
                Dispatcher.UIThread.RunJobs();
                view.UpdateLayout();
                if (relicSettings.TranslatePoint(new Point(0, 0), (Visual)settingsScroll.Content!) is { } top)
                    settingsScroll.Offset = new Vector(0, Math.Max(0, top.Y - 6));
                Dispatcher.UIThread.RunJobs();
                view.UpdateLayout();
                require(settingsScroll.Offset.Y > 0 && priorityHint.TextLayout.Height <= priorityHint.Bounds.Height + 1,
                    "settings_relic_priority_text_fits_" + width);
                var chips = priority.GetVisualDescendants().OfType<Border>().Where(chip => chip.Classes.Contains("MarkChip")).ToArray();
                require(chips.Length == 5 && chips.All(chip => chip.TranslatePoint(new Point(0, 0), priority) is { } at
                    && at.X >= 0 && at.X + chip.Bounds.Width <= priority.Bounds.Width + 1
                    && at.Y >= 0 && at.Y + chip.Bounds.Height <= priority.Bounds.Height + 1),
                    "all_five_mark_priorities_fit_" + width);
                using var pageFrame = new RenderTargetBitmap(new PixelSize(width, 900));
                pageFrame.Render(view);
                pageFrame.Save(Path.Combine(priorityOutput, width == 960 ? "labyrinth-relic-priority.png" : "labyrinth-relic-priority-390.png"));
            }
            var input = view.FindControl<PcrCountInput>("DifficultyInput")!;
            var blur = typeof(PcrCountInput).GetMethod("OnLostFocus", BindingFlags.Instance | BindingFlags.NonPublic)!;
            foreach (var draft in new[] { "", "invalid", "8" })
            {
                input.SetCurrentValue(NumericUpDown.TextProperty, draft);
                Dispatcher.UIThread.RunJobs();
                blur.Invoke(input, new object[] { new RoutedEventArgs(InputElement.LostFocusEvent) });
                Dispatcher.UIThread.RunJobs();
                require(input.Text == draft && input.DraftText == draft && settings.Difficulty == draft,
                    "settings_numeric_draft_survives_blur_" + draft);
            }
            input.SetCurrentValue(NumericUpDown.TextProperty, "2");
            Dispatcher.UIThread.RunJobs();
            require(settings.Difficulty == "2" && owner(new InstanceConfiguration(id)).LabyrinthSettings.Difficulty == "2",
                "settings_valid_numeric_edit_is_saved");
            settings.RouteMode = "冲分";
            settings.MinExBattles = "17";
            settings.Difficulty = "1";
            Dispatcher.UIThread.RunJobs();
            view.RevealValidationField(settings.Status);
            Dispatcher.UIThread.RunJobs();
            var clearMinimum = view.FindControl<Button>("ClearLegacyMinimumButton")!;
            require(settings.Status.Contains("0–16") && settings.MinExBattles == "17" && clearMinimum.IsEffectivelyVisible
                && view.FindControl<Expander>("RouteSettings")!.IsExpanded
                && owner(new InstanceConfiguration(id)).LabyrinthSettings.Difficulty == "2",
                "impossible_old_ex_requirement_is_neither_clamped_nor_silently_dropped");
            typeof(Button).GetMethod("OnClick", BindingFlags.Instance | BindingFlags.NonPublic)!.Invoke(clearMinimum, null);
            Dispatcher.UIThread.RunJobs();
            require(settings.MinExBattles == "0" && !clearMinimum.IsEffectivelyVisible
                && owner(new InstanceConfiguration(id)).LabyrinthSettings.Difficulty == "1",
                "removing_the_old_ex_requirement_revalidates_the_shorter_map");
            settings.Difficulty = "5";
            selector.SetCurrentValue(ComboBox.SelectedItemProperty, "稳定通关");
            selector.SetCurrentValue(ComboBox.SelectedItemProperty, "智能冲分");
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            var customTarget = view.FindControl<PcrCountInput>("SmartTargetScoreInput")!;
            var autoRetry = view.FindControl<PcrCountInput>("ScoreMaxRerollsInput")!;
            require(settings.IsSmartScoreRoute && customTarget.IsEffectivelyVisible && autoRetry.IsEffectivelyEnabled
                && !view.FindControl<StackPanel>("LegacyRerollSettings")!.IsVisible
                && view.FindControl<CheckBox>("KeepOldRunToggle") is null
                && view.FindControl<TextBlock>("FreshStartHint") is { IsVisible: true, Text: { } warning } && warning.Contains("无报酬撤退") && warning.Contains("确认返票")
                && settings.MinExBattles == "0" && settings.ScoreMaxRerolls == "0" && settings.TargetScore == "50000",
                "returning_to_smart_uses_one_score_and_one_count_without_restart_permission");
            customTarget.SetCurrentValue(NumericUpDown.TextProperty, "45555");
            autoRetry.SetCurrentValue(NumericUpDown.TextProperty, "340");
            Dispatcher.UIThread.RunJobs();
            var restoredSmart = owner(new InstanceConfiguration(id)).LabyrinthSettings;
            var snapshot = restoredSmart.Snapshot();
            require(restoredSmart.IsSmartScoreRoute && restoredSmart.TargetScore == "45555" && restoredSmart.ScoreMaxRerolls == "340"
                && restoredSmart.AutoScreening && (string?)snapshot["route"]?["score_screening"] == "smart"
                && (string?)snapshot["route"]?["score_action"] == "continuous"
                && (int?)snapshot["route"]?["settlement_min_score"] == 45555
                && (int?)snapshot["route"]?["score_max_restarts"] == 0 && snapshot["route"]?["score_ticket_limit"] == null
                && snapshot["route"]?["score_time_limit"] == null && settings.Overview.Route.Contains("340 次"),
                "manual_target_and_count_persist_without_additional_constraints");
            window.Width = 390;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            var choices = view.FindControl<Grid>("ScoreChoices")!;
            require(choices.Bounds.Width is > 0 and < 390 && autoRetry.Bounds.Width > 200
                && Grid.GetRow(choices.Children[1]) == 1 && customTarget.Bounds.Width > 200,
                "narrow_window_stacks_score_and_rerolls");
            window.Width = 960;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            require(Grid.GetRow(choices.Children[1]) == 0 && Grid.GetColumn(choices.Children[1]) == 1,
                "wide_window_restores_the_two_score_columns");
            autoRetry.SetCurrentValue(NumericUpDown.TextProperty, "10000");
            Dispatcher.UIThread.RunJobs();
            blur.Invoke(autoRetry, new object[] { new RoutedEventArgs(InputElement.LostFocusEvent) });
            view.FindControl<Expander>("RouteSettings")!.IsExpanded = false;
            view.RevealValidationField(settings.Status);
            Dispatcher.UIThread.RunJobs();
            require(autoRetry.Text == "10000" && settings.Status.Contains("重刷上限") && view.FindControl<Expander>("RouteSettings")!.IsExpanded
                && owner(new InstanceConfiguration(id)).LabyrinthSettings.ScoreMaxRerolls == "340",
                "smart_limit_invalid_draft_is_preserved_and_revealed_without_saving");
            autoRetry.SetCurrentValue(NumericUpDown.TextProperty, "340");
            selector.SetCurrentValue(ComboBox.SelectedItemProperty, "快速通关");
            Dispatcher.UIThread.RunJobs();
            require(settings.MinExBattles == "0" && !settings.IsSmartScoreRoute && !settings.Reroll
                && view.FindControl<CheckBox>("KeepOldRunToggle") is null && view.FindControl<TextBlock>("FreshStartHint")!.IsVisible
                && view.FindControl<StackPanel>("LegacyRerollSettings")!.IsVisible,
                "leaving_smart_mode_does_not_grant_classic_restarts");
            settings.Difficulty = "2"; settings.RouteMode = "价值路线 v2";
            view.FindControl<Expander>("RouteSettings")!.IsExpanded = false;
            Dispatcher.UIThread.RunJobs();
            var saved = File.ReadAllBytes(path);
            view.RevealValidationField("本次未能开始：请填写游戏玩家 ID（个人简介，非B站 UID），必须为正整数。");
            Dispatcher.UIThread.RunJobs();
            require(view.FindControl<Expander>("AccountSettings")!.IsExpanded
                && view.FindControl<TextBox>("ExpectedPlayerIdInput")!.PasswordChar == '*', "settings_error_reveals_account_without_unmasking");
            view.FindControl<Expander>("AccountSettings")!.IsExpanded = false;
            view.RevealValidationField("本次未能开始：刷取次数请输入 0–9999 的整数。");
            Dispatcher.UIThread.RunJobs();
            require(view.FindControl<Expander>("RouteSettings")!.IsExpanded
                && File.ReadAllBytes(path).SequenceEqual(saved), "settings_error_navigation_does_not_revalidate_or_save");
            view.FindControl<Expander>("RouteSettings")!.IsExpanded = false;
            view.RevealValidationField("本次未能开始：普通战胜率请输入 0–100 的整数。");
            Dispatcher.UIThread.RunJobs();
            require(view.FindControl<Expander>("EventSettings")!.IsExpanded, "settings_win_rate_error_reveals_event_section");
            view.FindControl<Expander>("EventSettings")!.IsExpanded = false;
            view.RevealValidationField("本次未能开始：连续事件策略无效。");
            Dispatcher.UIThread.RunJobs();
            require(view.FindControl<Expander>("EventSettings")!.IsExpanded, "settings_chain_policy_error_reveals_event_section");
            view.FindControl<Expander>("EventSettings")!.IsExpanded = false;
            view.FindControl<ScrollViewer>("SettingsScroll")!.Offset = default;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            var output = Path.Combine(fixtureRoot, "settings-ux");
            Directory.CreateDirectory(output);
            using var frame = new RenderTargetBitmap(new PixelSize(960, 900));
            frame.Render(view);
            frame.Save(Path.Combine(output, "labyrinth-basic.png"));
        }
        finally { window.Close(); Dispatcher.UIThread.RunJobs(); }
    }

    private static void CheckEventChoices(PcrLabyrinthView view, Window window, PcrLabyrinthSettings settings,
        Action<bool, string> require, string fixtureRoot)
    {
        var section = view.FindControl<Expander>("EventSettings")!;
        var chain = view.FindControl<ComboBox>("EventChainPolicySelector")!;
        var scroll = view.FindControl<ScrollViewer>("SettingsScroll")!;
        var texts = new[] { "EventBenefitHint", "EventPaymentHint", "EventRiskHint", "EventOverrideHint" }
            .Select(name => view.FindControl<TextBlock>(name)!).ToArray();
        var previous = settings.EventChainPolicy;
        var output = Path.Combine(fixtureRoot, "settings-ux");
        Directory.CreateDirectory(output);
        try
        {
            section.IsExpanded = true;
            Dispatcher.UIThread.RunJobs();
            Thread.Sleep(400);
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            chain.SetCurrentValue(ComboBox.SelectedItemProperty, "优先停止");
            Dispatcher.UIThread.RunJobs();
            require((string?)settings.Snapshot()["strategy"]?["event_chain_policy"] == "stop",
                "continuous_event_selector_still_supports_stop");
            chain.SetCurrentValue(ComboBox.SelectedItemProperty, "自动（按预计收益）");
            Dispatcher.UIThread.RunJobs();
            require((string?)settings.Snapshot()["strategy"]?["event_chain_policy"] == "auto"
                && settings.Overview.Events.Contains("自动（按预计收益）"),
                "continuous_event_selector_switches_back_to_auto");
            require(new[] { "金币余额", "剩余商店", "角色和遗物", "战斗风险", "目标分" }.All(term => texts[0].Text!.Contains(term))
                && texts[1].Text!.Contains("金币不足") && texts[1].Text!.Contains("只选免费选项")
                && texts[1].Text!.Contains("没有可用选项时停止") && texts[2].Text!.Contains("模型不可用")
                && texts[2].Text!.Contains("填写的胜率") && texts[3].Text!.Contains("手动指定的选项优先于连续事件设置")
                && texts[3].Text!.Contains("先看连续事件设置，再按预计收益自动选择"),
                "event_guidance_explains_limited_funds_risk_estimates_and_manual_priority");
            foreach (var width in new[] { 390, 960 })
            {
                window.Width = width;
                Dispatcher.UIThread.RunJobs();
                view.UpdateLayout();
                if (section.TranslatePoint(new Point(0, 0), (Visual)scroll.Content!) is { } top)
                    scroll.Offset = new Vector(0, Math.Max(0, top.Y - 6));
                Dispatcher.UIThread.RunJobs();
                view.UpdateLayout();
                var selectors = view.FindControl<ItemsControl>("EventChoicesInput")!
                    .GetVisualDescendants().OfType<ComboBox>().Append(chain).ToArray();
                require(selectors.Length == settings.EventChoiceItems.Count + 1
                    && selectors.All(c => c.IsEffectivelyVisible && (string?)c.SelectedItem == "自动（按预计收益）"
                        && c.Bounds.Width > 200 && c.Bounds.Width < width)
                    && texts.All(t => t.IsEffectivelyVisible && t.TextWrapping == TextWrapping.Wrap
                        && t.Bounds.Width <= width && t.TextLayout.Height <= t.Bounds.Height + 1),
                    "event_labels_and_wrapped_descriptions_fit_" + width);
                using var frame = new RenderTargetBitmap(new PixelSize(width, 900));
                frame.Render(view);
                frame.Save(Path.Combine(output, $"labyrinth-events-{width}.png"));
            }
        }
        finally
        {
            settings.EventChainPolicy = previous;
            section.IsExpanded = false;
            window.Width = 960;
            scroll.Offset = default;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
        }
    }

    private static void CheckOpeningBudget(PcrLabyrinthView view, TaskQueueViewModel previous,
        Func<InstanceConfiguration, TaskQueueViewModel> owner, Action<bool, string> require, string fixtureRoot)
    {
        const string id = "pcr-opening-budget";
        var config = new InstanceConfiguration(id);
        var vm = owner(config);
        var settings = vm.LabyrinthSettings;
        var routes = view.FindControl<Expander>("RouteSettings")!;
        PcrLabyrinthSettings Reopen() => owner(new InstanceConfiguration(id)).LabyrinthSettings;
        int Effective(PcrLabyrinthSettings profile) => (int)profile.Snapshot()["route"]!["target_score"]!;
        try
        {
            view.DataContext = vm;
            routes.IsExpanded = true;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            var input = view.FindControl<PcrCountInput>("SmartTargetScoreInput")!;
            var difficulty = view.FindControl<PcrCountInput>("DifficultyInput")!;
            var retries = view.FindControl<PcrCountInput>("ScoreMaxRerollsInput")!;
            var preview = view.FindControl<TextBlock>("OpeningScorePreview")!;
            bool HasFloor(int floor) => preview.IsEffectivelyVisible && preview.Text == settings.OpeningScoreHint
                && preview.Text.Contains($"智能筛图参考线为 {floor:N0} 分") && preview.Text.Contains("同账号战绩");
            void Edit(PcrCountInput control, string text) {
                control.SetCurrentValue(NumericUpDown.TextProperty, text);
                Dispatcher.UIThread.RunJobs();
            }
            require(settings.Difficulty == "5" && settings.TargetScore == "50000"
                && input.IsEffectivelyVisible && retries.IsEffectivelyVisible && retries.Text == "9999",
                "new_profile_shows_editable_target_and_reroll_count");
            require(HasFloor(49000), "default_target_shows_calibrated_reference");
            void CaptureRoute(int level)
            {
                var output = Path.Combine(fixtureRoot, "settings-ux");
                Directory.CreateDirectory(output);
                routes.BringIntoView();
                Dispatcher.UIThread.RunJobs();
                view.UpdateLayout();
                using var frame = new RenderTargetBitmap(new PixelSize(960, 900));
                frame.Render(view);
                frame.Save(Path.Combine(output, $"labyrinth-opening-d{level}.png"));
            }
            Thread.Sleep(350);
            Dispatcher.UIThread.RunJobs();
            CaptureRoute(5);
            var references = new[] { 0,12000,30000,35000,42500,50000 };
            foreach (var level in new[] { 1,2,3,4,5 })
            {
                Edit(difficulty, level.ToString());
                var current = Reopen();
                require(settings.Difficulty == level.ToString() && current.Difficulty == settings.Difficulty
                    && current.TargetScore == (level == 5 ? "50000" : "")
                    && Effective(current) == references[level] && current.TargetScoreHint.Contains(references[level].ToString("N0"))
                    && current.Overview.Route.Contains(references[level].ToString()),
                    "changing_difficulty_uses_its_own_visible_reference_" + level);
                require(HasFloor(references[level]-1000), "difficulty_updates_the_live_floor_" + level);
                if (level == 1) CaptureRoute(1);
                Edit(input, level == 1 ? "50000" : (references[level] + 100).ToString());
                require(HasFloor(level == 1 ? 49000 : references[level]-900), "manual_target_updates_the_live_floor_" + level);
                require(Effective(Reopen()) == (level == 1 ? 50000 : references[level] + 100),
                    "manual_target_persists_independently_" + level);
            }
            foreach (var level in new[] { 3,1,4,2,5 })
            {
                Edit(difficulty, level.ToString());
                var explicitTarget = level == 1 ? 50000 : references[level] + 100;
                require(settings.TargetScore == explicitTarget.ToString() && input.Text == settings.TargetScore
                    && Effective(Reopen()) == explicitTarget, "return_to_saved_target_" + level);
                Edit(input, "");
                var blur = typeof(PcrCountInput).GetMethod("OnLostFocus", BindingFlags.Instance | BindingFlags.NonPublic)!;
                blur.Invoke(input, new object[] { new RoutedEventArgs(InputElement.LostFocusEvent) });
                Dispatcher.UIThread.RunJobs();
                var current = Reopen();
                require(HasFloor(references[level]-1000), "cleared_target_restores_the_live_floor_" + level);
                require(string.IsNullOrEmpty(input.Text) && current.TargetScore == "" && Effective(current) == references[level]
                    && current.Snapshot()["draft_score_targets"] == null && current.ScoreMaxRerolls == "9999",
                    "clearing_target_restores_reference_after_blur_and_reload_" + level);
            }
            Edit(input, "999");
            require(HasFloor(0), "small_targets_never_show_a_negative_floor");
            Edit(input, "1000000");
            require(preview.Text!.Contains("目标分数请填") && !preview.Text.Contains("门槛"),
                "invalid_target_does_not_show_a_false_floor");
            Edit(input, "");
            Edit(retries, "100");
            require(Reopen().ScoreMaxRerolls == "100", "saved_reroll_limit_is_preserved");
            Edit(retries, "9999");
            var restored = Reopen();
            require(restored.ScoreMaxRerolls == "9999" && restored.AutoScreening && restored.Overview.Route.Contains("9999 次"),
                "large_reroll_limit_is_not_truncated_by_removed_ticket_or_time_caps");
            var before = File.ReadAllBytes(config.GetConfigFilePath());
            _ = settings.Overview;
            routes.IsExpanded = false;
            Dispatcher.UIThread.RunJobs();
            require(before.SequenceEqual(File.ReadAllBytes(config.GetConfigFilePath())),
                "viewing_the_count_has_no_persistence_side_effects");
            routes.IsExpanded = true;
            settings.Goals[1].Enabled = true;
            settings.Goals[1].Clears = "999";
            Dispatcher.UIThread.RunJobs();
            require(Reopen().ScoreMaxRerolls == "9999", "an_added_guild_does_not_shrink_the_reroll_limit");
            Edit(retries, "0");
            var disabled = Reopen().Snapshot();
            require(preview.Text!.Contains("不自动换图") && preview.Text.Contains("指定 Boss"),
                "zero_retries_does_not_claim_a_floor_or_a_low_score_stop");
            require((bool?)disabled["reroll"] == false && (string?)disabled["route"]?["score_action"] == "continuous"
                && (int?)disabled["route"]?["settlement_min_score"] == 50000
                && (int?)disabled["route"]?["score_max_restarts"] == 2, "opening_off_does_not_disable_settlement");
            var manual = view.FindControl<PcrCountInput>("OpeningMinScoreInput")!;
            var whole = view.FindControl<PcrCountInput>("ScoreMaxRestartsInput")!;
            var toggle = view.FindControl<CheckBox>("MinSettlementToggle")!;
            Edit(manual, "49400");
            Edit(whole, "0");
            toggle.SetCurrentValue(CheckBox.IsCheckedProperty, false);
            Dispatcher.UIThread.RunJobs();
            var custom = Reopen().Snapshot()["route"]!;
            require(preview.Text!.Contains("49400") && (int?)custom["opening_min_score"] == 49400
                && (int?)custom["score_max_restarts"] == 0 && (int?)custom["settlement_min_score"] == 0,
                "manual_opening_and_disabled_settlement_round_trip");
            Edit(manual, "");
            Edit(whole, "2");
            toggle.SetCurrentValue(CheckBox.IsCheckedProperty, true);
            Dispatcher.UIThread.RunJobs();
            Edit(retries, "340");
            require(HasFloor(49000), "positive_retries_restore_the_live_floor");
            Edit(difficulty, "1");
            Edit(input, "16789");
            var primary = settings.SelectedAccount;
            settings.AddAccount();
            Dispatcher.UIThread.RunJobs();
            require(settings.Difficulty == "5" && settings.TargetScore == "50000" && settings.ScoreMaxRerolls == "9999",
                "another_account_starts_on_difficulty_five_without_a_custom_target");
            Edit(difficulty, "1");
            require(settings.TargetScore == "" && Effective(settings) == 12000,
                "another_account_cannot_inherit_the_first_accounts_custom_low_level_target");
            settings.SelectedAccount = primary;
            Dispatcher.UIThread.RunJobs();
            require(settings.Difficulty == "1" && settings.TargetScore == "16789" && settings.ScoreMaxRerolls == "340",
                "switching_back_restores_per_account_target_and_count");
        }
        finally
        {
            routes.IsExpanded = false;
            view.DataContext = previous;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
        }
    }

    private static void CheckRouteCompatibility(PcrLabyrinthView view, TaskQueueViewModel fresh,
        Func<InstanceConfiguration, TaskQueueViewModel> owner, Action<bool, string> require)
    {
        foreach (var (name, savedProfile, expectedTarget, expectedRetries) in new[] {
            ("empty", new JObject(), 50000, 0),
            ("saved_unlimited", new JObject { ["route"] = new JObject { ["mode"] = "smart_score",
                ["target_score"] = 0, ["score_action"] = "opening", ["score_screening"] = "smart" } }, 50000, 0),
            ("saved_daily", new JObject { ["difficulty"] = 5, ["route"] = new JObject { ["mode"] = "smart_score",
                ["target_score"] = 40000, ["score_screening"] = "smart" } }, 40000, 0),
            ("follow", new JObject { ["difficulty"] = 5, ["draft_score_follow_difficulty"] = true,
                ["route"] = new JObject { ["mode"] = "smart_score", ["target_score"] = 40000, ["score_action"] = "opening" } }, 50000, 2),
            ("stale_follow_marker", new JObject { ["draft_score_follow_difficulty"] = true,
                ["route"] = new JObject { ["mode"] = "smart_score", ["target_score"] = 45000, ["score_screening"] = "smart" } }, 45000, 0),
            ("missing", new JObject { ["route"] = new JObject { ["mode"] = "smart_score", ["score_screening"] = "smart" } }, 50000, 0),
            ("hint", new JObject { ["reroll"] = true, ["route"] = new JObject { ["mode"] = "smart_score",
                ["score_screening"] = "smart", ["score_action"] = "hint" } }, 50000, 0),
            ("disabled", new JObject { ["reroll"] = false, ["route"] = new JObject { ["mode"] = "smart_score",
                ["score_screening"] = "smart", ["score_action"] = "opening" } }, 50000, 0),
            ("compact", new JObject { ["difficulty"] = 2, ["reroll"] = true, ["route"] = new JObject {
                ["mode"] = "smart_score", ["score_max_rerolls"] = 20 } }, 30000, 20),
            ("compact_zero", new JObject { ["difficulty"] = 2, ["reroll"] = true, ["route"] = new JObject {
                ["mode"] = "smart_score", ["target_score"] = 0, ["score_max_rerolls"] = 20 } }, 30000, 0),
            ("no_compact_permission", new JObject { ["difficulty"] = 2, ["route"] = new JObject {
                ["mode"] = "smart_score", ["score_max_rerolls"] = 20 } }, 30000, 0),
            ("old_follow_zero", new JObject { ["difficulty"] = 1, ["draft_score_follow_difficulty"] = true,
                ["route"] = new JObject { ["mode"] = "smart_score", ["target_score"] = 0, ["score_action"] = "opening" } }, 12000, 0),
            ("manual_nonpreset", new JObject { ["difficulty"] = 3, ["route"] = new JObject {
                ["mode"] = "smart_score", ["target_score"] = 34123, ["score_action"] = "continuous", ["score_max_rerolls"] = 35 } }, 34123, 35) })
        {
            var id = "pcr-preserve-action-" + name;
            var oldConfig = new InstanceConfiguration(id);
            oldConfig.SetValueAndPersist(PcrLabyrinthSettings.Key, savedProfile.ToString(Newtonsoft.Json.Formatting.None));
            var old = owner(oldConfig).LabyrinthSettings;
            var snapshot = old.Snapshot();
            require(old.ScoreMaxRerolls == expectedRetries.ToString() && old.AutoScreening == (expectedRetries > 0)
                && (bool?)snapshot["reroll"] == (expectedRetries > 0)
                && (int?)snapshot["route"]?["target_score"] == expectedTarget
                && (string?)snapshot["route"]?["score_action"] == (expectedRetries > 0 ? "opening" : "hint"),
                "existing_profile_uses_one_target_without_granting_restarts_" + name);
            old.Save();
            require(JToken.DeepEquals(snapshot, owner(new InstanceConfiguration(id)).LabyrinthSettings.Snapshot()),
                "migrated_profile_roundtrip_" + name);
        }
        foreach (var level in new[] { 1,2,3,4 })
        foreach (var oldScore in new[] { 40000,45000,50000 })
        {
            var config = new InstanceConfiguration($"pcr-old-preset-{level}-{oldScore}");
            var saved = new JObject {
                ["difficulty"] = level, ["reroll"] = true, ["max_seconds"] = 1800, ["refresh_shop"] = false,
                ["route"] = new JObject { ["mode"] = "smart_score", ["target_score"] = oldScore,
                    ["score_max_rerolls"] = 1069, ["score_action"] = "opening", ["score_time_limit"] = 5400,
                    ["score_ticket_limit"] = 3 }
            };
            config.SetValueAndPersist(PcrLabyrinthSettings.Key, saved.ToString(Newtonsoft.Json.Formatting.None));
            var old = owner(config).LabyrinthSettings;
            var snapshot = old.Snapshot();
            var reference = new[] { 0, 12000, 30000, 35000, 42500 }[level];
            require(old.Difficulty == level.ToString() && old.TargetScore == "" && old.ShowScoreMigrationNotice
                && (int?)snapshot["route"]?["target_score"] == reference && old.ScoreMaxRerolls == "1069"
                && snapshot["max_seconds"] == null && snapshot["route"]?["score_time_limit"] == null
                && snapshot["route"]?["score_ticket_limit"] == null && (bool?)snapshot["refresh_shop"] == true,
                $"legacy_preset_uses_correct_reference_and_builtin_refresh_{level}_{oldScore}");
        }
        var panel = view.FindControl<Expander>("RouteSettings")!;
        var selector = view.FindControl<ComboBox>("RouteModeSelector")!;
        var notice = view.FindControl<StackPanel>("LegacyRouteNotice")!;
        var switchRoute = view.FindControl<Button>("SwitchToSmartButton")!;
        panel.IsExpanded = true;
        try
        {
            foreach (var mode in new[] { "value", "template", "score", "normal", "strict", "missing", "veto" })
            {
                var id = "pcr-settings-legacy-route-" + mode;
                var config = new InstanceConfiguration(id);
                bool oldSmart = mode is "normal" or "strict" or "missing" or "veto";
                var route = new JObject {
                    ["mode"] = oldSmart ? "smart_score" : mode, ["perfect_start"] = false,
                    ["allowance"] = 3, ["third_choice"] = "event",
                    ["area3_bosses"] = new JArray(312505), ["area5_bosses"] = new JArray(310103)
                };
                if (mode == "score" || oldSmart) route["min_ex_battles"] = 4;
                if (mode != "missing" && (mode == "score" || oldSmart)) route["target_score"] = 47555;
                if (oldSmart)
                {
                    if (mode != "missing") route["score_screening"] = mode == "strict" ? "strict" : "normal";
                    route["score_action"] = "opening";
                    route["score_estimate_filter"] = mode is "normal" or "missing";
                    route["score_min_probability"] = 21;
                    route["score_max_rerolls"] = 1;
                    route["score_ticket_limit"] = 2;
                    route["score_time_limit"] = 1801;
                }
                var saved = new JObject { ["version"] = 1, ["route"] = route, ["reroll"] = true,
                    ["draft_score_estimate_filter"] = mode == "veto" };
                config.SetValueAndPersist(PcrLabyrinthSettings.Key, saved.ToString(Newtonsoft.Json.Formatting.None));
                var original = File.ReadAllBytes(config.GetConfigFilePath());
                var vm = owner(config);
                var settings = vm.LabyrinthSettings;
                PcrLabyrinthSettings Reopen() => owner(new InstanceConfiguration(id)).LabyrinthSettings;
                view.DataContext = vm;
                Dispatcher.UIThread.RunJobs();
                view.UpdateLayout();
                require(notice.IsEffectivelyVisible != oldSmart && switchRoute.IsEffectivelyVisible != oldSmart
                    && (oldSmart ? selector.SelectedItem as string == "智能冲分" : selector.SelectedItem == null)
                    && original.SequenceEqual(File.ReadAllBytes(config.GetConfigFilePath())),
                    "legacy_route_load_is_read_only_" + mode);
                var before = settings.Snapshot();
                settings.Save();
                Dispatcher.UIThread.RunJobs();
                require(JToken.DeepEquals(before, Reopen().Snapshot()) && !settings.AdaptiveShop && !settings.AutoEquip,
                    "legacy_settings_roundtrip_without_new_defaults_" + mode);
                if (!oldSmart)
                {
                    require((string?)before["route"]?["mode"] == mode && (int?)before["route"]?["allowance"] == 3
                        && (bool?)before["route"]?["perfect_start"] == false && (bool?)before["reroll"] == true,
                        "legacy_route_preserves_old_conditions_" + mode);
                    continue;
                }
                var enabled = mode != "missing";
                require((string?)before["route"]?["score_screening"] == "smart"
                    && (string?)before["route"]?["score_action"] == (enabled ? "opening" : "hint")
                    && (int?)before["route"]?["score_max_rerolls"] == (enabled ? 1 : 0)
                    && (int?)before["route"]?["target_score"] == (enabled ? 47555 : 50000)
                    && before["route"]?["score_min_probability"] == null && before["route"]?["score_estimate_filter"] == null
                    && (int?)before["route"]?["min_ex_battles"] == 4 && before["route"]?["score_time_limit"] == null
                    && before["route"]?["score_ticket_limit"] == null && (bool?)before["reroll"] == enabled,
                    "one_smart_filter_retains_legacy_constraints_without_granting_restarts_" + mode);
            }
        }
        finally
        {
            view.DataContext = fresh;
            panel.IsExpanded = false;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
        }
    }

    private static void CheckGoalModeSettings(PcrLabyrinthView view, TaskQueueViewModel fresh,
        Func<InstanceConfiguration, TaskQueueViewModel> owner, Action<bool, string> require)
    {
        const string id = "pcr-settings-legacy-goal-mode";
        const string attempts = "attempts";
        const string clears = "clears";
        var input = view.FindControl<ItemsControl>("GoalsInput")!;

        JToken GoalRow(JObject settings, string collection, int guild) =>
            settings[collection]!.Single(row => (int?)row["guild_id"] == guild);
        string? Mode(JObject settings, string collection, int guild) =>
            (string?)GoalRow(settings, collection, guild)["mode"];
        JObject SavedSettings() => JObject.Parse(InstanceConfiguration.ReadValueFromFile(id, PcrLabyrinthSettings.Key));
        PcrCountInput CountInput(PcrLabyrinthGoal goal) => input.GetVisualDescendants().OfType<PcrCountInput>()
            .Single(control => ReferenceEquals(control.DataContext, goal));
        Button ConversionButton(PcrLabyrinthGoal goal) => input.GetVisualDescendants().OfType<Button>()
            .Single(button => ReferenceEquals(button.DataContext, goal) && button.Content is "改按通关次数");

        view.UpdateLayout();
        var freshGoal = fresh.LabyrinthSettings.Goals.Single(goal => goal.GuildId == 1);
        require(!freshGoal.UsesLegacyAttemptTarget && Mode(fresh.LabyrinthSettings.Snapshot(), "goals", 1) == clears
            && CountInput(freshGoal).IsEffectivelyVisible && !ConversionButton(freshGoal).IsEffectivelyVisible,
            "settings_new_goal_saves_clears_and_shows_only_count_input");

        var selected = new JArray(
            new JObject { ["guild_id"] = 1, ["clears"] = 2, ["mode"] = attempts },
            new JObject { ["guild_id"] = 2, ["clears"] = 4 });
        var drafts = (JArray)selected.DeepClone();
        drafts.Add(new JObject { ["guild_id"] = 3, ["clears"] = 3, ["mode"] = attempts, ["enabled"] = false });
        var config = new InstanceConfiguration(id);
        config.SetValueAndPersist(PcrLabyrinthSettings.Key,
            new JObject { ["version"] = 1, ["goals"] = selected, ["draft_goals"] = drafts }
                .ToString(Newtonsoft.Json.Formatting.None));
        var legacyVm = owner(config);
        var settings = legacyVm.LabyrinthSettings;
        var legacyGoal = settings.Goals.Single(goal => goal.GuildId == 1);
        var disabledGoal = settings.Goals.Single(goal => goal.GuildId == 3);
        require(legacyGoal.UsesLegacyAttemptTarget && legacyGoal.Clears == "2"
            && Mode(settings.Snapshot(), "goals", 1) == attempts && Mode(settings.Snapshot(), "goals", 2) == clears,
            "settings_open_legacy_modes_preserves_attempts_and_defaults_missing_mode_to_clears");

        settings.Difficulty = "3";
        var beforeConversion = SavedSettings();
        require((int?)beforeConversion["difficulty"] == 3 && Mode(beforeConversion, "goals", 1) == attempts
            && Mode(beforeConversion, "draft_goals", 1) == attempts && Mode(beforeConversion, "draft_goals", 3) == attempts,
            "settings_unrelated_autosave_preserves_legacy_modes");
        var oldAccount = settings.SelectedAccount!;
        settings.AddAccount();
        require(settings.SelectedAccount!.Id != oldAccount.Id && !legacyGoal.UsesLegacyAttemptTarget,
            "settings_new_account_does_not_inherit_legacy_attempts");
        settings.SelectedAccount = oldAccount;
        require(settings.SelectedAccount!.Id == oldAccount.Id && legacyGoal.UsesLegacyAttemptTarget && legacyGoal.Clears == "2",
            "settings_switch_back_to_legacy_account_preserves_attempts");
        disabledGoal.SwitchToClearTargetCommand.Execute(null);
        require(disabledGoal.UsesLegacyAttemptTarget && Mode(SavedSettings(), "draft_goals", 3) == attempts,
            "settings_disabled_legacy_goal_cannot_be_converted");

        try
        {
            view.DataContext = legacyVm;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            var button = ConversionButton(legacyGoal);
            require(button.IsEffectivelyVisible && button.IsEffectivelyEnabled && !CountInput(legacyGoal).IsEffectivelyVisible
                && input.GetVisualDescendants().OfType<TextBlock>().Any(label => ReferenceEquals(label.DataContext, legacyGoal)
                    && label.IsEffectivelyVisible && label.Text == "旧目标：尝试 2 局"),
                "settings_legacy_goal_displays_its_count_and_one_time_conversion");
            require(button.Command?.CanExecute(button.CommandParameter) == true, "settings_legacy_conversion_binds_command");
            button.Command!.Execute(button.CommandParameter);
            Dispatcher.UIThread.RunJobs();
            require(!legacyGoal.UsesLegacyAttemptTarget && legacyGoal.Clears == "2"
                && !button.IsEffectivelyVisible && CountInput(legacyGoal).IsEffectivelyVisible,
                "settings_explicit_conversion_keeps_count_and_reveals_clear_input");

            var afterConversion = SavedSettings();
            require(Mode(afterConversion, "goals", 1) == clears && Mode(afterConversion, "draft_goals", 1) == clears
                && JToken.DeepEquals(GoalRow(beforeConversion, "goals", 2), GoalRow(afterConversion, "goals", 2))
                && JToken.DeepEquals(GoalRow(beforeConversion, "draft_goals", 3), GoalRow(afterConversion, "draft_goals", 3)),
                "settings_conversion_persists_only_changed_goal_mode");
            var reopened = owner(new InstanceConfiguration(id)).LabyrinthSettings;
            require(Mode(reopened.Snapshot(), "goals", 1) == clears
                && reopened.Goals.Single(goal => goal.GuildId == 1).Clears == "2"
                && reopened.Goals.Single(goal => goal.GuildId == 3).UsesLegacyAttemptTarget,
                "settings_converted_mode_and_other_attempt_goal_reopen");
        }
        finally
        {
            view.DataContext = fresh;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
        }
    }
}
