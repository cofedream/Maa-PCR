using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Xml.Linq;
using Avalonia;
using Avalonia.Controls;
using Avalonia.LogicalTree;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Styling;
using Avalonia.Threading;
using MFAAvalonia.Configuration;
using MFAAvalonia.Extensions.MaaFW;
using MFAAvalonia.Helper;
using MFAAvalonia.Pcr;
using MFAAvalonia.ViewModels.Pages;
using Newtonsoft.Json.Linq;

var screenRoutingOnly = args.Length == 3 && args[2] == "--screen-routing";
if ((!screenRoutingOnly && args.Length != 2) || args.Take(2).Any(arg => !Path.IsPathFullyQualified(arg)) || !OperatingSystem.IsWindows())
{
    Console.Error.WriteLine("PCR credential checks require absolute evidence/source directories and Windows.");
    return 2;
}
try
{
    AppBuilder.Configure<Application>().UsePlatformDetect().SetupWithoutStarting();
    Application.Current!.RequestedThemeVariant = ThemeVariant.Light;
    Application.Current!.Styles.Add(new SukiUI.SukiTheme { ThemeColor = SukiUI.Enums.SukiColor.Blue });
    var count = 0;
    void Require(bool result, string name)
    {
        if (!result) throw new InvalidOperationException(name);
        count++;
    }
    // 界面文案用 {pcr:T 'messageKey'} 标记接入翻译；原始 XAML 断言经 zh-CN 基准词表比较简体文案。
    var baseCatalog = JObject.Parse(File.ReadAllText(
        Path.Combine(args[1], "assets", "i18n", "zh-CN.json")));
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
    var root = Path.Combine(args[0], "gui-credentials-" + Guid.NewGuid().ToString("N"));
    Directory.CreateDirectory(root);
    // Bypass owner/device initialization; use real settings and persistence with an isolated config root.
    const BindingFlags fields = BindingFlags.Instance | BindingFlags.Static | BindingFlags.NonPublic;
    typeof(AppPaths).GetField("_configDirectory", fields)!.SetValue(null, Path.Combine(root, "config"));
    typeof(AppPaths).GetField("_initialized", fields)!.SetValue(null, true);
    PcrLabyrinthBossCatalog.UseRepositoryRoot(args[1]);
    TaskQueueViewModel Owner(InstanceConfiguration config)
    {
        var processor = (MaaProcessor)RuntimeHelpers.GetUninitializedObject(typeof(MaaProcessor));
        typeof(MaaProcessor).GetField("<InstanceId>k__BackingField", fields)!.SetValue(processor,
            Path.GetFileNameWithoutExtension(config.GetConfigFilePath()));
        typeof(MaaProcessor).GetField("<InstanceConfiguration>k__BackingField", fields)!.SetValue(processor, config);
        var owner = (TaskQueueViewModel)RuntimeHelpers.GetUninitializedObject(typeof(TaskQueueViewModel));
        typeof(TaskQueueViewModel).GetField("_processorField", fields)!.SetValue(owner, processor);
        return owner;
    }
    const string fixtureId = "pcr-labyrinth-v1";
    ScreenRouteChecks.Run(args[1], Owner, Require);
    CaptureSchemeChecks.Run(args[1], Owner, Require);
    if (screenRoutingOnly)
    {
        Console.WriteLine($"PCR labyrinth screen routing checks passed: {count}");
        return 0;
    }
    PcrLabyrinthSettings Reload() => new(Owner(new InstanceConfiguration(fixtureId)));
    var config = new InstanceConfiguration(fixtureId);
    var firstOwner = Owner(config);
    Require(firstOwner.CanEditPcrTarget, "isolated_owner_allows_settings_edits");
    var probe = Encoding.UTF8.GetBytes("DPAPI-fixture-only");
    var protectedProbe = ProtectedData.Protect(probe, null, DataProtectionScope.CurrentUser);
    var decodedProbe = ProtectedData.Unprotect(protectedProbe, null, DataProtectionScope.CurrentUser);
    try { Require(probe.SequenceEqual(decodedProbe), "windows_current_user_dpapi_available"); }
    finally { CryptographicOperations.ZeroMemory(probe); CryptographicOperations.ZeroMemory(decodedProbe); }
    var identityRoot = Path.Combine(root, "development-identity");
    Directory.CreateDirectory(identityRoot);
    File.WriteAllText(Path.Combine(identityRoot, "pcr-repository.txt"), identityRoot);
    var identityGit = Path.Combine(identityRoot, ".git");
    Directory.CreateDirectory(identityGit);
    File.WriteAllText(Path.Combine(identityGit, "HEAD"), "ref: refs/heads/feat/title-test\n");
    Require(DevelopmentIdentity.Resolve(identityRoot) == " · feat/title-test",
        "development_title_suffix_uses_branch");
    var linkedGit = Path.Combine(root, "linked-git");
    Directory.CreateDirectory(linkedGit);
    File.WriteAllText(Path.Combine(linkedGit, "HEAD"), "ref: refs/heads/worktree-branch\n");
    Directory.Delete(identityGit, recursive: true);
    File.WriteAllText(Path.Combine(identityRoot, ".git"), "gitdir: " + linkedGit);
    Require(DevelopmentIdentity.Resolve(identityRoot) == " · worktree-branch",
        "linked_worktree_title_suffix_uses_branch");
    File.Delete(Path.Combine(identityRoot, "pcr-repository.txt"));
    Require(DevelopmentIdentity.Resolve(identityRoot) == "",
        "installed_title_has_no_development_suffix");
    SettingsUxChecks.Run(args[1], root, Owner, Require);
    var settings = new PcrLabyrinthSettings(firstOwner);
    Require(settings.IsSmartScoreRoute && settings.AutoScreening && settings.ScoreMaxRerolls == "9999" && settings.ScoreMaxRestarts == "2" && settings.CheckSettlement
        && settings.Difficulty == "5" && settings.TargetScore == "50000"
        && (bool?)settings.Snapshot()["reroll"] == true,
        "new_smart_route_protects_the_existing_game_and_screens_only_at_opening");
    settings.SelectedRoute = "稳定通关";
    Require(!settings.IsSmartScoreRoute && !settings.Reroll,
        "switching_to_stable_never_authorizes_discarding_current_progress");
    Require(!settings.Snapshot().ContainsKey("keep_old_run"), "restart_policy_does_not_change_old_batch_goal_snapshot");
    Require(!settings.ShowCredentials && settings.CredentialMask == '*', "fresh_credentials_masked");
    const string player = "98765432123456789", username = "fixture-CRED-username", password = "fixture-CRED-password";
    settings.ExpectedPlayerId = player;
    settings.Username = username;
    settings.Password = password;
    var file = config.GetConfigFilePath();
    Require(File.Exists(file), "credential_edit_persists_config_file: " + settings.CredentialsStatus);
    var stored = File.ReadAllText(file);
    Require(!stored.Contains(player) && !stored.Contains(username) && !stored.Contains(password), "all_three_values_absent_from_disk_plaintext");
    var ciphertext = config.GetValue(PcrLabyrinthSettings.CredentialsKey, "");
    Require(ciphertext.Length > 0 && JToken.Parse(stored)[PcrLabyrinthSettings.CredentialsKey]?.Type == JTokenType.String,
        "only_ciphertext_stored");
    var plaintext = ProtectedData.Unprotect(Convert.FromBase64String(ciphertext), null, DataProtectionScope.CurrentUser);
    try
    {
        var decoded = JObject.Parse(Encoding.UTF8.GetString(plaintext));
        Require((string?)decoded["expected_player_id"] == player && (string?)decoded["username"] == username
            && (string?)decoded["password"] == password, "windows_current_user_dpapi_roundtrip");
    }
    finally { CryptographicOperations.ZeroMemory(plaintext); }
    var loaded = Reload();
    Require(loaded.ExpectedPlayerId == player && loaded.Username == username && loaded.Password == password,
        "restart_restores_all_three_values");
    Require(!loaded.ShowCredentials && loaded.CredentialMask == '*', "restart_hides_credentials");
    loaded.ToggleCredentialsCommand.Execute(null);
    Require(loaded.ShowCredentials && loaded.CredentialMask == '\0' && loaded.CredentialsVisibilityText == "隐藏",
        "view_button_reveals_credentials");
    loaded.HideCredentials();
    Require(!loaded.ShowCredentials && loaded.CredentialMask == '*' && loaded.Username == username && loaded.Password == password,
        "start_switch_hide_keeps_credentials");
    var cacheRoot=PcrRuntimePaths.ResolveDataRepository(AppContext.BaseDirectory);
    var tokenSettings=new PcrLabyrinthSettings(Owner(new InstanceConfiguration("sdk-cache-only")));
    tokenSettings.ExpectedPlayerId=player; tokenSettings.Username=username; tokenSettings.Password=password;
    var cacheName=Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes("cn-bilibili\0"+player))).ToLowerInvariant()+".bin";
    var cacheFile=Path.Combine(cacheRoot,"data","auth",cacheName);
    Require(!File.Exists(cacheFile),"synthetic_sdk_cache_does_not_preexist");
    Directory.CreateDirectory(Path.GetDirectoryName(cacheFile)!);
    File.WriteAllBytes(cacheFile,protectedProbe);
    tokenSettings.Password=password+"-changed";
    Require(!File.Exists(cacheFile),"credential_change_removes_old_sdk_session");
    File.WriteAllBytes(cacheFile,protectedProbe);
    tokenSettings.DeleteAccount(); tokenSettings.DeleteAccount();
    Require(!File.Exists(cacheFile),"account_deletion_removes_sdk_session");
    settings.Difficulty = "invalid-draft";
    settings.Username = "fixture-CRED-after-invalid-draft";
    Require(Reload().Username == settings.Username, "credential_save_independent_of_invalid_task_draft");
    settings.Difficulty = "1";
    var before = File.ReadAllBytes(file);
    var previousCiphertext = config.GetValue(PcrLabyrinthSettings.CredentialsKey, "");
    using (var locked = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read))
    {
        settings.Password = "fixture-CRED-retry";
        Require(settings.CredentialsStatus.Contains("保存失败"), "failed_save_is_reported_without_secret");
        Require(File.ReadAllBytes(file).SequenceEqual(before), "failed_save_keeps_previous_file");
        Require(config.GetValue(PcrLabyrinthSettings.CredentialsKey, "") == previousCiphertext,
            "failed_save_keeps_previous_in_memory_ciphertext");
        Require(Reload().Password == password, "failed_save_preserves_restart_password");
    }
    settings.Save();
    Require(Reload().Password == "fixture-CRED-retry", "explicit_save_retries_pending_credentials");
    config.SetValueAndPersist(PcrLabyrinthSettings.CredentialsKey, "invalid-ciphertext-fixture");
    loaded = Reload();
    Require(loaded.ExpectedPlayerId == "" && loaded.Username == "" && loaded.Password == ""
        && loaded.CredentialsStatus.Contains("无法解密"), "invalid_ciphertext_is_not_exposed");
    loaded.Save();
    Require(InstanceConfiguration.ReadValueFromFile(fixtureId, PcrLabyrinthSettings.CredentialsKey)
        == "invalid-ciphertext-fixture", "task_save_preserves_unreadable_ciphertext");
    loaded.ExpectedPlayerId = player;
    loaded.Username = username;
    loaded.Password = password;
    Require(Reload().Password == password, "explicit_credential_edit_recovers_unreadable_ciphertext");
    var view = XDocument.Load(Path.Combine(args[1], "gui", "MFAAvalonia", "MFAAvalonia", "Pcr", "PcrLabyrinthView.axaml"));
    XNamespace avalonia = "https://github.com/avaloniaui";
    var inputs = view.Descendants(avalonia + "TextBox").Where(node => new[] { "ExpectedPlayerId", "Username", "Password" }
        .Any(name => ((string?)node.Attribute("Text"))?.Contains("LabyrinthSettings." + name + ",") == true)).ToArray();
    Require(inputs.Length == 3 && inputs.All(node => (string?)node.Attribute("PasswordChar")
        == "{Binding LabyrinthSettings.CredentialMask}"), "all_three_ui_fields_use_mask_binding");
    Require(view.Descendants(avalonia + "Button").Any(node => (string?)node.Attribute("Command")
        == "{Binding LabyrinthSettings.ToggleCredentialsCommand}"), "ui_view_button_is_connected");
    var liveOwner = Owner(new InstanceConfiguration(fixtureId));
    var liveView = new PcrLabyrinthView { DataContext = liveOwner };
    Dispatcher.UIThread.RunJobs();
    Require(!liveView.GetLogicalDescendants().OfType<CheckBox>().Any(control => control.Name == "KeepOldRunToggle"), "restart_toggle_removed");
    Require(!liveView.GetLogicalDescendants().OfType<CheckBox>().Any(control => control.Name == "SkipJoinAnimationSetupToggle")
        && !liveOwner.LabyrinthSettings.Snapshot().ContainsKey("skip_join_animation_setup"), "animation_setup_automatic");
    var liveInputs = liveView.GetLogicalDescendants().OfType<TextBox>()
        .Where(input => new[] { player, username, password }.Contains(input.Text)).ToArray();
    Require(liveInputs.Length == 3 && liveInputs.All(input => input.PasswordChar == '*'),
        "real_avalonia_controls_start_masked");
    liveOwner.LabyrinthSettings.ToggleCredentialsCommand.Execute(null);
    Dispatcher.UIThread.RunJobs();
    Require(liveInputs.All(input => input.PasswordChar == '\0'), "real_avalonia_view_action_reveals_all_fields");
    liveOwner.LabyrinthSettings.HideCredentials();
    Dispatcher.UIThread.RunJobs();
    Require(liveInputs.All(input => input.PasswordChar == '*'), "real_avalonia_hide_action_masks_all_fields");
    // 渠道与登录方式均由 channels.json 动态渲染；未适配渠道禁用并带 tips。
    var serverSelectorXml = view.Descendants(avalonia + "ComboBox").SingleOrDefault(node => (string?)node.Attribute("Name") == "ServerSelector");
    Require(serverSelectorXml is not null
        && ((string?)serverSelectorXml.Attribute("ItemsSource"))?.Contains("LabyrinthSettings.Servers") == true
        && view.Descendants(avalonia + "Setter").Any(setter => (string?)setter.Attribute("Property") == "IsEnabled"
            && (string?)setter.Attribute("Value") == "{ReflectionBinding IsEnabled}")
        && view.Descendants(avalonia + "Setter").Any(setter => (string?)setter.Attribute("Property") == "ToolTip.Tip"
            && (string?)setter.Attribute("Value") == "{ReflectionBinding DisplayTip}")
        && view.Descendants(avalonia + "Setter").Any(setter => (string?)setter.Attribute("Property") == "ToolTip.ShowOnDisabled"
            && (string?)setter.Attribute("Value") == "True"),
        "server_selector_binds_disabled_and_tips_from_catalog");
    var tokenSelector = view.Descendants(avalonia + "ComboBox").SingleOrDefault(node => (string?)node.Attribute("Name") == "TokenSourceSelector");
    Require(tokenSelector is not null
        && ((string?)tokenSelector.Attribute("ItemsSource"))?.Contains("LabyrinthSettings.AvailableLoginModes") == true
        && ((string?)tokenSelector.Attribute("SelectedItem"))?.Contains("LabyrinthSettings.SelectedLoginMode") == true
        && ((string?)tokenSelector.Attribute("IsEnabled"))?.Contains("LabyrinthSettings.CanChooseTokenSource") == true
        && ((string?)tokenSelector.Attribute("ToolTip.Tip"))?.Contains("LabyrinthSettings.LoginModeTip") == true,
        "device_token_selector_is_bound");
    Require(view.Descendants(avalonia + "Setter").Any(setter => (string?)setter.Attribute("Property") == "Opacity"
        && (string?)setter.Attribute("Value") == "{ReflectionBinding DisplayOpacity}"),
        "disabled_channel_style_uses_configured_opacity");
    Require(PcrAccountChannelCatalog.Channels.Select(channel => channel.Id).SequenceEqual(new[] {
                "cn-bilibili", "cn-tencent", "cn-oppo", "cn-xiaomi", "cn-huawei", "cn-vivo", "cn-aligames", "cn-4399", "cn-mumu" })
        && PcrAccountChannelCatalog.Modes.Select(mode => mode.Id).SequenceEqual(new[] {
                PcrAccountChannelCatalog.AccountPassword, PcrAccountChannelCatalog.DeviceToken })
        && PcrAccountChannelCatalog.Modes.All(mode => !string.IsNullOrWhiteSpace(mode.Label) && !string.IsNullOrWhiteSpace(mode.Tip))
        && PcrAccountChannelCatalog.Find("cn-bilibili") is { IsEnabled: true, SupportsPassword: true, SupportsDeviceToken: true }
        && PcrAccountChannelCatalog.Find("cn-tencent") is { IsEnabled: true, SupportsPassword: false, SupportsDeviceToken: true }
        && PcrAccountChannelCatalog.Find("cn-oppo") is { IsEnabled: true, SupportsPassword: false, SupportsDeviceToken: true }
        && PcrAccountChannelCatalog.Channels.Where(channel => !channel.IsEnabled).All(channel =>
            channel.Id is not ("cn-bilibili" or "cn-tencent" or "cn-oppo") && !channel.SupportsPassword && !string.IsNullOrWhiteSpace(channel.Tip)),
        "channel_catalog_loaded_from_json");
    var liveServerSelector = liveView.GetLogicalDescendants().OfType<ComboBox>().Single(control => control.Name == "ServerSelector");
    var liveServers = liveServerSelector.Items.OfType<PcrLabyrinthServer>().ToArray();
    Require(liveServers.Length == 9 && liveServers.Count(server => server.IsEnabled) == 3
        && liveServers.Take(3).All(server => server.IsEnabled) && liveServers.Skip(3).All(server => !server.IsEnabled)
        && liveServers[0].DisplayOpacity == 1.0 && liveServers[3].DisplayOpacity < 0.6,
        "server_selector_renders_config_channels");
    liveServerSelector.SetCurrentValue(ComboBox.SelectedItemProperty, liveServers.Single(server => server.Id == "cn-xiaomi"));
    Dispatcher.UIThread.RunJobs();
    Require(liveOwner.LabyrinthSettings.Server == "cn-bilibili",
        "disabled_channel_cannot_be_selected_from_dropdown");
    Require(new[] { "UsernameInput", "PasswordInput" }.All(name => view.Descendants(avalonia + "TextBox")
            .Single(node => (string?)node.Attribute("Name") == name).Ancestors()
            .Any(ancestor => (string?)ancestor.Attribute("IsVisible") == "{Binding LabyrinthSettings.UsePasswordLogin}")),
        "password_inputs_hidden_in_device_mode");
    var deviceConfig = new InstanceConfiguration("pcr-device-token-check");
    var deviceSettings = new PcrLabyrinthSettings(Owner(deviceConfig));
    Require(deviceSettings.LoginMode == PcrAccountChannelCatalog.AccountPassword
        && deviceSettings.SelectedLoginMode?.Id == PcrAccountChannelCatalog.AccountPassword
        && deviceSettings.AvailableLoginModes.Count == 2 && deviceSettings.TokenSource == deviceSettings.TokenSources[0] && !deviceSettings.UseDeviceToken
        && deviceSettings.UsePasswordLogin && deviceSettings.CanUseDeviceToken
        && deviceSettings.CanUsePasswordLogin && deviceSettings.CanChooseTokenSource
        && deviceSettings.DeviceTokenReaderAvailable, "bilibili_defaults_to_optional_password_login");
    var adbFixture = Path.Combine(root, "device-adb.exe");
    File.WriteAllBytes(adbFixture, Array.Empty<byte>());
    var animationConfig = new InstanceConfiguration("pcr-legacy-animation-check");
    var legacyAnimation = deviceSettings.Snapshot();
    legacyAnimation["skip_join_animation_setup"] = true;
    legacyAnimation["difficulty"] = 5;
    animationConfig.SetValueAndPersist(PcrLabyrinthSettings.Key, legacyAnimation.ToString(Newtonsoft.Json.Formatting.None));
    var automaticAnimation = new PcrLabyrinthSettings(Owner(animationConfig));
    automaticAnimation.Save();
    Require(automaticAnimation.Difficulty == "5"
        && !JObject.Parse(animationConfig.GetValue(PcrLabyrinthSettings.Key, "")).ContainsKey("skip_join_animation_setup"),
        "legacy_skip_removed_on_save_without_resetting_difficulty");
    deviceSettings.ExpectedPlayerId = player;
    deviceSettings.Username = username;
    deviceSettings.Password = password;
    var passwordRequest = deviceSettings.BuildStartRequest(adbFixture, "127.0.0.1:5555", false, false);
    Require(passwordRequest["token_source"] == null && (string?)passwordRequest["credentials"]?["password"] == password,
        "password_login_request_keeps_credentials_and_has_no_device_source");
    deviceSettings.SelectedLoginMode = deviceSettings.AvailableLoginModes.Single(mode => mode.Id == PcrAccountChannelCatalog.DeviceToken);
    Require(deviceSettings.UseDeviceToken && !deviceSettings.UsePasswordLogin
        && deviceSettings.Username == username && deviceSettings.Password == password,
        "device_token_switch_preserves_plaintext_credentials");
    var deviceRequest = deviceSettings.BuildStartRequest(adbFixture, "127.0.0.1:5555", false, false);
    Require(!passwordRequest.ContainsKey("skip_join_animation_setup") && !deviceRequest.ContainsKey("skip_join_animation_setup"),
        "account_requests_do_not_forward_skip_animation");
    Require((string?)deviceRequest["token_source"] == "device" && deviceRequest["credentials"] == null
        && (long?)deviceRequest["account_id"] == long.Parse(player),
        "device_request_has_no_credentials_and_keeps_player_id");
    var deviceStored = ProtectedData.Unprotect(Convert.FromBase64String(
        deviceConfig.GetValue(PcrLabyrinthSettings.CredentialsKey, "")), null, DataProtectionScope.CurrentUser);
    try
    {
        var decodedDevice = JObject.Parse(Encoding.UTF8.GetString(deviceStored));
        Require((string?)decodedDevice["expected_player_id"] == player && (string?)decodedDevice["username"] == username
            && (string?)decodedDevice["password"] == password, "device_mode_preserves_encrypted_credentials");
    }
    finally { CryptographicOperations.ZeroMemory(deviceStored); }
    var deviceReload = new PcrLabyrinthSettings(Owner(deviceConfig));
    Require(deviceReload.UseDeviceToken && deviceReload.ExpectedPlayerId == player
        && deviceReload.Username == username && deviceReload.Password == password,
        "device_token_choice_and_saved_credentials_survive_restart");
    deviceReload.LoginMode = PcrAccountChannelCatalog.AccountPassword;
    var restoredRequest = deviceReload.BuildStartRequest(adbFixture, "127.0.0.1:5555", false, false);
    Require(deviceReload.UsePasswordLogin && deviceReload.Username == username && deviceReload.Password == password
        && restoredRequest["token_source"] == null
        && (string?)restoredRequest["credentials"]?["username"] == username
        && (string?)restoredRequest["credentials"]?["password"] == password,
        "switching_back_to_password_restores_original_credentials");
    deviceReload.LoginMode = PcrAccountChannelCatalog.DeviceToken;
    Require(deviceReload.UseDeviceToken && deviceReload.Username == username && deviceReload.Password == password,
        "switching_back_to_device_keeps_saved_credentials");
    var tencentConfig = new InstanceConfiguration("pcr-tencent-device-token-check");
    var tencentSettings = new PcrLabyrinthSettings(Owner(tencentConfig));
    tencentSettings.Server = "cn-tencent";
    Require(tencentSettings.UseDeviceToken && !tencentSettings.UsePasswordLogin
        && !tencentSettings.CanUsePasswordLogin && !tencentSettings.CanChooseTokenSource
        && tencentSettings.CanUseDeviceToken && tencentSettings.DeviceTokenReaderAvailable
        && tencentSettings.SelectedLoginMode?.Id == PcrAccountChannelCatalog.DeviceToken
        && tencentSettings.AvailableLoginModes.Count == 1 && tencentSettings.TokenSources.Length == 1
        && tencentSettings.Username == "" && tencentSettings.Password == "",
        "tencent_channel_forces_device_token");
    tencentSettings.LoginMode = PcrAccountChannelCatalog.AccountPassword;
    Require(tencentSettings.UseDeviceToken && !tencentSettings.UsePasswordLogin
        && !tencentSettings.CanUsePasswordLogin, "non_bilibili_cannot_switch_to_password_login");
    tencentSettings.ExpectedPlayerId = player;
    var tencentRequest = tencentSettings.BuildStartRequest(adbFixture, "127.0.0.1:5555", false, false);
    Require((string?)tencentRequest["server"] == "cn-tencent"
        && (string?)tencentRequest["token_source"] == "device" && tencentRequest["credentials"] == null
        && (long?)tencentRequest["account_id"] == long.Parse(player),
        "tencent_device_request_has_no_credentials_and_keeps_player_id");
    var tencentReload = new PcrLabyrinthSettings(Owner(tencentConfig));
    Require(tencentReload.Server == "cn-tencent" && tencentReload.UseDeviceToken
        && tencentReload.CanUseDeviceToken && !tencentReload.CanUsePasswordLogin
        && tencentReload.ExpectedPlayerId == player && tencentReload.Password == "",
        "tencent_device_token_and_player_id_survive_restart");
    var disabledServer = PcrLabyrinthServer.All.Single(item => item.Id == "cn-aligames");
    Require(!disabledServer.IsEnabled && !string.IsNullOrWhiteSpace(disabledServer.Tip)
        && disabledServer.Tip.Contains("暂不可选择"), "unadapted_channel_is_disabled_with_tip");
    foreach (var candidateSettings in new[] { tencentSettings, deviceReload, deviceSettings }) {
        var previousServer = candidateSettings.Server;
        candidateSettings.SelectedServer = disabledServer;
        Dispatcher.UIThread.RunJobs();
        Require(candidateSettings.Server == previousServer && candidateSettings.UseDeviceToken && !candidateSettings.UsePasswordLogin,
            "disabled_channel_selection_is_rejected");
    }
    var migrationConfig = new InstanceConfiguration("pcr-channel-password-migration");
    var migrationSettings = new PcrLabyrinthSettings(Owner(migrationConfig));
    migrationSettings.ExpectedPlayerId = player;
    migrationSettings.Username = username;
    migrationSettings.Password = password;
    Require(migrationSettings.UsePasswordLogin, "bilibili_password_mode_before_channel_migration");
    migrationSettings.Server = "cn-tencent";
    migrationSettings.ExpectedPlayerId = player;
    var migratedRequest = migrationSettings.BuildStartRequest(adbFixture, "127.0.0.1:5555", false, false);
    Require(migrationSettings.UseDeviceToken && !migrationSettings.UsePasswordLogin
        && !migrationSettings.CanUsePasswordLogin && migrationSettings.Username == "" && migrationSettings.Password == ""
        && (string?)migratedRequest["server"] == "cn-tencent"
        && (string?)migratedRequest["token_source"] == "device" && migratedRequest["credentials"] == null,
        "channel_switch_forces_device_and_clears_password");
    var migrationStored = ProtectedData.Unprotect(Convert.FromBase64String(
        migrationConfig.GetValue(PcrLabyrinthSettings.CredentialsKey, "")), null, DataProtectionScope.CurrentUser);
    try
    {
        var decodedMigration = JObject.Parse(Encoding.UTF8.GetString(migrationStored));
        Require((string?)decodedMigration["username"] == "" && (string?)decodedMigration["password"] == "",
            "channel_forced_device_rewrites_saved_credentials_without_password");
    }
    finally { CryptographicOperations.ZeroMemory(migrationStored); }
    // 设备令牌模式切换时立即做 root 预检（注入假 runner，不访问真实 ADB）。
    var rootRunnerField = typeof(PcrLabyrinthSettings).GetField("rootCheckRunner", fields);
    var currentDeviceField = typeof(TaskQueueViewModel).GetField("_currentDevice", fields);
    Require(rootRunnerField is not null && currentDeviceField is not null, "root_check_test_seams_available");
    var rootAdbDirectory = Path.Combine(root, "root-check-adb");
    Directory.CreateDirectory(rootAdbDirectory);
    var rootAdbFixture = Path.Combine(rootAdbDirectory, "adb.exe");
    File.WriteAllBytes(rootAdbFixture, Array.Empty<byte>());
    object SyntheticRootDevice() => new MaaFramework.Binding.AdbDeviceInfo("synthetic-root-device", rootAdbFixture,
        "127.0.0.1:5555", (MaaFramework.Binding.AdbScreencapMethods)0, (MaaFramework.Binding.AdbInputMethods)0, "{}");
    var noTargetSettings = new PcrLabyrinthSettings(Owner(new InstanceConfiguration("pcr-root-no-target")));
    noTargetSettings.LoginMode = PcrAccountChannelCatalog.DeviceToken;
    Require(noTargetSettings.UseDeviceToken
        && noTargetSettings.CredentialsStatus.Contains("请先在设备栏选择有效的 ADB 目标"),
        "root_check_without_target_is_explained");
    var rootSeen = new List<(string Adb, string Serial)>();
    var rootOwner = Owner(new InstanceConfiguration("pcr-root-precheck"));
    currentDeviceField!.SetValue(rootOwner, SyntheticRootDevice());
    var rootSettings = new PcrLabyrinthSettings(rootOwner);
    rootRunnerField!.SetValue(rootSettings, new Func<string, string, CancellationToken, Task<PcrRootCheckResult>>(
        (adb, serial, token) => {
            rootSeen.Add((adb, serial));
            return Task.FromResult(new PcrRootCheckResult(PcrRootCheckResult.RootUnavailable,
                "无法获得模拟器的 root 权限；请在模拟器设置里开启 root 后重试。"));
        }));
    rootSettings.Server = "cn-tencent";
    Require(rootSettings.UseDeviceToken && rootSeen.Count == 1
        && rootSeen[0] == (rootAdbFixture, "127.0.0.1:5555")
        && rootSettings.CredentialsStatus.Contains("无法获得模拟器的 root 权限"),
        "root_check_runs_immediately_on_device_token_switch");
    var rootedOwner = Owner(new InstanceConfiguration("pcr-root-precheck-ok"));
    currentDeviceField.SetValue(rootedOwner, SyntheticRootDevice());
    var rootedSettings = new PcrLabyrinthSettings(rootedOwner);
    rootRunnerField.SetValue(rootedSettings, new Func<string, string, CancellationToken, Task<PcrRootCheckResult>>(
        (adb, serial, token) => Task.FromResult(new PcrRootCheckResult(PcrRootCheckResult.Rooted,
            "已检测到模拟器 root 权限；开始任务时仍会再次检查。"))));
    rootedSettings.LoginMode = PcrAccountChannelCatalog.DeviceToken;
    Require(rootedSettings.CredentialsStatus.Contains("已检测到模拟器 root 权限"),
        "root_check_success_is_reported_inline");
    rootedSettings.Server = "cn-tencent";
    Require(rootedSettings.CredentialsStatus.Contains("已检测到模拟器 root 权限"),
        "root_check_reruns_when_device_mode_stays_active_across_server_switch");
    var staleGate = new TaskCompletionSource<PcrRootCheckResult>(TaskCreationOptions.RunContinuationsAsynchronously);
    var staleOwner = Owner(new InstanceConfiguration("pcr-root-precheck-stale"));
    currentDeviceField.SetValue(staleOwner, SyntheticRootDevice());
    var staleSettings = new PcrLabyrinthSettings(staleOwner);
    rootRunnerField.SetValue(staleSettings, new Func<string, string, CancellationToken, Task<PcrRootCheckResult>>(
        (adb, serial, token) => staleGate.Task));
    staleSettings.LoginMode = PcrAccountChannelCatalog.DeviceToken;
    Require(staleSettings.CredentialsStatus == "正在检查所选模拟器的 root 权限…",
        "root_check_pending_state_is_visible");
    staleSettings.LoginMode = PcrAccountChannelCatalog.AccountPassword;
    staleGate.SetResult(new PcrRootCheckResult(PcrRootCheckResult.RootUnavailable,
        "无法获得模拟器的 root 权限；请在模拟器设置里开启 root 后重试。"));
    for (var pump = 0; pump < 20; pump++) { Dispatcher.UIThread.RunJobs(); Thread.Sleep(5); }
    Dispatcher.UIThread.RunJobs();
    Require(staleSettings.UsePasswordLogin && staleSettings.CredentialsStatus.Contains("已切换到账号密码登录")
        && !staleSettings.CredentialsStatus.Contains("无法获得模拟器的 root 权限"),
        "root_check_result_is_discarded_after_switching_back_to_password");
    // 开局三人候选：图鉴/公会名单/内嵌布局/保存格式；不连接设备，也不读游戏设置。
    PcrLabyrinthCharacterCatalog.UseRepositoryRoot(args[1]);
    var rosterConfig = new InstanceConfiguration("pcr-labyrinth-rosters");
    var rosterOwner = Owner(rosterConfig);
    var rosterSettings = new PcrLabyrinthSettings(rosterOwner);
    var catalog = rosterSettings.CharacterCatalog;
    Require(catalog.Guilds.Count == 10, "opening_catalog_has_ten_guilds");
    var expectedGuildSizes = new[] { 18, 16, 15, 12, 9, 13, 17, 11, 14, 17 };
    Require(catalog.Guilds.Select(guild => guild.Characters.Count).SequenceEqual(expectedGuildSizes),
        "opening_catalog_guild_sizes: " + string.Join(",", catalog.Guilds.Select(guild => guild.Characters.Count)));
    Require(catalog.Guilds.Select(guild => guild.Name).SequenceEqual(new[] {
            "美食殿堂", "破晓之星", "咲恋救济院", "王宫骑士团", "拉比林斯",
            "慈乐之音", "恶魔伪王国军", "伊丽莎白牧场", "墨丘利财团", "暮光流星群" }),
        "opening_catalog_guild_names");
    var rosterCharacters = catalog.Guilds.SelectMany(guild => guild.Characters).ToArray();
    Require(rosterCharacters.Select(character => character.Id).Distinct().Count() == rosterCharacters.Length,
        "opening_catalog_units_unique_across_guilds");
    Require(rosterCharacters.All(character => character.IconPath is not null && File.Exists(character.IconPath)),
        "opening_catalog_units_have_icon_files");
    Require(catalog.Guilds[0].Characters.Any(character => character.Id == "1075" && character.Name.Contains("佩可莉姆")),
        "opening_catalog_contains_guild_one_default");
    Require(catalog.Guilds[0].Characters.Select(character => character.Id)
            .SequenceEqual(new[] { "1060", "1078", "1120", "1211", "1272", "1059", "1076", "1119", "1155", "1253",
                "1058", "1075", "1118", "1210", "1279", "1064", "1207", "1351" }),
        "opening_catalog_guild_one_matches_game_screenshot");
    var iconProbe = catalog.Guilds[0].Characters[0].Icon;
    Require(iconProbe is null || iconProbe.PixelSize.Width == 128, "opening_catalog_icon_probe");
    // 内置默认候选与公会附赠角色只用于 GUI 回显；未自定义时 Python 使用同一份默认（Python 回归校验一致）。
    Require(catalog.Guilds.Sum(guild => guild.Defaults.Count) == 30
        && catalog.Guilds.All(guild => guild.Defaults.Count == 3 && guild.Defaults.All(slot => slot.Count > 0)),
        "opening_catalog_builtin_defaults_cover_three_slots_per_guild");
    Require(catalog.Guilds[1].Defaults[1].SequenceEqual(new[] { "1088", "1002" }),
        "opening_catalog_new_year_yui_before_yui");
    Require(catalog.Guilds[7].Defaults.All(slot => slot.Count == 1)
        && catalog.Guilds[7].Defaults.Select(slot => slot[0]).SequenceEqual(new[] { "1033", "1026", "1038" }),
        "opening_catalog_elizabeth_park_mahiru_rin_shiori");
    Require(catalog.Guilds[1].Defaults[2].SequenceEqual(new[] { "1003", "1801", "1225" }),
        "opening_catalog_upstream_defaults_parsed: " + string.Join(",", catalog.Guilds[1].Defaults[2]));
    Require(catalog.Guilds[4].Granted.SequenceEqual(new[] { "1068" })
        && catalog.Guilds.Where(guild => guild.GuildId != 5).All(guild => guild.Granted.Count == 0),
        "opening_catalog_granted_character_parsed");
    Require(catalog.DisplayName("1801").Contains("日和") && catalog.DisplayName("9999") == "9999",
        "opening_catalog_default_plan_names_resolve");
    // strategy 快照携带每个公会的完整角色 ID 名单（guild_units），供 Python 做名单限定的整页一对一分配；
    // 该字段只由图鉴生成，不写回加载路径。
    var snapshotStrategy = rosterSettings.Snapshot()["strategy"] as JObject;
    var snapshotGuildUnits = snapshotStrategy?["guild_units"] as JObject;
    Require(snapshotGuildUnits is not null && snapshotGuildUnits.Count == 10,
        "guild_units_snapshot_has_ten_guilds: " + snapshotStrategy?["guild_units"]?.ToString(Newtonsoft.Json.Formatting.None));
    Require(snapshotGuildUnits!.Properties().Select(property => property.Name).SequenceEqual(new[] { "1", "2", "3", "4", "5", "6", "7", "8", "9", "10" }),
        "guild_units_snapshot_keys_are_guild_ids");
    var snapshotGuildArrays = snapshotGuildUnits.Properties().Select(property => property.Value as JArray).ToArray();
    Require(snapshotGuildArrays.All(array => array is not null)
        && snapshotGuildArrays.Select(array => array!.Count).SequenceEqual(expectedGuildSizes),
        "guild_units_snapshot_guild_sizes: " + string.Join(",", snapshotGuildArrays.Select(array => array?.Count)));
    Require(snapshotGuildArrays.Select((array, index) => array!.Values<string>()
            .SequenceEqual(catalog.Guilds[index].Characters.Select(character => character.Id))).All(matches => matches),
        "guild_units_snapshot_matches_catalog");
    var snapshotGuildIds = snapshotGuildArrays.SelectMany(array => array!.Values<string>()).ToArray();
    Require(snapshotGuildIds.Length == expectedGuildSizes.Sum() && snapshotGuildIds.Distinct().Count() == snapshotGuildIds.Length,
        "guild_units_snapshot_ids_unique_across_guilds: " + snapshotGuildIds.Length);
    // 1–10 号公会三个槽位留空都等于由引擎自动选人。
    var newGuildConfig = new InstanceConfiguration("pcr-labyrinth-new-guild-roster");
    var newGuildSettings = new PcrLabyrinthSettings(Owner(newGuildConfig));
    Require(newGuildSettings.Goals.Select(goal => goal.GuildId).SequenceEqual(Enumerable.Range(1, 10)),
        "opening_goals_cover_guild_ids_one_to_ten");
    Require(newGuildSettings.Goals.Select(goal => goal.Name).SequenceEqual(new[] {
            "美食殿堂", "破晓之星", "咲恋救济院", "王宫骑士团", "拉比林斯",
            "慈乐之音", "恶魔伪王国军", "伊丽莎白牧场", "墨丘利财团", "暮光流星群" }),
        "opening_goal_names_match_guild_selection_order");
    foreach (var newGoal in newGuildSettings.Goals)
    {
        var wasEnabled = newGoal.Enabled;
        newGoal.Enabled = true;
        Require(newGuildSettings.Snapshot()["strategy"]?["opening_rosters"] is JObject { Count: 0 },
            "opening_empty_slots_keep_upstream_default_for_guild_" + newGoal.GuildId);
        newGoal.Enabled = wasEnabled;
    }
    // 未自定义时 GUI 回显内置默认：逐槽列出备用角色，5 号公会显示附赠角色。
    var defaultPlanGoal = newGuildSettings.Goals[1];
    Require(defaultPlanGoal.PlanLabel == "自动选人 · 备用阵容" && defaultPlanGoal.UsingBuiltInPlan && !defaultPlanGoal.HasCustomRoster,
        "opening_builtin_plan_label_for_empty_slots");
    Require(defaultPlanGoal.DefaultPlanText.Contains("怜") && defaultPlanGoal.DefaultPlanText.Contains("优衣")
        && defaultPlanGoal.DefaultPlanText.Contains("日和莉（公主）（当前公会不可选）")
        && defaultPlanGoal.DefaultPlanText.Split("；").Length == 3,
        "opening_builtin_default_plan_echo: " + defaultPlanGoal.DefaultPlanText);
    Require(!defaultPlanGoal.HasGrantedText, "opening_guild_without_grant_has_no_granted_echo");
    var grantedGoal = newGuildSettings.Goals[4];
    Require(grantedGoal.HasGrantedText && grantedGoal.GrantedText.Contains("菈比莉斯塔"),
        "opening_guild_five_granted_character_echo: " + grantedGoal.GrantedText);
    // 6 号公会选满三个槽位后可以正常保存、重开与开始。
    var newGuildGoal = newGuildSettings.Goals[5];
    Require(!newGuildGoal.DefaultPlanText.Contains("不可选"),
        "opening_default_plan_marks_only_unselectable: " + newGuildGoal.DefaultPlanText);
    Require(newGuildGoal.Pool.Count == 13, "opening_guild_six_pool_size: " + newGuildGoal.Pool.Count);
    var newGuildPicks = newGuildGoal.Pool.Take(3).Select(character => character.Id).ToArray();
    newGuildGoal.Pool.First(character => character.Id == newGuildPicks[0]).ToggleCommand!.Execute(null);
    Require(newGuildGoal.PlanLabel == "已自定义" && !newGuildGoal.UsingBuiltInPlan,
        "opening_custom_plan_label_after_pick: " + newGuildGoal.PlanLabel);
    Require(newGuildSettings.Status.Contains("三个槽位都至少选择一个角色"),
        "opening_new_guild_partial_pick_blocked: " + newGuildSettings.Status);
    foreach (var id in newGuildPicks.Skip(1))
        newGuildGoal.Pool.First(character => character.Id == id).ToggleCommand!.Execute(null);
    newGuildGoal.Enabled = true;
    newGuildSettings.Save();
    Require(!newGuildSettings.Status.StartsWith("保存失败"), "opening_new_guild_roster_saves: " + newGuildSettings.Status);
    var savedNewGuild = JObject.Parse(newGuildConfig.GetValue(PcrLabyrinthSettings.Key, ""));
    Require(savedNewGuild["goals"] is JArray savedNewGoals
        && savedNewGoals.OfType<JObject>().Any(row => (int?)row["guild_id"] == 6),
        "opening_new_guild_goal_saved_as_goal");
    var savedNewRoster = savedNewGuild["strategy"]?["opening_rosters"]?["6"] as JArray;
    Require(savedNewRoster is not null && savedNewRoster.Count == 3
        && string.Join("/", savedNewRoster.Select(slot => string.Join(",", slot.Values<string>()))) == string.Join("/", newGuildPicks),
        "opening_new_guild_roster_saved: " + savedNewRoster);
    var restoredNewGuild = new PcrLabyrinthSettings(Owner(newGuildConfig));
    Require(restoredNewGuild.Goals[5].Enabled && restoredNewGuild.Goals[5].HasCustomRoster
        && restoredNewGuild.Goals[5].Slots.SelectMany(slot => slot.Candidates).Select(character => character.Id).SequenceEqual(newGuildPicks),
        "opening_new_guild_roster_restored: " + string.Join("/", restoredNewGuild.Goals[5].Slots.Select(slot => slot.HeaderText)));
    Require(restoredNewGuild.Snapshot()["strategy"]?["opening_rosters"]?["6"] is JArray,
        "opening_new_guild_roster_snapshot_after_restore");
    var rosterView = new PcrLabyrinthView { DataContext = rosterOwner };
    Dispatcher.UIThread.RunJobs();
    var rosterXaml = XDocument.Load(Path.Combine(args[1], "gui", "MFAAvalonia", "MFAAvalonia", "Pcr", "PcrLabyrinthView.axaml"));
    XNamespace xaml = "https://github.com/avaloniaui";
    string[] ClassesOf(XElement node) => ((string?)node.Attribute("Classes"))?.Split(' ', StringSplitOptions.RemoveEmptyEntries) ?? [];
    var rosterExpanderNodes = rosterXaml.Descendants(xaml + "Expander")
        .Where(node => Visible((string?)node.Attribute("Header")) == "各公会开局三人候选").ToArray();
    Require(rosterExpanderNodes.Length == 1, "opening_roster_expander_present");
    var rosterExpanderNode = rosterExpanderNodes[0];
    Require(rosterExpanderNode.Descendants(xaml + "Border").Any(node => ClassesOf(node).Contains("OpeningSlotBox")),
        "opening_slot_boxes_in_view");
    Require(rosterExpanderNode.Descendants(xaml + "Button").Any(node =>
            ClassesOf(node).Contains("CandidateChip") && (string?)node.Attribute("Command") == "{Binding ToggleCommand}"),
        "opening_candidate_chips_bound_in_view");
    Require(rosterExpanderNode.Descendants(xaml + "ItemsControl").Any(node => (string?)node.Attribute("ItemsSource") == "{Binding Slots}"),
        "opening_slots_bound_in_view");
    Require(rosterExpanderNode.Descendants(xaml + "ItemsControl").Any(node => (string?)node.Attribute("ItemsSource") == "{Binding Pool}"),
        "opening_pool_bound_in_view");
    Require(rosterExpanderNode.Descendants(xaml + "TextBlock").Any(node => (string?)node.Attribute("Text") == "{Binding PlanLabel}"),
        "opening_builtin_plan_label_bound_in_view");
    Require(rosterExpanderNode.Descendants(xaml + "TextBlock").Any(node => (string?)node.Attribute("Text") == "{Binding DefaultPlanText}"),
        "opening_builtin_default_plan_bound_in_view");
    Require(rosterExpanderNode.Descendants(xaml + "TextBlock").Any(node => (string?)node.Attribute("Text") == "{Binding GrantedText}"),
        "opening_granted_character_bound_in_view");
    Require(!rosterExpanderNode.Descendants(xaml + "TextBox").Any(), "opening_no_text_input_in_roster_ui");
    Require(!rosterExpanderNode.Descendants().Any(node => (string?)node.Attribute("Name") == "OpeningPickerPanel"),
        "opening_popup_removed_from_view");
    Require(rosterExpanderNode.Descendants(xaml + "TextBlock").Any(node =>
            Visible((string?)node.Attribute("Text")).Contains("自动选人。下方显示备用阵容")),
        "opening_default_roster_hint_in_view");
    Require(rosterSettings.Goals.Sum(goal => goal.Slots.Count) == 30, "opening_goals_have_three_slots_each");
    Require(rosterSettings.Goals.Select(goal => goal.Pool.Count).SequenceEqual(expectedGuildSizes),
        "opening_goal_pools_match_guild_sizes");
    var dawn = rosterSettings.Goals.Single(goal => goal.GuildId == 2);
    var christmasYui = dawn.Pool.Single(character => character.Id == "1364");
    Require(christmasYui.Name.Contains("优衣") && snapshotGuildArrays[1]!.Values<string>().Contains("1364"),
        "opening_christmas_yui_in_picker_and_snapshot");
    christmasYui.ToggleCommand!.Execute(null);
    Require(dawn.Slots[0].Candidates.Single().Id == "1364", "opening_christmas_yui_selectable");
    christmasYui.ToggleCommand!.Execute(null);
    Require(dawn.UsingBuiltInPlan, "opening_christmas_yui_removed_restores_defaults");
    var rosterGoal = rosterSettings.Goals[0];
    PcrLabyrinthCharacter Pick(string id) => rosterGoal.Pool.First(character => character.Id == id);
    Require(rosterGoal.Slots.All(slot => slot.IsEmpty) && rosterGoal.Slots.All(slot => slot.HeaderText == "未选"),
        "opening_slots_start_empty");
    Pick("1075").ToggleCommand!.Execute(null);
    Require(rosterGoal.Slots[0].Candidates.Count == 1 && rosterGoal.Slots[0].Candidates[0].Id == "1075"
        && rosterGoal.Slots[0].HeaderText.Contains("佩可莉姆（夏日）"), "opening_pick_fills_first_slot");
    Require(Pick("1075").IsSelected && Pick("1075").Badge == "1", "opening_picked_chip_marked_with_slot");
    Pick("1351").ToggleCommand!.Execute(null);
    Pick("1059").ToggleCommand!.Execute(null);
    Require(rosterGoal.Slots[1].Candidates.Single().Id == "1351" && rosterGoal.Slots[2].Candidates.Single().Id == "1059",
        "opening_pick_fills_three_slots");
    Pick("1060").ToggleCommand!.Execute(null);
    Require(rosterGoal.HasRosterHint && rosterGoal.Slots.All(slot => slot.Candidates.Count == 1), "opening_fourth_pick_rejected");
    Pick("1075").ToggleCommand!.Execute(null);
    Require(rosterGoal.Slots[0].IsEmpty && !Pick("1075").IsSelected && !rosterGoal.HasRosterHint, "opening_toggle_removes_pick");
    Pick("1075").ToggleCommand!.Execute(null);
    Require(rosterGoal.Slots[0].Candidates.Single().Id == "1075", "opening_refill_after_remove");
    rosterSettings.Save();
    var savedRosterJson = JObject.Parse(rosterConfig.GetValue(PcrLabyrinthSettings.Key, ""))["strategy"]?["opening_rosters"] as JObject;
    Require(savedRosterJson?["1"] is JArray savedSlots && savedSlots.Count == 3
        && string.Join("/", savedSlots.Select(slot => string.Join(",", slot.Values<string>()))) == "1075/1351/1059",
        "opening_roster_saved_legacy_format: " + savedRosterJson);
    var savedGuildUnits = JObject.Parse(rosterConfig.GetValue(PcrLabyrinthSettings.Key, ""))["strategy"]?["guild_units"] as JObject;
    Require(savedGuildUnits is not null && savedGuildUnits.Count == 10,
        "guild_units_persisted_in_saved_strategy: " + savedGuildUnits?.ToString(Newtonsoft.Json.Formatting.None));
    var restored = new PcrLabyrinthSettings(Owner(rosterConfig));
    Require(restored.Goals[0].Slots.Select(slot => string.Join(",", slot.Candidates.Select(character => character.Name)))
            .SequenceEqual(new[] { "佩可莉姆（夏日）", "雪菲（夏日）", "可可萝" }),
        "opening_roster_restored_names: " + string.Join(" / ", restored.Goals[0].Slots.Select(slot => slot.HeaderText)));
    var restoredPool = restored.Goals[0].Pool;
    Require(restoredPool.First(character => character.Id == "1075") is { IsSelected: true, Badge: "1" }
        && restoredPool.First(character => character.Id == "1351") is { IsSelected: true, Badge: "2" }
        && restoredPool.First(character => character.Id == "1059") is { IsSelected: true, Badge: "3" },
        "opening_roster_restored_chips_highlighted");
    foreach (var id in new[] { "1075", "1351", "1059" })
        restored.Goals[0].Pool.First(character => character.Id == id).ToggleCommand!.Execute(null);
    Dispatcher.UIThread.RunJobs();
    restored.Save();
    var clearedRosterJson = JObject.Parse(rosterConfig.GetValue(PcrLabyrinthSettings.Key, ""));
    Require(clearedRosterJson["strategy"]?["opening_rosters"] is JObject { Count: 0 },
        "opening_roster_cleared_saved_empty: "
        + clearedRosterJson["strategy"]?["opening_rosters"]?.ToString(Newtonsoft.Json.Formatting.None)
        + " slots=" + string.Join(",", restored.Goals.Select(goal => string.Join("|", goal.Slots.Select(slot => slot.Candidates.Count)))));
    // 旧配置的多候选优先级仍可读取、逐个移除，并按原顺序保存。
    var legacyRosterConfig = new InstanceConfiguration("pcr-labyrinth-legacy-roster");
    legacyRosterConfig.SetValueAndPersist(PcrLabyrinthSettings.Key,
        new JObject { ["goals"] = new JArray(new JObject { ["guild_id"] = 3, ["clears"] = 1 }),
            ["strategy"] = new JObject { ["opening_rosters"] = new JObject {
                ["3"] = new JArray(new JArray("1025", "1077"), new JArray("1121"), new JArray("1308")) } } }.ToString(Newtonsoft.Json.Formatting.None));
    var legacyRoster = new PcrLabyrinthSettings(Owner(legacyRosterConfig));
    var legacyGoal = legacyRoster.Goals[2];
    Require(legacyGoal.Slots[0].Candidates.Select(character => character.Id).SequenceEqual(new[] { "1025", "1077" })
        && legacyGoal.Slots[0].HeaderText.Contains("铃莓") && legacyGoal.Slots[0].HeaderText.Contains("铃莓（夏日）"),
        "opening_legacy_priority_list_read");
    Require(legacyGoal.Slots[0].Candidates[0].ToggleCommand is not null, "opening_loaded_command_ready_before_pool");
    legacyGoal.Slots[0].Candidates[0].ToggleCommand!.Execute(null);
    Require(legacyGoal.Slots[0].Candidates.Single().Id == "1077", "opening_legacy_priority_item_removed");
    legacyRoster.Save();
    var legacySaved = JObject.Parse(legacyRosterConfig.GetValue(PcrLabyrinthSettings.Key, ""))["strategy"]?["opening_rosters"]?["3"] as JArray;
    Require(legacySaved is not null && string.Join("/", legacySaved.Select(slot => string.Join(",", slot.Values<string>()))) == "1077/1121/1308",
        "opening_legacy_priority_saved: " + legacySaved);
    var legacySavedStrategy = JObject.Parse(legacyRosterConfig.GetValue(PcrLabyrinthSettings.Key, ""))["strategy"] as JObject;
    Require(legacySavedStrategy?["guild_units"] is JObject { Count: 10 },
        "guild_units_present_for_legacy_config: " + legacySavedStrategy);
    // 图鉴之外的旧 ID 保留为占位项：可显示、不可加入。
    var unknownRosterConfig = new InstanceConfiguration("pcr-labyrinth-unknown-roster");
    unknownRosterConfig.SetValueAndPersist(PcrLabyrinthSettings.Key,
        new JObject { ["goals"] = new JArray(new JObject { ["guild_id"] = 3, ["clears"] = 1 }),
            ["strategy"] = new JObject { ["opening_rosters"] = new JObject {
                ["3"] = new JArray(new JArray("1025"), new JArray("9999"), new JArray("1145")) } } }.ToString(Newtonsoft.Json.Formatting.None));
    var unknownRoster = new PcrLabyrinthSettings(Owner(unknownRosterConfig));
    var unknownGoal = unknownRoster.Goals[2];
    var placeholder = unknownGoal.Slots[1].Candidates.Single();
    Require(placeholder.Id == "9999" && placeholder.IsPlaceholder && unknownGoal.Slots[1].HeaderText.Contains("未列入预置名单"),
        "opening_unknown_saved_id_kept_as_placeholder");
    Require(placeholder.ToggleCommand is not null, "opening_placeholder_has_remove_command");
    placeholder.ToggleCommand!.Execute(null);
    Require(unknownGoal.Slots[1].IsEmpty, "opening_placeholder_can_be_removed");
    unknownGoal.Toggle(placeholder);
    Require(unknownGoal.Slots[1].IsEmpty, "opening_unselected_placeholder_cannot_be_added");
    foreach (var id in new[] { "1801", "9999" }) {
        var retainedConfig = new InstanceConfiguration("pcr-labyrinth-retained-" + id);
        var originalSlots = new JArray(new JArray("1089", "1003"), new JArray("1088"), new JArray(id));
        retainedConfig.SetValueAndPersist(PcrLabyrinthSettings.Key,
            new JObject { ["goals"] = new JArray(new JObject { ["guild_id"] = 2, ["clears"] = 1 }),
                ["strategy"] = new JObject { ["opening_rosters"] = new JObject { ["2"] = originalSlots } } }
                .ToString(Newtonsoft.Json.Formatting.None));
        var retained = new PcrLabyrinthSettings(Owner(retainedConfig));
        var retainedGoal = retained.Goals[1];
        Require(retainedGoal.Slots.SelectMany(slot => slot.Candidates).All(character => character.ToggleCommand is not null),
            "opening_all_retained_commands_ready_" + id);
        retained.Save();
        Require(JToken.DeepEquals(JObject.Parse(retainedConfig.GetValue(PcrLabyrinthSettings.Key, ""))["strategy"]?["opening_rosters"]?["2"], originalSlots),
            "opening_unedited_retained_ids_and_order_preserved_" + id);
        retainedGoal.Slots[0].Candidates[0].ToggleCommand!.Execute(null);
        retained.Save();
        var reloaded = new PcrLabyrinthSettings(Owner(retainedConfig));
        Require(reloaded.Goals[1].Slots[0].Candidates.Single().Id == "1003"
            && reloaded.Goals[1].Slots[2].Candidates.Single().Id == id, "opening_remove_save_reload_keeps_other_ids_" + id);
        foreach (var slot in reloaded.Goals[1].Slots)
            foreach (var character in slot.Candidates.ToArray()) character.ToggleCommand!.Execute(null);
        reloaded.Save();
        Require(JObject.Parse(retainedConfig.GetValue(PcrLabyrinthSettings.Key, ""))["strategy"]?["opening_rosters"] is JObject { Count: 0 },
            "opening_retained_roster_clears_to_default_" + id);
    }
    PcrLabyrinthCharacterCatalog.UseRepositoryRoot(Path.Combine(root, "missing-character-pack"));
    var unavailable = new PcrLabyrinthSettings(Owner(legacyRosterConfig));
    Require(unavailable.HasRosterStatus && unavailable.Goals[2].Pool.Count == 0, "opening_missing_catalog_visible");
    Require(unavailable.Goals[2].Slots.SelectMany(slot => slot.Candidates).All(character => character.ToggleCommand is not null),
        "opening_missing_catalog_keeps_remove_commands");
    unavailable.Save();
    Require(JToken.DeepEquals(JObject.Parse(legacyRosterConfig.GetValue(PcrLabyrinthSettings.Key, ""))["strategy"]?["opening_rosters"]?["3"], legacySaved),
        "opening_missing_catalog_preserves_saved_ids");
    foreach (var slot in unavailable.Goals[2].Slots)
        foreach (var character in slot.Candidates.ToArray()) character.ToggleCommand!.Execute(null);
    unavailable.Save();
    Require(JObject.Parse(legacyRosterConfig.GetValue(PcrLabyrinthSettings.Key, ""))["strategy"]?["opening_rosters"] is JObject { Count: 0 },
        "opening_missing_catalog_can_clear_to_default");
    PcrLabyrinthCharacterCatalog.UseRepositoryRoot(args[1]);
    Require(rosterExpanderNode.Descendants(xaml + "ItemsControl").Any(node => (string?)node.Attribute("ItemsSource") == "{Binding Candidates}")
        && rosterExpanderNode.Descendants(xaml + "Button").Any(node => ClassesOf(node).Contains("OpeningSelected")
            && (string?)node.Attribute("Command") == "{Binding ToggleCommand}"), "opening_saved_candidates_have_remove_buttons");
    var guiConfig = new InstanceConfiguration("pcr-labyrinth-roster-buttons");
    guiConfig.SetValueAndPersist(PcrLabyrinthSettings.Key,
        new JObject { ["goals"] = new JArray(new JObject { ["guild_id"] = 2, ["clears"] = 1 }),
            ["strategy"] = new JObject { ["opening_rosters"] = new JObject {
                ["2"] = new JArray(new JArray("1089"), new JArray("1088"), new JArray("1801")) } } }.ToString(Newtonsoft.Json.Formatting.None));
    var guiOwner = Owner(guiConfig);
    var guiView = new PcrLabyrinthView { DataContext = guiOwner, Background = Brushes.White };
    var guiExpander = guiView.GetLogicalDescendants().OfType<Expander>().Single(control => control.Header is "各公会开局三人候选");
    guiExpander.IsExpanded = true;
    var guiWindow = new Window { Content = guiView, Width = 1100, Height = 1400, ShowActivated = false,
        ShowInTaskbar = false, Position = new PixelPoint(-12000, -12000) };
    try
    {
        guiWindow.Show();
        Dispatcher.UIThread.RunJobs();
        guiView.UpdateLayout();
        guiExpander.BringIntoView();
        Dispatcher.UIThread.RunJobs();
        using (var frame = new RenderTargetBitmap(new PixelSize(1100, 1400))) {
            frame.Render(guiView); frame.Save(Path.Combine(root, "opening-roster-before.png"));
        }
        Button[] SelectedButtons() => guiView.GetLogicalDescendants().OfType<Button>()
            .Where(button => button.Classes.Contains("OpeningSelected")).ToArray();
        var actualButtons = SelectedButtons();
        Require(actualButtons.Length == 3 && actualButtons.All(button => button.Command?.CanExecute(button.CommandParameter) == true),
            "opening_actual_saved_buttons_are_enabled");
        var click = typeof(Button).GetMethod("OnClick", BindingFlags.Instance | BindingFlags.NonPublic)!;
        click.Invoke(actualButtons.Single(button => button.DataContext is PcrLabyrinthCharacter { Id: "1801" }), null);
        Dispatcher.UIThread.RunJobs();
        Require(guiOwner.LabyrinthSettings.Goals[1].Slots[2].IsEmpty, "opening_actual_button_removes_retained_placeholder");
        foreach (var button in SelectedButtons()) click.Invoke(button, null);
        Dispatcher.UIThread.RunJobs();
        Require(JObject.Parse(guiConfig.GetValue(PcrLabyrinthSettings.Key, ""))["strategy"]?["opening_rosters"] is JObject { Count: 0 },
            "opening_actual_buttons_clear_and_persist_default");
        Require(!guiOwner.LabyrinthSettings.Goals[1].Pool.Any(character => character.IsSelected), "opening_actual_buttons_clear_pool_selection");
        System.Threading.Thread.Sleep(250);
        Dispatcher.UIThread.RunJobs();
        guiView.UpdateLayout();
        using var after = new RenderTargetBitmap(new PixelSize(1100, 1400));
        after.Render(guiView); after.Save(Path.Combine(root, "opening-roster-after.png"));
    }
    finally { guiWindow.Close(); Dispatcher.UIThread.RunJobs(); }
    Require(!File.ReadAllText(Path.Combine(args[1], "gui", "MFAAvalonia", "MFAAvalonia", "Pcr", "PcrLabyrinthView.axaml")).Contains("OpeningRoster"),
        "opening_legacy_textbox_removed_from_view");
    Require(!MaaProcessorManager.IsInstanceCreated && !Directory.EnumerateFiles(root, "*.tmp", SearchOption.AllDirectories).Any(),
        "no_device_manager_or_atomic_temporary_file_left");
    Console.WriteLine($"PCR credential checks passed: {count}; network logins=0; game inputs=0; isolated config={root}");
    return 0;
}
catch (Exception error)
{
    Console.Error.WriteLine("PCR credential checks failed: " + error);
    return 1;
}
