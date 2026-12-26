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
        require(Array.IndexOf(nodes, Named("AccountSettings")) < Array.IndexOf(nodes, Named("GoalsInput")),
            "settings_account_entry_precedes_task_goals");
        require(((string?)Named("BasicSettings").Attribute("Text"))?.Contains("目标通关次数", StringComparison.Ordinal) == true
            && !Named("GoalsInput").Descendants().Any(node => node.Name.LocalName == "ComboBox"),
            "settings_goal_editor_offers_only_clear_count");
        require(Named("MaxAttemptsInput").Ancestors().Contains(Named("RerollSettings"))
            && Named("MaxMinutesInput").Ancestors().Contains(Named("RerollSettings")), "settings_reroll_limits_are_in_advanced_section");
        require((string?)Named("MaxAttemptsInput").Attribute("Maximum") == "5000"
            && nodes.Any(node => node.Name.LocalName == "TextBlock"
                && ((string?)node.Attribute("Text"))?.Contains("刷取次数上限为 5000 次", StringComparison.Ordinal) == true),
            "settings_reroll_attempt_cap_is_5000_with_hint");
        var rootMarkup = XDocument.Load(Path.Combine(sourceRoot, "gui", "MFAAvalonia", "MFAAvalonia",
            "Views", "Windows", "RootView.axaml"));
        require(rootMarkup.Descendants().Any(node => node.Name.LocalName == "TextBlock"
                && (string?)node.Attribute("Text") == "{Binding DevelopmentIdentitySuffix}"),
            "settings_window_title_shows_development_identity");
        require(nodes.Count(node => node.Name.LocalName == "PcrCountInput") == 8
            && nodes.Where(node => node.Name.LocalName == "PcrCountInput")
                .All(node => (string?)node.Attribute("ClipValueToMinMax") == "False"), "settings_numeric_inputs_preserve_invalid_drafts");
        require(new[] { "TargetScoreInput", "MinExBattlesInput", "AllowanceInput", "ScoreScreeningSelector",
                "ScoreMinProbabilityInput", "ScoreEstimateFilterToggle" }.All(name => nodes.All(node => (string?)node.Attribute("Name") != name))
            && !nodes.Any(node => (string?)node.Attribute("Content") == "固定模板要求完美开局"),
            "retired_route_and_probability_inputs_are_absent");
        require(Named("ScoreLimits").Ancestors().Contains(Named("SmartScoreOptions"))
            && Named("ScoreTicketLimitInput").Ancestors().Contains(Named("ScoreLimits"))
            && Named("Area3BossInput").Ancestors().Contains(Named("RouteAdvancedSettings"))
            && Named("Area5BossInput").Ancestors().Contains(Named("RouteAdvancedSettings")),
            "score_limits_and_boss_filters_are_separately_collapsible");
        foreach (var (name, low, high) in new[] {
            ("SmartTargetScoreInput", "1", "999999"),
            ("ScoreTicketLimitInput", "1", "10000"), ("ScoreTimeLimitInput", "60", "86400"),
            ("ScoreMaxRerollsInput", "0", "9999") })
            require(Named(name).Ancestors().Contains(Named("SmartScoreOptions"))
                && (string?)Named(name).Attribute("Minimum") == low && (string?)Named(name).Attribute("Maximum") == high,
                "smart_route_bounds_" + name);
        require((string?)Named("EventSettings").Attribute("Header") == "事件策略"
            && (string?)Named("RelicSettings").Attribute("Header") == "遗物与商店策略", "settings_event_strategy_is_independent_section");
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
        require(nodes.Any(node => node.Name.LocalName == "TextBlock" && (string?)node.Attribute("Text") == "遗物印记优先级"),
            "settings_relic_priority_title");

        const string id = "pcr-settings-ux";
        var config = new InstanceConfiguration(id);
        var vm = owner(config);
        var settings = vm.LabyrinthSettings;
        require(settings.AccountSummary.Contains("待填写") && !settings.Status.StartsWith("已自动保存"),
            "settings_empty_account_and_unsaved_initial_state_are_explicit");
        require(settings.IsSmartScoreRoute && settings.TargetScore == "0" && settings.ScoreScreening == "智能"
            && settings.ScorePreset == "跟随难度" && settings.RouteHint.Contains("难度 1 不限目标")
            && settings.ScoreAction == "开局自动筛图" && !settings.Reroll && (bool)settings.Snapshot()["reroll"]!
            && settings.ScoreActionHint.Contains("进图后不因分数退局") && settings.ScoreActionHint.Contains("动态改线")
            && settings.AdaptiveShop && settings.AutoEquip,
            "fresh_protocol_profile_screens_only_before_play");
        require(settings.MaxAttempts == "100" && (int)settings.Snapshot()["max_attempts"]! == 100,
            "settings_reroll_attempts_default_100");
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
        require(settings.EventChainPolicy == settings.EventChainPolicies[0], "settings_event_chain_policy_defaults_auto");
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
        require(battleEvent.Choices.Length == 3 && battleEvent.Selected == battleEvent.Choices[0],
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
            CheckOpeningBudget(view, vm, owner, require);
            var reroll = view.GetLogicalDescendants().OfType<CheckBox>()
                .Single(control => (control.Content as string)?.StartsWith("启用刷开局") == true);
            var selector = view.FindControl<ComboBox>("RouteModeSelector")!;
            require(!reroll.IsEffectivelyVisible && selector.SelectedItem as string == "智能冲分"
                && !view.FindControl<StackPanel>("LegacyRouteNotice")!.IsVisible,
                "new_settings_do_not_offer_legacy_screening");
            selector.SetCurrentValue(ComboBox.SelectedItemProperty, "稳定通关");
            Dispatcher.UIThread.RunJobs();
            require(reroll.IsChecked == false && !owner(new InstanceConfiguration(id)).LabyrinthSettings.Reroll,
                "stable_route_does_not_inherit_reroll_permission");
            reroll.SetCurrentValue(CheckBox.IsCheckedProperty, true);
            Dispatcher.UIThread.RunJobs();
            require(reroll.IsChecked == true && owner(new InstanceConfiguration(id)).LabyrinthSettings.Reroll,
                "settings_reroll_may_be_explicitly_enabled");
            reroll.SetCurrentValue(CheckBox.IsCheckedProperty, false);
            Dispatcher.UIThread.RunJobs();
            require(!settings.Reroll && !(bool)settings.Snapshot()["reroll"]!
                && !owner(new InstanceConfiguration(id)).LabyrinthSettings.Reroll,
                "settings_explicit_reroll_off_persists_and_reopens");
            reroll.SetCurrentValue(CheckBox.IsCheckedProperty, true);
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
            var chipTops = priority.GetVisualDescendants().OfType<Border>()
                .Where(chip => chip.Classes.Contains("MarkChip"))
                .Select(chip => Math.Round(chip.TranslatePoint(new Point(0, 0), priority)?.Y ?? double.NaN, 1))
                .Distinct().ToArray();
            require(chipTops.Length == 1 && !double.IsNaN(chipTops[0]), "settings_relic_priority_blocks_share_one_row");
            var priorityOutput = Path.Combine(fixtureRoot, "settings-ux");
            Directory.CreateDirectory(priorityOutput);
            var settingsScroll = view.FindControl<ScrollViewer>("SettingsScroll")!;
            if (priority.TranslatePoint(new Point(0, 0), (Visual)settingsScroll.Content!) is { } priorityTop)
                settingsScroll.Offset = new Vector(0, Math.Max(0, priorityTop.Y - 180));
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            require(settingsScroll.Offset.Y > 0, "settings_relic_priority_frame_scrolled");
            using (var pageFrame = new RenderTargetBitmap(new PixelSize(960, 900)))
            {
                pageFrame.Render(view);
                pageFrame.Save(Path.Combine(priorityOutput, "labyrinth-relic-priority.png"));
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
            var limits = view.FindControl<Expander>("ScoreLimits")!;
            var actions = view.FindControl<ComboBox>("ScoreActionSelector")!;
            require(settings.IsSmartScoreRoute && !customTarget.IsVisible && !autoRetry.IsEffectivelyEnabled
                && !view.FindControl<StackPanel>("LegacyRerollSettings")!.IsVisible
                && view.FindControl<CheckBox>("KeepOldRunToggle") is null
                && view.FindControl<TextBlock>("FreshStartHint") is { IsVisible: true, Text: { } warning } && warning.Contains("放弃旧局")
                && settings.MinExBattles == "0" && !limits.IsExpanded && (limits.Tag as string)?.Contains("90 分钟") == true
                && actions.Items.OfType<string>().SequenceEqual(new[] { "仅提示", "开局自动筛图", "开局与局内自动重刷" }),
                "smart_initial_hint_has_three_permissions_visible_limits_and_no_minimum");
            view.FindControl<ComboBox>("ScorePresetSelector")!.SetCurrentValue(ComboBox.SelectedItemProperty, "自定义");
            actions.SetCurrentValue(ComboBox.SelectedItemProperty, "开局与局内自动重刷");
            limits.IsExpanded = true;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            require(customTarget.IsEffectivelyVisible && autoRetry.IsEffectivelyEnabled
                && settings.ScoreScreeningHint.Contains("4,200") && settings.ScoreScreeningHint.Contains("所有路线")
                && !settings.LegacyScreening,
                "smart_custom_target_reveals_no_probability_settings");
            customTarget.SetCurrentValue(NumericUpDown.TextProperty, "45555");
            autoRetry.SetCurrentValue(NumericUpDown.TextProperty, "4");
            Dispatcher.UIThread.RunJobs();
            var restoredSmart = owner(new InstanceConfiguration(id)).LabyrinthSettings;
            require(restoredSmart.IsSmartScoreRoute && restoredSmart.TargetScore == "45555" && restoredSmart.ScorePreset == "自定义"
                && restoredSmart.ScoreScreening == "智能" && restoredSmart.ScoreMaxRerolls == "4"
                && restoredSmart.AutoScreening && !restoredSmart.StrictScreening
                && (limits.Tag as string)?.Contains("本次最多可筛掉 2 张图") == true
                && settings.ScoreActionHint.Contains("最终 Boss 前") && settings.ScoreActionHint.Contains("放弃已打进度"),
                "smart_active_controls_and_limits_are_persisted");
            var tickets = view.FindControl<PcrCountInput>("ScoreTicketLimitInput")!;
            tickets.SetCurrentValue(NumericUpDown.TextProperty, "1");
            Dispatcher.UIThread.RunJobs();
            require(settings.ScoreActionHint.Contains("无法重刷") && restoredSmart.ScoreTicketLimit == "3"
                && owner(new InstanceConfiguration(id)).LabyrinthSettings.ScoreTicketLimit == "1",
                "one_ticket_disables_reopening_even_when_the_reroll_budget_is_larger");
            tickets.SetCurrentValue(NumericUpDown.TextProperty, "3");
            var seconds = view.FindControl<PcrCountInput>("ScoreTimeLimitInput")!;
            window.Width = 390;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            var choices = view.FindControl<Grid>("ScoreChoices")!;
            var row = new[] { tickets, autoRetry, seconds }.Select(control => control.TranslatePoint(default, limits)?.Y).ToArray();
            require(choices.Bounds.Width is > 0 and < 390 && actions.Bounds.Width > 200
                && Grid.GetRow(choices.Children[1]) == 1 && row[0].HasValue && row.Distinct().Count() == 1,
                "narrow_window_stacks_the_long_action_and_aligns_the_three_limits");
            window.Width = 960;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            require(Grid.GetRow(choices.Children[1]) == 0 && Grid.GetColumn(choices.Children[1]) == 1,
                "wide_window_restores_the_two_score_columns");
            seconds.SetCurrentValue(NumericUpDown.TextProperty, "59");
            Dispatcher.UIThread.RunJobs();
            blur.Invoke(seconds, new object[] { new RoutedEventArgs(InputElement.LostFocusEvent) });
            view.FindControl<Expander>("RouteSettings")!.IsExpanded = false;
            limits.IsExpanded = false;
            view.RevealValidationField(settings.Status);
            Dispatcher.UIThread.RunJobs();
            require(seconds.Text == "59" && settings.Status.Contains("总时长") && limits.IsExpanded && view.FindControl<Expander>("RouteSettings")!.IsExpanded
                && owner(new InstanceConfiguration(id)).LabyrinthSettings.ScoreTimeLimit == "5400",
                "smart_limit_invalid_draft_is_preserved_and_revealed_without_saving");
            seconds.SetCurrentValue(NumericUpDown.TextProperty, "5400");
            selector.SetCurrentValue(ComboBox.SelectedItemProperty, "快速通关");
            Dispatcher.UIThread.RunJobs();
            require(settings.MinExBattles == "0" && !settings.IsSmartScoreRoute && !settings.Reroll
                && view.FindControl<CheckBox>("KeepOldRunToggle") is null && view.FindControl<TextBlock>("FreshStartHint")!.IsVisible
                && view.FindControl<StackPanel>("LegacyRerollSettings")!.IsVisible,
                "leaving_continuous_smart_mode_does_not_grant_classic_restarts");
            settings.Difficulty = "2"; settings.RouteMode = "价值路线 v2";
            view.FindControl<Expander>("RouteSettings")!.IsExpanded = false;
            Dispatcher.UIThread.RunJobs();
            var saved = File.ReadAllBytes(path);
            view.RevealValidationField("本次未能开始：请填写游戏玩家 ID（个人简介，非B站 UID），必须为正整数。");
            Dispatcher.UIThread.RunJobs();
            require(view.FindControl<Expander>("AccountSettings")!.IsExpanded
                && view.FindControl<TextBox>("ExpectedPlayerIdInput")!.PasswordChar == '*', "settings_error_reveals_account_without_unmasking");
            view.FindControl<Expander>("AccountSettings")!.IsExpanded = false;
            view.RevealValidationField("本次未能开始：刷取分钟请输入 1–30 的整数。");
            Dispatcher.UIThread.RunJobs();
            require(view.FindControl<Expander>("RerollSettings")!.IsExpanded
                && File.ReadAllBytes(path).SequenceEqual(saved), "settings_error_navigation_does_not_revalidate_or_save");
            view.FindControl<Expander>("RerollSettings")!.IsExpanded = false;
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

    private static void CheckOpeningBudget(PcrLabyrinthView view, TaskQueueViewModel previous,
        Func<InstanceConfiguration, TaskQueueViewModel> owner, Action<bool, string> require)
    {
        const string id = "pcr-opening-budget";
        var config = new InstanceConfiguration(id);
        var vm = owner(config);
        var settings = vm.LabyrinthSettings;
        var limits = view.FindControl<Expander>("ScoreLimits")!;
        var routes = view.FindControl<Expander>("RouteSettings")!;
        bool Shows(int n) => (limits.Tag as string)?.Contains($"本次最多可筛掉 {n} 张图") == true
            && settings.ScoreBudgetHint.Contains($"本次最多可筛掉 {n} 张图");
        bool NoEstimate() => !(limits.Tag as string ?? "").Contains("最多可筛掉") && !settings.ScoreBudgetHint.Contains("最多可筛掉");
        try
        {
            view.DataContext = vm;
            routes.IsExpanded = limits.IsExpanded = true;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
            var preset = view.FindControl<ComboBox>("ScorePresetSelector")!;
            var difficulty = view.FindControl<PcrCountInput>("DifficultyInput")!;
            require((string?)preset.SelectedItem == "跟随难度" && NoEstimate() && settings.TargetScore == "0",
                "low_difficulty_default_does_not_screen_based_on_score");
            difficulty.SetCurrentValue(NumericUpDown.TextProperty, "5");
            Dispatcher.UIThread.RunJobs();
            require(settings.TargetScore == "40000" && settings.RouteHint.Contains("难度 5 目标为 40,000 分")
                && settings.ScorePreset == "跟随难度" && !settings.Snapshot().ContainsKey("draft_score_follow_difficulty"),
                "high_difficulty_default_uses_daily_score_without_gui_metadata");
            require(Shows(2) && settings.ScoreAction == "开局自动筛图" && settings.ScoreBudgetHint.Contains("首图")
                && settings.ScoreBudgetHint.Contains("战败") && settings.ScoreBudgetHint.Contains("90 分钟"),
                "opening_budget_defaults_count_first_map_and_explain_shared_constraints");
            var retries = view.FindControl<PcrCountInput>("ScoreMaxRerollsInput")!;
            var tickets = view.FindControl<PcrCountInput>("ScoreTicketLimitInput")!;
            retries.SetCurrentValue(NumericUpDown.TextProperty, "5");
            Dispatcher.UIThread.RunJobs();
            var restored = owner(new InstanceConfiguration(id)).LabyrinthSettings;
            require(Shows(2) && settings.ScoreBudgetHint.Contains("开图上限至少设为 6 张")
                && restored.ScoreMaxRerolls == "5" && restored.ScoreTicketLimit == "3" && restored.AutoScreening,
                "manual_reroll_cap_never_lifts_ticket_limit");
            var before = File.ReadAllBytes(config.GetConfigFilePath());
            _ = settings.Overview;
            limits.IsExpanded = false;
            Dispatcher.UIThread.RunJobs();
            require(Shows(2) && before.SequenceEqual(File.ReadAllBytes(config.GetConfigFilePath())),
                "viewing_the_budget_has_no_persistence_side_effects");
            limits.IsExpanded = true;
            settings.Goals[1].Enabled = true;
            Dispatcher.UIThread.RunJobs();
            require(Shows(1), "enabled_guild_reduces_the_shared_budget");
            settings.Goals[1].Clears = "2";
            Dispatcher.UIThread.RunJobs();
            require(Shows(0), "goal_count_reserves_every_completion");
            settings.Goals[1].Clears = "3";
            Dispatcher.UIThread.RunJobs();
            require(Shows(0) && settings.ScoreBudgetHint.Contains("不足以完成全部目标"), "shortage_is_not_an_extra_reroll");
            settings.Goals[1].Clears = "";
            Dispatcher.UIThread.RunJobs();
            require(NoEstimate(), "invalid_goal_draft_hides_screening_count");
            settings.Goals[1].Enabled = false;
            settings.Goals[0].Enabled = false;
            Dispatcher.UIThread.RunJobs();
            require(NoEstimate(), "no_guild_means_no_opening_estimate");
            settings.Goals[0].Enabled = true;
            settings.Goals[1].Clears = "1";
            tickets.SetCurrentValue(NumericUpDown.TextProperty, "6");
            Dispatcher.UIThread.RunJobs();
            require(Shows(5) && !settings.ScoreBudgetHint.Contains("至少设为"), "increasing_ticket_limit_allows_five_retries");
            settings.ScoreMaxRerolls = "100";
            Dispatcher.UIThread.RunJobs();
            require(Shows(5) && settings.ScoreBudgetHint.Contains("设为 101 张"), "old_maximum_counts_first_map_too");
            settings.ScoreMaxRerolls = "9999";
            tickets.SetCurrentValue(NumericUpDown.TextProperty, "10000");
            Dispatcher.UIThread.RunJobs();
            require(Shows(9999) && settings.ScoreBudgetHint.Contains("通行证"), "large_screening_budget_includes_first_map");
            settings.Goals[1].Enabled = true;
            Dispatcher.UIThread.RunJobs();
            require(Shows(9998) && settings.ScoreBudgetHint.Contains("超过 10000 张")
                && !settings.ScoreBudgetHint.Contains("设为 10001 张"), "do_not_suggest_out_of_range_ticket_limits");
            settings.Goals[1].Enabled = false;
            settings.ScoreMaxRerolls = "10000";
            Dispatcher.UIThread.RunJobs();
            require(NoEstimate(), "invalid_retry_draft_hides_screening_count");
            settings.ScoreMaxRerolls = "5";
            settings.ScoreTicketLimit = "0";
            Dispatcher.UIThread.RunJobs();
            require(NoEstimate(), "invalid_ticket_draft_hides_screening_count");
            settings.ScoreTicketLimit = "6";
            settings.ScoreAction = "仅提示";
            Dispatcher.UIThread.RunJobs();
            require(NoEstimate() && !owner(new InstanceConfiguration(id)).LabyrinthSettings.AutoScreening,
                "hint_only_never_promises_screening");
            settings.ScoreAction = "开局与局内自动重刷";
            settings.ScorePreset = "不限目标";
            Dispatcher.UIThread.RunJobs();
            require(NoEstimate() && !settings.ScoreActionHint.Contains("最终 Boss"), "unlimited_target_does_not_suggest_score_retirement");
            foreach (var (label, target) in new[] { ("日常 40,000 分", "40000"), ("进阶 45,000 分", "45000"),
                ("极限 50,000 分", "50000"), ("自定义", "47777"), ("不限目标", "0") })
            {
                preset.SetCurrentValue(ComboBox.SelectedItemProperty, "跟随难度");
                Dispatcher.UIThread.RunJobs();
                preset.SetCurrentValue(ComboBox.SelectedItemProperty, label);
                Dispatcher.UIThread.RunJobs();
                if (label == "自定义") settings.TargetScore = target;
                settings.Difficulty = "1";
                settings.Difficulty = "5";
                Dispatcher.UIThread.RunJobs();
                var explicitPlan = owner(new InstanceConfiguration(id)).LabyrinthSettings;
                require(explicitPlan.ScorePreset == label && explicitPlan.TargetScore == target
                    && !JObject.Parse(InstanceConfiguration.ReadValueFromFile(id, PcrLabyrinthSettings.Key))
                        .ContainsKey("draft_score_follow_difficulty"), "explicit_preset_stops_following_" + label);
            }
            preset.SetCurrentValue(ComboBox.SelectedItemProperty, "跟随难度");
            Dispatcher.UIThread.RunJobs();
            settings.Difficulty = "3";
            Dispatcher.UIThread.RunJobs();
            require(NoEstimate() && settings.TargetScore == "0" && settings.RouteHint.Contains("难度 3 不限目标")
                && owner(new InstanceConfiguration(id)).LabyrinthSettings.ScorePreset == "跟随难度",
                "returning_to_follow_restores_auto_target");
            settings.ScorePreset = "日常 40,000 分";
            settings.ScoreScreening = "普通";
            Dispatcher.UIThread.RunJobs();
            require(NoEstimate(), "legacy_rules_do_not_claim_smart_goal_reservations");
        }
        finally
        {
            routes.IsExpanded = limits.IsExpanded = false;
            view.DataContext = previous;
            Dispatcher.UIThread.RunJobs();
            view.UpdateLayout();
        }
    }

    private static void CheckRouteCompatibility(PcrLabyrinthView view, TaskQueueViewModel fresh,
        Func<InstanceConfiguration, TaskQueueViewModel> owner, Action<bool, string> require)
    {
        foreach (var (name, savedProfile) in new[] {
            ("empty", new JObject()),
            ("saved_unlimited", new JObject { ["route"] = new JObject { ["mode"] = "smart_score",
                ["target_score"] = 0, ["score_screening"] = "smart" } }),
            ("saved_daily", new JObject { ["difficulty"] = 5, ["route"] = new JObject { ["mode"] = "smart_score",
                ["target_score"] = 40000, ["score_screening"] = "smart" } }),
            ("stale_follow_marker", new JObject { ["draft_score_follow_difficulty"] = true,
                ["route"] = new JObject { ["mode"] = "smart_score", ["target_score"] = 45000, ["score_screening"] = "smart" } }),
            ("missing", new JObject { ["route"] = new JObject { ["mode"] = "smart_score", ["score_screening"] = "smart" } }),
            ("hint", new JObject { ["reroll"] = true, ["route"] = new JObject { ["mode"] = "smart_score",
                ["score_screening"] = "smart", ["score_action"] = "hint" } }),
            ("disabled", new JObject { ["reroll"] = false, ["route"] = new JObject { ["mode"] = "smart_score",
                ["score_screening"] = "smart", ["score_action"] = "opening" } }) })
        {
            var oldConfig = new InstanceConfiguration("pcr-preserve-action-" + name);
            oldConfig.SetValueAndPersist(PcrLabyrinthSettings.Key, savedProfile.ToString(Newtonsoft.Json.Formatting.None));
            var old = owner(oldConfig).LabyrinthSettings;
            var oldTarget = old.TargetScore;
            old.Difficulty = old.Difficulty == "5" ? "1" : "5";
            require(old.ScoreAction == "仅提示" && !old.AutoScreening && (bool?)old.Snapshot()["reroll"] == false
                && old.ScorePreset != "跟随难度" && old.TargetScore == oldTarget,
                "existing_profile_does_not_inherit_opening_permission_" + name);
        }
        var panel = view.FindControl<Expander>("RouteSettings")!;
        var selector = view.FindControl<ComboBox>("RouteModeSelector")!;
        var notice = view.FindControl<StackPanel>("LegacyRouteNotice")!;
        var upgrade = view.FindControl<Button>("UpgradeScreeningButton")!;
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
                require(notice.IsEffectivelyVisible && upgrade.IsEffectivelyVisible == oldSmart
                    && switchRoute.IsEffectivelyVisible != oldSmart && settings.LegacyScreening == oldSmart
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
                require((string?)before["route"]?["score_screening"] == (mode == "strict" ? "strict" : "normal")
                    && (string?)before["route"]?["score_action"] == "opening"
                    && (int?)before["route"]?["score_min_probability"] == 21
                    && (int?)before["route"]?["target_score"] == (mode == "missing" ? 0 : 47555)
                    && (bool?)before["route"]?["score_estimate_filter"] == (mode == "normal"),
                    "legacy_screening_retains_only_effective_authorizations_" + mode);
                typeof(Button).GetMethod("OnClick", BindingFlags.Instance | BindingFlags.NonPublic)!.Invoke(upgrade, null);
                Dispatcher.UIThread.RunJobs();
                var updated = Reopen();
                var now = updated.Snapshot();
                require(!notice.IsVisible && !updated.LegacyScreening && updated.ScoreAction == "仅提示"
                    && updated.TargetScore == settings.TargetScore && updated.MinExBattles == "4"
                    && updated.ScoreMaxRerolls == "1" && updated.ScoreTicketLimit == "2" && updated.ScoreTimeLimit == "1801"
                    && (string?)now["route"]?["score_screening"] == "smart"
                    && (bool?)now["route"]?["score_estimate_filter"] == false
                    && (int?)now["route"]?["score_min_probability"] == 5 && (bool?)now["reroll"] == false
                    && !updated.Reroll && !updated.AutoEquip && !updated.AdaptiveShop,
                    "explicit_upgrade_keeps_targets_and_budgets_without_authorizing_restarts_" + mode);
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
