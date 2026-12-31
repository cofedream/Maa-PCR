using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Automation.Peers;
using Avalonia.Automation.Provider;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.LogicalTree;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Styling;
using Avalonia.Threading;
using Avalonia.VisualTree;
using MFAAvalonia.Configuration;
using MFAAvalonia.Extensions.MaaFW;
using MFAAvalonia.Helper;
using MFAAvalonia.Pcr;
using MFAAvalonia.ViewModels.Pages;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

if (args.Length!=2 || args.Any(arg=>!Path.IsPathFullyQualified(arg)) || !OperatingSystem.IsWindows()) return 2;
try {
    AppBuilder.Configure<Application>().UsePlatformDetect().SetupWithoutStarting();
    Application.Current!.RequestedThemeVariant=ThemeVariant.Light;
    var theme = new SukiUI.SukiTheme { ThemeColor = SukiUI.Enums.SukiColor.Blue };
    Application.Current.Styles.Add(theme);
    var root=Path.Combine(args[0],"accounts-"+Guid.NewGuid().ToString("N")); Directory.CreateDirectory(root);
    const BindingFlags fields=BindingFlags.Instance|BindingFlags.Static|BindingFlags.NonPublic;
    typeof(AppPaths).GetField("_configDirectory",fields)!.SetValue(null,Path.Combine(root,"config"));
    typeof(AppPaths).GetField("_initialized",fields)!.SetValue(null,true);
    PcrLabyrinthCharacterCatalog.UseRepositoryRoot(args[1]);
    PcrLabyrinthBossCatalog.UseRepositoryRoot(args[1]);
    PcrLabyrinthEventCatalog.UseRepositoryRoot(args[1]);
    PcrAlphaOwner.Install(root);
    var count=0;
    void Require(bool condition,string name) { if (!condition) throw new InvalidOperationException(name); count++; }
    TaskQueueViewModel Owner(InstanceConfiguration config) {
        var processor=(MaaProcessor)RuntimeHelpers.GetUninitializedObject(typeof(MaaProcessor));
        typeof(MaaProcessor).GetField("<InstanceId>k__BackingField",fields)!.SetValue(processor,Path.GetFileNameWithoutExtension(config.GetConfigFilePath()));
        typeof(MaaProcessor).GetField("<InstanceConfiguration>k__BackingField",fields)!.SetValue(processor,config);
        var vm=(TaskQueueViewModel)RuntimeHelpers.GetUninitializedObject(typeof(TaskQueueViewModel));
        typeof(TaskQueueViewModel).GetField("_processorField",fields)!.SetValue(vm,processor); return vm;
    }
    string Encrypt(string player,string login,string password) {
        var bytes=Encoding.UTF8.GetBytes(new JObject { ["version"]=1,["expected_player_id"]=player,["username"]=login,["password"]=password }.ToString(Formatting.None));
        try { return Convert.ToBase64String(ProtectedData.Protect(bytes,null,DataProtectionScope.CurrentUser)); }
        finally { CryptographicOperations.ZeroMemory(bytes); }
    }
    const string profile="pcr-labyrinth-accounts", bookKey="PcrLabyrinthAccountsV1";
    const string playerA="98765432111111111",loginA="fixture-private-A",passwordA="fixture-secret-A";
    var config=new InstanceConfiguration(profile);
    var legacy=new JObject { ["version"]=1,["goals"]=new JArray(new JObject { ["guild_id"]=1,["clears"]=3 }),
        ["difficulty"]=4,["max_seconds"]=61,["strategy"]=new JObject {
            ["personal_scores"]=new JObject { ["1001"]=87.5,["9999"]=61.25 },
            ["opening_rosters"]=new JObject { ["1"]=new JArray(new JArray("1075"),new JArray("1059"),new JArray("1064")) } } };
    config.SetValueAndPersist("unrelated-fixture-marker","retain-me");
    config.SetValueAndPersist(PcrLabyrinthSettings.Key,legacy.ToString(Formatting.None));
    config.SetValueAndPersist(PcrLabyrinthSettings.CredentialsKey,Encrypt(playerA,loginA,passwordA));
    var file=config.GetConfigFilePath(); var beforeLoad=File.ReadAllBytes(file);
    PcrLabyrinthSettings Reload() => new(Owner(new InstanceConfiguration(profile)));
    var settings=new PcrLabyrinthSettings(Owner(config));
    Require(File.ReadAllBytes(file).SequenceEqual(beforeLoad),"loading_legacy_profile_does_not_modify_file");
    Require(settings.NeedsLoginChoice && settings.Username=="", "ambiguous_account_defers_credentials");
    settings.ConfirmProtocolCommand.Execute(null);
    Require(settings.Accounts.Count==1 && settings.Server=="cn-bilibili" && settings.ExpectedPlayerId==playerA
        && settings.Username==loginA && settings.Password==passwordA,"legacy_account_and_dpapi_values_loaded");
    Require(settings.Difficulty=="4" && !settings.Snapshot().ContainsKey("max_seconds")
        && settings.Goals[0].Clears=="3", "legacy_strategy_and_goal_survive_removal_of_elapsed_limit");
    Require(settings.UseBattleModel && settings.Snapshot()["strategy"]?["use_battle_model"]==null
        && settings.Overview.Team.Contains("模型优先") && settings.BattleModelHint.Contains("仅供参考"),
        "legacy_d4_model_is_preferred_without_rewriting_the_default_or_claiming_a_win_rate");
    Require(settings.RefreshMinBalance=="0" && (int?)settings.Snapshot()["strategy"]?["refresh_min_balance"]==0,
        "legacy_shop_refresh_has_no_coin_reserve");
    const string credentialsOnlyId="pcr-credentials-without-plan";
    var credentialsOnly=new InstanceConfiguration(credentialsOnlyId);
    credentialsOnly.SetValueAndPersist(PcrLabyrinthSettings.CredentialsKey,Encrypt(playerA,loginA,passwordA));
    var previousAccount=new PcrLabyrinthSettings(Owner(credentialsOnly));
    Require(previousAccount.IsSmartScoreRoute && previousAccount.ScoreMaxRerolls=="0"
        && (bool?)previousAccount.Snapshot()["reroll"]==false,
        "existing_credential_only_account_does_not_grant_opening_screening");
    PcrLabyrinthSettings ReadRoster() => new(Owner(new InstanceConfiguration("pcr-roster-edit")));
    var rosterSettings=ReadRoster();
    var edits=0;
    rosterSettings.PropertyChanged+=(_,e)=>{ if (e.PropertyName==nameof(PcrLabyrinthSettings.Overview)) edits++; };
    var secondGuild=rosterSettings.Goals[1];
    secondGuild.Enabled=true;
    secondGuild.Clears="4";
    secondGuild.UsesLegacyAttemptTarget=true;
    Require(edits==3 && ReadRoster().Goals[1] is { Enabled:true, Clears:"4", UsesLegacyAttemptTarget:true },
        "each_goal_field_autosaves_once");
    secondGuild.SwitchToClearTargetCommand.Execute(null);
    Require(edits==4 && !ReadRoster().Goals[1].UsesLegacyAttemptTarget, "switch_to_clear_target_autosaves_once");
    var firstGuild=rosterSettings.Goals[0];
    var picks=firstGuild.Pool.Take(4).ToArray();
    edits=0;
    foreach (var pick in picks.Take(3)) pick.ToggleCommand!.Execute(null);
    Require(edits==3 && ReadRoster().Goals[0].Slots.Select(s=>s.Candidates.Single().Id).SequenceEqual(picks.Take(3).Select(c=>c.Id)),
        "roster_add_refreshes_once_per_pick_and_saves_complete_slots");
    picks[3].ToggleCommand!.Execute(null);
    Require(firstGuild.HasRosterHint && edits==3,"full_roster_hint_does_not_autosave");
    foreach (var pick in picks.Take(3)) pick.ToggleCommand!.Execute(null);
    Require(edits==6 && !firstGuild.HasRosterHint && !ReadRoster().Goals[0].HasCustomRoster,
        "roster_remove_refreshes_once_per_pick_and_persists_empty_plan");
    const string justCreatedId="pcr-new-account-opening-roundtrip";
    var justCreated=new PcrLabyrinthSettings(Owner(new InstanceConfiguration(justCreatedId)));
    justCreated.Username=loginA;
    var credentialsSaved=new PcrLabyrinthSettings(Owner(new InstanceConfiguration(justCreatedId)));
    Require(credentialsSaved.ScoreMaxRerolls=="9999" && credentialsSaved.AutoScreening && credentialsSaved.Username==loginA
        && credentialsSaved.TargetScore=="50000",
        "new_account_credentials_only_save_persists_the_opening_policy");
    credentialsSaved.Password=passwordA;
    credentialsSaved.ExpectedPlayerId=playerA;
    foreach (var difficulty in new[] { 1, 4, 2, 5, 3 }) {
        credentialsSaved.Difficulty=difficulty.ToString();
        var resumed=new PcrLabyrinthSettings(Owner(new InstanceConfiguration(justCreatedId)));
        var request=resumed.BuildStartRequest(Path.Combine(root,"synthetic-adb.exe"),"127.0.0.1:5555",false,true);
        var reference = new[] { 0,12000,30000,35000,42500,50000 }[difficulty];
        Require(resumed.TargetScore==(difficulty==5 ? "50000" : "")
            && (int?)request["settings"]?["route"]?["target_score"]==reference
            && (string?)request["settings"]?["route"]?["score_action"]==(difficulty==5 ? "continuous" : "opening")
            && (int?)request["settings"]?["route"]?["settlement_min_score"]==(difficulty==5 ? 50000 : 0)
            && !request.Descendants().OfType<JProperty>().Any(property=>property.Name.StartsWith("draft_")),
            "reference_target_survives_difficulty_change_and_reload_"+difficulty);
        Require(!resumed.NeedsLoginChoice && resumed.UseBattleModel && resumed.Overview.Team.Contains("模型优先")
            && resumed.BattleModelHint.Contains("仅供参考")==(difficulty<5)
            && (int?)request["settings"]?["difficulty"]==difficulty
            && request["settings"]?["strategy"]?["use_battle_model"]==null,
            "model_default_applies_at_the_requested_difficulty_"+difficulty);
    }
    credentialsSaved.ScoreMaxRerolls="0";
    credentialsSaved.DeleteAccountCommand.Execute(null);
    credentialsSaved.DeleteAccountCommand.Execute(null);
    var replacement=new PcrLabyrinthSettings(Owner(new InstanceConfiguration(justCreatedId)));
    Require(replacement.ScoreMaxRerolls=="9999" && replacement.AutoScreening && replacement.Username=="",
        "replacing_the_last_deleted_account_creates_a_fresh_opening_plan");
    var oldSnapshot=settings.Snapshot();
    Require((string?)oldSnapshot["route"]?["mode"]=="value" && oldSnapshot["route"]?["target_score"]==null
        && oldSnapshot["route"]?["min_ex_battles"]==null && oldSnapshot["strategy"]?["shop_planning"]==null,
        "legacy_batch_does_not_gain_unrequested_route_or_shop_fields");
    Require(settings.GetPersonalScores()["9999"]!.Value<decimal>()==61.25m && settings.Goals[0].HasCustomRoster,
        "legacy_unknown_decimal_ratings_and_roster_preserved");
    settings.AccountName="测试主账号";
    Require(config.GetValue(bookKey,"").Length>0 && Reload().AccountName=="测试主账号","account_rename_migrates_and_persists_library");
    settings.ResponseIntervalMs=500; settings.AutoDatabaseUpdate=false;
    settings.RefreshMinBalance="500";
    Require((int?)Reload().Snapshot()["strategy"]?["refresh_min_balance"]==500,"shop_refresh_reserve_persists_to_run_settings");
    settings.RefreshMinBalance="-1";
    Require(settings.Status.Contains("商店刷新后最低余额") && Reload().RefreshMinBalance=="500",
        "invalid_shop_refresh_reserve_keeps_last_valid_value");
    settings.RefreshMinBalance="500";
    settings.ShopRefreshLimit="2";
    settings.Area3ShopMinRelicRarity="3";
    Require((int?)Reload().Snapshot()["strategy"]?["shop_refresh_limit"]==2
        && (int?)Reload().Snapshot()["strategy"]?["area3_shop_min_relic_rarity"]==3,
        "shop_visit_limit_and_area3_rarity_persist");
    settings.SpecialEquipmentMode="自动装备"; settings.SpecialEquipmentEx=false;
    Require((int?)Reload().Snapshot()["strategy"]?["response_interval_ms"]==500
        && (bool?)Reload().Snapshot()["strategy"]?["auto_database_update"]==false,"response_and_database_options_persist");
    Require(Reload().Snapshot()["strategy"]?["special_equipment_battles"]?.Values<string>().SequenceEqual(new[]{"NORMAL","BOSS"})==true,
        "special_equipment_mode_and_scope_persist");
    settings.SpecialEquipmentNormal=false; settings.SpecialEquipmentBoss=false;
    Require(settings.Status.Contains("至少选择一种") && Reload().SpecialEquipmentBoss,
        "auto_equip_requires_a_battle_and_keeps_last_valid_scope");
    settings.SpecialEquipmentNormal=true; settings.SpecialEquipmentBoss=true;
    settings.RouteMode="冲分"; settings.AdaptiveShop=true;
    Require(settings.Snapshot()["route"]?["target_score"]==null && settings.Snapshot()["route"]?["min_ex_battles"]==null,
        "score_mode_zero_thresholds_are_optional");
    settings.TargetScore="52000"; settings.MinExBattles="6";
    var planned=Reload().BuildStartRequest(Path.Combine(root,"synthetic-adb.exe"),"127.0.0.1:5555",false,true);
    Require((string?)planned["settings"]?["route"]?["mode"]=="score"
        && (int?)planned["settings"]?["route"]?["target_score"]==52000
        && (int?)planned["settings"]?["route"]?["min_ex_battles"]==6
        && (string?)planned["settings"]?["strategy"]?["shop_planning"]=="adaptive"
        && planned["settings"]?["max_seconds"]==null && planned["credentials"]!=null,
        "score_and_shop_reach_protocol_without_a_deadline");
    settings.TargetScore="1000000";
    Require(settings.Status.Contains("目标分数") && Reload().TargetScore=="52000","invalid_score_does_not_replace_saved_target");
    settings.TargetScore="52000"; settings.MinExBattles="30";
    Require(settings.Status.Contains("最低 EX 场次") && Reload().MinExBattles=="6","impossible_ex_minimum_is_rejected");
    settings.MinExBattles="29"; settings.Difficulty="1";
    Require(settings.Status.Contains("最低 EX 场次") && settings.Status.Contains("0–16") && Reload().Difficulty=="4",
        "changing_to_short_map_rechecks_ex_limit_without_clamping");
    settings.MinExBattles="16"; settings.Difficulty="4"; settings.MinExBattles="6";
    var classicScore=settings.Snapshot();
    settings.RouteMode="智能冲分";
    var smartDefault=Reload().BuildStartRequest(Path.Combine(root,"synthetic-adb.exe"),"127.0.0.1:5555",false,true);
    var smartRoute=smartDefault["settings"]!["route"]!;
    Require((string?)smartRoute["mode"]=="smart_score" && (int?)smartRoute["target_score"]==42500
        && smartRoute["min_ex_battles"]==null && (string?)smartRoute["score_action"]=="hint"
        && (string?)smartRoute["score_screening"]=="smart" && smartRoute["score_min_probability"]==null
        && smartRoute["score_estimate_filter"]==null && (int?)smartRoute["score_max_rerolls"]==0
        && smartRoute["score_time_limit"]==null && smartRoute["score_ticket_limit"]==null
        && (bool?)smartDefault["settings"]?["reroll"]==false && (bool?)smartDefault["keep_old_run"]==false
        && smartDefault["settings"]?["draft_legacy_route"]==null && smartDefault["settings"]?["max_seconds"]==null
        && smartDefault["settings"]?["max_attempts"]==null,
        "switching_to_smart_score_does_not_grant_restarts_or_add_hidden_limits");
    foreach (var value in new[] { 1,40000,46234,50000,999999 }) {
        settings.TargetScore=value.ToString();
        Require((int?)Reload().Snapshot()["route"]?["target_score"]==value,"entered_score_roundtrip_"+value);
    }
    settings.ScoreMaxRerolls="9999";
    Require((bool?)Reload().Snapshot()["reroll"]==true
        && (string?)Reload().Snapshot()["route"]?["score_action"]=="opening"
        && (int?)Reload().Snapshot()["route"]?["score_max_rerolls"]==9999,
        "smart_opening_authorizes_screening_up_to_entered_limit");
    settings.TargetScore="46234"; settings.MinExBattles="4";
    settings.ScoreMaxRerolls="0";
    var disabled=Reload().Snapshot();
    Require((int?)disabled["route"]?["target_score"]==46234 && (int?)disabled["route"]?["min_ex_battles"]==4
        && (string?)disabled["route"]?["score_action"]=="hint" && (string?)disabled["route"]?["score_screening"]=="smart"
        && (int?)disabled["route"]?["score_max_rerolls"]==0 && (bool?)disabled["reroll"]==false,
        "zero_attempts_disables_screening_and_keeps_target_and_route_constraints");
    foreach (var (action,legacyReroll) in new[] { ("opening",true), ("continuous",false) }) {
        var vetoProfile="pcr-labyrinth-veto-"+action;
        var imported=(JObject)disabled.DeepClone();
        imported["reroll"]=false;
        imported["route"]!["score_action"]=action;
        imported["route"]!["score_max_rerolls"]=2;
        imported["route"]!["score_ticket_limit"]=3;
        imported["draft_legacy_route"]=new JObject { ["reroll"]=legacyReroll,["target_score"]="52000",["min_ex_battles"]="6" };
        new InstanceConfiguration(vetoProfile).SetValueAndPersist(PcrLabyrinthSettings.Key,imported.ToString(Formatting.None));
        PcrLabyrinthSettings ReadVeto() => new(Owner(new InstanceConfiguration(vetoProfile)));
        var denied=ReadVeto();
        Require(denied.ScoreMaxRerolls=="0" && !denied.AutoScreening && (bool?)denied.Snapshot()["reroll"]==false,
            "explicit_reroll_veto_wins_over_smart_action_"+action);
        denied.Save();
        var saved=ReadVeto();
        var snapshot=saved.Snapshot();
        Require((string?)snapshot["route"]?["score_action"]=="hint" && (bool?)snapshot["reroll"]==false
            && new InstanceConfiguration(vetoProfile).GetValue(bookKey,"").Length>0,
            "saving_vetoed_smart_settings_cannot_enable_reroll_"+action);
        saved.RouteMode="冲分";
        var previous=ReadVeto().Snapshot();
        Require((bool?)previous["reroll"]==legacyReroll && (int?)previous["route"]?["target_score"]==52000
            && (int?)previous["route"]?["min_ex_battles"]==6, "veto_does_not_change_legacy_draft_"+action);
    }
    foreach (var (property,bad) in new[] {
        (nameof(settings.TargetScore),"0"), (nameof(settings.TargetScore),"1000000"),
        (nameof(settings.ScoreMaxRerolls),"-1"), (nameof(settings.ScoreMaxRerolls),"10000") }) {
        var input=typeof(PcrLabyrinthSettings).GetProperty(property)!;
        var valid=input.GetValue(settings);
        input.SetValue(settings,bad);
        Require(settings.Status.StartsWith("保存失败") && JToken.DeepEquals(disabled,Reload().Snapshot()),
            "invalid_smart_draft_preserves_previous_save_"+property+bad);
        input.SetValue(settings,valid);
    }
    settings=Reload();
    settings.RouteMode="冲分";
    Require(JToken.DeepEquals(classicScore,settings.Snapshot()),
        "classic_score_and_reroll_restored_across_smart_reload_without_wire_fields");
    var ownerType=typeof(PcrLabyrinthSettings).Assembly.GetType("MFAAvalonia.Pcr.PcrLabyrinthOwner")!;
    string? StatusMessage(string method,string code)=>(string?)ownerType.GetMethod(method,fields)!.Invoke(null,[code]);
    Require(StatusMessage("SettingsStatusFor","gateway_active_run")!.Contains("已保留")
        && StatusMessage("StatusFor","gateway_retry_exhausted")!.Contains("网关错误"),
        "gateway_failure_explains_kept_progress_or_retry_exhaustion");
    foreach (var (code,detail) in new[] { ("score_opening_below_floor","低于开打门槛"), ("score_opening_unverified","无法确认") }) {
        var message=StatusMessage("SettingsStatusFor",code)!;
        Require(message.Contains(detail) && message.Contains("保留本图并停止")
            && StatusMessage("SmartStopHint",code)==message && StatusMessage("StatusFor",code)!.Contains(message),
            "smart_opening_stop_preserves_the_current_map_"+code);
    }
    Require(new[] { "score_time_limit", "score_ticket_limit", "score_reroll_limit", "score_budget_unknown",
            "score_retire_unknown", "score_retire_unverified", "score_old_run_protected" }
        .All(code=>StatusMessage("SettingsStatusFor",code) is { Length: >0 } message && !message.Contains("本次未确认完成")),
        "smart_terminal_codes_have_actionable_player_messages");
    Require(new[] { "kept_existing_run", "kept_run_unknown", "opening_not_matching", "failed_max_retry" }
        .All(code=>StatusMessage("SmartStopHint",code) is { Length: >0 } message
            && !message.Contains("关闭") && !message.Contains("REROLL")),
        "smart_stop_messages_do_not_suggest_hidden_classic_controls");
    Require(new[] { "score_filter_ticket_limit", "score_filter_reroll_limit", "score_filter_goals_reserved", "score_filter_kept" }
        .All(code=>StatusMessage("SettingsStatusFor",code) is string message
            && message.Contains("放弃") && message.Contains("Boss") && message.Contains("重试")
            && StatusMessage("StatusFor",code)!.Contains(message))
        && StatusMessage("SettingsStatusFor","score_ticket_limit")!.Contains("不代表通行证")
        && StatusMessage("SmartStopHint","kept_run_unknown")!.Contains("未确认"),
        "filtered_map_retry_distinct_from_unsafe_resume_and_game_balance");
    foreach (var (code, detail) in new[] {
        ("game_session_unknown","账号、模拟器"), ("battle_model_context_changed","关卡和队伍"),
        ("model_selection_stopped","出战角色和队伍顺序"), ("model_inventory_busy","其他任务"),
        ("model_inventory_input_unknown","不要重复点击或滑动"), ("model_inventory_panel_unknown","标签页和弹窗"),
        ("model_inventory_return_unknown","地图区域和遗物数量")
    }) {
        var status=StatusMessage("SettingsStatusFor",code);
        var log=StatusMessage("StatusFor",code);
        Require(status!=null && status.Contains("已停止") && status.Contains("保留现场") && status.Contains(detail)
            && !status.Contains("重试") && !status.Contains("再次开始") && !status.Contains("重新开始")
            && StatusMessage("SmartStopHint",code)==null && log!=null && log.StartsWith(status,StringComparison.Ordinal)
            && log.Contains(code), "battle_stop_preserves_the_scene_and_diagnostic_code_"+code);
    }
    var primary=settings.SelectedAccount!;
    foreach (var (label, mode) in new[] { ("稳定通关","stable"), ("快速通关","fast"), ("固定模板路线","template") }) {
        settings.RouteMode=label;
        var other=Reload().Snapshot()["route"];
        Require((string?)other?["mode"]==mode && other?["target_score"]==null && other?["min_ex_battles"]==null,
            "inactive_score_controls_do_not_filter_"+mode);
    }
    settings.RouteMode="冲分";
    settings.UseBattleModel=false;
    settings.AddAccountCommand.Execute(null);
    var fresh=settings.Snapshot();
    Require(settings.UseBattleModel && fresh["strategy"]?["use_battle_model"]==null,
        "fresh_account_model_preference_does_not_inherit_other_account_opt_out");
    Require(settings.AdaptiveShop && settings.AutoEquip && settings.IsSmartScoreRoute
        && settings.TargetScore=="50000" && settings.MinExBattles=="0"
        && !settings.NeedsLoginChoice && settings.AutoScreening && (bool?)fresh["reroll"]==true
        && (string?)fresh["route"]?["score_screening"]=="smart" && (string?)fresh["route"]?["score_action"]=="continuous"
        && (int?)fresh["route"]?["score_max_restarts"]==2 && (int?)fresh["route"]?["settlement_min_score"]==50000
        && fresh["route"]?["area3_bosses"] is JArray { Count: 0 } && fresh["route"]?["area5_bosses"] is JArray { Count: 0 }
        && (string?)fresh["route"]?["third_choice"]=="either" && (string?)fresh["strategy"]?["shop_planning"]=="adaptive"
        && fresh["strategy"]?["special_equipment_battles"]?.Values<string>().SequenceEqual(new[]{"NORMAL","EX","BOSS"})==true,
        "new_account_starts_with_smart_score_and_no_hard_opening_filters");
    Require(JToken.DeepEquals(fresh,Reload().Snapshot()) && Reload().TargetScore=="50000" && settings.ScoreMaxRerolls=="9999"
        && fresh["route"]?["score_ticket_limit"]==null && fresh["route"]?["score_time_limit"]==null,
        "adding_an_account_persists_both_limits_even_before_the_first_edit");
    Require(settings.RefreshMinBalance=="0","new_account_has_default_shop_refresh_reserve");
    Require(settings.ShopRefreshLimit=="0" && settings.Area3ShopMinRelicRarity=="0",
        "new_account_has_no_additional_shop_restrictions");
    Require(settings.Accounts.Count==2 && settings.SelectedAccount!=primary && settings.Username=="" && settings.Password==""
        && settings.ExpectedPlayerId=="" && !settings.ShowCredentials,"adding_account_starts_empty_and_masked");
    Require(settings.Difficulty=="5" && settings.Goals[0].Clears=="1" && settings.GetPersonalScores().Count==0
        && !settings.Goals.Any(goal=>goal.HasCustomRoster) && settings.ResponseIntervalMs==300 && settings.AutoDatabaseUpdate,
        "new_account_does_not_inherit_settings_or_personal_ratings");
    const string channelPlayer="98765432222222222";
    settings.AccountName="渠道测试账号"; settings.Server="cn-tencent";
    settings.ExpectedPlayerId=channelPlayer;
    settings.Difficulty="2"; settings.Goals[0].Clears="8";
    var secondary=settings.SelectedAccount!;
    var reloadedChannel=Reload();
    Require(reloadedChannel.Server=="cn-tencent" && reloadedChannel.SelectedAccount!.Id==secondary.Id
        && reloadedChannel.UseDeviceToken && reloadedChannel.Username=="" && reloadedChannel.Password==""
        && reloadedChannel.ExpectedPlayerId==channelPlayer,
        "selected_channel_account_roundtrip");
    Require(settings.UseDeviceToken && !settings.UsePasswordLogin
        && settings.SelectedLoginMode?.Id==PcrAccountChannelCatalog.DeviceToken
        && settings.LoginHint.Contains("微信或 QQ"),
        "channel_account_uses_device_token_not_channel_password");
    var raw=File.ReadAllText(file);
    Require(new[]{playerA,loginA,passwordA,channelPlayer}.All(secret=>!raw.Contains(secret)),
        "no_plaintext_player_uid_login_or_password_on_disk");
    Require(new InstanceConfiguration(profile).GetValue("unrelated-fixture-marker","")=="retain-me","unrelated_instance_values_retained");
    settings.SelectedAccount=primary;
    Require(settings.IsScoreRoute && settings.TargetScore=="52000" && settings.MinExBattles=="6"
        && settings.AdaptiveShop && settings.AutoEquip && !settings.SpecialEquipmentEx,
        "account_switch_restores_route_shop_and_equipment_scope_together");
    Require(!settings.UseBattleModel && (bool?)settings.Snapshot()["strategy"]?["use_battle_model"]==false,
        "account_switch_restores_model_opt_out");
    settings.UseBattleModel=true;
    Require(settings.RefreshMinBalance=="500","switching_back_restores_shop_refresh_reserve");
    Require(settings.Username==loginA && settings.Password==passwordA && settings.ExpectedPlayerId==playerA
        && settings.Difficulty=="4" && settings.Goals[0].Clears=="3" && settings.ResponseIntervalMs==500,
        "account_switch_restores_credentials_and_independent_settings");
    Require(settings.GetPersonalScores()["1001"]!.Value<decimal>()==87.5m && settings.Goals[0].HasCustomRoster
        && !settings.ShowCredentials,"switch_back_retains_personal_data_and_hides_credentials");
    var isolatedScores=settings.GetPersonalScores(); isolatedScores["1001"]=4;
    Require(settings.GetPersonalScores()["1001"]!.Value<decimal>()==87.5m,"ratings_get_returns_independent_draft");
    isolatedScores["1001"]=75; settings.ApplyPersonalScores(isolatedScores);
    Require(Reload().GetPersonalScores()["1001"]!.Value<int>()==75 && Reload().GetPersonalScores()["9999"]!.Value<decimal>()==61.25m,
        "ratings_apply_updates_current_account_and_retains_unedited_unknown_decimal");
    var rejectedRatingDraft=settings.GetPersonalScores(); rejectedRatingDraft["1001"]=11;
    bool ratingSaveFailed=false;
    using (var ratingLock=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read)) {
        try { settings.ApplyPersonalScores(rejectedRatingDraft); } catch (InvalidOperationException) { ratingSaveFailed=true; }
    }
    Require(ratingSaveFailed && settings.GetPersonalScores()["1001"]!.Value<int>()==75,"failed_rating_save_rolls_back_active_scores");
    settings.Difficulty="5";
    Require(Reload().GetPersonalScores()["1001"]!.Value<int>()==75,"other_setting_save_does_not_commit_cancelled_rating_draft");
    settings.Difficulty="4";
    settings.Difficulty="unfinished-draft";
    settings.SelectedAccount=secondary;
    Require(settings.SelectedAccount==primary && settings.Difficulty=="unfinished-draft" && settings.Status.StartsWith("保存失败"),
        "switch_blocked_if_task_draft_invalid");
    settings.Difficulty="4";
    settings.SelectedAccount=secondary;
    settings.Server="cn-bilibili";
    Require(settings.Username=="" && settings.Password=="" && settings.ExpectedPlayerId==""
        && Reload().Password=="" && Reload().Server=="cn-bilibili","changing_server_clears_old_server_credentials");
    settings.Server="cn-tencent"; settings.ExpectedPlayerId=channelPlayer;
    var beforeDelete=File.ReadAllBytes(file);
    settings.DeleteAccountCommand.Execute(null);
    Require(settings.DeleteAccountPending && settings.Accounts.Count==2 && File.ReadAllBytes(file).SequenceEqual(beforeDelete),
        "delete_first_click_only_requests_confirmation");
    settings.DeleteAccountCommand.Execute(null);
    Require(settings.Accounts.Count==1 && settings.SelectedAccount==primary && Reload().Username==loginA,
        "delete_confirm_removes_only_selected_account");
    var sameFile=File.ReadAllBytes(file); settings.IsPaused=true; settings.PausePending=true;
    Require(settings.PauseLabel=="正在等待暂停…" && File.ReadAllBytes(file).SequenceEqual(sameFile),"pause_status_is_runtime_only");
    settings.PausePending=false; Require(settings.PauseLabel=="继续","paused_label_offers_resume"); settings.IsPaused=false;
    var stale=Reload(); settings.AccountName="并发更新后的账号";
    var currentBytes=File.ReadAllBytes(file);
    stale.Difficulty="3";
    Require(stale.Status.Contains("其他窗口") && File.ReadAllBytes(file).SequenceEqual(currentBytes),
        "stale_account_writer_cannot_overwrite_current_library");
    settings.Username="fixture-locked-previous";
    var previousBytes=File.ReadAllBytes(file);
    using (var locked=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read)) {
        settings.Password="fixture-locked-new";
        Require(settings.CredentialsStatus.Contains("保存失败") && File.ReadAllBytes(file).SequenceEqual(previousBytes),
            "failed_atomic_credential_save_keeps_previous_file");
    }
    settings.Save(); Require(Reload().Password=="fixture-locked-new","pending_credential_save_retries_after_lock_released");
    var outside=new InstanceConfiguration(profile); var book=JObject.Parse(outside.GetValue(bookKey,""));
    var selected=(string)book["selected_id"]!;
    book["accounts"]!.Single(item=>(string?)item["id"]==selected)["server"]="cn-unrecognized-fixture";
    outside.SetValueAndPersist(bookKey,book.ToString(Formatting.None));
    var unknown=Reload();
    Require(unknown.Server=="cn-unrecognized-fixture" && unknown.SelectedServer is null,"unknown_saved_server_never_defaults_to_bilibili");
    bool rejected=false; try { unknown.Snapshot(); } catch (InvalidOperationException) { rejected=true; }
    Require(rejected,"unknown_saved_server_cannot_start");
    var unsupportedBefore=File.ReadAllBytes(file); unknown.Save();
    Require(unknown.Status.StartsWith("保存失败") && File.ReadAllBytes(file).SequenceEqual(unsupportedBefore),"unknown_saved_server_preserved_until_explicit_correction");
    unknown.Server="cn-bilibili";
    Require(unknown.Password=="" && Reload().Server=="cn-bilibili","correcting_unknown_server_requires_new_credentials");
    var unsupportedConfig=new InstanceConfiguration("pcr-labyrinth-accounts-future");
    unsupportedConfig.SetValueAndPersist(bookKey,new JObject { ["version"]=2,["private-future-field"]="retain-fixture" }.ToString(Formatting.None));
    var futureBefore=File.ReadAllBytes(unsupportedConfig.GetConfigFilePath());
    var future=new PcrLabyrinthSettings(Owner(unsupportedConfig)); future.Save();
    Require(future.Status.StartsWith("保存失败") && File.ReadAllBytes(unsupportedConfig.GetConfigFilePath()).SequenceEqual(futureBefore),
        "unsupported_account_library_cannot_be_overwritten_with_defaults");
    // Old channel accounts stored account/password credentials. Loading under the
    // device-only policy must migrate the mode without destroying that history.
    const string legacyLogin="legacy-channel-login", legacyPass="legacy-channel-secret";
    const string legacyChannelProfile="pcr-labyrinth-legacy-channel-account";
    var legacyChannelId=Guid.NewGuid().ToString("N");
    var legacyChannelConfig=new InstanceConfiguration(legacyChannelProfile);
    var legacyChannelSettings=(JObject)legacy.DeepClone();
    var legacyEncrypted=Encrypt(channelPlayer,legacyLogin,legacyPass);
    legacyChannelConfig.SetValueAndPersist(bookKey,new JObject { ["version"]=1,["selected_id"]=legacyChannelId,
        ["accounts"]=new JArray(new JObject { ["id"]=legacyChannelId,["name"]="历史渠道账号",["server"]="cn-vivo",
            ["settings"]=legacyChannelSettings,["credentials"]=legacyEncrypted }) }.ToString(Formatting.None));
    legacyChannelConfig.SetValueAndPersist(PcrLabyrinthSettings.Key,legacyChannelSettings.ToString(Formatting.None));
    legacyChannelConfig.SetValueAndPersist(PcrLabyrinthSettings.CredentialsKey,legacyEncrypted);
    var legacyBefore=File.ReadAllBytes(legacyChannelConfig.GetConfigFilePath());
    var legacyLoaded=new PcrLabyrinthSettings(Owner(legacyChannelConfig));
    Require(File.ReadAllBytes(legacyChannelConfig.GetConfigFilePath()).SequenceEqual(legacyBefore)
        && legacyLoaded.NeedsLoginChoice && legacyLoaded.Username=="","legacy_channel_waits_for_confirmation");
    legacyLoaded.ConfirmProtocolCommand.Execute(null);
    Require(legacyLoaded.Server=="cn-vivo" && legacyLoaded.UseDeviceToken && !legacyLoaded.UsePasswordLogin
        && !legacyLoaded.DeviceTokenReaderAvailable && legacyLoaded.Username==legacyLogin && legacyLoaded.Password==legacyPass,
        "legacy_channel_account_migrates_to_device_mode_without_losing_credentials");
    legacyLoaded.Save();
    Require(legacyChannelConfig.GetValue(PcrLabyrinthSettings.CredentialsKey,"")==legacyEncrypted,
        "legacy_channel_credentials_ciphertext_retained_after_save");
    var legacyReload=new PcrLabyrinthSettings(Owner(new InstanceConfiguration(legacyChannelProfile)));
    Require(legacyReload.UseDeviceToken && legacyReload.ExpectedPlayerId==channelPlayer
        && legacyReload.Username==legacyLogin && legacyReload.Password==legacyPass,
        "legacy_channel_credentials_survive_restart_in_device_mode");

    const string candidate="PCR_LABYRINTH_SCREEN_CANDIDATE";
    var oldCandidate=Environment.GetEnvironmentVariable(candidate);
    try {
        Environment.SetEnvironmentVariable(candidate,"1");
        const string fallbackProfile="labyrinth-v2-fallback";
        var fallbackConfig=new InstanceConfiguration(fallbackProfile);
        fallbackConfig.SetValueAndPersist(PcrLabyrinthSettings.CredentialsKey,Encrypt(playerA,loginA,passwordA));
        var fallback=new PcrLabyrinthSettings(Owner(fallbackConfig));
        JObject Start() => fallback.BuildStartRequest(Path.Combine(root,"synthetic-adb.exe"),"127.0.0.1:5555",false,true);
        var opaque=fallbackConfig.GetValue(PcrLabyrinthSettings.CredentialsKey,"");
        foreach (var difficulty in new[] { "1", "2", "3", "4", "5" }) {
            fallback.Difficulty=difficulty;
            Require(fallback.NeedsLoginChoice && fallback.Username=="" && fallback.Password=="",
                "model_preference_does_not_opt_in_to_protocol_"+difficulty);
            try { Start(); Require(false,"blocked_before_explicit_choice"); }
            catch (InvalidOperationException e) { Require(e.Message.Contains("登录方式"), "migration_hint"); }
        }
        fallback.SpecialEquipmentMode="自动装备";
        fallback.SelectedRoute="稳定通关";
        Require(fallback.NeedsLoginChoice && new InstanceConfiguration(fallbackProfile)
            .GetValue(PcrLabyrinthSettings.CredentialsKey,"")==opaque,"no_implicit_credential_replacement");
        fallback.ConfirmProtocolCommand.Execute(null);
        foreach (var route in new[] {"稳定通关","快速通关","智能冲分"}) {
            fallback.SelectedRoute=route;
            var start=Start();
            Require(!fallback.NeedsLoginChoice && (string?)start["access_mode"]=="protocol"
                && (string?)start["credentials"]?["username"]==loginA && (bool?)start["keep_old_run"]==false
                && !fallback.ShowCredentials, "one_protocol_owner_for_"+route);
        }
    } finally { Environment.SetEnvironmentVariable(candidate,oldCandidate); }
    Directory.CreateDirectory(Path.Combine(root,"assets","labyrinth","model","r3_v3_a128_b128_dist4_s45"));
    var guiOwner=Owner(new InstanceConfiguration(profile)); var view=new PcrLabyrinthView { DataContext=guiOwner,Background=Brushes.White };
    var window=new Window { Content=view,Width=1080,Height=1100,ShowActivated=false,ShowInTaskbar=false,Position=new PixelPoint(-12000,-12000) };
    try {
        window.Show(); Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        var accountPanel=view.GetLogicalDescendants().OfType<Expander>().Single(control=>control.Name=="AccountSettings");
        accountPanel.IsExpanded=true; Dispatcher.UIThread.RunJobs(); System.Threading.Thread.Sleep(350); Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        var accountSelector=view.GetLogicalDescendants().OfType<ComboBox>().Single(control=>control.Name=="AccountSelector");
        Require(accountSelector.Items.Count==1 && accountSelector.SelectedItem==guiOwner.LabyrinthSettings.SelectedAccount,
            "real_account_selector_is_bound");
        // 账号 A 给 1 号公会选过三人后切到使用默认阵容的账号 B：B 没有 opening_rosters 条目，
        // 也必须刷新方案标签与默认名单，不能停在 A 的「已自定义」。
        var guiSettings=guiOwner.LabyrinthSettings;
        void SaveView(string name) {
            Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
            using var frame=new RenderTargetBitmap(new PixelSize(1080,1100));
            frame.Render(view); frame.Save(Path.Combine(root,name+".png"));
        }
        void SaveSummary(string server,string playerId,int index,string outcome,int? score,int guildId,Action<JObject>? customize=null) {
            var area=Path.Combine(root,".runtime","labyrinth-work");
            var key=Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes("laby-stats-v1:"+playerId)));
            var partition=server=="cn-bilibili" ? area : Path.Combine(area,"servers",server);
            var folder=Directory.CreateDirectory(Path.Combine(partition,"ledger","statistics",key));
            var record=new JObject {
                ["version"]=1,["guild_id"]=guildId,["difficulty"]=5,["mode"]="score",
                ["ended_at"]=$"2026-12-24T01:00:{index:D2}.133456Z",["duration_ms"]=930000,
                ["target_score"]=52000,["outcome"]=outcome,["settled_score"]=score,["estimated_score"]=51000,
                ["battles"]=15,["ex_wins"]=6,["retries"]=1,["route"]=new JArray(),["events"]=new JArray() };
            if (index==5) record["route_estimates"]=new JObject { ["stable"]=42000,["fast"]=38000,["score"]=51000 };
            if (index==4) record["route_estimates"]=new JObject { ["stable"]=0,["fast"]=35000,["score"]=48000 };
            if (index==3) record["route_estimates"]=new JObject { ["stable"]=false,["fast"]=33000,["score"]="45000" };
            if (index==5) record["events"]=new JArray {
                new JObject { ["kind"]="equipment",["result"]="confirmed" },
                new JObject { ["kind"]="equipment",["result"]="unchanged" },
                new JObject { ["kind"]="equipment",["result"]="skipped" },
                new JObject { ["kind"]="shop",["action"]="buy",["price"]=850 },
                new JObject { ["kind"]="input",["operation"]="purchase",["price"]=850 },
                new JObject { ["kind"]="purchase",["price"]=850 },
                new JObject { ["kind"]="refresh",["price"]=300 },
                new JObject { ["kind"]="reward",["price"]=500 }
            };
            if (index==4) {
                record["events_truncated"]=true;
                record["events"]=new JArray {
                    new JObject { ["kind"]="purchase",["price"]="100" },
                    new JObject { ["kind"]="refresh",["price"]=0 },
                    new JObject { ["kind"]="purchase",["price"]=-5 }
                };
            }
            if (index==3) record["events"]=new JArray {
                new JObject { ["kind"]="equipment",["result"]="unverified" },
                new JObject { ["kind"]="shop",["action"]="refresh",["price"]=999 },
                new JObject { ["kind"]="input",["operation"]="special_equipment_equip_confirm" }, true, 123
            };
            customize?.Invoke(record);
            var name=$"20261224T0100{index:D2}133456Z-{Guid.NewGuid():N}.json";
            File.WriteAllText(Path.Combine(folder.FullName,name),record.ToString(Formatting.None));
        }
        void SaveGoal(string outcome, int? score, int played, int? ticket=null) {
            var key=Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes("laby-stats-v1:"+playerA)));
            var dir=Directory.CreateDirectory(Path.Combine(root,".runtime","labyrinth-work","ledger","statistics",key,"goals"));
            var id=Guid.NewGuid().ToString("N");
            var r=new JObject {
                ["goal_id"]=id, ["version"]=1, ["guild_id"]=1, ["difficulty"]=5, ["goal_count"]=1, ["played"]=played,
                ["target"]=50000, ["max_restarts"]=2, ["max_rerolls"]=100, ["four_upgrades"]=true,
                ["rerolls"]=2, ["restarts"]=Math.Max(0,played-1), ["settled_score"]=score, ["outcome"]=outcome,
                ["duration_ms"]=600000, ["screening_ms"]=2000, ["handoff_ms"]=41000, ["net_tickets"]=ticket
            };
            File.WriteAllText(Path.Combine(dir.FullName,id+".json"),r.ToString(Formatting.None));
        }
        SaveGoal("cleared",50000,1,1);
        SaveGoal("cleared",53200,2,1);
        SaveGoal("cleared",49800,1,1);
        SaveGoal("cleared",null,1,1);
        SaveGoal("stopped",null,0);
        SaveGoal("score_restart_limit",null,3);
        SaveSummary("cn-bilibili",playerA,5,"cleared",53200,1);
        SaveSummary("cn-bilibili",playerA,4,"cleared",null,2);
        SaveSummary("cn-bilibili",playerA,3,"failed",null,3);
        SaveSummary("cn-bilibili",playerA,2,"unknown",null,4);
        SaveSummary("cn-bilibili",playerA,1,"unknown",99999,5);
        SaveSummary("cn-bilibili","12345",8,"cleared",65000,5);
        SaveSummary("cn-tencent",playerA,7,"cleared",44800,6);
        var statistics=guiSettings.Statistics;
        var history=view.FindControl<ToggleButton>("StatisticsToggle")!;
        void ReadHistory() {
            history.SetCurrentValue(ToggleButton.IsCheckedProperty,true);
            var deadline=Environment.TickCount64+10000;
            do { Dispatcher.UIThread.RunJobs(); System.Threading.Thread.Sleep(10); }
            while(statistics.Reading && Environment.TickCount64<deadline);
            Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
            Require(statistics.Expanded && !statistics.Reading,"history_finishes_bounded_read");
        }
        guiSettings.ExpectedPlayerId=playerA;
        var beforeHistory=File.ReadAllBytes(file);
        ReadHistory();
        Require(statistics.GoalSummary.Contains("五万结算达标 2/3") && statistics.GoalSummary.Contains("预算内完成 2/6")
            && statistics.GoalDetails.Contains("首打五万 1/6") && statistics.GoalDetails.Contains("含缺分结算 2/4")
            && statistics.GoalDetails.Contains("每小时 2 局五万") && statistics.GoalDetails.Contains("已核净耗 4 张")
            && statistics.GoalDetails.Contains("预算耗尽 1") && statistics.GoalDetails.Contains("手动停止 1"),
            "goal_denominators_must_include_unused_budget_stops_and_missing_scores");
        var detail=view.FindControl<Expander>("ScoreGoalSummary")!;
        detail.IsExpanded=true; Dispatcher.UIThread.RunJobs(); System.Threading.Thread.Sleep(400); Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        Require(view.FindControl<TextBlock>("ScoreGoalDetails")!.Text==statistics.GoalDetails && detail.IsEffectivelyVisible,
            "score_goal_statistics_expands");
        SaveView("score-goal-history");
        detail.IsExpanded=false; Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        Require(statistics.Rows.Count==4 && statistics.Rows[0].Title.Contains("美食殿堂")
            && statistics.Rows[0].Result.Contains(53200.ToString("N0"))
            && statistics.Rows[1].Result.Contains("未读到分数") && statistics.Rows[2].Result=="战败"
            && statistics.Rows[3].Result=="结果未确认" && statistics.Summary.Contains("1 局有结算分")
            && statistics.Summary.Contains("跳过 1 条") && File.ReadAllBytes(file).SequenceEqual(beforeHistory),
            "only_this_account_and_server_are_shown_and_unread_scores_are_not_zero");
        Require(view.FindControl<ItemsControl>("StatisticsRows")!.Items.Count==4
            && view.FindControl<TextBlock>("StatisticsSummary")!.Text==statistics.Summary,
            "history_summary_and_rows_are_bound");
        Require(statistics.Rows[0].Comparison.Contains("稳定通关") && statistics.Rows[0].Comparison.Contains("冲分")
            && statistics.Rows[1].HasComparison && !statistics.Rows[1].Comparison.Contains("稳定通关")
            && !statistics.Rows[2].HasComparison && !statistics.Rows[3].HasComparison,
            "same_map_estimates_require_two_positive_values_and_never_invent_missing_scores");
        Require(statistics.Rows[0].Activity=="穿戴确认返回 1 次 · 装备无变化 1 次 · 跳过穿戴 1 次 · 购买 1 次 · 刷新 1 次 · 已知花费 "
                +1150.ToString("N0")+" 金币" && statistics.Rows[1].Activity=="仅部分记录 · 购买 2 次 · 刷新 1 次 · 仅 1 次有价格，花费 0 金币"
            && !statistics.Rows[2].HasActivity && !statistics.Rows[3].HasActivity,
            "equipment_and_spending_use_only_confirmed_facts_and_mark_truncation");
        Require(view.FindControl<ItemsControl>("StatisticsRows")!.GetVisualDescendants().OfType<TextBlock>()
            .Any(row=>row.IsEffectivelyVisible && row.Text==statistics.Rows[0].Activity),"activity_summary_visible");
        SaveView("statistics-view");
        statistics.RefreshCommand.Execute(null);
        guiSettings.ExpectedPlayerId="12345";
        Require(!statistics.Expanded && statistics.Rows.Count==0 && statistics.Summary=="" && !statistics.HasGoals,
            "account_change_clears_previous_summary_during_refresh");
        ReadHistory();
        Require(!statistics.HasGoals && statistics.Rows.Count==1 && statistics.Rows[0].Result.Contains(65000.ToString("N0")),
            "pending_previous_read_cannot_overwrite_new_account");
        SaveSummary("cn-bilibili","23456",9,"cleared",47000,5, record => {
            record["difficulty"]=4;
            record["events"]=new JArray {
                new JObject { ["kind"]="formation",["selection"]="model",["decision_ms"]=530 },
                new JObject { ["kind"]="formation",["selection"]="model",["decision_ms"]=120000 },
                new JObject { ["kind"]="formation",["selection"]="rules",["fallback"]="enemy" },
                new JObject { ["kind"]="formation",["selection"]="rules",["fallback"]="enemy" },
                new JObject { ["kind"]="formation",["selection"]="rules",["fallback"]="inventory" },
                new JObject { ["kind"]="formation" },
                new JObject { ["kind"]="battle",["selection"]="model" },
                new JObject { ["kind"]="formation",["selection"]="unknown" }
            };
        });
        SaveSummary("cn-bilibili","23456",8,"failed",null,3,record => {
            record["difficulty"]=1;
            record["events"]=new JArray {
                new JObject { ["kind"]="formation",["selection"]="model",["decision_ms"]=500 },
                new JObject { ["kind"]="formation",["selection"]="model",["decision_ms"]="600" },
                new JObject { ["kind"]="formation",["selection"]="rules",["fallback"]="untrusted-string" }
            };
        });
        SaveSummary("cn-bilibili","23456",7,"failed",null,2,record => {
            record["difficulty"]=2;
            record["events"]=new JArray { new JObject { ["kind"]="formation",["selection"]="rules",["fallback"]="disabled" } };
        });
        SaveSummary("cn-bilibili","23456",6,"cleared",42000,1,record => {
            record["difficulty"]=3;
            record["events"]=new JArray { new JObject { ["kind"]="formation",["selection"]="rules",["fallback"]="effective" } };
        });
        guiSettings.ExpectedPlayerId="23456";
        ReadHistory();
        Require(statistics.Rows.Count==4 && statistics.Rows[0].Title.Contains("难度 4")
            && statistics.Rows[1].Title.Contains("难度 1") && statistics.Rows[2].Title.Contains("难度 2")
            && statistics.Rows[3].Title.Contains("难度 3"),"model_history_preserves_lower_difficulties");
        Require(statistics.Rows.Count==4
            && statistics.Rows[0].Activity==$"模型选队 2 次（共 {120530:N0} 毫秒） · 规则选队 3 次（敌人信息未核实 2 次、阵容或资源未核实 1 次）"
            && statistics.Rows[1].Activity=="模型选队 2 次 · 规则选队 1 次"
            && statistics.Rows[2].Activity=="规则选队 1 次（模型已关闭）",
            "selection_summary_is_from_formations_only_and_omits_unverified_durations_and_untrusted_text");
        Require(statistics.Rows[3].Activity=="规则选队 1 次（有效角色名单未核全）",
            "incomplete_effective_roster_explains_rule_fallback");
        SaveSummary("cn-bilibili","23458",9,"cleared",51200,5,record => {
            record["events"]=new JArray {
                new JObject { ["kind"]="battle_income",["income"]=4200,["inferred_team"]=1,["gold_error"]=40 },
                new JObject { ["kind"]="battle_income",["income"]=810,["gold_error"]=-60 },
                new JObject { ["kind"]="battle_income",["income"]="bad",["inferred_team"]=3 }
            };
        });
        guiSettings.ExpectedPlayerId="23458";
        ReadHistory();
        Require(statistics.Rows.Single().Activity == $"核实 2 场战斗实收 {5010:N0} 金币 · 按实收推算第 3 区首领由第 1 队击杀 · 2 场精算与实收平均相差 50 金币",
            "isolated_income_and_absolute_error_exclude_unverified_samples");
        SaveSummary("cn-bilibili","23457",9,"cleared",47000,1,record => {
            record["events"]=new JArray {
                new JObject { ["kind"]="formation",["selection"]="rules",["fallback"]="unreadable" }
            };
        });
        SaveSummary("cn-bilibili","23457",8,"failed",null,1,record => {
            record["events"]=new JArray {
                new JObject { ["kind"]="formation",["selection"]="rules",["fallback"]="unreadable" },
                new JObject { ["kind"]="formation",["selection"]="rules",["fallback"]="not_installed" },
                new JObject { ["kind"]="formation",["selection"]="rules",["fallback"]="unreadable" }
            };
        });
        guiSettings.ExpectedPlayerId="23457";
        ReadHistory();
        Require(statistics.Rows.Count==2
            && statistics.Rows[0].Activity=="规则选队 1 次（当前 Windows 用户无法读取模型文件）",
            "unreadable_model_explains_why_the_current_windows_user_fell_back_to_rules");
        Require(statistics.Rows[1].Activity=="规则选队 3 次（当前 Windows 用户无法读取模型文件 2 次、未安装完整模型包 1 次）",
            "history_distinguishes_an_unreadable_model_from_an_incomplete_installation");
        JObject Report(int samples,string reason) => new() {
            ["forecast_version"]=1,["target_score"]=52000,["expected_score"]=39800,["conservative_score"]=36200,
            ["upper_score"]=49900,["theoretical_score"]=59200,["upper_certified"]=false,["samples"]=samples,
            ["probability_percent"]=0.0,["probability_upper_percent"]=3.5,["reason"]=reason,
            ["rerolls"]=1,["tickets"]=2,["route_changes"]=0,["offset"]=0
        };
        string OpeningDecision(string reason,int margin,int raw) {
            var report=Report(36,reason);
            report["target_score"]=50000; report["expected_score"]=raw;
            report["map_opening_margin"]=margin; report["map_expected_score"]=53000;
            report["calibrated_score"]=raw<50000-margin ? 50000 : 46000; report["calibration_samples"]=36;
            using var json=System.Text.Json.JsonDocument.Parse(new JObject { ["smart_score"]=report }.ToString(Formatting.None));
            var forecast=(ValueTuple<string,int?>)typeof(PcrLabyrinthStatistics).GetMethod("SmartForecast",fields)!
                .Invoke(null,[json.RootElement,50000,null,false])!;
            return forecast.Item1;
        }
        Require(OpeningDecision("smart_low",1000,48999).Contains($"低于 {49000:N0} 分门槛")
            && OpeningDecision("within_margin",1000,49000).Contains($"达到 {49000:N0} 分门槛")
            && !OpeningDecision("smart_low",1000,49000).Contains("分门槛")
            && !OpeningDecision("within_margin",1000,48999).Contains("分门槛"),
            "current_opening_uses_chosen_raw_score_and_one_thousand_margin");
        Require(OpeningDecision("smart_low",2000,47999).Contains($"低于 {48000:N0} 分门槛")
            && OpeningDecision("within_margin",2000,48000).Contains($"达到 {48000:N0} 分门槛")
            && !OpeningDecision("smart_low",2000,48000).Contains("分门槛")
            && !OpeningDecision("within_margin",2000,47999).Contains("分门槛"),
            "opening_history_compares_only_chosen_uncorrected_score_to_inclusive_floor");
        Require(OpeningDecision("smart_low",4200,45000).Contains($"最高预计加 {4200:N0} 分")
            && OpeningDecision("smart_low",6000,43000).Contains($"最高预计加 {6000:N0} 分")
            && OpeningDecision("within_margin",4200,46000).Contains("考虑开局低估")
            && !OpeningDecision("smart_low",3500,43000).Contains("门槛"),
            "old_history_keeps_its_map_margin_and_unknown_margins_are_not_reinterpreted");
        SaveSummary("cn-bilibili","34567",15,"cleared",53200,1,record=>{
            record["mode"]="smart_score"; record["smart_score"]=Report(32,"possible");
            var last=Report(36,"route_changed"); last["expected_score"]=52200; last["upper_score"]=55000;
            last["rerolls"]=9999; last["tickets"]=29988;
            last["offset"]=2; last["route_changes"]=1; last["probability_percent"]=62.5; last["probability_upper_percent"]=73.2;
            record["last_smart_score"]=last;
            record["events"]=new JArray { new JObject { ["kind"]="equipment",["result"]="reused" } };
        });
        SaveSummary("cn-bilibili","34567",14,"score_retired",null,1,record=>{
            record["mode"]="smart_score";record["smart_score"]=Report(96,"probability_low");
        });
        SaveSummary("cn-bilibili","34567",13,"unknown",null,1,record=>{
            record["mode"]="smart_score";record["smart_score"]=Report(12,"probability_low");
        });
        SaveSummary("cn-bilibili","34567",12,"score_retired",null,1,record=>{
            record["mode"]="smart_score";record["smart_score"]=Report(0,"estimate_low");
        });
        SaveSummary("cn-bilibili","34567",11,"failed",null,1,record=>{
            record["mode"]="smart_score";record["smart_score"]=Report(37,"untrusted-text");
            record["last_smart_score"]=new JObject { ["forecast_version"]=27,["target_score"]=52000,["expected_score"]=91827 };
        });
        SaveSummary("cn-bilibili","34567",10,"score_retired",null,1);
        guiSettings.ExpectedPlayerId="34567";
        ReadHistory();
        Require(statistics.Rows.Count==5 && statistics.Summary.Contains("通关 1") && statistics.Summary.Contains("战败 1")
            && statistics.Summary.Contains("主动重刷 2") && statistics.Summary.Contains("未确认 1") && statistics.Summary.Contains("已跳过 1 条"),
            "smart_retirements_are_separate_from_failures_and_unknown_and_legacy_modes_reject_them");
        var scored=statistics.Rows[0];
        Require(scored.Forecast.Contains("开局预计 "+39800.ToString("N0")) && scored.Forecast.Contains("最近预计 "+52200.ToString("N0"))
            && scored.Forecast.Contains("累计重刷 9999 次") && scored.Forecast.Contains("累计开图 29988 次")
            && scored.Forecast.Contains("改线 1 次") && scored.Forecast.Contains("情景范围")
            && scored.Forecast.Contains("结算超出 "+1200.ToString("N0")+" 分") && scored.Forecast.Contains("当时达标概率")
            && !scored.Forecast.Contains("已确认上限") && scored.Activity=="沿用装备 1 次"
            && scored.Detail.Contains("模型理论上限 "+59200.ToString("N0")) && scored.Result.Contains(53200.ToString("N0")),
            "smart_forecasts_and_theoretical_ceiling_are_not_settlement_scores");
        Require(statistics.Rows[1].Forecast.Contains("达标概率 0%") && statistics.Rows[1].Forecast.Contains("上界低于设置值")
            && statistics.Rows[2].Forecast.Contains("达标概率未知") && !statistics.Rows[2].Forecast.Contains("上界低于设置值")
            && statistics.Rows[3].Forecast.Contains("4,200") && !statistics.Rows[4].Forecast.Contains("untrusted-text")
            && !statistics.Rows[4].Forecast.Contains(91827.ToString("N0")),
            "smart_decisions_handle_small_samples_estimates_unknown_models_and_private_strings");
        var rows=view.FindControl<ItemsControl>("StatisticsRows")!;
        var more=rows.GetVisualDescendants().OfType<ToggleButton>().First(button=>button.Name=="RunDetailsToggle");
        var reused=rows.GetVisualDescendants().OfType<TextBlock>().Single(label=>label.Text==scored.Activity);
        Require(more.IsEffectivelyVisible && !reused.IsEffectivelyVisible,"smart_history_is_compact");
        ((IToggleProvider)ControlAutomationPeer.CreatePeerForElement(more)).Toggle();
        Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        Require(reused.IsEffectivelyVisible && more.IsChecked==true,"smart_details_expand_with_keyboard_automation");
        guiSettings.ExpectedPlayerId=playerA;
        var shopPanel=view.FindControl<Expander>("RelicSettings")!;
        shopPanel.IsExpanded=true;
        Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        var reserveInput=view.FindControl<TextBox>("RefreshMinBalanceInput")!;
        reserveInput.SetCurrentValue(TextBox.TextProperty,"1100");
        Dispatcher.UIThread.RunJobs();
        Require(guiSettings.RefreshMinBalance=="1100" && (int?)Reload().Snapshot()["strategy"]?["refresh_min_balance"]==1100,
            "real_shop_refresh_reserve_input_persists");
        var adaptive=view.FindControl<CheckBox>("AdaptiveShopToggle")!;
        var oldShop=guiSettings.AdaptiveShop;
        adaptive.SetCurrentValue(CheckBox.IsCheckedProperty,!oldShop);
        Dispatcher.UIThread.RunJobs();
        Require(Reload().AdaptiveShop!=oldShop,"switch_shop_plan_persists_per_profile");
        adaptive.SetCurrentValue(CheckBox.IsCheckedProperty,oldShop);
        Dispatcher.UIThread.RunJobs();
        var purchase=view.FindControl<CheckBox>("ShopPurchasesToggle")!;
        var refreshLimit=view.FindControl<TextBox>("ShopRefreshLimitInput")!;
        Require(view.FindControl<CheckBox>("ShopRefreshToggle")==null && (bool?)Reload().Snapshot()["refresh_shop"]==true,
            "area_three_and_five_refresh_requires_no_separate_permission");
        purchase.SetCurrentValue(CheckBox.IsCheckedProperty,false);
        Dispatcher.UIThread.RunJobs();
        Require(!Reload().BuyRelics && !refreshLimit.IsEffectivelyEnabled && !reserveInput.IsEffectivelyEnabled
            && guiSettings.Overview.Shop.Contains("不购买"), "disabling_purchases_disables_refresh");
        purchase.SetCurrentValue(CheckBox.IsCheckedProperty,true);
        Dispatcher.UIThread.RunJobs();
        Require(Reload().BuyRelics && Reload().RefreshMinBalance=="1100" && refreshLimit.IsEffectivelyEnabled
            && reserveInput.IsEffectivelyEnabled && guiSettings.Overview.Shop.Contains("第 3、5 区刷新"),
            "turning_purchases_back_on_keeps_refresh_preferences");
        shopPanel.IsExpanded=false;
        var openingPanel=view.GetLogicalDescendants().OfType<Expander>().Single(control=>control.Name=="OpeningSettings");
        openingPanel.IsExpanded=true; Dispatcher.UIThread.RunJobs(); System.Threading.Thread.Sleep(350); Dispatcher.UIThread.RunJobs();
        openingPanel.BringIntoView(); Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        var guildOne=guiSettings.Goals[0];
        // 旧账号已有三人，先清空，再选择本用例要核对的角色。
        foreach (var previousPick in guildOne.Slots.SelectMany(slot=>slot.Candidates).ToArray())
            guildOne.Toggle(previousPick);
        var selectedPicks=guildOne.Pool.Take(3).ToArray();
        foreach (var pick in selectedPicks) pick.ToggleCommand!.Execute(null);
        Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        var guildOneTexts=view.GetLogicalDescendants().OfType<TextBlock>().Where(node=>node.DataContext==guildOne).ToArray();
        Require(guildOne.HasCustomRoster && guildOne.PlanLabel=="已自定义"
            && guildOneTexts.Any(node=>node.Text=="已自定义"), "account_a_custom_roster_shows_custom_label");
        guiSettings.AddAccountCommand.Execute(null);
        Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        Require(!guildOne.HasCustomRoster && guildOne.PlanLabel=="自动选人 · 备用阵容"
            && !string.IsNullOrEmpty(guildOne.DefaultPlanText) && guildOne.Pool.All(c=>!c.IsSelected && c.Badge==""),
            "account_switch_refreshes_builtin_plan: "+guildOne.PlanLabel);
        Require(guildOneTexts.Any(node=>node.Text=="自动选人 · 备用阵容"),
            "account_switch_updates_bound_plan_label: "+string.Join("|",guildOneTexts.Select(node=>node.Text)));
        guiSettings.SelectedAccount=guiSettings.Accounts[0];
        Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        Require(guildOne.HasCustomRoster && guildOneTexts.Any(node=>node.Text=="已自定义"),
            "account_switch_back_restores_custom_plan_label");
        Require(guildOne.Slots.Select(slot=>slot.Candidates.Single()).SequenceEqual(selectedPicks),
            "account_switch_back_restores_selected_characters");
        Require(selectedPicks.All(c=>c.IsSelected) && selectedPicks.Select(c=>c.Badge).SequenceEqual(new[]{"1","2","3"}),
            "account_switch_back_restores_selection_badges");
        openingPanel.IsExpanded=false;
        var serverSelector=view.GetLogicalDescendants().OfType<ComboBox>().Single(control=>control.Name=="ServerSelector");
        Require(serverSelector.Items.OfType<PcrLabyrinthServer>().Take(2).Select(item=>item.Id).SequenceEqual(new[]{"cn-bilibili","cn-tencent"}),
            "enabled_channels_are_listed_before_disabled_channels");
        serverSelector.IsDropDownOpen=true; Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        var disabledItem=serverSelector.GetLogicalDescendants().OfType<ComboBoxItem>()
            .FirstOrDefault(item=>item.DataContext is PcrLabyrinthServer { Id: "cn-xiaomi" });
        var enabledItem=serverSelector.GetLogicalDescendants().OfType<ComboBoxItem>()
            .FirstOrDefault(item=>item.DataContext is PcrLabyrinthServer { Id: "cn-bilibili" });
        Require(disabledItem is { IsEnabled: false } && disabledItem.Opacity < 0.6
            && enabledItem is { IsEnabled: true } && enabledItem.Opacity == 1.0
            && ToolTip.GetTip(disabledItem) is string disabledTip && disabledTip.Contains("暂不可选择"),
            "disabled_channel_dropdown_item_is_dimmed_unselectable_with_tip");
        serverSelector.IsDropDownOpen=false; Dispatcher.UIThread.RunJobs();
        var serverConfirmField=typeof(PcrLabyrinthSettings).GetField("serverSwitchConfirm",fields);
        Require(serverConfirmField is not null,"server_switch_confirmation_test_seam_available");
        var switchConfirmResult=false; var switchConfirmCount=0;
        serverConfirmField!.SetValue(guiSettings,new Func<PcrLabyrinthServer,Task<bool>>(target=>{
            switchConfirmCount++; return Task.FromResult(switchConfirmResult);
        }));
        var credentialsBeforeSwitch=(guiSettings.Username,guiSettings.Password,guiSettings.ExpectedPlayerId);
        serverSelector.SetCurrentValue(ComboBox.SelectedItemProperty,PcrLabyrinthServer.All.Single(item=>item.Id=="cn-tencent"));
        for (var pump=0;pump<4;pump++) { Dispatcher.UIThread.RunJobs(); Thread.Sleep(5); }
        Dispatcher.UIThread.RunJobs();
        Require(guiSettings.Server=="cn-bilibili" && switchConfirmCount==1
            && (guiSettings.Username,guiSettings.Password,guiSettings.ExpectedPlayerId)==credentialsBeforeSwitch
            && guiSettings.CredentialsStatus.Contains("已取消切换渠道"),
            "cancelled_server_switch_preserves_credentials_and_player_id");
        switchConfirmResult=true;
        guiSettings.SelectedServer=PcrLabyrinthServer.All.Single(item=>item.Id=="cn-tencent");
        for (var pump=0;pump<4;pump++) { Dispatcher.UIThread.RunJobs(); Thread.Sleep(5); }
        Dispatcher.UIThread.RunJobs();
        Require(guiSettings.Server=="cn-tencent" && switchConfirmCount==2
            && Reload().Server=="cn-tencent","confirmed_server_selector_change_persists: server="+guiSettings.Server
            +", confirms="+switchConfirmCount+", persisted="+Reload().Server);
        guiSettings.ExpectedPlayerId=playerA;
        ReadHistory();
        Require(statistics.Rows.Count==1 && statistics.Rows[0].Result.Contains(44800.ToString("N0")),
            "same_numeric_player_id_on_a_channel_uses_its_own_history");
        history.SetCurrentValue(ToggleButton.IsCheckedProperty,false);
        Require(view.GetLogicalDescendants().OfType<TextBox>().Single(control=>control.Name=="UsernameInput").PasswordChar=='*',
            "real_channel_uid_control_starts_masked");
        using (var frame=new RenderTargetBitmap(new PixelSize(1080,1100))) { frame.Render(view); frame.Save(Path.Combine(root,"accounts-view.png")); }
        accountPanel.IsExpanded=false;
        var rerollPanel=view.GetLogicalDescendants().OfType<Expander>().Single(control=>control.Name=="RerollSettings");
        rerollPanel.IsExpanded=true; Dispatcher.UIThread.RunJobs(); System.Threading.Thread.Sleep(350); Dispatcher.UIThread.RunJobs();
        rerollPanel.BringIntoView(); Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        var interval=view.GetLogicalDescendants().OfType<ComboBox>().Single(control=>control.Items.OfType<int>().SequenceEqual(new[]{300,500}));
        interval.SetCurrentValue(ComboBox.SelectedItemProperty,300); Dispatcher.UIThread.RunJobs();
        Require(guiOwner.LabyrinthSettings.ResponseIntervalMs==300 && Reload().ResponseIntervalMs==300,"real_response_interval_control_persists");
        var database=view.GetLogicalDescendants().OfType<CheckBox>().Single(control=>(control.Content as string)?.StartsWith("在后台检查游戏数据库") == true);
        database.SetCurrentValue(CheckBox.IsCheckedProperty,true); Dispatcher.UIThread.RunJobs();
        Require(guiOwner.LabyrinthSettings.AutoDatabaseUpdate && Reload().AutoDatabaseUpdate,"real_database_update_control_persists");
        var modelData=view.FindControl<TextBlock>("BattleModelDatabaseHint")!;
        Require(modelData.IsEffectivelyVisible && modelData.TextWrapping==TextWrapping.Wrap
            && modelData.Text!.Contains("角色资料") && modelData.Text.Contains("不会更换模型权重"),
            "database_hint_distinguishes_unit_facts_from_model_weights");
        database.SetCurrentValue(CheckBox.IsCheckedProperty,false); Dispatcher.UIThread.RunJobs();
        Require(!Reload().AutoDatabaseUpdate && Reload().UseBattleModel,
            "disabling_database_updates_preserves_the_independent_model_preference");
        database.SetCurrentValue(CheckBox.IsCheckedProperty,true); Dispatcher.UIThread.RunJobs();
        using (var frame=new RenderTargetBitmap(new PixelSize(1080,1100))) { frame.Render(view); frame.Save(Path.Combine(root,"runtime-options-view.png")); }
        rerollPanel.IsExpanded=false;
        var routePanel=view.GetLogicalDescendants().OfType<Expander>().Single(control=>control.Name=="RouteSettings");
        routePanel.IsExpanded=true; Dispatcher.UIThread.RunJobs(); System.Threading.Thread.Sleep(350); Dispatcher.UIThread.RunJobs();
        routePanel.BringIntoView(); Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        var routeSelector=view.FindControl<ComboBox>("RouteModeSelector")!;
        var scoreOptions=view.FindControl<StackPanel>("ScoreRouteOptions")!;
        Require(routeSelector.Items.OfType<string>().SequenceEqual(new[]{"智能冲分","稳定通关","快速通关"})
            && routeSelector.SelectedItem==null && guiSettings.IsScoreRoute && Reload().IsScoreRoute
            && view.FindControl<StackPanel>("LegacyRouteNotice")!.IsEffectivelyVisible,
            "legacy_score_reopens_without_reentering_the_route_picker");
        void ClickRouteButton(string name) {
            var button=view.FindControl<Button>(name)!;
            Require(button.IsEffectivelyVisible && button.IsEffectivelyEnabled, "route_action_available_"+name);
            typeof(Button).GetMethod("OnClick",BindingFlags.Instance|BindingFlags.NonPublic)!.Invoke(button,null);
            Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        }
        ClickRouteButton("SwitchToSmartButton");
        var updated=Reload();
        Require(updated.IsSmartScoreRoute && updated.TargetScore=="52000" && updated.MinExBattles=="6"
            && !updated.AutoScreening && (string?)updated.Snapshot()["route"]?["score_screening"]=="smart"
            && updated.ScoreMaxRerolls=="0" && !updated.Reroll,
            "explicitly_upgrading_old_score_keeps_user_thresholds");
        ClickRouteButton("ClearLegacyMinimumButton");
        Require(Reload().MinExBattles=="0" && !view.FindControl<Button>("ClearLegacyMinimumButton")!.IsEffectivelyVisible,
            "legacy_ex_requirement_can_be_explicitly_removed");
        routeSelector.SetCurrentValue(ComboBox.SelectedItemProperty,"快速通关");
        Dispatcher.UIThread.RunJobs();
        Require(!scoreOptions.IsVisible && Reload().RouteMode=="快速通关" && !Reload().Reroll,
            "fast_route_hides_score_thresholds_and_does_not_grant_restarts");
        routeSelector.SetCurrentValue(ComboBox.SelectedItemProperty,"智能冲分");
        Dispatcher.UIThread.RunJobs();
        var target=view.FindControl<PcrCountInput>("SmartTargetScoreInput")!;
        target.SetCurrentValue(NumericUpDown.TextProperty,"53000");
        Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        Require(scoreOptions.IsVisible && Reload().TargetScore=="53000" && Reload().MinExBattles=="0"
            && guiSettings.Overview.Route.Contains("53000"),"real_smart_score_input_persists_with_summary");
        view.FindControl<Expander>("RouteAdvancedSettings")!.IsExpanded=true;
        Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        var bossChips=view.GetLogicalDescendants().OfType<ToggleButton>()
            .Where(control=>control.DataContext is PcrLabyrinthBossChoice && control.Content is StackPanel panel
                && panel.Children.OfType<Image>().Any()).ToArray();
        Require(bossChips.Length==10,"real_boss_filter_shows_ten_icon_chips");
        if (!bossChips.Any(chip=>chip.IsChecked==true)) {
            ((PcrLabyrinthBossChoice)bossChips[0].DataContext!).Selected=true;
            Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
            System.Threading.Thread.Sleep(350); Dispatcher.UIThread.RunJobs();
        }
        Require(bossChips.Any(chip=>chip.IsChecked==true && chip.Background is ISolidColorBrush brush
                && brush.Color==theme.ActiveColorTheme!.Primary), "real_selected_boss_chip_uses_theme_color");
        Require(bossChips.All(control=>control.Content is StackPanel panel
                && panel.Children.OfType<Image>().Single().Source is Bitmap bitmap && bitmap.PixelSize.Width==128),
            "real_boss_filter_icons_decode_from_boss_pack");
        foreach (var chip in bossChips.GroupBy(chip=>((PcrLabyrinthBossChoice)chip.DataContext!).Area).Select(group=>group.First())) {
            var choice=(PcrLabyrinthBossChoice)chip.DataContext!;
            var initial=choice.Selected;
            var peer=(IToggleProvider)ControlAutomationPeer.CreatePeerForElement(chip);
            void CheckState(bool expected) {
                Dispatcher.UIThread.RunJobs();
                Require(choice.Selected==expected && chip.IsChecked==expected
                    && peer.ToggleState==(expected ? ToggleState.On : ToggleState.Off),
                    "boss_chip_reports_checked_state");
                var saved=Reload();
                var choices=choice.Area==3 ? saved.Area3Bosses : saved.Area5Bosses;
                Require(choices.Single(boss=>boss.Id==choice.Id).Selected==expected,"boss_chip_saves_checked_state");
            }
            CheckState(initial);
            typeof(ToggleButton).GetMethod("OnClick",BindingFlags.Instance|BindingFlags.NonPublic)!.Invoke(chip,null);
            CheckState(!initial);
            peer.Toggle();
            CheckState(initial);
        }
        using (var frame=new RenderTargetBitmap(new PixelSize(1080,1100))) { frame.Render(view); frame.Save(Path.Combine(root,"boss-filter-view.png")); }
        routePanel.IsExpanded=false;
        var teamPanel=view.GetLogicalDescendants().OfType<Expander>().Single(control=>control.Name=="TeamSettings");
        teamPanel.IsExpanded=true; Dispatcher.UIThread.RunJobs(); System.Threading.Thread.Sleep(350); Dispatcher.UIThread.RunJobs();
        teamPanel.BringIntoView(); Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        guiSettings.Difficulty="5"; Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        var model=view.FindControl<CheckBox>("BattleModelToggle")!;
        var hint=view.FindControl<TextBlock>("BattleModelHint")!;
        var modelAction=view.FindControl<Button>("BattleModelAction")!;
        var modelSource=view.FindControl<TextBlock>("BattleModelSource")!;
        var modelStatus=view.FindControl<TextBlock>("BattleModelStatus")!;
        Require(modelAction.IsEffectivelyVisible && modelAction.IsEffectivelyEnabled
            && modelAction.Command==guiSettings.BattleModelSetup.PrepareCommand
            && (string?)modelAction.Content=="检查模型更新" && guiSettings.BattleModelSetup.Status==modelStatus.Text
            && modelSource.IsEffectivelyVisible && modelSource.Text=="内置模型 R3 · Flysky701/LimingjieNN"
            && modelSource.TextWrapping==TextWrapping.Wrap && modelStatus.Text!.Contains("无需检查更新")
            && modelStatus.Text.Contains("联网检查并自动应用兼容版本") && !modelStatus.Text.Contains("已核验")
            && modelStatus.TextWrapping==TextWrapping.Wrap && !guiSettings.BattleModelSetup.Busy,
            "bundled_model_credits_and_opt_in_updates");
        var fine=view.FindControl<CheckBox>("CalculatorToggle")!;
        var install=view.FindControl<Button>("DownloadCalculator")!;
        var calcHint=view.FindControl<TextBlock>("CalculatorStatus")!;
        Require(fine.IsEffectivelyVisible && fine.IsChecked==true && install.IsEffectivelyEnabled
            && install.Command==guiSettings.BattleModelSetup.CalculatorCommand
            && view.FindControl<Button>("TrialCalculator")!.Command==install.Command
            && view.FindControl<Button>("PrepareCalculatorAssets")!.Command==install.Command
            && !view.FindControl<Button>("CancelCalculator")!.IsEffectivelyVisible
            && view.FindControl<Button>("ImportCalculator")!.IsEffectivelyVisible
            && view.FindControl<Button>("ReuseCalculator")!.IsEffectivelyVisible
            && calcHint.Text==guiSettings.BattleModelSetup.CalculatorStatus && !calcHint.Text.Contains("试算通过"),
            "fine_simulation_defaults_on_without_starting_or_claiming_ready");
        using (var frame=new RenderTargetBitmap(new PixelSize(1080,1100))) {
            frame.Render(view); frame.Save(Path.Combine(root,"calculator-settings.png"));
        }
        var finePeer=(IToggleProvider)ControlAutomationPeer.CreatePeerForElement(fine);
        finePeer.Toggle(); Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        Require(!install.IsEffectivelyVisible && !Reload().FineSimulation
            && (bool?)Reload().BuildStartRequest(Path.Combine(root,"synthetic-adb.exe"),"127.0.0.1:5555",false,true)
                ["settings"]?["strategy"]?["fine_simulation"]==false,"fine_simulation_opt_out_reaches_protocol");
        finePeer.Toggle(); Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        Require(Reload().FineSimulation && Reload().Snapshot()["strategy"]?["fine_simulation"]==null,
            "fine_simulation_preserves_default_payload");
        var modelPeer=(IToggleProvider)ControlAutomationPeer.CreatePeerForElement(model);
        foreach (var level in new[] { "5", "1", "2", "3", "4" }) {
            guiSettings.Difficulty=level; Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
            Require(model.IsEffectivelyVisible && model.IsEffectivelyEnabled && model.IsChecked==true
                && (string?)teamPanel.Tag==guiSettings.Overview.Team && guiSettings.Overview.Team.Contains("模型优先")
                && (string?)model.Content=="普通战、EX 和 Boss 优先用 R3 选队"
                && hint.IsEffectivelyVisible && hint.TextWrapping==TextWrapping.Wrap && hint.Text==guiSettings.BattleModelHint
                && hint.Text!.Contains("仅供参考")==(level!="5") && hint.Text.Contains("模型不可用") && !hint.Text.Contains("安装")
                && hint.Text.Contains("按规则选队") && hint.Text.Contains("普通战先比较原队与速杀队"),
                "model_toggle_explains_scope_and_training_limit_"+level);
        }
        modelPeer.Toggle(); Dispatcher.UIThread.RunJobs();
        var modelOff=Reload();
        var requestOff=modelOff.BuildStartRequest(Path.Combine(root,"synthetic-adb.exe"),"127.0.0.1:5555",false,true);
        Require(!modelOff.UseBattleModel && !fine.IsEffectivelyVisible && model.IsChecked==false && !modelAction.IsEffectivelyVisible
            && !modelStatus.IsEffectivelyVisible && !modelSource.IsEffectivelyVisible && guiSettings.Overview.Team.Contains("规则选队")
            && !hint.Text!.Contains("仅供参考") && hint.Text.Contains("EX 和 Boss 按规则选队")
            && (int?)requestOff["settings"]?["difficulty"]==4
            && (bool?)requestOff["settings"]?["strategy"]?["use_battle_model"]==false,
            "disabling_model_at_d4_persists_and_reaches_protocol_request");
        guiSettings.Difficulty="1"; Dispatcher.UIThread.RunJobs();
        Require(!Reload().UseBattleModel && model.IsChecked==false && hint.Text==guiSettings.BattleModelHint
            && (string?)teamPanel.Tag==guiSettings.Overview.Team && guiSettings.Overview.Team.Contains("规则选队"),
            "changing_difficulty_does_not_reenable_a_disabled_model");
        modelPeer.Toggle(); Dispatcher.UIThread.RunJobs();
        Require(Reload().UseBattleModel && Reload().Snapshot()["strategy"]?["use_battle_model"]==null
            && hint.Text!.Contains("仅供参考") && guiSettings.Overview.Team.Contains("模型优先"),
            "reenabling_model_at_d1_omits_compatible_default");
        guiSettings.Difficulty="5"; Dispatcher.UIThread.RunJobs();
        Require(!hint.Text!.Contains("仅供参考") && model.IsChecked==true,"d5_restores_model_hint_after_lower_levels");
        var equipment=view.GetLogicalDescendants().OfType<ComboBox>().Single(control=>control.Items.OfType<string>().SequenceEqual(new[]{"关闭","自动装备"}));
        equipment.SetCurrentValue(ComboBox.SelectedItemProperty,"关闭"); Dispatcher.UIThread.RunJobs();
        var scope=view.FindControl<StackPanel>("EquipmentScope")!;
        Require(guiOwner.LabyrinthSettings.SpecialEquipmentMode=="关闭" && Reload().SpecialEquipmentMode=="关闭"
            && !scope.IsVisible,"real_equipment_mode_control_persists");
        equipment.SetCurrentValue(ComboBox.SelectedItemProperty,"自动装备"); Dispatcher.UIThread.RunJobs();
        Require(scope.IsVisible && Reload().AutoEquip && !Reload().SpecialEquipmentEx,
            "real_equipment_reactivation_preserves_which_battles_to_equip");
        Require(view.GetLogicalDescendants().OfType<Button>().Any(control=>control.Name=="RoleRatingsButton" && control.IsEffectivelyEnabled),
            "personal_rating_editor_has_enabled_visible_entry");
        using (var frame=new RenderTargetBitmap(new PixelSize(1080,1100))) { frame.Render(view); frame.Save(Path.Combine(root,"team-options-view.png")); }
        window.Width=610;
        Dispatcher.UIThread.RunJobs(); view.UpdateLayout();
        Require(model.TranslatePoint(default,teamPanel) is { } m && m.X>=0 && m.X+model.Bounds.Width<=teamPanel.Bounds.Width
            && hint.TranslatePoint(default,teamPanel) is { } h && h.X>=0 && h.X+hint.Bounds.Width<=teamPanel.Bounds.Width,
            "narrow_window_retains_model_toggle_and_wrapped_hint");
        var chevron=routePanel.GetVisualDescendants().OfType<PathIcon>().Single(icon=>icon.Name=="SectionChevron"
            && icon.GetVisualAncestors().OfType<Expander>().First()==routePanel);
        Require(chevron.TranslatePoint(default,routePanel) is { } arrow && arrow.X+chevron.Bounds.Width<=routePanel.Bounds.Width
            && routePanel.Bounds.Width<610 && routePanel.GetVisualDescendants().OfType<TextBlock>()
                .Any(label=>label.Text==guiSettings.Overview.Route && label.TextWrapping==TextWrapping.Wrap),
            "narrow_window_keeps_full_route_summary_and_chevron_in_view");
    } finally { window.Close(); Dispatcher.UIThread.RunJobs(); }
    Require(!MaaProcessorManager.IsInstanceCreated && !Directory.EnumerateFiles(root,"*.tmp",SearchOption.AllDirectories).Any(),
        "no_device_manager_or_atomic_temporary_file_left");
    Console.WriteLine($"Labyrinth account and settings checks passed: {count}; network logins=0; game inputs=0; evidence={root}"); return 0;
} catch (Exception error) { Console.Error.WriteLine("Labyrinth account checks failed: "+error); return 1; }
