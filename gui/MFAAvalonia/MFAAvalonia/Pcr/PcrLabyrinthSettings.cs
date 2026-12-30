using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Avalonia.Threading;
using MaaFramework.Binding;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using MFAAvalonia.Configuration;
using MFAAvalonia.ViewModels.UsersControls;
using MFAAvalonia.ViewModels.Pages;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using SukiUI.Controls;
using SukiUI.MessageBox;
namespace MFAAvalonia.Pcr;
public partial class PcrLabyrinthSettings : ObservableObject {
    public const string Key = "PcrLabyrinthSettingsV1";
    public const string CredentialsKey = "PcrLabyrinthCredentialsV1";
    private readonly TaskQueueViewModel vm;
    private bool ready;
    private bool relicPriorityMigrated;
    private bool credentialsDirty;
    private bool credentialsDeferred;
    [ObservableProperty] private bool needsLoginChoice;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(RouteSummary))] private bool reconcileLegacy;
    public string RouteSummary => NeedsLoginChoice ? PcrText.T("pcr.labyrinth.settings.route_summary")
        : ReconcileLegacy ? PcrText.T("pcr.labyrinth.settings.route_summary_2")
        : UseDeviceToken ? PcrText.T("pcr.labyrinth.settings.route_summary_3") : PcrText.T("pcr.labyrinth.settings.route_summary_4");

    [RelayCommand] private void ConfirmProtocol() {
        if (!ready || !vm.CanEditPcrTarget || !NeedsLoginChoice) return;
        NeedsLoginChoice = false;
        EnsureProtocolCredentials();
        NotifyAccessRoute();
        SaveCore(automatic:true);
        if (UseDeviceToken) BeginRootCheck();
    }

    public PcrLabyrinthStatistics Statistics { get; }
    public PcrLabyrinthModelSetup BattleModelSetup { get; }
    // Summaries show the current draft without validating, changing or saving it.
    public sealed record SectionOverview(string Targets, string Route, string Team, string Shop,
        string Events, string Opening, string Recognition);

    public SectionOverview Overview {
        get {
            var active = Goals.Where(goal => goal.Enabled).ToArray();
            var targets = active.Length == 0 ? PcrText.T("pcr.labyrinth.settings.overview_2") : PcrText.T("pcr.labyrinth.settings.overview", active.Length);
            if (active.Any(goal => goal.UsesLegacyAttemptTarget))
                targets += PcrText.T("pcr.labyrinth.settings.overview_3");
            else if (active.Length > 0) {
                var counts = active.Select(goal => int.TryParse(goal.Clears, NumberStyles.None,
                    CultureInfo.InvariantCulture, out var n) ? n : 0).ToArray();
                targets += counts.Any(n => n is < 1 or > 999) ? PcrText.T("pcr.labyrinth.settings.overview_5") : PcrText.T("pcr.labyrinth.settings.overview_4", counts.Sum());
            }

            static string Filter(IReadOnlyList<PcrLabyrinthBossChoice> choices) =>
                choices.Count(choice => choice.Selected) switch {
                    0 => PcrText.T("pcr.labyrinth.settings.filter"), 1 => choices.First(choice => choice.Selected).Name, var n => PcrText.T("pcr.labyrinth.settings.filter_2", n)
                };
            var condition = HasScoreOptions && EffectiveTarget != "0" ? PcrText.T("pcr.labyrinth.settings.overview_6", EffectiveTarget) : "";
            condition += Reroll
                ? PcrText.T("pcr.labyrinth.settings.overview_8", IsSmartScoreRoute ? ScoreMaxRerolls : LegacyMaxRerolls) : PcrText.T("pcr.labyrinth.settings.overview_7");
            if (IsSmartScoreRoute) condition += (CheckSettlement ? PcrText.T("pcr.labyrinth.settings.overview_10") : PcrText.T("pcr.labyrinth.settings.overview_9"))
                + PcrText.T("pcr.labyrinth.settings.overview_11", ScoreMaxRestarts);
            if (HasScoreOptions && MinExBattles != "0") condition += PcrText.T("pcr.labyrinth.settings.overview_12", MinExBattles);
            var route = bossCatalog == null ? PcrText.T("pcr.labyrinth.settings.overview_13")
                : PcrText.T("pcr.labyrinth.settings.overview_14", RouteMode, condition, Filter(Area3Bosses), Filter(Area5Bosses));
            var shop = !BuyRelics ? PcrText.T("pcr.labyrinth.settings.overview_15")
                : PcrText.T("pcr.labyrinth.settings.overview_17") + (RefreshMinBalance == "0" ? "" : PcrText.T("pcr.labyrinth.settings.overview_16", RefreshMinBalance));
            var equipment = AutoEquip ? PcrText.T("pcr.labyrinth.settings.overview_19") : PcrText.T("pcr.labyrinth.settings.overview_18");
            var selection = !UseBattleModel ? PcrText.T("pcr.labyrinth.settings.overview_22") : FineSimulation ? PcrText.T("pcr.labyrinth.settings.overview_21") : PcrText.T("pcr.labyrinth.settings.overview_20");
            var overrides = EventChoiceItems.Count(item => item.SelectedChoiceId != null);
            var events = HasEventChoicesStatus ? PcrText.T("pcr.labyrinth.settings.overview_23") : PcrText.T("pcr.labyrinth.settings.overview_24", EventChainPolicy)
                + (overrides > 0 ? PcrText.T("pcr.labyrinth.settings.overview_25", overrides) : "");
            var custom = Goals.Count(goal => goal.HasCustomRoster);
            var opening = HasRosterStatus || Goals.Any(goal => goal.HasRosterWarning || (goal.HasCustomRoster && goal.Slots.Any(slot => slot.IsEmpty))) ? PcrText.T("pcr.labyrinth.settings.overview_26")
                : custom == 0 ? PcrText.T("pcr.labyrinth.settings.overview_28") : PcrText.T("pcr.labyrinth.settings.overview_27", custom);
            return new SectionOverview(targets, route,
                PcrText.T("pcr.labyrinth.settings.overview_29", selection, BossMode, equipment, PlayerWeight),
                shop, events, opening, PcrText.T("pcr.labyrinth.settings.overview_30", ResponseIntervalMs, AutoDatabaseUpdate ? PcrText.T("pcr.labyrinth.settings.overview_32") : PcrText.T("pcr.labyrinth.settings.overview_31")));
        }
    }
    public bool CanEditCredentials => !credentialsDeferred;
    public IReadOnlyList<PcrLabyrinthServer> Servers => PcrLabyrinthServer.All;
    public PcrLabyrinthServer? CurrentChannel => PcrAccountChannelCatalog.Find(Server);
    public IReadOnlyList<PcrLoginMode> AvailableLoginModes => CurrentChannel?.Modes ?? Array.Empty<PcrLoginMode>();
    public string[] TokenSources => AvailableLoginModes.Select(mode => mode.DisplayLabel).ToArray();
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(SelectedLoginMode), nameof(TokenSource), nameof(UseDeviceToken),
        nameof(UsePasswordLogin), nameof(LoginModeTip), nameof(LoginHint), nameof(AccountSummary))]
    private string loginMode = PcrAccountChannelCatalog.AccountPassword;
    public PcrLoginMode? SelectedLoginMode {
        get => AvailableLoginModes.FirstOrDefault(mode => mode.Id == LoginMode);
        set { if (value is not null && AvailableLoginModes.Any(mode => mode.Id == value.Id)) LoginMode=value.Id; }
    }
    // Legacy label-based alias: options/labels come from channels.json; the getter and setter
    // match the stable Label, never a translated value.
    public string TokenSource {
        get => SelectedLoginMode?.Label ?? "";
        set { var match=AvailableLoginModes.FirstOrDefault(mode => mode.Label == value); if (match is not null) LoginMode=match.Id; }
    }
    public bool UseDeviceToken => LoginMode == PcrAccountChannelCatalog.DeviceToken;
    public bool UsePasswordLogin => !UseDeviceToken;
    public bool CanUseDeviceToken => AvailableLoginModes.Any(mode => mode.Id == PcrAccountChannelCatalog.DeviceToken);
    public bool CanUsePasswordLogin => AvailableLoginModes.Any(mode => mode.Id == PcrAccountChannelCatalog.AccountPassword);
    public bool CanChooseTokenSource => CurrentChannel?.IsEnabled == true && AvailableLoginModes.Count > 1;
    public bool DeviceTokenReaderAvailable => CurrentChannel is { IsEnabled: true, SupportsDeviceToken: true };
    public string LoginModeTip => SelectedLoginMode?.DisplayTip ?? CurrentChannel?.DisplayTip ?? "";
    private string? saved;
    private PcrLabyrinthAccounts? accountLibrary;
    private PcrLabyrinthAccount? selectedAccount;
    private bool switchingAccount;
    private PcrLabyrinthBossCatalog? bossCatalog;
    private string bossCatalogError = "";
    internal Func<PcrLabyrinthServer, Task<bool>> serverSwitchConfirm = PromptServerSwitchAsync;
    private bool HasAccountDataToClear => !string.IsNullOrEmpty(Username) || !string.IsNullOrEmpty(Password)
        || !string.IsNullOrEmpty(ExpectedPlayerId) || !string.IsNullOrEmpty(selectedAccount?.Credentials);
    private void ResetServerSelector() => Dispatcher.UIThread.Post(() => {
        OnPropertyChanged(nameof(Server));
        OnPropertyChanged(nameof(SelectedServer));
        OnPropertyChanged(nameof(CurrentChannel));
    }, DispatcherPriority.Background);
    public ObservableCollection<PcrLabyrinthAccount> Accounts { get; } = new();
    [ObservableProperty] private string accountName = "账号 1";
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(SelectedServer),nameof(CurrentChannel),nameof(AvailableLoginModes),nameof(SelectedLoginMode),nameof(TokenSource),nameof(TokenSources),nameof(LoginModeTip),nameof(LoginLabel),nameof(PasswordLabel),nameof(LoginHint),nameof(CanUseDeviceToken),nameof(CanUsePasswordLogin),nameof(CanChooseTokenSource),nameof(DeviceTokenReaderAvailable))]
    private string server = "cn-bilibili";
    public PcrLabyrinthServer? SelectedServer {
        get => CurrentChannel;
        set {
            if (value is null || value.Id == Server) { OnPropertyChanged(nameof(SelectedServer)); return; }
            if (!value.IsEnabled) { OnPropertyChanged(nameof(SelectedServer)); return; }
            if (HasAccountDataToClear) {
                ResetServerSelector();
                _=ConfirmServerSwitchAsync(value);
                return;
            }
            Server=value.Id;
        }
    }
    private static async Task<bool> PromptServerSwitchAsync(PcrLabyrinthServer target) {
        var result=await SukiMessageBox.ShowDialog(new SukiMessageBoxHost {
            Content=PcrText.T("pcr.labyrinth.settings.prompt_server_switch_async", target.Name),
            ActionButtonsPreset=SukiMessageBoxButtons.YesNo,
            IconPreset=SukiMessageBoxIcons.Warning
        },new SukiMessageBoxOptions { Title=PcrText.T("pcr.labyrinth.settings.suki_message_box_options") });
        return result is SukiMessageBoxResult.Yes;
    }
    private async Task ConfirmServerSwitchAsync(PcrLabyrinthServer target) {
        var original=Server;
        var confirmed=false;
        try { confirmed=await serverSwitchConfirm(target); }
        catch { confirmed=false; }
        ResetServerSelector();
        if (!confirmed) {
            CredentialsStatus=PcrText.T("pcr.labyrinth.settings.confirm_server_switch_async");
            return;
        }
        if (Server!=original || !target.IsEnabled) return;
        Server=target.Id;
    }
    public string LoginLabel => Server=="cn-bilibili" ? PcrText.T("pcr.labyrinth.settings.login_label_2") : PcrText.T("pcr.labyrinth.settings.login_label");
    public string PasswordLabel => Server=="cn-bilibili" ? PcrText.T("pcr.labyrinth.settings.password_label") : PcrText.T("pcr.labyrinth.settings.password_label_2");
    public string LoginHint => UseDeviceToken
        ? Server=="cn-tencent"
            ? PcrText.T("pcr.labyrinth.settings.login_hint")
            : Server=="cn-oppo"
                ? PcrText.T("pcr.labyrinth.settings.login_hint_2")
            : Server=="cn-bilibili"
                ? PcrText.T("pcr.labyrinth.settings.login_hint_3")
                : DeviceTokenReaderAvailable
                    ? PcrText.T("pcr.labyrinth.settings.login_hint_4")
                    : CurrentChannel?.DisplayTip ?? PcrText.T("pcr.labyrinth.settings.login_hint_5")
        : Server=="cn-bilibili"
            ? PcrText.T("pcr.labyrinth.settings.login_hint_6")
            : LoginModeTip;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(PauseLabel))] private bool isPaused;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(PauseLabel))] private bool pausePending;
    public string PauseLabel => PausePending ? PcrText.T("pcr.labyrinth.settings.pause_label_2") : IsPaused ? PcrText.T("pcr.labyrinth.settings.pause_label_3") : PcrText.T("pcr.labyrinth.settings.pause_label");
    [ObservableProperty, NotifyPropertyChangedFor(nameof(DeleteAccountText))] private bool deleteAccountPending;
    public string DeleteAccountText => DeleteAccountPending ? PcrText.T("pcr.labyrinth.settings.delete_account_text_2") : PcrText.T("pcr.labyrinth.settings.delete_account_text");
    public PcrLabyrinthAccount? SelectedAccount {
        get => selectedAccount;
        set {
            if (value is null || ReferenceEquals(value,selectedAccount) || !Accounts.Contains(value)) return;
            if (!ready) { SetProperty(ref selectedAccount,value); return; }
            if (!vm.CanEditPcrTarget || !SaveBeforeAccountChange()) { OnPropertyChanged(nameof(SelectedAccount)); return; }
            try {
                accountLibrary!.Save(Accounts.ToArray(),value.Id);
                SetProperty(ref selectedAccount,value); ApplyAccount(value); vm.NotifyPcrSelectionChanged();
            } catch (Exception ex) { Status=PcrText.T("pcr.labyrinth.settings.selected_account", ex.Message); OnPropertyChanged(nameof(SelectedAccount)); }
        }
    }
    partial void OnServerChanged(string value) {
        if (!ready || switchingAccount) return;
        Statistics.Clear();
        networkCheckCancel?.Cancel();
        CancelRootCheck();
        var channel=PcrAccountChannelCatalog.Find(value);
        var wasReady=ready; ready=false;
        try {
            // The selected channel only keeps a mode listed in channels.json;
            // otherwise fall back to that channel's first configured mode.
            if (channel is null || channel.Modes.All(mode => mode.Id != LoginMode)) {
                var fallback=channel?.Modes.FirstOrDefault()?.Id;
                if (!string.IsNullOrEmpty(fallback)) LoginMode=fallback;
            }
            Username=""; Password=""; ExpectedPlayerId=""; ShowCredentials=false; credentialsDeferred=false; credentialsDirty=true;
        }
        finally { ready=wasReady; }
        if (UseDeviceToken && vm.CanEditPcrTarget) SaveCredentials();
        OnPropertyChanged(nameof(CanEditCredentials));
        OnPropertyChanged(nameof(CurrentChannel));
        OnPropertyChanged(nameof(AvailableLoginModes));
        OnPropertyChanged(nameof(SelectedLoginMode));
        OnPropertyChanged(nameof(TokenSource));
        OnPropertyChanged(nameof(TokenSources));
        OnPropertyChanged(nameof(LoginModeTip));
        OnPropertyChanged(nameof(UseDeviceToken));
        OnPropertyChanged(nameof(UsePasswordLogin));
        OnPropertyChanged(nameof(LoginHint));
        OnPropertyChanged(nameof(AccountSummary));
        OnPropertyChanged(nameof(CanUsePasswordLogin));
        OnPropertyChanged(nameof(CanChooseTokenSource));
        OnPropertyChanged(nameof(DeviceTokenReaderAvailable));
        CredentialsStatus=UseDeviceToken
            ? DeviceTokenReaderAvailable
                ? PcrText.T("pcr.labyrinth.settings.on_server_changed")
                : CurrentChannel?.DisplayTip ?? PcrText.T("pcr.labyrinth.settings.on_server_changed_2")
            : PcrText.T("pcr.labyrinth.settings.on_server_changed_3");
        NetworkCheckStatus="";
        if (UseDeviceToken) BeginRootCheck();
    }
    partial void OnLoginModeChanged(string value) {
        if (!ready) return;
        CancelRootCheck();
        var channel=CurrentChannel;
        if (channel is null || channel.Modes.All(mode => mode.Id != value)) {
            var fallback=channel?.Modes.FirstOrDefault()?.Id;
            var restore=ready; ready=false;
            try { if (!string.IsNullOrEmpty(fallback)) LoginMode=fallback; } finally { ready=restore; }
            OnPropertyChanged(nameof(LoginMode));
        }
        if (UseDeviceToken) {
            // Switching login mode must never destroy saved account credentials.
            // Device mode only hides them and never sends them to the worker.
            var wasReady=ready; ready=false;
            try { ShowCredentials=false; } finally { ready=wasReady; }
            CredentialsStatus=DeviceTokenReaderAvailable
                ? PcrText.T("pcr.labyrinth.settings.on_login_mode_changed")
                : CurrentChannel?.DisplayTip ?? PcrText.T("pcr.labyrinth.settings.login_hint_5");
        } else {
            CredentialsStatus=string.IsNullOrEmpty(Username) && string.IsNullOrEmpty(Password)
                ? PcrText.T("pcr.labyrinth.settings.on_login_mode_changed_2")
                : PcrText.T("pcr.labyrinth.settings.on_login_mode_changed_3");
        }
        OnPropertyChanged(nameof(SelectedLoginMode));
        OnPropertyChanged(nameof(TokenSource));
        OnPropertyChanged(nameof(LoginModeTip));
        OnPropertyChanged(nameof(UseDeviceToken));
        OnPropertyChanged(nameof(UsePasswordLogin));
        OnPropertyChanged(nameof(LoginHint));
        OnPropertyChanged(nameof(AccountSummary));
        OnPropertyChanged(nameof(CanUsePasswordLogin));
        OnPropertyChanged(nameof(CanChooseTokenSource));
        OnPropertyChanged(nameof(DeviceTokenReaderAvailable));
        vm.NotifyPcrSelectionChanged();
        if (vm.CanEditPcrTarget) SaveCore(automatic:true);
        if (UseDeviceToken) BeginRootCheck();
    }
    public string[] SpecialEquipmentModes { get; } = { PcrText.T("pcr.interface.option.alpha_rewards_final.no.label"), PcrText.T("pcr.labyrinth.settings.overview_19") };
    [ObservableProperty, NotifyPropertyChangedFor(nameof(AutoEquip))] private string specialEquipmentMode = PcrText.T("pcr.interface.option.alpha_rewards_final.no.label");
    public bool AutoEquip => SpecialEquipmentMode == SpecialEquipmentModes[1];
    [ObservableProperty] private bool specialEquipmentNormal = true;
    [ObservableProperty] private bool specialEquipmentEx = true;
    [ObservableProperty] private bool specialEquipmentBoss = true;
    public int[] ResponseIntervals { get; } = { 300,500 };
    [ObservableProperty] private int responseIntervalMs = 300;
    [ObservableProperty] private bool autoDatabaseUpdate = true;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(BattleModelHint))] private bool useBattleModel = true;
    [ObservableProperty] private bool fineSimulation = true;
    public string BattleModelHint => !UseBattleModel
        ? PcrText.T("pcr.labyrinth.settings.battle_model_hint")
        : (Difficulty is "1" or "2" or "3" or "4" ? PcrText.T("pcr.labyrinth.settings.battle_model_hint_2") : "")
            + PcrText.T("pcr.labyrinth.settings.battle_model_hint_3");
    public ObservableCollection<PcrLabyrinthGoal> Goals { get; }
    internal static readonly IReadOnlyDictionary<string, string> RouteLabels = new Dictionary<string, string> {
        ["value"]=PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings"), ["template"]=PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_3"), ["stable"]=PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_6"), ["fast"]=PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_4"), ["score"]=PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_2"), ["smart_score"]=PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_5")
    };
    public string[] RouteModes { get; } = [RouteLabels["smart_score"], RouteLabels["stable"], RouteLabels["fast"]];
    private string? RouteKey => RouteLabels.FirstOrDefault(pair => pair.Value == RouteMode).Key;
    public bool IsValueRoute => RouteKey == "value";
    public bool IsTemplateRoute => RouteKey == "template";
    public bool IsScoreRoute => RouteKey == "score";
    public string RouteHint => RouteKey switch {
        "stable" => PcrText.T("pcr.labyrinth.settings.route_hint"),
        "fast" => PcrText.T("pcr.labyrinth.settings.route_hint_2"),
        "smart_score" => PcrText.T("pcr.labyrinth.settings.route_hint_3"),
        "score" => PcrText.T("pcr.labyrinth.settings.route_hint_4"),
        "template" => PcrText.T("pcr.labyrinth.settings.route_hint_5"),
        _ => PcrText.T("pcr.labyrinth.settings.route_hint_6")
    };
    private int ExLimit => int.TryParse(Difficulty, NumberStyles.None, CultureInfo.InvariantCulture, out var n) && n == 1 ? 16 : 29;
    public string[] ThirdChoices { get; } = { PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_9"), PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_8"), PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_7") };
    [ObservableProperty, NotifyPropertyChangedFor(nameof(RouteHint), nameof(BattleModelHint), nameof(TargetScoreHint), nameof(OpeningScoreHint))] private string difficulty = "5";
    [ObservableProperty] private bool buyRelics = true;
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsScoreRoute), nameof(IsSmartScoreRoute), nameof(HasScoreOptions),
        nameof(IsValueRoute), nameof(IsTemplateRoute), nameof(RouteHint),
        nameof(AutoScreening), nameof(Reroll), nameof(OpeningScoreHint), nameof(SelectedRoute), nameof(IsLegacyRoute),
        nameof(ShowScoreMigrationNotice), nameof(ShowLegacyRouteNotice), nameof(LegacyRouteSummary),
        nameof(HasLegacyMinimum))]
    private string routeMode = PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings");
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HasScoreTarget), nameof(LegacyRouteSummary), nameof(OpeningScoreHint))]
    private string targetScore = "0";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HasLegacyMinimum), nameof(LegacyMinimumHint))] private string minExBattles = "0";
    [ObservableProperty] private bool adaptiveShop;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(LegacyRouteSummary))] private string allowance = "1";
    [ObservableProperty] private string thirdChoice = PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_9");
    [ObservableProperty, NotifyPropertyChangedFor(nameof(LegacyRouteSummary))] private bool perfectStart = true;
    public IReadOnlyList<PcrLabyrinthBossChoice> Area3Bosses { get; }
    public IReadOnlyList<PcrLabyrinthBossChoice> Area5Bosses { get; }
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasBossFilterStatus))]
    private string bossFilterStatus = "";
    public bool HasBossFilterStatus => BossFilterStatus.Length>0;
    public string[] BossModes { get; } = { PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_11"), PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_10") };
    [ObservableProperty] private string bossMode = PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_10");
    [ObservableProperty] private string deploymentWeights = "1,0.35,0.2";
    [ObservableProperty] private string damageWeight = "0.5";
    [ObservableProperty] private string survivalWeight = "0.23";
    [ObservableProperty] private string functionWeight = "0.13";
    [ObservableProperty] private string formationWeight = "0.04";
    [ObservableProperty] private string cohesionWeight = "0.1";
    [ObservableProperty] private string playerWeight = "70";
    [ObservableProperty] private bool attributePairingBonusEnabled = true;
    [ObservableProperty] private string duplicateRolePenalty = "8";
    [ObservableProperty] private string mixedDamagePenalty = "15";
    [ObservableProperty] private string effectiveCharacterSystemBonus = "8";
    [ObservableProperty] private bool preferPureBossDamageSystem = true;
    [ObservableProperty] private bool singleBossFallbackToMultiAfterThreeFailures = true;
    [ObservableProperty] private string singleBossRetryCountBeforeMulti = "0";
    [ObservableProperty] private bool rerollAfterThreeBattleFailures = true;
    [ObservableProperty] private string baselineLastArea = "3";
    [ObservableProperty] private string baselineTarget = "4";
    [ObservableProperty] private string debuffPivotMinimum = "12";
    [ObservableProperty] private string debuffPivotTolerance = "2";
    [ObservableProperty] private string relicMarkPriority = "";
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasRelicPriorityNotice))]
    private string relicPriorityNotice = "";
    public bool HasRelicPriorityNotice => RelicPriorityNotice.Length>0;
    [ObservableProperty] private string refreshFromArea = "5";
    [ObservableProperty] private string refreshMinBalance = "0";
    [ObservableProperty] private string shopRefreshLimit = "0";
    [ObservableProperty] private string area3ShopMinRelicRarity = "0";
    [ObservableProperty] private string normalWinRate = "95";
    [ObservableProperty] private string extremeWinRate = "70";
    public string[] EventChainPolicies { get; } = { PcrText.T("pcr.labyrinth.events.pcr_labyrinth_event_setting"), PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_13"), PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_12") };
    [ObservableProperty] private string eventChainPolicy = PcrText.T("pcr.labyrinth.events.pcr_labyrinth_event_setting");
    public ObservableCollection<PcrLabyrinthEventSetting> EventChoiceItems { get; } = new();
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasEventChoicesStatus))]
    private string eventChoicesStatus = "";
    public bool HasEventChoicesStatus => EventChoicesStatus.Length>0;
    private JObject savedEventChoiceOverrides = new();
    private JObject personalScores = new();
    [ObservableProperty, NotifyPropertyChangedFor(nameof(AccountSummary))] private string expectedPlayerId = "";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(AccountSummary))] private string username = "";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(AccountSummary))] private string password = "";
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(CredentialMask), nameof(CredentialsVisibilityText))]
    private bool showCredentials;
    public char CredentialMask => ShowCredentials ? '\0' : '*';
    public string CredentialsVisibilityText => ShowCredentials ? PcrText.T("pcr.labyrinth.settings.credentials_visibility_text_2") : PcrText.T("pcr.labyrinth.settings.credentials_visibility_text");
    [ObservableProperty] private string credentialsStatus = PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_14");
    [ObservableProperty, NotifyPropertyChangedFor(nameof(SaveButtonText))] private string status = PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_15");
    // Status is display text; a few start/cleanup paths may surface raw exception text too.
    private bool StatusIsSaveFailure => Status.StartsWith(PcrText.T("pcr.labyrinth.settings.status_is_save_failure"), StringComparison.Ordinal)
        || Status.StartsWith("保存失败：", StringComparison.Ordinal);
    public string SaveButtonText => credentialsDirty || StatusIsSaveFailure ? PcrText.T("pcr.labyrinth.settings.save_button_text_2") : PcrText.T("pcr.labyrinth.settings.save_button_text");
    public string AccountSummary => NeedsLoginChoice ? PcrText.T("pcr.labyrinth.settings.account_summary")
        : credentialsDirty ? PcrText.T("pcr.labyrinth.settings.account_summary_2")
        : string.IsNullOrWhiteSpace(ExpectedPlayerId)
            || (!UseDeviceToken && (string.IsNullOrWhiteSpace(Username) || string.IsNullOrWhiteSpace(Password))) ? PcrText.T("pcr.labyrinth.settings.account_summary_3")
        : UseDeviceToken
            ? DeviceTokenReaderAvailable ? PcrText.T("pcr.labyrinth.settings.account_summary_4") : CurrentChannel?.DisplayTip ?? PcrText.T("pcr.labyrinth.settings.account_summary_5")
            : PcrText.T("pcr.labyrinth.settings.account_summary_6");
    [ObservableProperty] private string progress = PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_16");
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(NetworkCheckText), nameof(HasNetworkCheckStatus))]
    private bool networkCheckPending;
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasNetworkCheckStatus))]
    private string networkCheckStatus = "";
    public string NetworkCheckText => NetworkCheckPending ? PcrText.T("pcr.labyrinth.settings.network_check_text") : PcrText.T("pcr.labyrinth.settings.network_check_text_2");
    public bool HasNetworkCheckStatus => NetworkCheckStatus.Length>0;
    // A completed report is discarded when the account or channel it was
    // started from has changed; the in-flight child is cancelled.
    private static string StaleNetworkCheckStatus => PcrText.T("pcr.labyrinth.settings.stale_network_check_status");
    private CancellationTokenSource? networkCheckCancel;
    // Root precheck on switching to the root-backed token mode mirrors the
    // worker's adb root acquisition; the worker still rechecks at task start.
    private CancellationTokenSource? rootCheckCancel;
    private int rootCheckGeneration;
    internal Func<string,string,CancellationToken,Task<PcrRootCheckResult>> rootCheckRunner = PcrLabyrinthRootCheck.RunAsync;
    private PcrLabyrinthCharacterCatalog? characterCatalog;
    public PcrLabyrinthCharacterCatalog CharacterCatalog => characterCatalog ??= CreateCharacterCatalog();
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasRosterStatus))]
    private string rosterStatus = "";
    public bool HasRosterStatus => RosterStatus.Length>0;
    public PcrLabyrinthSettings(TaskQueueViewModel owner) {
        vm=owner;
        Statistics=new PcrLabyrinthStatistics(this);
        BattleModelSetup=new PcrLabyrinthModelSetup(owner);
        Goals=new(new[] {
            new PcrLabyrinthGoal(1,"美食殿堂",this), new PcrLabyrinthGoal(2,"破晓之星",this), new PcrLabyrinthGoal(3,"咲恋救济院",this),
            new PcrLabyrinthGoal(4,"王宫骑士团",this),new PcrLabyrinthGoal(5,"拉比林斯",this),
            new PcrLabyrinthGoal(6,"慈乐之音",this), new PcrLabyrinthGoal(7,"恶魔伪王国军",this), new PcrLabyrinthGoal(8,"伊丽莎白牧场",this),
            new PcrLabyrinthGoal(9,"墨丘利财团",this),new PcrLabyrinthGoal(10,"暮光流星群",this) });
        Goals[0].Enabled=true;
        try { bossCatalog=PcrLabyrinthBossCatalog.Load(); }
        catch (Exception ex) { bossCatalogError=ex.Message; }
        Area3Bosses=bossCatalog is null ? new List<PcrLabyrinthBossChoice>() : bossCatalog.Choices(3,this);
        Area5Bosses=bossCatalog is null ? new List<PcrLabyrinthBossChoice>() : bossCatalog.Choices(5,this);
        // 已保存的筛选在 ApplyAccount 中逐区载入。
        ApplyBossFilters(null);
        LoadEventChoices();
        try {
            var configuration=vm.Processor.InstanceConfiguration;
            accountLibrary=new PcrLabyrinthAccounts(configuration);
            foreach (var account in accountLibrary.Accounts) Accounts.Add(account);
            selectedAccount=Accounts.Single(account=>account.Id==accountLibrary.SelectedId);
            // A previously stored empty object or credentials-only account must
            // not gain restart permissions when opening the new UI.
            if (!configuration.ContainsKey(PcrLabyrinthAccounts.Key) && !configuration.ContainsKey(Key)
                && !configuration.ContainsKey(CredentialsKey) && selectedAccount.Settings.Count == 0
                && selectedAccount.Credentials.Length == 0)
                selectedAccount.Settings=InitialAccountSettings(newAccount:true);
            ApplyAccount(selectedAccount);
        } catch (Exception ex) {
            Status=PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_17", ex.Message);
            CredentialsStatus=PcrText.T("pcr.labyrinth.settings.pcr_labyrinth_settings_18");
        }
        foreach (var g in Goals) g.PropertyChanged+=(_,_)=>SaveCore(automatic:true);
        ready=true;
        FlushRelicPriorityMigration();
    }
    private void LoadEventChoices() {
        try {
            var catalog=PcrLabyrinthEventCatalog.Load();
            foreach (var info in catalog.Events.Where(info => info.Configurable)) EventChoiceItems.Add(new PcrLabyrinthEventSetting(info,this));
            EventChoicesStatus="";
        } catch (Exception ex) {
            EventChoicesStatus=PcrText.T("pcr.labyrinth.settings.load_event_choices", ex.Message);
        }
    }
    private void ApplySavedEventChoices() {
        foreach (var item in EventChoiceItems) {
            var token=savedEventChoiceOverrides[item.EventId];
            item.LoadSelection(token?.Type==JTokenType.Integer ? (int?)token : null);
        }
    }
    internal void EventChoiceEdited() {
        if (!ready) return;
        vm.NotifyPcrSelectionChanged();
        SaveCore(automatic:true);
    }
    internal void BossSelectionEdited() {
        if (!ready) return;
        // 用户已重新选择，本次保存会写入清洗后的 ID；载入时的“已忽略”提示不再成立。
        BossFilterStatus="";
        NotifyAccessRoute();
        vm.NotifyPcrSelectionChanged();
        SaveCore(automatic:true);
    }
    // 读回时只保留表中仍存在的 ID：陌生 ID 逐个丢弃，全部丢弃即视为不限制（空选择）。
    private void ApplyBossFilters(JObject? route) {
        // 目录加载失败时保持可见错误；不把“无法读取目录”静默当成“不限制”。
        if (bossCatalog is null) {
            BossFilterStatus=PcrText.T("pcr.labyrinth.settings.apply_boss_filters", bossCatalogError);
            return;
        }
        var ignored=new List<int>();
        ApplyBossSelection(Area3Bosses,3,route?["area3_bosses"],ignored);
        ApplyBossSelection(Area5Bosses,5,route?["area5_bosses"],ignored);
        BossFilterStatus=ignored.Count==0 ? "" : PcrText.T("pcr.labyrinth.settings.apply_boss_filters_2", string.Join(",",ignored));
    }
    private void ApplyBossSelection(IReadOnlyList<PcrLabyrinthBossChoice> choices,int area,JToken? token,List<int> ignored) {
        var requested=token is JArray array
            ? array.OfType<JValue>().Where(value=>value.Type==JTokenType.Integer).Select(value=>value.Value<int>()).ToArray()
            : token is null && NeedsLoginChoice ? Array.Empty<int>() : bossCatalog!.DefaultIds(area);
        foreach (var choice in choices) choice.Selected=requested.Contains(choice.Id);
        ignored.AddRange(requested.Where(id=>choices.All(choice=>choice.Id!=id)));
    }
    private void ApplyAccount(PcrLabyrinthAccount account) {
        var wasReady=ready; ready=false; switchingAccount=true;
        try {
            Statistics.Clear();
            networkCheckCancel?.Cancel();
            RelicPriorityNotice="";
            NetworkCheckStatus="";
            relicPriorityMigrated=false;
            saved=account.Settings.Count==0 ? null : account.Settings.ToString(Formatting.None);
            AccountName=account.Name; Server=account.Server;
            foreach (var goal in Goals) {
                foreach (var slot in goal.Slots) { slot.ClearLoaded(); slot.Refresh(); }
                goal.RosterWarning=""; goal.RosterHint="";
            }
            ReconcileLegacy = false;
            var d = account.Settings;
            // Old builds selected screen play outside the saved profile. A legacy
            // natural-boss route cannot prove which login the player intended.
            var route = d["route"] as JObject;
            NeedsLoginChoice = (string?)d["draft_access_mode"] switch {
                "protocol" => false, "pending" => true,
                _ => (string?)d["access_mode"] == "screen" || d.Count == 0 ||
                    ((string?)route?["mode"] is null or "value" or "template"
                     && (string?)d["strategy"]?["shop_planning"] != "adaptive"
                     && route?["area3_bosses"] is not JArray { Count: > 0 }
                     && route?["area5_bosses"] is not JArray { Count: > 0 })
            };
            LoadSettings(d);
            var channel=CurrentChannel;
            if (channel is null || channel.Modes.All(mode => mode.Id != LoginMode)) {
                var fallback=channel?.Modes.FirstOrDefault()?.Id;
                if (!string.IsNullOrEmpty(fallback)) LoginMode=fallback;
            }
            // 新账号可能没有某个公会的 opening_rosters；槽位已在上方清空，这里统一刷新
            // 方案标签与默认名单，避免界面停在上一账号的「已自定义」。
            foreach (var goal in Goals) goal.RefreshOpeningPlan();
            ExpectedPlayerId=Username=Password="";
            credentialsDirty=false;
            credentialsDeferred = NeedsLoginChoice && !string.IsNullOrEmpty(account.Credentials);
            if (!NeedsLoginChoice) {
                LoadCredentials(account.Credentials);
                if (UseDeviceToken) {
                    // Legacy/channel accounts keep their encrypted credentials as
                    // history. Device-token login hides them and never sends them.
                    ShowCredentials=false;
                    CredentialsStatus=DeviceTokenReaderAvailable
                        ? PcrText.T("pcr.labyrinth.settings.apply_account")
                        : CurrentChannel?.DisplayTip ?? PcrText.T("pcr.labyrinth.settings.apply_account_2");
                }
            } else CredentialsStatus = credentialsDeferred
                ? PcrText.T("pcr.labyrinth.settings.apply_account_3") : PcrText.T("pcr.labyrinth.settings.apply_account_4");
            ShowCredentials=false; DeleteAccountPending=false;
            Status=Servers.Any(item=>item.Id==Server) ? PcrText.T("pcr.labyrinth.settings.apply_account_5") : PcrText.T("pcr.labyrinth.settings.apply_account_6");
            relicPriorityMigrated=HasRelicPriorityNotice;
        } finally { ready=wasReady; switchingAccount=false; }
        FlushRelicPriorityMigration();
        NotifyAccessRoute();
        if (ready && UseDeviceToken && !NeedsLoginChoice) BeginRootCheck(); else CancelRootCheck();
    }
    private void NotifyAccessRoute() {
        OnPropertyChanged(nameof(Overview));
        OnPropertyChanged(nameof(ShowLegacyRouteNotice));
        OnPropertyChanged(nameof(RouteSummary));
        OnPropertyChanged(nameof(CanEditCredentials));
        OnPropertyChanged(nameof(AccountSummary));
        OnPropertyChanged(nameof(UseDeviceToken));
        OnPropertyChanged(nameof(UsePasswordLogin));
        OnPropertyChanged(nameof(CurrentChannel));
        OnPropertyChanged(nameof(AvailableLoginModes));
        OnPropertyChanged(nameof(SelectedLoginMode));
        OnPropertyChanged(nameof(TokenSource));
        OnPropertyChanged(nameof(TokenSources));
        OnPropertyChanged(nameof(LoginModeTip));
        OnPropertyChanged(nameof(CanUseDeviceToken));
        OnPropertyChanged(nameof(CanUsePasswordLogin));
        OnPropertyChanged(nameof(CanChooseTokenSource));
        OnPropertyChanged(nameof(DeviceTokenReaderAvailable));
        OnPropertyChanged(nameof(LoginHint));
    }
    partial void OnExpectedPlayerIdChanged(string value) => Statistics.Clear();
    internal bool CanReadStatistics => !NeedsLoginChoice && !credentialsDirty && selectedAccount != null
        && selectedAccount.Server == Server && SelectedServer != null;
    partial void OnAdaptiveShopChanged(bool value) => ProtocolStrategyChanged();
    private void ProtocolStrategyChanged() {
        if (!ready) return;
        NotifyAccessRoute();
    }
    internal void EnsureProtocolCredentials() {
        if (NeedsLoginChoice || !credentialsDeferred || selectedAccount == null) return;
        var wasReady = ready;
        ready = false;
        try {
            credentialsDeferred = false;
            LoadCredentials(selectedAccount.Credentials);
        } finally { ready = wasReady; }
        OnPropertyChanged(nameof(CanEditCredentials));
        OnPropertyChanged(nameof(AccountSummary));
    }
    // Persist explicit defaults from the first write, even if the user only
    // adds an account or saves credentials before closing the app.
    private JObject InitialAccountSettings(bool newAccount) => new JObject {
        ["version"]=1, ["difficulty"]=5, ["reroll"]=newAccount,
        ["route"]=new JObject {
            ["mode"]="smart_score", ["target_score"]=DefaultScoreTarget, ["score_screening"]="smart",
            ["score_max_rerolls"]=newAccount ? MaxRerolls : 0, ["score_max_restarts"]=newAccount ? 2 : 0,
            ["opening_min_score"]=0, ["settlement_min_score"]=newAccount ? DefaultScoreTarget : 0,
            ["score_action"]=newAccount ? "continuous" : "hint", ["third_choice"]="either",
            ["area3_bosses"]=new JArray(), ["area5_bosses"]=new JArray()
        },
        ["strategy"]=new JObject { ["special_equipment_mode"]="auto_equip", ["shop_planning"]="adaptive" }
    };
    private void LoadSettings(JObject d) {
        if (d.Count == 0) d=InitialAccountSettings(newAccount:false);
        LoginMode=(string?)d["token_source"] switch {
            "device" or PcrAccountChannelCatalog.DeviceToken => PcrAccountChannelCatalog.DeviceToken,
            _ => PcrAccountChannelCatalog.AccountPassword
        };
        Difficulty=d["difficulty"]?.ToString() ?? "5";
        BuyRelics=(bool?)d["buy_relics"] ?? true;
        var strategy=d["strategy"] as JObject ?? new JObject();
        {
            PlayerWeight=strategy["player_weight"]?.ToString() ?? "70";
            AttributePairingBonusEnabled=(bool?)strategy["attribute_pairing_bonus_enabled"] ?? true;
            DuplicateRolePenalty=strategy["duplicate_role_penalty"]?.ToString() ?? "8";
            MixedDamagePenalty=strategy["mixed_damage_penalty"]?.ToString() ?? "15";
            EffectiveCharacterSystemBonus=strategy["effective_character_system_bonus"]?.ToString() ?? "8";
            PreferPureBossDamageSystem=(bool?)strategy["prefer_pure_boss_damage_system"] ?? true;
            SingleBossFallbackToMultiAfterThreeFailures=(bool?)strategy["single_boss_fallback_to_multi_after_three_failures"] ?? true;
            SingleBossRetryCountBeforeMulti=strategy["single_boss_retry_count_before_multi"]?.ToString() ?? "0";
            RerollAfterThreeBattleFailures=(bool?)strategy["reroll_after_three_battle_failures"] ?? true;
            BaselineLastArea=strategy["baseline_last_area"]?.ToString() ?? "3";
            BaselineTarget=strategy["baseline_target"]?.ToString() ?? "4";
            DebuffPivotMinimum=strategy["debuff_pivot_minimum"]?.ToString() ?? "12";
            DebuffPivotTolerance=strategy["debuff_pivot_tolerance"]?.ToString() ?? "2";
            RelicMarkPriority=NormalizeRelicPriority(strategy["relic_mark_priority"] as JArray);
            RefreshFromArea=strategy["refresh_from_area"]?.ToString() ?? "5";
            RefreshMinBalance=strategy["refresh_min_balance"]?.ToString() ?? "0";
            AdaptiveShop=(string?)strategy["shop_planning"]=="adaptive";
            ShopRefreshLimit=strategy["shop_refresh_limit"]?.ToString() ?? "0";
            Area3ShopMinRelicRarity=strategy["area3_shop_min_relic_rarity"]?.ToString() ?? "0";
            NormalWinRate=strategy["normal_win_rate"]?.ToString() ?? "95";
            ExtremeWinRate=strategy["extreme_win_rate"]?.ToString() ?? "70";
            EventChainPolicy=(string?)strategy["event_chain_policy"] switch { "continue"=>EventChainPolicies[1],"stop"=>EventChainPolicies[2],_=>EventChainPolicies[0] };
            savedEventChoiceOverrides=strategy["event_choice_overrides"] is JObject overrides ? (JObject)overrides.DeepClone() : new JObject();
            if (strategy["opening_rosters"] is JObject rosters) foreach (var goal in Goals) if (rosters[goal.GuildId.ToString(CultureInfo.InvariantCulture)] is JArray slots) goal.LoadOpeningRoster(slots);
            BossMode=(string?)strategy["boss_mode"]=="multi" ? BossModes[0] : BossModes[1];
            DeploymentWeights=strategy["deployment_weights"] is JArray weights ? string.Join(",",weights.Select(x=>x.ToString(Formatting.None))) : "1,0.35,0.2";
            var scores=strategy["scoring_overrides"];
            DamageWeight=scores?["systemDamageWeight"]?.ToString() ?? "0.5";
            SurvivalWeight=scores?["systemSurvivalWeight"]?.ToString() ?? "0.23";
            FunctionWeight=scores?["systemFunctionWeight"]?.ToString() ?? "0.13";
            FormationWeight=scores?["systemFormationWeight"]?.ToString() ?? "0.04";
            CohesionWeight=scores?["systemCohesionWeight"]?.ToString() ?? "0.1";
            personalScores=strategy["personal_scores"] is JObject scoresByRole ? (JObject)scoresByRole.DeepClone() : new JObject();
            SpecialEquipmentMode=(string?)strategy["special_equipment_mode"]=="auto_equip" ? SpecialEquipmentModes[1] : SpecialEquipmentModes[0];
            var equipmentBattles=strategy["special_equipment_battles"] as JArray;
            SpecialEquipmentNormal=equipmentBattles is null || equipmentBattles.Values<string>().Contains("NORMAL");
            SpecialEquipmentEx=equipmentBattles is null || equipmentBattles.Values<string>().Contains("EX");
            SpecialEquipmentBoss=equipmentBattles is null || equipmentBattles.Values<string>().Contains("BOSS");
            ResponseIntervalMs=(int?)strategy["response_interval_ms"] ?? 300;
            AutoDatabaseUpdate=(bool?)strategy["auto_database_update"] ?? true;
            UseBattleModel=(bool?)strategy["use_battle_model"] ?? true;
            FineSimulation=(bool?)strategy["fine_simulation"] ?? true;
        }
        ApplySavedEventChoices();

        RouteMode=RouteLabels.GetValueOrDefault((string?)d["route"]?["mode"] ?? "value", RouteLabels["value"]);
        LoadScoreSettings(d);
        ThirdChoice=(string?)d["route"]?["third_choice"] switch { "event"=>ThirdChoices[1],"either"=>ThirdChoices[2],_=>ThirdChoices[0] };
        Allowance=d["route"]?["allowance"]?.ToString() ?? "1";
        PerfectStart=(bool?)d["route"]?["perfect_start"] ?? true;
        ApplyBossFilters(d["route"] as JObject);
        foreach (var goal in Goals) {
            var row=(d["draft_goals"] ?? d["goals"])?.FirstOrDefault(x=>(int?)x["guild_id"]==goal.GuildId);
            goal.Enabled=(bool?)row?["enabled"] ?? (row!=null || d["draft_goals"] is null && d["goals"] is null && goal.GuildId==1);
            goal.Clears=row?["clears"]?.ToString() ?? "1";
            goal.UsesLegacyAttemptTarget=(string?)row?["mode"]=="attempts";
        }
    }
    internal void SwitchToClearTarget(PcrLabyrinthGoal goal) {
        if (ready && vm.CanEditPcrTarget && goal.Enabled) goal.UsesLegacyAttemptTarget=false;
    }
    private bool SaveBeforeAccountChange() {
        SaveCore(automatic:false);
        return !credentialsDirty && !StatusIsSaveFailure;
    }
    private void PersistAccount(JObject data,string encrypted) {
        if (accountLibrary is null || selectedAccount is null) throw new InvalidOperationException("账号库尚未成功载入，原内容不会被覆盖。");
        var name=AccountName.Trim();
        if (name.Length is <1 or >40 || name.Any(char.IsControl)) throw new InvalidOperationException("账号名称请输入 1–40 个可见字符。");
        if (!Servers.Any(item=>item.Id==Server)) throw new InvalidOperationException("请选择有效的服务器。");
        var replacement=new PcrLabyrinthAccount(selectedAccount.Id,name,Server,data,encrypted);
        var candidate=Accounts.Select(account=>account==selectedAccount ? replacement : account).ToArray();
        accountLibrary.Save(candidate,replacement.Id);
        if (selectedAccount.Server!=Server || selectedAccount.Credentials!=encrypted) ClearSdkSession(selectedAccount);
        selectedAccount.Name=name; selectedAccount.Server=Server;
        selectedAccount.Settings=(JObject)data.DeepClone(); selectedAccount.Credentials=encrypted;
    }
    [RelayCommand] public void AddAccount() {
        if (!vm.CanEditPcrTarget || !SaveBeforeAccountChange()) return;
        if (Accounts.Count>=100) { Status=PcrText.T("pcr.labyrinth.settings.add_account"); return; }
        var account=new PcrLabyrinthAccount(Guid.NewGuid().ToString("N"),$"账号 {Accounts.Count+1}","cn-bilibili",InitialAccountSettings(newAccount:true),"");
        try {
            accountLibrary!.Save(Accounts.Append(account).ToArray(),account.Id);
            Accounts.Add(account); selectedAccount=account; OnPropertyChanged(nameof(SelectedAccount)); ApplyAccount(account);
            vm.NotifyPcrSelectionChanged();
        } catch (Exception ex) { Status=PcrText.T("pcr.labyrinth.settings.selected_account", ex.Message); }
    }
    [RelayCommand] public void DeleteAccount() {
        if (!vm.CanEditPcrTarget || selectedAccount is null || accountLibrary is null) return;
        if (!DeleteAccountPending) { DeleteAccountPending=true; Status=PcrText.T("pcr.labyrinth.settings.delete_account"); return; }
        var removed=selectedAccount;
        var remaining=Accounts.Where(account=>account!=removed).ToList();
        if (remaining.Count==0) remaining.Add(new PcrLabyrinthAccount(Guid.NewGuid().ToString("N"),"账号 1","cn-bilibili",InitialAccountSettings(newAccount:true),""));
        try {
            accountLibrary.Save(remaining,remaining[0].Id);
            ClearSdkSession(removed);
            Accounts.Remove(removed); if (Accounts.Count==0) Accounts.Add(remaining[0]);
            selectedAccount=remaining[0]; OnPropertyChanged(nameof(SelectedAccount)); ApplyAccount(selectedAccount);
            vm.NotifyPcrSelectionChanged();
        } catch (Exception ex) { Status=PcrText.T("pcr.labyrinth.settings.selected_account", ex.Message); }
    }
    public JObject GetPersonalScores() => (JObject)personalScores.DeepClone();
    public void ApplyPersonalScores(JObject values) {
        if (!vm.CanEditPcrTarget) throw new InvalidOperationException("任务运行中不能修改个人评分。");
        if (values.Count>1000 || values.Properties().Any(item=>!System.Text.RegularExpressions.Regex.IsMatch(item.Name,@"^[1-9][0-9]{3,5}$")
            || item.Value.Type is not (JTokenType.Integer or JTokenType.Float) || !double.IsFinite(item.Value.Value<double>())
            || item.Value.Value<double>() is <0 or >100)) throw new InvalidOperationException("个人评分数据无效。");
        var previous=personalScores;
        personalScores=(JObject)values.DeepClone(); SaveCore(automatic:true);
        if (StatusIsSaveFailure) { personalScores=previous; throw new InvalidOperationException(Status); }
    }
    private PcrLabyrinthCharacterCatalog CreateCharacterCatalog() => PcrLabyrinthCharacterCatalog.Load();
    internal PcrLabyrinthCharacterCatalog? TryCharacterCatalog() {
        try {
            characterCatalog ??= CreateCharacterCatalog();
            RosterStatus="";
            return characterCatalog;
        } catch (Exception ex) { RosterStatus=PcrText.T("pcr.labyrinth.settings.try_character_catalog", ex.Message); return null; }
    }
    internal IReadOnlyList<PcrLabyrinthCharacter> PoolForGuild(PcrLabyrinthGoal goal) {
        if (TryCharacterCatalog() is not { } catalog) return Array.Empty<PcrLabyrinthCharacter>();
        var roster=catalog.ForGuild(goal.GuildId);
        foreach (var character in roster.Characters)
            character.ToggleCommand=new RelayCommand(()=>goal.Toggle(character));
        return roster.Characters;
    }
    internal PcrLabyrinthCharacter PlaceholderCharacter(string id) =>
        new(id, PcrText.T("pcr.labyrinth.settings.placeholder_character", id), PcrLabyrinthCharacterCatalog.Normalize(id), null, placeholder:true);
    internal void RosterEdited() {
        if (!ready) return;
        vm.NotifyPcrSelectionChanged();
        SaveCore(automatic:true);
    }
    protected override void OnPropertyChanged(PropertyChangedEventArgs e) {
        base.OnPropertyChanged(e);
        if (!ready || e.PropertyName is nameof(ShowCredentials) or nameof(CredentialMask) or nameof(CredentialsVisibilityText) or nameof(CredentialsStatus)
                or nameof(RosterStatus) or nameof(HasRosterStatus) or nameof(AccountSummary) or nameof(SaveButtonText)
                or nameof(Overview) or nameof(NeedsLoginChoice) or nameof(ReconcileLegacy) or nameof(RouteSummary) or nameof(CanEditCredentials)
                or nameof(AutoEquip) or nameof(IsValueRoute) or nameof(IsTemplateRoute) or nameof(IsScoreRoute)
                or nameof(RouteHint) or nameof(BattleModelHint)
                or nameof(IsSmartScoreRoute) or nameof(HasScoreOptions) or nameof(ShowScoreMigrationNotice)
                or nameof(TargetScoreHint) or nameof(OpeningScoreHint) or nameof(ScoreMigrationNotice)
                or nameof(AutoScreening) or nameof(Reroll) or nameof(HasScoreTarget)
                or nameof(SelectedRoute) or nameof(IsLegacyRoute)
                or nameof(ShowLegacyRouteNotice) or nameof(LegacyRouteSummary)
                or nameof(HasLegacyMinimum) or nameof(LegacyMinimumHint)
                or nameof(SelectedAccount) or nameof(SelectedServer) or nameof(LoginLabel) or nameof(PasswordLabel) or nameof(LoginHint)
                or nameof(UseDeviceToken) or nameof(UsePasswordLogin) or nameof(CanUseDeviceToken)
                or nameof(CanUsePasswordLogin) or nameof(CanChooseTokenSource) or nameof(DeviceTokenReaderAvailable)
                or nameof(LoginMode) or nameof(SelectedLoginMode) or nameof(TokenSource) or nameof(TokenSources)
                or nameof(AvailableLoginModes) or nameof(CurrentChannel) or nameof(LoginModeTip)
                or nameof(IsPaused) or nameof(PausePending) or nameof(PauseLabel) or nameof(DeleteAccountPending) or nameof(DeleteAccountText)
                or nameof(BossFilterStatus) or nameof(HasBossFilterStatus)
                or nameof(NetworkCheckPending) or nameof(NetworkCheckStatus)
                or nameof(NetworkCheckText) or nameof(HasNetworkCheckStatus)
                or nameof(RelicPriorityNotice) or nameof(HasRelicPriorityNotice)) return;
        vm.NotifyPcrSelectionChanged();
        if (e.PropertyName is nameof(ExpectedPlayerId) or nameof(Username) or nameof(Password)) {
            credentialsDirty=true;
            if (vm.CanEditPcrTarget) SaveCredentials();
        }
        else if (e.PropertyName is not (nameof(Status) or nameof(Progress))) SaveCore(automatic:true);
    }
    [RelayCommand] public void ToggleCredentials() {
        EnsureProtocolCredentials();
        ShowCredentials=!ShowCredentials;
    }
    // On-demand only: a pre-start gate cannot predict a single slow handshake
    // mid-run, so this reports fixed reachability facts and never blocks Start.
    [RelayCommand] public async Task CheckNetworkAsync() {
        if (NetworkCheckPending || !ready) return;
        if (!vm.CanEditPcrTarget || PcrProfileRunGate.Busy) { NetworkCheckStatus=PcrText.T("pcr.labyrinth.settings.check_network_async"); return; }
        var startedAccount=SelectedAccount;
        var startedServer=Server;
        using var cancel=new CancellationTokenSource();
        networkCheckCancel=cancel;
        NetworkCheckPending=true;
        NetworkCheckStatus=PcrText.T("pcr.labyrinth.settings.check_network_async_2");
        try {
            var report=await PcrLabyrinthNetworkCheck.RunAsync(startedServer,cancel.Token);
            if (cancel.IsCancellationRequested
                || !PcrLabyrinthNetworkCheck.IsCurrent(startedServer,startedAccount,
                    Server,SelectedAccount)) {
                NetworkCheckStatus=StaleNetworkCheckStatus;
                return;
            }
            NetworkCheckStatus=PcrLabyrinthNetworkCheck.Describe(report);
            vm.Processor.AddLog(NetworkCheckStatus);
        } catch (OperationCanceledException) {
            NetworkCheckStatus=cancel.IsCancellationRequested ? StaleNetworkCheckStatus : PcrText.T("pcr.labyrinth.settings.check_network_async_3");
        } catch (Exception ex) {
            NetworkCheckStatus=PcrText.T("pcr.labyrinth.settings.check_network_async_4", ex is InvalidOperationException or InvalidDataException
                ? ex.Message : PcrText.T("pcr.labyrinth.settings.check_network_async_5"));
        } finally {
            if (ReferenceEquals(networkCheckCancel,cancel)) networkCheckCancel=null;
            NetworkCheckPending=false;
        }
    }
    private void CancelRootCheck() {
        rootCheckGeneration++;
        var cancel=rootCheckCancel; rootCheckCancel=null;
        if (cancel is not null) { try { cancel.Cancel(); } catch { } }
    }
    private void BeginRootCheck() {
        CancelRootCheck();
        if (!ready || NeedsLoginChoice || !UseDeviceToken) return;
        if (!DeviceTokenReaderAvailable) {
            CredentialsStatus=CurrentChannel?.DisplayTip ?? PcrText.T("pcr.labyrinth.settings.apply_account_2");
            return;
        }
        if (!vm.CanEditPcrTarget || PcrProfileRunGate.Busy) return;
        if (vm.CurrentDevice is not AdbDeviceInfo device
            || !AdbEditorDialogViewModel.TryNormalizePcrAdbTarget(device.AdbPath,device.AdbSerial,out var adbPath,out var serial)) {
            CredentialsStatus=PcrText.T("pcr.labyrinth.settings.begin_root_check");
            return;
        }
        var generation=rootCheckGeneration;
        var startedServer=Server;
        var startedAccount=SelectedAccount;
        var cancel=new CancellationTokenSource();
        rootCheckCancel=cancel;
        CredentialsStatus=PcrText.T("pcr.labyrinth.settings.begin_root_check_2");
        _=CheckRootAsync(generation,adbPath,serial,startedServer,startedAccount,cancel);
    }
    private async Task CheckRootAsync(int generation,string adbPath,string serial,string startedServer,
        PcrLabyrinthAccount? startedAccount,CancellationTokenSource cancel) {
        try {
            var result=await rootCheckRunner(adbPath,serial,cancel.Token);
            if (cancel.IsCancellationRequested || generation!=rootCheckGeneration) return;
            if (!ready || !UseDeviceToken || Server!=startedServer || !ReferenceEquals(SelectedAccount,startedAccount)) return;
            if (vm.CurrentDevice is not AdbDeviceInfo current
                || !AdbEditorDialogViewModel.TryNormalizePcrAdbTarget(current.AdbPath,current.AdbSerial,out var nowPath,out var nowSerial)
                || !string.Equals(nowPath,adbPath,StringComparison.OrdinalIgnoreCase)
                || !string.Equals(nowSerial,serial,StringComparison.Ordinal)) {
                CredentialsStatus=PcrText.T("pcr.labyrinth.settings.check_root_async");
                return;
            }
            CredentialsStatus=result.Message;
        } catch (OperationCanceledException) {
        } catch {
            if (cancel.IsCancellationRequested || generation!=rootCheckGeneration || !ready || !UseDeviceToken) return;
            CredentialsStatus=PcrText.T("pcr.labyrinth.root.check.run_async_5");
        } finally {
            if (ReferenceEquals(rootCheckCancel,cancel)) rootCheckCancel=null;
            cancel.Dispose();
        }
    }
    public void HideCredentials() => ShowCredentials=false;
    private void ClearSdkSession(PcrLabyrinthAccount account) {
        if (string.IsNullOrEmpty(account.Credentials)) return;
        try {
            var bytes=ProtectedData.Unprotect(Convert.FromBase64String(account.Credentials),null,DataProtectionScope.CurrentUser);
            try {
                var data=JObject.Parse(Encoding.UTF8.GetString(bytes));
                if (!long.TryParse((string?)data["expected_player_id"],NumberStyles.None,CultureInfo.InvariantCulture,out var id) || id<=0) return;
                var name=Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(account.Server+"\0"+id.ToString(CultureInfo.InvariantCulture)))).ToLowerInvariant()+".bin";
                File.Delete(Path.Combine(PcrRuntimePaths.ResolveDataRepository(AppContext.BaseDirectory),"data","auth",name));
            } finally { CryptographicOperations.ZeroMemory(bytes); }
        } catch { CredentialsStatus=PcrText.T("pcr.labyrinth.settings.clear_sdk_session"); }
    }
    private void LoadCredentials(string encrypted) {
        if (string.IsNullOrEmpty(encrypted)) { CredentialsStatus=PcrText.T("pcr.labyrinth.settings.load_credentials"); return; }
        try {
            if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException();
            var bytes=ProtectedData.Unprotect(Convert.FromBase64String(encrypted),null,DataProtectionScope.CurrentUser);
            try {
                var data=JObject.Parse(Encoding.UTF8.GetString(bytes));
                if ((int?)data["version"]!=1 || new[]{"expected_player_id","username","password"}.Any(key=>data[key]?.Type!=JTokenType.String))
                    throw new InvalidOperationException();
                ExpectedPlayerId=(string)data["expected_player_id"]!;
                Username=(string)data["username"]!;
                Password=(string)data["password"]!;
                CredentialsStatus=PcrText.T("pcr.labyrinth.settings.load_credentials_2");
            } finally { CryptographicOperations.ZeroMemory(bytes); }
        } catch { CredentialsStatus=PcrText.T("pcr.labyrinth.settings.load_credentials_3"); }
    }
    private void SaveCredentials() {
        if (!credentialsDirty) return;
        try {
            if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException();
            var bytes=Encoding.UTF8.GetBytes(new JObject { ["version"]=1,["expected_player_id"]=ExpectedPlayerId,
                ["username"]=Username,["password"]=Password }.ToString(Formatting.None));
            string encrypted;
            try { encrypted=Convert.ToBase64String(ProtectedData.Protect(bytes,null,DataProtectionScope.CurrentUser)); }
            finally { CryptographicOperations.ZeroMemory(bytes); }
            PersistAccount(selectedAccount?.Settings ?? new JObject(),encrypted);
            credentialsDirty=false;
            CredentialsStatus=PcrText.T("pcr.labyrinth.settings.save_credentials");
        } catch { CredentialsStatus=PcrText.T("pcr.labyrinth.settings.save_credentials_2"); }
        OnPropertyChanged(nameof(AccountSummary));
        OnPropertyChanged(nameof(SaveButtonText));
    }
    private static int Number(string s,int min,int max,string label) {
        if (!int.TryParse(s,NumberStyles.None,CultureInfo.InvariantCulture,out var n) || n<min || n>max) throw new InvalidOperationException($"{label}请输入 {min}–{max} 的整数。");
        return n;
    }
    private static double Weight(string text,double max,string label) {
        if (!double.TryParse(text,NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out var value)
                || !double.IsFinite(value) || value<0 || value>max)
            throw new InvalidOperationException($"{label}请输入 0–{max} 的数值。");
        return value;
    }
    private JObject OpeningRostersSnapshot() {
        var rosters=new JObject();
        foreach (var goal in Goals) {
            var filled=goal.Slots.Where(slot=>slot.Candidates.Count>0).ToArray();
            if (filled.Length==0) {
                // 三个槽位留空时由运行端按公会名单选人。
                continue;
            }
            if (filled.Length!=goal.Slots.Count)
                throw new InvalidOperationException($"{goal.Name}的开局候选需要三个槽位都至少选择一个角色；若要自动选人，请把三个槽位都清空。");
            var roles=goal.Slots.SelectMany(slot=>slot.Candidates.Select(character=>character.Id)).ToArray();
            if (roles.Any(id=>!System.Text.RegularExpressions.Regex.IsMatch(id,@"^[0-9]{4,6}$")) || roles.Distinct().Count()!=roles.Length)
                throw new InvalidOperationException($"{goal.Name}的开局候选包含无效或重复的角色 ID。");
            rosters[goal.GuildId.ToString(CultureInfo.InvariantCulture)]=new JArray(goal.Slots.Select(slot=>new JArray(slot.Candidates.Select(character=>character.Id))));
        }
        return rosters;
    }
    private JArray RelicPrioritySnapshot() {
        if (string.IsNullOrWhiteSpace(RelicMarkPriority)) return new JArray();
        var marks=RelicMarkPriority.Split(',',StringSplitOptions.TrimEntries).Select(mark=>mark switch { "暴击"=>"会心", "削弱" or "崩弱"=>"弱体", _=>mark }).ToArray();
        if (marks.Distinct().Count()!=marks.Length || marks.Any(mark=>!PcrMarkPriorityList.Marks.Contains(mark)))
            throw new InvalidOperationException("遗物印记优先级请填写不重复的加速、会心、守备、强化、弱体，用逗号分隔。");
        return new JArray(marks);
    }
    // A stored ordered subset was expressible by the old text box, but the block list
    // only renders all five marks. Keep the stored relative order, append the missing
    // marks in built-in order, and migrate the account once with a visible notice.
    private string NormalizeRelicPriority(JArray? priority) {
        var stored=PcrMarkPriorityList.Normalize(priority?.Values<string>());
        if (stored.Count==0) return "";
        if (stored.Count>=PcrMarkPriorityList.Marks.Count) return string.Join(",",stored);
        var expanded=PcrMarkPriorityList.Expand(stored);
        RelicPriorityNotice=PcrText.T("pcr.labyrinth.settings.normalize_relic_priority", string.Join("，",stored.Select(PcrMarkPriorityList.DisplayMark)), string.Join("，",expanded.Select(PcrMarkPriorityList.DisplayMark)));
        return string.Join(",",expanded);
    }
    private void FlushRelicPriorityMigration() {
        if (!relicPriorityMigrated || !ready || !vm.CanEditPcrTarget) return;
        SaveCore(automatic:true);
    }
    partial void OnRelicMarkPriorityChanged(string value) {
        if (ready) RelicPriorityNotice="";
    }
    private JObject EventChoiceOverridesSnapshot() {
        var result=(JObject)savedEventChoiceOverrides.DeepClone();
        foreach (var item in EventChoiceItems) {
            if (item.SelectedChoiceId is int choiceId) result[item.EventId]=choiceId;
            else result.Remove(item.EventId);
        }
        return result;
    }
    private JObject StrategySnapshot() {
        if (!SpecialEquipmentModes.Contains(SpecialEquipmentMode)) throw new InvalidOperationException("特别装备模式无效。");
        if (!EventChainPolicies.Contains(EventChainPolicy)) throw new InvalidOperationException("连续事件策略无效。");
        var equipmentBattles=new JArray();
        if (SpecialEquipmentNormal) equipmentBattles.Add("NORMAL");
        if (SpecialEquipmentEx) equipmentBattles.Add("EX");
        if (SpecialEquipmentBoss) equipmentBattles.Add("BOSS");
        if (SpecialEquipmentMode==SpecialEquipmentModes[1] && equipmentBattles.Count==0) throw new InvalidOperationException("请至少选择一种启用特别装备的战斗。");
        if (!ResponseIntervals.Contains(ResponseIntervalMs)) throw new InvalidOperationException("响应间隔请选择 300 或 500 毫秒。");
        if (!BossModes.Contains(BossMode)) throw new InvalidOperationException("Boss 编组模式无效。");
        var parts=DeploymentWeights.Split(',',StringSplitOptions.TrimEntries);
        if (parts.Length!=3) throw new InvalidOperationException("招募权重请填写三队数值，用逗号分隔。");
        var deployment=parts.Select(x=>Weight(x,10,"招募权重")).ToArray();
        if (deployment[0]<=0) throw new InvalidOperationException("第一队招募权重必须大于 0。");
        var scores=new JObject {
            ["systemDamageWeight"]=Weight(DamageWeight,1,"伤害权重"),
            ["systemSurvivalWeight"]=Weight(SurvivalWeight,1,"生存权重"),
            ["systemFunctionWeight"]=Weight(FunctionWeight,1,"功能权重"),
            ["systemFormationWeight"]=Weight(FormationWeight,1,"站位权重"),
            ["systemCohesionWeight"]=Weight(CohesionWeight,1,"元素契合权重") };
        if (Math.Abs(scores.Properties().Sum(x=>(double)x.Value)-1)>0.000001)
            throw new InvalidOperationException("五项队伍评分权重之和必须为 1。");
        var strategy=new JObject { ["boss_mode"]=BossMode==BossModes[0] ? "multi":"single",
            ["special_equipment_mode"]=SpecialEquipmentMode==SpecialEquipmentModes[1] ? "auto_equip" : "off",
            ["special_equipment_battles"]=equipmentBattles,["response_interval_ms"]=ResponseIntervalMs,
            ["auto_database_update"]=AutoDatabaseUpdate,
            ["player_weight"]=Number(PlayerWeight,0,100,"玩家评分占比"),
            ["attribute_pairing_bonus_enabled"]=AttributePairingBonusEnabled,
            ["duplicate_role_penalty"]=Number(DuplicateRolePenalty,0,30,"重复职能扣分"),
            ["mixed_damage_penalty"]=Number(MixedDamagePenalty,0,30,"物法混编扣分"),
            ["effective_character_system_bonus"]=Number(EffectiveCharacterSystemBonus,0,30,"有效效果角色加分"),
            ["prefer_pure_boss_damage_system"]=PreferPureBossDamageSystem,
            ["single_boss_fallback_to_multi_after_three_failures"]=SingleBossFallbackToMultiAfterThreeFailures,
            ["single_boss_retry_count_before_multi"]=Number(SingleBossRetryCountBeforeMulti,0,10,"单队Boss转多队前重试次数"),
            ["reroll_after_three_battle_failures"]=RerollAfterThreeBattleFailures,
            ["baseline_last_area"]=Number(BaselineLastArea,0,5,"补基础层数截止区域"),
            ["baseline_target"]=Number(BaselineTarget,1,4,"基础目标层数"),
            ["debuff_pivot_minimum"]=Number(DebuffPivotMinimum,5,15,"转追弱体最低层数"),
            ["debuff_pivot_tolerance"]=Number(DebuffPivotTolerance,0,5,"弱体落后容差"),
            ["relic_mark_priority"]=RelicPrioritySnapshot(),
            ["refresh_from_area"]=Number(RefreshFromArea,1,5,"商店刷新起始区域"),
            ["refresh_min_balance"]=Number(RefreshMinBalance,0,int.MaxValue,"商店刷新后最低余额"),
            ["shop_refresh_limit"]=Number(ShopRefreshLimit,0,99,"每家商店最多刷新次数"),
            ["area3_shop_min_relic_rarity"]=Number(Area3ShopMinRelicRarity,0,3,"第 3 区商店最低遗物星级"),
            ["normal_win_rate"]=Number(NormalWinRate,0,100,"普通战胜率"),
            ["extreme_win_rate"]=Number(ExtremeWinRate,0,100,"EX战胜率"),
            ["event_chain_policy"]=EventChainPolicy==EventChainPolicies[1] ? "continue" : EventChainPolicy==EventChainPolicies[2] ? "stop" : "auto",
            ["event_choice_overrides"]=EventChoiceOverridesSnapshot(),
            ["opening_rosters"]=OpeningRostersSnapshot(),
            ["deployment_weights"]=new JArray(deployment),["scoring_overrides"]=scores,
            ["personal_scores"]=personalScores.DeepClone() };
        if (AdaptiveShop) strategy["shop_planning"]="adaptive";
        if (!UseBattleModel) strategy["use_battle_model"]=false;
        if (!FineSimulation) strategy["fine_simulation"]=false;
        if (TryCharacterCatalog() is { } catalog) {
            var units=new JObject();
            foreach (var guild in catalog.Guilds)
                units[guild.GuildId.ToString(CultureInfo.InvariantCulture)]=new JArray(guild.Characters.Select(character=>character.Id));
            strategy["guild_units"]=units;
        }
        return strategy;
    }
    public JObject Snapshot() {
        if (accountLibrary is null || selectedAccount is null) throw new InvalidOperationException("账号库尚未成功载入，原内容不会被覆盖。");
        if (!Servers.Any(item=>item.Id==Server)) throw new InvalidOperationException("未知服务器，请重新选择服务器并填写凭据。");
        var goals=new JArray(Goals.Where(g=>g.Enabled).Select(g=>new JObject { ["guild_id"]=g.GuildId,["clears"]=Number(g.Clears,1,999,g.Name+"目标次数"),["mode"]=g.Mode }));
        if (goals.Count==0) throw new InvalidOperationException("请至少选择一个目标公会。");
        if (RouteKey is null || !ThirdChoices.Contains(ThirdChoice)) throw new InvalidOperationException("路线设置无效。");
        if (bossCatalog is null) throw new InvalidOperationException("Boss 目录加载失败，无法保存或开始："+bossCatalogError);
        // A hidden value-route draft must not stop another mode from running.
        var allowance = !IsValueRoute && (!int.TryParse(Allowance,NumberStyles.None,CultureInfo.InvariantCulture,out var a) || a > 3)
            ? "1" : Allowance;
        var route = new JObject {
            ["mode"]=RouteKey, ["perfect_start"]=PerfectStart, ["allowance"]=Number(allowance,0,3,"价值容差"),
            ["third_choice"]=ThirdChoice==ThirdChoices[0] ? "relic":ThirdChoice==ThirdChoices[1] ? "event":"either",
            ["area3_bosses"]=new JArray(bossCatalog.SelectedIds(3,Area3Bosses)),
            ["area5_bosses"]=new JArray(bossCatalog.SelectedIds(5,Area5Bosses)) };
        WriteScoreSettings(route);
        var settings = new JObject { ["version"]=1,["goals"]=goals,["difficulty"]=Number(Difficulty,1,5,"难度"),["reroll"]=Reroll,
            ["buy_relics"]=BuyRelics,["refresh_shop"]=true,["strategy"]=StrategySnapshot(),["route"]=route };
        // Only legacy routes count the first map in their wire format.
        if (!IsSmartScoreRoute)
            settings["max_attempts"] = Number(LegacyMaxRerolls, 0, MaxRerolls, "刷取次数") + 1;
        return settings;
    }
    public JObject BuildStartRequest(string adbPath,string serial,bool webgpu,bool cpuOnly,bool deferCapture=false) {
        if (NeedsLoginChoice) throw new InvalidOperationException("请在账号与服务器中确认旧配置的登录方式。");
        var snapshot=Snapshot();
        var channel=CurrentChannel;
        if (channel is not { IsEnabled: true })
            throw new InvalidOperationException(!string.IsNullOrWhiteSpace(channel?.Tip) ? channel!.Tip : "当前渠道暂不可用，请重新选择渠道。");
        var backend=PcrCaptureScheme.ConnectionBackend(vm.Processor.InstanceConfiguration);
        var request=new JObject { ["version"]=1,["settings"]=snapshot,["server"]=Server,
            ["keep_old_run"]=false,
            ["webgpu"]=webgpu,["cpu_only"]=cpuOnly,["capture_backend"]=backend,
            ["connection"]=new JObject { ["adb_path"]=adbPath,["serial"]=serial } };
        if (!deferCapture) PcrCaptureScheme.BindLabExtras(request);
        request["access_mode"]="protocol";
        if (ReconcileLegacy) request["reconcile_legacy"]=true;
        EnsureProtocolCredentials();
        if (!long.TryParse(ExpectedPlayerId,NumberStyles.None,CultureInfo.InvariantCulture,out var accountId) || accountId<=0)
            throw new InvalidOperationException("请填写游戏玩家 ID（个人简介，非B站 UID），必须为正整数。");
        request["account_id"]=accountId;
        if (UseDeviceToken || !CanUsePasswordLogin) {
            // A device request never carries credentials: the worker reads
            // the signed-in client's SDK token (root) at start.
            request["token_source"]="device";
        } else {
            request["credentials"]=new JObject { ["username"]=Username,["password"]=Password };
        }
        return request;
    }
    [RelayCommand] public void Save() => SaveCore(automatic:false);
    private void SaveCore(bool automatic) {
        if (!ready || !vm.CanEditPcrTarget) return;
        OnPropertyChanged(nameof(Overview));
        // A successful save writes the current five-mark order, so a pending one-time
        // subset migration no longer needs its own flush.
        relicPriorityMigrated=false;
        vm.NotifyPcrSelectionChanged();
        SaveCredentials();
        try {
            var data=Snapshot();
            SaveRouteDrafts(data);
            data["draft_access_mode"]=NeedsLoginChoice ? "pending" : "protocol";
            data["token_source"]=UseDeviceToken || !CanUsePasswordLogin ? "device" : "password";
            if (selectedAccount?.Settings["use_webgpu"] is { } legacyGpu) data["use_webgpu"]=legacyGpu.DeepClone();
            data["draft_goals"]=new JArray(Goals.Select(g=>new JObject { ["guild_id"]=g.GuildId,["enabled"]=g.Enabled,["clears"]=g.Clears,["mode"]=g.Mode }));
            var value=data.ToString(Formatting.None);
            if (value==saved && selectedAccount?.Name==AccountName.Trim() && selectedAccount?.Server==Server) { Status=credentialsDirty ? PcrText.T("pcr.labyrinth.settings.save_core") : PcrText.T("pcr.labyrinth.settings.save_core_2"); return; }
            PersistAccount(data,selectedAccount?.Credentials ?? "");
            if (InstanceConfiguration.ReadValueFromFile(vm.Processor.InstanceId,Key)!=value) throw new InvalidOperationException("设置未写入磁盘，请重新保存。");
            saved=value; Status=credentialsDirty ? PcrText.T("pcr.labyrinth.settings.save_core")
                : automatic ? PcrText.T("pcr.labyrinth.settings.save_core_3") : PcrText.T("pcr.labyrinth.settings.save_core_4");
        } catch (Exception ex) { Status=PcrText.T("pcr.labyrinth.settings.selected_account", ex.Message); }
    }
}
