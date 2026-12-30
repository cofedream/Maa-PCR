using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using MFAAvalonia.Helper;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

public sealed partial class PcrClanGuideView : UserControl
{
    private sealed record Choice(string Value, string Label) { public override string ToString() => Label; }
    private sealed class Member
    {
        public TextBox Role { get; } = new() { Watermark = PcrText.T("pcr.clan.guide.view.member"), MinWidth = 180 };
        public TextBox Star { get; } = new() { Watermark = PcrText.T("pcr.clan.guide.view.member_2"), MinWidth = 130 };
        public ComboBox Set { get; } = Toggle(false);
    }
    private readonly string repository;
    private readonly string statePath;
    private readonly string configDirectory;
    private readonly PcrClanDailyPlanView dailyPlan;
    // Instance-local readback seams retain the normal file operations by default.
    internal Func<string, string?> ReadSavedModeStamp { get; set; } = PcrClanGuide.Stamp;
    internal Func<string, (PcrClanGuideDocument Document, string? Stamp)> ReadSavedGuide { get; set; } = path =>
    {
        var value = PcrClanGuide.Read(path, out var stamp);
        return (value, stamp);
    };
    private readonly ComboBox executionMode = new() { ItemsSource = new[] { new Choice(PcrClanDailyExecution.Simulation, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view")), new Choice(PcrClanDailyExecution.FormalDaily, PcrText.T("pcr.clan.calibration.label_2")) }, MinWidth = 156 };
    private readonly ComboBox battleSpeed = new() { ItemsSource = new[] { new Choice("1", PcrText.T("pcr.axis.view.pcr_axis_view")), new Choice("2", PcrText.T("pcr.axis.view.pcr_axis_view_2")), new Choice("4", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_2")) }, MinWidth = 120 };
    private readonly TextBlock executionSummary = Note("");
    private readonly TextBlock calibrationSummary = Note("");
    private readonly TextBlock calibrationDetails = Note("");
    private readonly TextBlock speedLabel = new() { Text = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_3"), VerticalAlignment = VerticalAlignment.Center };
    private readonly TextBlock formalSpeed = new() { IsVisible = false, VerticalAlignment = VerticalAlignment.Center };
    private readonly Expander workSelection = new() { Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_4"), IsExpanded = true };
    private readonly Expander dailyDetails = new() { Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_5") };
    private Button stopFetch = null!;
    private readonly StackPanel formalControls = new() { Spacing = 6, IsVisible = false };
    private readonly TextBlock selectionSummary = Note(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_6"));
    private readonly Expander sourceDetails = new() { Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_7"), IsExpanded = false };
    private PcrClanDailyExecutionDocument execution = new();
    private string? executionHash;
    private bool executionLoaded;
    private PcrClanGuideDocument document = new();
    private string? loadedHash;
    private bool loaded;
    private bool displaying;
    private bool unparsedSwitches;
    private PcrGuideCatalog? catalog;
    private JObject? bundle;
    private Bitmap? bitmap;
    private Bitmap? previewBitmap;
    private CancellationTokenSource? fetchCancel;
    private readonly TextBox video = new() { Watermark = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_8"), MinWidth = 300 };
    private readonly ComboBox page = new() { PlaceholderText = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_9"), MinWidth = 180 };
    private readonly ComboBox package = new() { PlaceholderText = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_10"), MinWidth = 180 };
    private readonly ComboBox teams = new() { PlaceholderText = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_11"), MinWidth = 320, MaxWidth = 600 };
    private readonly ComboBox accounts = new() { PlaceholderText = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_12"), MinWidth = 224, MaxWidth = 420 };
    private readonly Dictionary<string, TextBox> fields = new();
    private readonly Member[] members = Enumerable.Range(0, 5).Select(_ => new Member()).ToArray();
    private readonly ComboBox auto = Toggle(false);
    private readonly ComboBox support = new() { ItemsSource = new[] { new Choice("none", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_13")), new Choice("qsjs", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_15")), new Choice("specified", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_14")) }, MinWidth = 180 };
    private readonly TextBox supportRole = new() { Watermark = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_16") };
    private readonly TextBox switches = new() { AcceptsReturn = true, MinHeight = 130, TextWrapping = TextWrapping.Wrap,
        Watermark = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_17") };
    private readonly TextBlock timingStatus = Note("");
    private readonly Image image = new() { Stretch = Stretch.Uniform, MaxHeight = 420 };
    private readonly Image preview = new() { Stretch = Stretch.Uniform, MaxHeight = 220 };
    private readonly TextBlock imageNote = Note(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_18"));
    private readonly TextBlock status = Note("");
    private readonly StackPanel saveConflict = new() { Spacing = 4, IsVisible = false };
    private bool hasSaveConflict;
    private readonly TextBlock saveConflictNote = Note("");
    private readonly CheckBox replaceOriginal = new() { Content = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_19") };
    private readonly TextBlock videoStatus = Note("");
    private readonly TextBlock cacheNotice = Note("");
    private readonly TextBlock accountNote = Note("");
    private readonly TabControl workspaceTabs = new() { Name = "ClanWorkspaceTabs", SelectedIndex = 0 };
    private readonly Control executionControls;
    private readonly StackPanel simulationPanel = new() { Spacing = 8 };
    private readonly TextBlock simulationLineup = Note("");
    private readonly Control simulationSelector;
    private readonly TextBlock modeAdvice = Note("");
    private readonly Button draftModeSwitch;
    private readonly Button useCalibratedSpeed;
    private int? calibratedSpeed;
    private readonly Button useLatest;
    private readonly Control[] editorControls;
    private readonly StackPanel formalPanel = new() { Spacing = 8 };
    private readonly Button switchToSimulation;
    private bool simulationDraft;
    private bool BrowsingSimulationInFormalMode => (workspaceTabs.SelectedIndex == 1 || simulationDraft || hasSaveConflict)
        && ExecutionMode == PcrClanDailyExecution.FormalDaily;
    public string StatusText => ManualMatchActive ? dailyPlan.StatusText : status.Text ?? "";
    public string ExecutionMode => executionLoaded ? execution.Mode : "unavailable";
    internal bool ManualMatchActive => workspaceTabs.SelectedIndex == 2 && dailyPlan.ManualActive;
    public string StartHint => ManualMatchActive ? PcrText.T("pcr.clan.guide.view.start_hint")
        : BrowsingSimulationInFormalMode ? PcrText.T("pcr.clan.guide.view.start_hint_2") : ExecutionHint;
    private bool FormalAvailable => displayCalibration.Supports("formal") && displayCalibration.FormalOpening;
    private string ManualExecutionHint => displayCalibration.Error == null && !displayCalibration.Capabilities.Contains("formal")
        ? PcrText.T("pcr.clan.guide.view.manual_execution_hint")
        : PcrText.T("pcr.clan.guide.view.manual_execution_hint_2");
    private string ExecutionHint => ExecutionMode switch
    {
        PcrClanDailyExecution.Simulation => PcrText.T("pcr.clan.guide.view.execution_hint"),
        PcrClanDailyExecution.FormalDaily when !FormalAvailable => ManualExecutionHint,
        PcrClanDailyExecution.FormalDaily when !displayCalibration.Supports("carryover") => PcrText.T("pcr.clan.guide.view.execution_hint_2"),
        PcrClanDailyExecution.FormalDaily => PcrText.T("pcr.clan.guide.view.execution_hint_3"),
        _ => PcrText.T("pcr.clan.guide.view.execution_hint_4")
    };
    public int BattleSpeed => execution.BattleSpeed;
    public string ExecutionSummaryText => executionSummary.Text ?? "";
    public event EventHandler? ExecutionModeChanged;
    public event EventHandler? AccountRefreshRequested;
    public event EventHandler? ManageAccountRequested;
    public string? ExecutionConfirmationForStart
    {
        get
        {
            if (!executionLoaded || ManualMatchActive || BrowsingSimulationInFormalMode || !HasCurrentConfirmation) return null;
            if (execution.Mode == PcrClanDailyExecution.Simulation) return Capture().ConfirmedFor;
            try
            {
                var plan = PcrClanDailyExecution.CreatePlan(configDirectory, repository, DateTimeOffset.Now);
                return SameFormalAccount(plan) ? (string?)plan["confirmed_for"] : null;
            }
            catch { return null; }
        }
    }
    public bool HasCurrentConfirmation
    {
        get { if (!loaded || loading || dailyPlan.IsLoading) return false; try { var value = Capture(); return value.ConfirmedFor != null && value.ConfirmedFor == (string?)PcrClanGuide.BuildPlan(value, configDirectory, repository, DateTimeOffset.Now)["confirmed_for"]; } catch { return false; } }
    }

    public PcrClanGuideView() : this(null) { }
    public PcrClanGuideView(string? repository) : this(repository ?? PcrAlphaOwner.Repository, PcrClanGuide.StatePath, AppPaths.ConfigDirectory, true) { }
    public PcrClanGuideView(string repository, string statePath, string configDirectory) : this(repository, statePath, configDirectory, false) { }
    private PcrClanGuideView(string repository, string statePath, string configDirectory, bool deferLoad)
    {
        this.repository = Path.GetFullPath(repository); this.statePath = Path.GetFullPath(statePath); this.configDirectory = Path.GetFullPath(configDirectory);
        var guide = new StackPanel { Spacing = 6 };
        workspaceTabs.ItemsSource = new[]
        {
            new TabItem { Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_20") },
            new TabItem { Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_21") },
            new TabItem { Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_22") }
        };
        workspaceTabs.SelectedIndex = 0;
        Avalonia.Automation.AutomationProperties.SetName(workspaceTabs, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_23"));
        guide.Children.Add(workspaceTabs);
        Avalonia.Automation.AutomationProperties.SetName(executionMode, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_24"));
        Avalonia.Automation.AutomationProperties.SetName(battleSpeed, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_3"));
        useCalibratedSpeed = Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_25"), () =>
        {
            if (calibratedSpeed is int speed && !loading && ExecutionMode == PcrClanDailyExecution.Simulation)
                GuardExecution(() => ChangeBattleSpeed(speed));
        });
        useCalibratedSpeed.Name = "ClanUseCalibratedSpeed";
        useCalibratedSpeed.IsVisible = false;
        executionControls = Buttons(SectionLabel(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_26")), executionMode, speedLabel, battleSpeed, useCalibratedSpeed, formalSpeed);
        guide.Children.Add(executionControls);
        guide.Children.Add(modeAdvice);
        draftModeSwitch = Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_27"), () => GuardExecution(() => ChangeExecutionMode(PcrClanDailyExecution.Simulation)));
        guide.Children.Add(draftModeSwitch);
        useLatest = Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_28"), () => _ = UseSelectedAccountAsync());
        ToolTip.SetTip(useLatest, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_29"));
        var manage = Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_30"), () => ManageAccountRequested?.Invoke(this, EventArgs.Empty));
        manage.Name = "ClanManageAccount";
        var refresh = Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_31"), () => AccountRefreshRequested?.Invoke(this, EventArgs.Empty));
        refresh.Name = "ClanRoleData";
        ToolTip.SetTip(refresh, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_32"));
        guide.Children.Add(Buttons(SectionLabel(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_33")), accounts, manage, refresh, useLatest));
        accountNote.FontSize = 13;
        guide.Children.Add(accountNote);
        guide.Children.Add(executionSummary);
        guide.Children.Add(calibrationSummary);
        guide.Children.Add(selectionSummary);
        formalControls.Children.Add(Note(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_34")));
        formalControls.Children.Add(Buttons(Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_36"), PreviewDaily), Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_35"), ConfirmDaily)));
        switchToSimulation = Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_27"), () => GuardExecution(() => ChangeExecutionMode(PcrClanDailyExecution.Simulation)));
        simulationPanel.Children.Add(Buttons(switchToSimulation, Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_37"), () => workspaceTabs.SelectedIndex = 0),
            Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_38"), () => workspaceTabs.SelectedIndex = 2)));
        simulationPanel.Children.Add(simulationLineup);
        guide.Children.Add(simulationPanel);
        var editorStart = guide.Children.Count;
        guide.Children.Add(Buttons(Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_40"), OpenManualMatch), Note(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_39"))));
        var chooseWork = new StackPanel { Spacing = 8 };
        chooseWork.Children.Add(video);
        stopFetch = Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_41"), () => fetchCancel?.Cancel()); stopFetch.IsVisible = false;
        chooseWork.Children.Add(Buttons(Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_43"), async () => await FetchVideo()), Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_42"), PickBundle), stopFetch));
        chooseWork.Children.Add(CreateLocalCaptureControls());
        Avalonia.Automation.AutomationProperties.SetName(videoStatus, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_44"));
        chooseWork.Children.Add(videoStatus);
        Avalonia.Automation.AutomationProperties.SetName(cacheNotice, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_45"));
        chooseWork.Children.Add(cacheNotice);
        chooseWork.Children.Add(Buttons(page, package, teams));
        workSelection.Content = chooseWork; guide.Children.Add(workSelection);
        var source = new StackPanel { Spacing = 8 }; source.Children.Add(imageNote); source.Children.Add(image); source.Children.Add(preview); source.Children.Add(calibrationDetails);
        sourceDetails.Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_46");
        sourceDetails.Content = source; guide.Children.Add(sourceDetails);
        var target = new Grid { ColumnDefinitions = new ColumnDefinitions("*,*,*"), RowDefinitions = new RowDefinitions("Auto,Auto"), ColumnSpacing = 12, RowSpacing = 8 };
        var reference = new StackPanel { Spacing = 8 };
        var targetFields = new[] { ("period", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_51")), ("phase", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_55")), ("boss", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_48")), ("round_min", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_53")), ("round_max", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_52")), ("boss_name", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_47")), ("package", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_50")), ("team_label", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_54")), ("reference_damage", PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_49")) };
        for (var index = 0; index < targetFields.Length; index++)
        {
            var (key, label) = targetFields[index]; var panel = new StackPanel { Spacing = 3 }; panel.Children.Add(Note(label));
            var box = new TextBox(); Avalonia.Automation.AutomationProperties.SetName(box, label); fields.Add(key, box); panel.Children.Add(box);
            Watch(box, targetChanged: key is "period" or "phase" or "boss");
            if (index < 6) { Grid.SetRow(panel, index / 3); Grid.SetColumn(panel, index % 3); target.Children.Add(panel); }
            else reference.Children.Add(panel);
        }
        guide.Children.Add(new Expander { Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_56"), Content = target });
        guide.Children.Add(new TextBlock { Text = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_57"), FontSize = 16, FontWeight = FontWeight.SemiBold, Margin = new Thickness(0, 8, 0, 0) });
        guide.Children.Add(Note(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_58")));
        var roster = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*,Auto,Auto"), RowDefinitions = new RowDefinitions("Auto,Auto,Auto,Auto,Auto,Auto"), ColumnSpacing = 10, RowSpacing = 6 };
        foreach (var (text, col) in new[] { (PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_62"), 0), (PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_61"), 1), (PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_60"), 2), (PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_59"), 3) }) { var label = Note(text); Grid.SetColumn(label, col); roster.Children.Add(label); }
        for (var n = 0; n < 5; n++)
        {
            var row = members[n]; var index = Note((n + 1).ToString()); Grid.SetRow(index, n + 1); roster.Children.Add(index);
            foreach (var (control, col) in new (Control, int)[] { (row.Role, 1), (row.Star, 2), (row.Set, 3) }) { Grid.SetColumn(control, col); Grid.SetRow(control, n + 1); roster.Children.Add(control); }
            Avalonia.Automation.AutomationProperties.SetName(row.Role, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_63", n + 1));
            Avalonia.Automation.AutomationProperties.SetName(row.Star, PcrText.T("pcr.axis.view.build_unit_card_5", n + 1));
            Avalonia.Automation.AutomationProperties.SetName(row.Set, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_64", n + 1));
            Watch(row.Role); Watch(row.Star); row.Set.SelectionChanged += (_, _) => Invalidate();
        }
        guide.Children.Add(roster);
        guide.Children.Add(Buttons(Note(PcrText.T("pcr.axis.view.build_opening_row_5")), auto, Note(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_65")), support));
        guide.Children.Add(new StackPanel { Children = { supportRole } });
        guide.Children.Add(new Expander { Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_66"), Content = Note(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_67")) });
        var timing = new StackPanel { Spacing = 6 }; timing.Children.Add(Note(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_68"))); timing.Children.Add(switches);
        timing.Children.Add(timingStatus);
        guide.Children.Add(new Expander { Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_69"), Content = timing });
        Avalonia.Automation.AutomationProperties.SetName(replaceOriginal, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_70"));
        Avalonia.Automation.AutomationProperties.SetName(saveConflictNote, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_71"));
        saveConflict.Children.Add(saveConflictNote);
        saveConflict.Children.Add(replaceOriginal);
        guide.Children.Add(saveConflict);
        guide.Children.Add(Buttons(Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_74"), () => _ = PersistAsync(true)), Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_73"), () => _ = PersistAsync(false)), Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_72"), () => _ = ReloadAsync())));
        guide.Children.Add(new Expander { Header = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_75"), Content = reference });
        editorControls = guide.Children.Skip(editorStart).Where(control => control != saveConflict).ToArray();
        guide.Children.Add(status);
        dailyPlan = new PcrClanDailyPlanView(this.repository, PcrClanDailyPlan.PathFor(this.configDirectory), this.configDirectory,
            this.statePath, Capture, () => !hasSaveConflict && HasCurrentConfirmation, LoadReviewed, LoadReviewedAsync, CaptureRecommendationContext)
            { LoadTrial = LoadTrialReviewedAsync, LoadManualDraft = LoadManualDraftAsync };
        dailyPlan.ManualModeChanged += (_, _) =>
        {
            UpdateWorkspace(openPage: true);
            ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
        };
        simulationSelector = dailyPlan.CreateSimulationSelector();
        simulationPanel.Children.Add(simulationSelector);
        dailyDetails.Content = dailyPlan;
        guide.Children.Add(dailyDetails);
        formalPanel.Children.Add(formalControls);
        guide.Children.Add(formalPanel);
        Content = new ScrollViewer { Content = guide, Margin = new Thickness(14, 8, 14, 10), HorizontalScrollBarVisibility = Avalonia.Controls.Primitives.ScrollBarVisibility.Disabled };
        workspaceTabs.SelectionChanged += (_, args) =>
        {
            if (args.Source != workspaceTabs) return;
            if (workspaceTabs.SelectedIndex != 2)
            {
                dailyPlan.CloseManual();
                dailyPlan.LeavePlanningPage();
            }
            // Keep editors attached, including unsaved roster values and jobs being loaded.
            // Browsing pages must never persist a mode or start an account read.
            UpdateWorkspace(openPage: true);
            ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
        };
        UpdateWorkspace(openPage: true);
        page.SelectionChanged += (_, _) => { if (!displaying) Guard(() => PopulatePackages(true), true); };
        package.SelectionChanged += (_, _) => { if (!displaying) Guard(() => PopulateTeams(true), true); };
        teams.SelectionChanged += (_, _) => { if (!displaying && teams.SelectedItem is Choice choice) _ = SelectJobAsync(choice.Value); };
        accounts.SelectionChanged += (_, _) =>
        {
            if (displaying) return;
            _ = UseSelectedAccountAsync();
        };
        auto.SelectionChanged += (_, _) => Invalidate(); support.SelectionChanged += (_, _) => { supportRole.IsVisible = (support.SelectedItem as Choice)?.Value == "specified"; Invalidate(); if (!displaying) UpdateCalibrationSummary(); };
        Watch(supportRole); Watch(switches); Watch(video);
        executionMode.SelectionChanged += (_, _) => { if (!displaying && executionMode.SelectedItem is Choice selected) GuardExecution(() => ChangeExecutionMode(selected.Value)); };
        battleSpeed.SelectionChanged += (_, _) => { if (!displaying && battleSpeed.SelectedItem is Choice selected) GuardExecution(() => ChangeBattleSpeed(int.Parse(selected.Value, CultureInfo.InvariantCulture))); };
        foreach (var (control, name) in new (Control, string)[] { (video, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_76")), (page, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_81")), (package, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_82")), (teams, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_83")), (accounts, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_80")), (auto, PcrText.T("pcr.axis.view.build_opening_row_5")), (support, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_79")), (supportRole, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_78")), (switches, PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_77")) })
            Avalonia.Automation.AutomationProperties.SetName(control, name);
        DetachedFromVisualTree += (_, _) => { fetchCancel?.Cancel(); CancelPendingLoad(); ReleaseImages(); };
        sourceDetails.PropertyChanged += (_, e) =>
        {
            if (e.Property != Expander.IsExpandedProperty) return;
            if (sourceDetails.IsExpanded) RestoreImages();
            else ReleaseImages();
        };
        AttachedToVisualTree += (_, _) =>
        {
            if (sourceDetails.IsExpanded) RestoreImages();
        };
        if (deferLoad) _ = ReloadAsync(); else Reload();
    }
    private static TextBlock SectionLabel(string text) => new()
    {
        Text = text, FontWeight = FontWeight.SemiBold, VerticalAlignment = VerticalAlignment.Center, MinWidth = 74
    };
    private void OpenManualMatch()
    {
        if (loading) { status.Text = PcrText.T("pcr.clan.guide.view.open_manual_match"); return; }
        workspaceTabs.SelectedIndex = 2;
        dailyDetails.IsExpanded = true;
        _ = dailyPlan.PreviewManualAsync();
    }
    private void UpdateWorkspace(bool openPage = false)
    {
        var library = workspaceTabs.SelectedIndex <= 0;
        var simulation = workspaceTabs.SelectedIndex == 1;
        var planning = workspaceTabs.SelectedIndex == 2;
        foreach (var control in editorControls) control.IsVisible = library;
        saveConflict.IsVisible = library && hasSaveConflict;
        simulationPanel.IsVisible = simulation;
        var manual = ManualMatchActive;
        dailyDetails.IsVisible = planning;
        formalPanel.IsVisible = planning && !manual;
        executionControls.IsVisible = selectionSummary.IsVisible = status.IsVisible = !manual;
        if (planning) dailyPlan.OpenPlanningPage();
        if (openPage && planning) dailyDetails.IsExpanded = true;
        switchToSimulation.IsVisible = BrowsingSimulationInFormalMode;
        draftModeSwitch.IsVisible = library && BrowsingSimulationInFormalMode;
        simulationSelector.IsEnabled = !loading && ExecutionMode == PcrClanDailyExecution.Simulation;
        modeAdvice.Text = BrowsingSimulationInFormalMode
            ? PcrText.T("pcr.clan.guide.view.update_workspace")
            : planning && ExecutionMode == PcrClanDailyExecution.Simulation
                ? FormalAvailable ? PcrText.T("pcr.clan.guide.view.update_workspace_2")
                    : ManualExecutionHint + "。"
                : "";
        modeAdvice.IsVisible = !manual && !string.IsNullOrEmpty(modeAdvice.Text);
        executionSummary.IsVisible = !manual && !BrowsingSimulationInFormalMode && (!executionLoaded || execution.Mode == PcrClanDailyExecution.FormalDaily || simulation);
        calibrationSummary.IsVisible = !manual && !BrowsingSimulationInFormalMode && displaySnapshot != null;
        if (simulation) UpdateSimulation();
        if (openPage && Content is ScrollViewer scroll) scroll.Offset = default;
    }
    private void UpdateSimulation()
    {
        if (workspaceTabs.SelectedIndex != 1) return;
        var owned = (displaySnapshot?["units"] as JArray)?.OfType<JObject>()
            .Select(unit => (int?)unit["unit_id"]).OfType<int>().ToHashSet();
        var complete = (bool?)displaySnapshot?["ownership_complete"] == true;
        var lines = new List<string>();
        foreach (var member in members)
        {
            var name = member.Role.Text?.Trim();
            if (string.IsNullOrEmpty(name)) continue;
            var ownership = PcrText.T("pcr.clan.guide.view.update_simulation");
            if (owned != null)
            {
                try { ownership = owned.Contains(Resolve(name)) ? PcrText.T("pcr.clan.guide.view.update_simulation_2") : complete ? PcrText.T("pcr.clan.guide.view.update_simulation_3") : PcrText.T("pcr.clan.guide.view.update_simulation_4"); }
                catch (InvalidDataException) { ownership = PcrText.T("pcr.clan.guide.view.update_simulation_5"); }
            }
            var star = string.IsNullOrWhiteSpace(member.Star.Text) ? PcrText.T("pcr.clan.guide.view.update_simulation_7") : PcrText.T("pcr.clan.guide.view.update_simulation_6", member.Star.Text.Trim());
            lines.Add(PcrText.T("pcr.clan.guide.view.update_simulation_8", name, ownership, star, member.Set.SelectedItem ?? PcrText.T("pcr.clan.guide.view.update_simulation_9")));
        }
        simulationLineup.Text = lines.Count == 0 ? PcrText.T("pcr.clan.guide.view.update_simulation_10")
            : string.Join(Environment.NewLine, lines) + Environment.NewLine
                + PcrText.T("pcr.clan.guide.view.update_simulation_11", auto.SelectedItem ?? PcrText.T("pcr.clan.guide.view.update_simulation_9"), support.SelectedItem ?? PcrText.T("pcr.clan.guide.view.update_simulation_12"));
    }
    private void RestoreImages()
    {
        if (!replacingJob) _ = RestoreImagesAsync();
    }
    private void ReleaseImages()
    {
        imageVersion++;
        image.Source = null; preview.Source = null;
        bitmap?.Dispose(); bitmap = null; previewBitmap?.Dispose(); previewBitmap = null;
    }
    private static ComboBox Toggle(bool unchanged) => new() { MinWidth = 100, ItemsSource = new[] { unchanged ? PcrText.T("pcr.clan.guide.view.toggle") : PcrText.T("pcr.clan.guide.view.update_simulation_9"), PcrText.T("pcr.interface.option.alpha_rewards_final.yes.label"), PcrText.T("pcr.interface.option.alpha_rewards_final.no.label") }, SelectedIndex = 0 };
    private static TextBlock Note(string text) => new() { Text = text, TextWrapping = TextWrapping.Wrap };
    private static WrapPanel Buttons(params Control[] controls)
    { var panel = new WrapPanel(); foreach (var item in controls) { item.Margin = new Thickness(0, 0, 8, 5); panel.Children.Add(item); } return panel; }
    private Button Button(string label, Action action)
    { var button = new Button { Content = label }; button.Click += (_, _) => { try { action(); } catch (Exception ex) { status.Text = PcrText.T("pcr.axis.view.button", ex.Message); } }; return button; }
    private void SetVideoStatus(string text) { videoStatus.Text = text; status.Text = text; }
    private void Guard(Action action, bool videoChoice = false)
    { try { action(); } catch (Exception ex) { document.ConfirmedFor = null; var message = PcrText.T("pcr.clan.guide.view.guard", ex.Message); if (videoChoice) SetVideoStatus(message); else status.Text = message; } }
    private void Watch(TextBox box, bool targetChanged = false) => box.PropertyChanged += (_, e) =>
    {
        if (e.Property != TextBox.TextProperty || displaying) return;
        Invalidate();
        if (targetChanged) UpdateCalibrationSummary();
    };
    private void Invalidate()
    {
        if (displaying) return;
        CancelPendingLoad(); document.ConfirmedFor = null; execution.ConfirmedFor = null;
        UpdateSelectionSummary(); RefreshSaveChoice();
        status.Text = PcrText.T("pcr.clan.guide.view.invalidate");
    }

    private void RefreshSaveChoice()
    {
        replaceOriginal.IsChecked = false;
        var old = PcrClanGuide.SaveConflict(document, CaptureRecommendationContext().Job);
        var changed = hasSaveConflict != (old != null);
        hasSaveConflict = old != null;
        if (old != null)
        {
            var reason = PcrClanGuide.CanReuse(old, document.SnapshotPath) ? PcrText.T("pcr.clan.guide.view.refresh_save_choice_2") : PcrText.T("pcr.clan.guide.view.refresh_save_choice");
            var target = old.Job["boss"]?.Type == JTokenType.Integer ? $"（{old.Job["period"]} {old.Job["phase"]}{old.Job["boss"]}）" : "";
            saveConflictNote.Text = PcrText.T("pcr.clan.guide.view.refresh_save_choice_3", reason, target)
                + PcrText.T("pcr.clan.guide.view.refresh_save_choice_4");
        }
        if (changed) { UpdateWorkspace(); ExecutionModeChanged?.Invoke(this, EventArgs.Empty); }
    }

    private bool TakeReplacementChoice(PcrClanGuideDocument value)
    {
        var requested = saveConflict.IsVisible && replaceOriginal.IsChecked == true;
        replaceOriginal.IsChecked = false;
        if (accounts.SelectedItem is Choice account && !SameSnapshotPath(account.Value, value.SnapshotPath))
            throw new InvalidOperationException("账号资料尚未成功切换，请重新选择账号后保存。");
        if (requested && PcrClanGuide.SaveConflict(value) == null)
            throw new InvalidOperationException("作业已变化，请重新选择保存方式。");
        return requested;
    }
    private void UpdateSelectionSummary()
    {
        UpdateSimulation();
        var roster = members.Select(m => m.Role.Text?.Trim()).Where(name => !string.IsNullOrEmpty(name)).ToArray();
        if (string.IsNullOrEmpty(document.SelectedJobId) && roster.Length == 0 && fields.Values.All(field => string.IsNullOrWhiteSpace(field.Text)))
        {
            selectionSummary.Text = PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_6");
            return;
        }
        string Value(string key) => fields[key].Text?.Trim() is { Length: > 0 } text ? text : PcrText.T("pcr.clan.guide.view.value");
        selectionSummary.Text = PcrText.T("pcr.clan.guide.view.update_selection_summary", Value("team_label"), Value("boss"), Value("phase"), Value("period"));
        if (document.Job["source"] is JObject source && IsLocalCapture(source))
            selectionSummary.Text += Environment.NewLine + PcrText.T("pcr.clan.guide.view.update_selection_summary_2", CaptureOrigin(source));
        if (roster.Length > 0) selectionSummary.Text += Environment.NewLine + string.Join(" / ", roster);
    }
    private static bool? State(ComboBox box) => box.SelectedIndex == 1 ? true : box.SelectedIndex == 2 ? false : null;
    private static bool? ParseState(string value)
    {
        var text = value.Trim();
        if (text.Length == 0 || text == PcrText.T("pcr.clan.guide.view.toggle") || text == "不变") return null;
        if (text == "true" || text == PcrText.T("pcr.axis.view.apply_auto_button_2") || text == PcrText.T("pcr.interface.option.alpha_rewards_final.yes.label") || text == "开" || text == "开启") return true;
        if (text == "false" || text == PcrText.T("pcr.axis.view.apply_auto_button") || text == PcrText.T("pcr.interface.option.alpha_rewards_final.no.label") || text == "关" || text == "关闭") return false;
        throw new InvalidDataException("开关只填写开、关或不变。");
    }
    private static JToken Numeric(string? value)
    { if (string.IsNullOrWhiteSpace(value)) return JValue.CreateNull(); return long.TryParse(value.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var number) ? new JValue(number) : new JValue(value.Trim()); }
    private int Resolve(string text)
    {
        text = text.Trim(); var value = text.Split('·').Last().Trim();
        if (int.TryParse(value, out var id) && catalog?.Units.Any(u => u.UnitId == id) == true) return id;
        var matches = catalog?.Units.Where(u => u.Name == text).ToArray();
        if (matches?.Length != 1) throw new InvalidDataException("角色未对应原目录：" + (text.Length == 0 ? "尚未填写" : text));
        return matches[0].UnitId;
    }
    public PcrClanGuideDocument Capture()
    {
        var captured = JsonConvert.DeserializeObject<PcrClanGuideDocument>(JsonConvert.SerializeObject(document))!;
        var job = captured.Job;
        foreach (var pair in fields) job[pair.Key] = pair.Key is "boss" or "round_min" or "round_max" or "reference_damage" ? Numeric(pair.Value.Text) : new JValue(pair.Value.Text?.Trim() ?? "");
        var ids = new JArray(); var stars = new JArray(); var sets = new JObject();
        foreach (var row in members)
        {
            JToken id;
            try { id = new JValue(Resolve(row.Role.Text ?? "")); } catch { id = JValue.CreateNull(); }
            ids.Add(id); stars.Add(Numeric(row.Star.Text));
            if (id.Type == JTokenType.Integer) sets[id.ToString()] = State(row.Set).HasValue ? new JValue(State(row.Set)) : JValue.CreateNull();
        }
        job["unit_ids"] = ids; job["stars"] = stars; job["set_by_unit"] = sets; job["auto"] = State(auto).HasValue ? new JValue(State(auto)) : JValue.CreateNull();
        job["support_mode"] = (support.SelectedItem as Choice)?.Value ?? "unknown";
        job["support_unit_id"] = JValue.CreateNull();
        if ((support.SelectedItem as Choice)?.Value == "specified")
        {
            try { job["support_unit_id"] = Resolve(supportRole.Text ?? ""); }
            catch { /* An unfinished support choice remains a draft, never an executable plan. */ }
        }
        var timeline = new JArray();
        var axis = (switches.Text ?? "").Trim();
        foreach (var line in (axis == "无切换" ? "" : axis).Split('\n', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries))
        {
            var cells = line.Split('|');
            if (cells.Length != 3) throw new InvalidDataException("秒数轴每行需有三列，用 | 分隔。");
            var values = new JObject();
            foreach (var setting in cells[2].Split(new[] { ';', '；' }, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
            {
                var split = setting.Split('=');
                if (split.Length != 2) throw new InvalidDataException("SET 切换填写角色=开或角色=关。");
                var id = Resolve(split[0]).ToString(CultureInfo.InvariantCulture);
                if (values.ContainsKey(id)) throw new InvalidDataException("同一秒的角色 SET 重复。");
                var state = ParseState(split[1]); if (!state.HasValue) throw new InvalidDataException("SET 差异必须明确开或关。");
                values[id] = state.Value;
            }
            var autoState = ParseState(cells[1]);
            timeline.Add(new JObject { ["remaining_seconds"] = Numeric(cells[0]), ["auto"] = autoState.HasValue ? new JValue(autoState) : JValue.CreateNull(), ["set_by_unit"] = values });
        }
        job["switches"] = axis.Length == 0 && unparsedSwitches ? JValue.CreateNull() : timeline;
        return captured;
    }
    // A Windows shortcut and a saved review may use different casing for the same directory.
    // Keep the original path in the reviewed material. Account, version and bytes are rechecked separately.
    private static bool SameSnapshotPath(string? left, string? right) =>
        !string.IsNullOrWhiteSpace(left) && string.Equals(left, right,
            OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal);

    private PcrClanGuideDocument CaptureRecommendationContext() => new()
    {
        BundlePath = document.BundlePath,
        BundleSha256 = document.BundleSha256,
        SelectedJobId = document.SelectedJobId,
        // A failed asynchronous account change can leave the picker ahead of the document.
        // Do not match the previous account while the user sees a different selection.
        SnapshotPath = accounts.SelectedItem is Choice selected && SameSnapshotPath(selected.Value, document.SnapshotPath)
            ? document.SnapshotPath : "",
        SnapshotSha256 = document.SnapshotSha256,
        Job = new JObject
        {
            ["period"] = fields["period"].Text?.Trim() ?? "",
            ["phase"] = fields["phase"].Text?.Trim() ?? "",
            ["boss"] = Numeric(fields["boss"].Text)
        }
    };
    private string RoleName(JToken? token)
    { var id = token?.Type == JTokenType.Integer ? (int?)token : null; return id.HasValue ? catalog?.Units.FirstOrDefault(u => u.UnitId == id)?.ToString() ?? id.ToString()! : ""; }
    public void Display(PcrClanGuideDocument value)
    {
        CancelPendingLoad();
        using var data = PrepareDisplay(value, sourceDetails.IsExpanded);
        ApplyDisplay(data);
    }
    private void ApplyDisplay(DisplayData data)
    {
        displaying = true;
        try
        {
            simulationDraft = false;
            document = data.Document; catalog = data.Catalog;
            workSelection.IsExpanded = string.IsNullOrEmpty(document.SelectedJobId);
            var job = document.Job;
            foreach (var pair in fields) pair.Value.Text = job[pair.Key]?.Type == JTokenType.Null ? "" : job[pair.Key]?.ToString() ?? "";
            var ids = job["unit_ids"] as JArray; var stars = job["stars"] as JArray;
            for (var index = 0; index < members.Length; index++)
            {
                var id = ids?.ElementAtOrDefault(index); var row = members[index];
                var candidate = job["members"] is JArray proposals ? proposals.ElementAtOrDefault(index) : null;
                var proposal = candidate?["proposal_unit_id"];
                row.Role.Text = RoleName(id?.Type == JTokenType.Integer ? id : proposal);
                row.Star.Text = stars?.ElementAtOrDefault(index)?.Type == JTokenType.Null ? "" : stars?.ElementAtOrDefault(index)?.ToString() ?? "";
                var set = id?.Type == JTokenType.Integer ? job["set_by_unit"]?[id.ToString()] : null;
                if (set?.Type != JTokenType.Boolean && candidate?["set"]?.Type == JTokenType.Boolean) set = candidate["set"];
                row.Set.SelectedIndex = set?.Type == JTokenType.Boolean ? ((bool)set ? 1 : 2) : 0;
            }
            auto.SelectedIndex = job["auto"]?.Type == JTokenType.Boolean ? ((bool)job["auto"]! ? 1 : 2) : 0;
            support.SelectedItem = ((IEnumerable<Choice>)support.ItemsSource!).FirstOrDefault(c => c.Value == (string?)job["support_mode"]);
            supportRole.Text = RoleName(job["support_unit_id"]); supportRole.IsVisible = (string?)job["support_mode"] == "specified";
            unparsedSwitches = job["switches"] is not JArray;
            switches.Text = job["switches"] is JArray timeline ? string.Join("\n", timeline.Select(step => PcrText.T("pcr.clan.guide.view.apply_display", step["remaining_seconds"], step["auto"]?.Type == JTokenType.Boolean ? ((bool)step["auto"]! ? PcrText.T("pcr.axis.view.apply_auto_button_2") : PcrText.T("pcr.axis.view.apply_auto_button")) : PcrText.T("pcr.clan.guide.view.toggle"), string.Join("；", (step["set_by_unit"] as JObject)?.Properties().Select(p => p.Name + "=" + (p.Value.Type == JTokenType.Boolean ? ((bool)p.Value ? PcrText.T("pcr.axis.view.apply_auto_button_2") : PcrText.T("pcr.axis.view.apply_auto_button")) : PcrText.T("pcr.clan.guide.view.update_simulation_9"))) ?? Array.Empty<string>())))) : "";
            timingStatus.Text = unparsedSwitches ? PcrText.T("pcr.clan.guide.view.apply_display_2") : PcrText.T("pcr.clan.guide.view.apply_display_3");
            var localCapture = IsLocalCapture(job["source"]);
            video.Text = localCapture ? "" : (string?)job["source"]?["url"] ?? "";
            fields["reference_damage"].IsReadOnly = localCapture;
            ReleaseImages();
            if (sourceDetails.IsExpanded)
            {
                bitmap = data.Image; previewBitmap = data.Preview; data.Image = data.Preview = null;
                image.Source = bitmap; preview.Source = previewBitmap;
                // The user may have expanded the details after the background read began.
                if (bitmap == null && previewBitmap == null) _ = RestoreImagesAsync();
            }
            imageNote.Text = localCapture ? DescribeCapture((JObject)job["source"]!) :
                PcrText.T("pcr.clan.guide.view.apply_display_4", job["source"]?["page"], job["source"]?["at_seconds"]);
            if (job["members"] is JArray candidateMembers && candidateMembers.Any(m => m["unit_id"]?.Type != JTokenType.Integer && m["proposal_unit_id"]?.Type == JTokenType.Integer))
                imageNote.Text += PcrText.T("pcr.clan.guide.view.apply_display_5");
            if (job["warnings"] is JArray warnings && warnings.Count > 0) imageNote.Text += "\n" + string.Join("；", warnings.Values<string>());
            ApplyAccount(data);
        }
        finally { displaying = false; }
        UpdateSelectionSummary();
    }
    public void LoadBundle(string path) => LoadBundle(path, null);
    private void LoadBundle(string path, int? preferredPage)
    {
        var next = PcrClanGuide.Bundle(path);
        var choices = PageChoices(next);
        var selected = preferredPage == null ? 0 : Array.FindIndex(choices, c => c.Value == preferredPage.Value.ToString(CultureInfo.InvariantCulture));
        if (selected < 0) throw new InvalidDataException("缓存中没有对应的分 P。");
        cacheNotice.Text = "";
        bundle = next;
        document.BundlePath = Path.GetFullPath(path); document.BundleSha256 = PcrClanGuide.Stamp(path)!; document.ConfirmedFor = null;
        displaying = true;
        try { page.ItemsSource = choices; page.IsVisible = !IsLocalCapture(next["source"]); page.SelectedIndex = choices.Length == 0 ? -1 : selected; }
        finally { displaying = false; }
        PopulatePackages();
        workSelection.IsExpanded = true;
        ShowBundleStatus();
    }
    private void PopulatePackages(bool asynchronously = false)
    {
        if (bundle == null) return;
        var number = (page.SelectedItem as Choice)?.Value;
        var list = ((JArray)bundle["jobs"]!).OfType<JObject>().Where(j => j["source"]?["page"]?.ToString() == number).Select(j => (string?)j["package"] ?? "").Distinct().ToArray();
        displaying = true;
        try { package.ItemsSource = list.Select(p => new Choice(p, p.Length == 0 ? PcrText.T("pcr.clan.guide.view.populate_packages") : p)).ToArray(); package.SelectedIndex = 0; }
        finally { displaying = false; }
        PopulateTeams(asynchronously);
    }
    private void PopulateTeams(bool asynchronously = false)
    {
        if (bundle == null) return;
        var number = (page.SelectedItem as Choice)?.Value; var name = (package.SelectedItem as Choice)?.Value;
        var list = ((JArray)bundle["jobs"]!).OfType<JObject>().Where(j => j["source"]?["page"]?.ToString() == number && ((string?)j["package"] ?? "") == name).ToArray();
        displaying = true;
        try { teams.ItemsSource = list.Select(TeamChoice).ToArray(); teams.SelectedIndex = 0; }
        finally { displaying = false; }
        if (teams.SelectedItem is Choice selected) { if (asynchronously) _ = SelectJobAsync(selected.Value); else SelectJob(selected.Value); }
        else { Invalidate(); SetVideoStatus(PcrText.T("pcr.clan.guide.view.populate_teams")); }
    }
    public void SelectJob(string jobId)
    {
        PcrClanGuide.Select(document, document.BundlePath, jobId);
        var expanded = workSelection.IsExpanded;
        try { Display(document); }
        finally { workSelection.IsExpanded = expanded; }
        if (!string.IsNullOrEmpty(cacheNotice.Text)) Invalidate();
        SynchronizeSelection(); status.Text = HasCurrentConfirmation ? PcrText.T("pcr.clan.guide.view.select_job") : PcrText.T("pcr.clan.guide.view.select_job_2");
        videoStatus.Text = status.Text;
    }
    private void SynchronizeSelection()
    {
        if (bundle == null) return;
        var selected = ((JArray)bundle["jobs"]!).OfType<JObject>().SingleOrDefault(j => (string?)j["source"]?["job_id"] == document.SelectedJobId);
        if (selected == null) return;
        var selectedPage = selected["source"]?["page"]?.ToString(); var selectedPackage = (string?)selected["package"] ?? "";
        var before = displaying; displaying = true;
        try
        {
            page.ItemsSource = PageChoices(bundle);
            page.IsVisible = !IsLocalCapture(bundle["source"]);
            page.SelectedItem = ((IEnumerable<Choice>)page.ItemsSource!).FirstOrDefault(c => c.Value == selectedPage);
            var jobs = ((JArray)bundle["jobs"]!).OfType<JObject>().Where(j => j["source"]?["page"]?.ToString() == selectedPage).ToArray();
            package.ItemsSource = jobs.Select(j => (string?)j["package"] ?? "").Distinct().Select(p => new Choice(p, p.Length == 0 ? PcrText.T("pcr.clan.guide.view.populate_packages") : p)).ToArray();
            package.SelectedItem = ((IEnumerable<Choice>)package.ItemsSource!).FirstOrDefault(c => c.Value == selectedPackage);
            teams.ItemsSource = jobs.Where(j => ((string?)j["package"] ?? "") == selectedPackage).Select(TeamChoice).ToArray();
            teams.SelectedItem = ((IEnumerable<Choice>)teams.ItemsSource!).FirstOrDefault(c => c.Value == document.SelectedJobId);
        }
        finally { displaying = before; }
    }
    public void RefreshAccounts()
    {
        var choices = new List<Choice>();
        foreach (var path in PcrClanGuide.SnapshotPaths(configDirectory))
        {
            try { choices.Add(AccountChoice(path, PcrClanGuide.ReadJson(path))); }
            catch { /* A malformed cache remains untouched and cannot be selected. */ }
        }
        var before = displaying; displaying = true;
        try { accounts.ItemsSource = choices; accounts.SelectedItem = choices.FirstOrDefault(c => SameSnapshotPath(c.Value, document.SnapshotPath)); }
        finally { displaying = before; }
        DescribeAccount();
    }
    public void UseAccountSnapshot(PcrGuideSnapshot snapshot)
    {
        var path = PcrClanGuide.SnapshotPaths(configDirectory).SingleOrDefault(p =>
            PcrClanGuide.Stamp(p)?.Equals(snapshot.Sha256, StringComparison.OrdinalIgnoreCase) == true)
            ?? throw new InvalidDataException("所选账号缓存已改变，请重新读取。");
        var next = JsonConvert.DeserializeObject<PcrClanGuideDocument>(JsonConvert.SerializeObject(document))!;
        next.SnapshotPath = path; next.SnapshotSha256 = PcrClanGuide.Stamp(path)!;
        var data = PcrClanGuide.Snapshot(next, configDirectory, repository, DateTimeOffset.Now, out _);
        if ((string?)data["account_id"] != snapshot.AccountId || (string?)data["server"] != snapshot.Server
            || (string?)data["content_version"] != snapshot.ContentVersion)
            throw new InvalidDataException("所选资料与账号身份不一致。");
        if (SameSnapshotPath(document.SnapshotPath, path) && document.SnapshotSha256 == next.SnapshotSha256) { RefreshAccounts(); return; }
        document.SnapshotPath = next.SnapshotPath; document.SnapshotSha256 = next.SnapshotSha256;
        Invalidate(); RefreshAccounts(); ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
        status.Text = PcrText.T("pcr.clan.guide.view.use_account_snapshot");
    }
    public void UseLatestAccount()
    {
        RefreshAccounts();
        if (accounts.SelectedItem is not Choice choice) { status.Text = PcrText.T("pcr.clan.guide.view.use_latest_account"); return; }
        var stamp = PcrClanGuide.Stamp(choice.Value) ?? throw new IOException("所选账号资料不存在，请重新读取。");
        if (document.SnapshotSha256 == stamp) return;
        document.SnapshotSha256 = stamp; Invalidate(); DescribeAccount(); ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
        status.Text = PcrText.T("pcr.clan.guide.view.use_latest_account_2");
    }
    private void DescribeAccount()
    {
        using var data = PrepareDisplay(document, false);
        ApplyAccount(data);
    }
    private void UpdateCalibrationSummary()
    {
        var calibration = displayCalibration;
        calibrationDetails.Text = calibration.Summary + Environment.NewLine + calibration.AutoBattleSummary;
        var formal = execution.Mode == PcrClanDailyExecution.FormalDaily;
        if (formal && executionLoaded)
        {
            formalSpeed.Text = FormalAvailable ? PcrText.T("pcr.clan.guide.view.update_calibration_summary") : PcrText.T("pcr.clan.guide.view.update_calibration_summary_2");
            executionSummary.Text = FormalAvailable
                ? PcrText.T("pcr.clan.guide.view.update_calibration_summary_3", ExecutionHint)
                    + (execution.BattleSpeed != 2 ? PcrText.T("pcr.clan.guide.view.update_calibration_summary_4") : "")
                : ManualExecutionHint + "。";
        }
        var capability = formal ? "formal" : "simulation";
        var label = formal ? PcrText.T("pcr.clan.calibration.label_2") : PcrText.T("pcr.clan.calibration.label");
        var version = (string?)displaySnapshot?["content_version"];
        var prefix = version == null ? PcrText.T("pcr.clan.guide.view.update_calibration_summary_5") : PcrText.T("pcr.clan.guide.view.update_calibration_summary_6", version);
        var reason = calibration.UnavailableReason(capability) ?? (!calibration.Supports(capability) ? PcrText.T("pcr.clan.guide.view.update_calibration_summary_7") : null);
        string? simulationTarget = null;
        var period = fields["period"].Text?.Trim();
        var phase = fields["phase"].Text?.Trim();
        var boss = Numeric(fields["boss"].Text);
        calibratedSpeed = null;
        if (reason == null && !formal)
        {
            (simulationTarget, reason) = calibration.CheckTarget("simulation", period, phase, boss, execution.BattleSpeed);
            // Do not write a different preference when browsing or loading a draft.
            if (executionLoaded && simulationTarget != null && reason != null && calibration.AutoBattleSpeeds != null)
            {
                var alternatives = calibration.AutoBattleSpeeds
                    .Where(speed => speed != execution.BattleSpeed
                        && calibration.CheckTarget("simulation", period, phase, boss, speed) == (simulationTarget, null))
                    .Take(2).ToArray();
                if (alternatives.Length == 1) calibratedSpeed = alternatives[0];
            }
        }
        useCalibratedSpeed.IsVisible = calibratedSpeed.HasValue;
        useCalibratedSpeed.IsEnabled = !loading && calibratedSpeed.HasValue;
        if (calibratedSpeed.HasValue) useCalibratedSpeed.Content = PcrText.T("pcr.clan.guide.view.update_calibration_summary_8", calibratedSpeed);
        if (reason == null && !formal && calibration.OwnUnitsOnly)
        {
            try
            {
                if (displaySnapshot == null || PcrClanGuide.SupportRequirement(Capture().Job, displaySnapshot).HasValue)
                    reason = PcrText.T("pcr.clan.guide.view.update_calibration_summary_9");
            }
            catch (Exception) { reason = PcrText.T("pcr.clan.guide.view.update_calibration_summary_10"); }
        }
        if (reason == null && formal && !calibration.FormalOpening) reason = PcrText.T("pcr.clan.guide.view.update_calibration_summary_11");
        if (reason == null && formal && execution.BattleSpeed != 2) reason = PcrText.T("pcr.clan.guide.view.update_calibration_summary_12");
        if (reason == null && !formal && execution.BattleSpeed != 1 && calibration.AutoBattleSpeeds?.Contains(execution.BattleSpeed) != true)
            reason = PcrText.T("pcr.clan.guide.view.update_calibration_summary_13", execution.BattleSpeed);
        calibrationSummary.Text = !executionLoaded ? PcrText.T("pcr.clan.guide.view.update_calibration_summary_14", prefix)
            : !formal && calibration.Supports("simulation") && boss.Type == JTokenType.Null && !string.IsNullOrEmpty(document.SelectedJobId)
                ? PcrText.T("pcr.clan.guide.view.update_calibration_summary_15", prefix)
            : calibratedSpeed != null ? PcrText.T("pcr.clan.guide.view.update_calibration_summary_16", prefix, simulationTarget, calibratedSpeed)
            : reason != null ? PcrText.T("pcr.clan.guide.view.update_calibration_summary_17", prefix, label, reason)
            : PcrText.T("pcr.clan.guide.view.update_calibration_summary_18", prefix, label,
                    simulationTarget == null ? "" : PcrText.T("pcr.clan.guide.view.update_calibration_summary_19", simulationTarget),
                    calibration.OwnUnitsOnly ? PcrText.T("pcr.clan.guide.view.update_calibration_summary_20") : "")
                + (formal ? PcrText.T("pcr.clan.guide.view.update_calibration_summary_22") : PcrText.T("pcr.clan.guide.view.update_calibration_summary_21"));
        if (calibration.LayoutPeriod != null && executionLoaded)
        {
            if (formal && calibration.Supports("carryover"))
                calibrationSummary.Text += PcrText.T("pcr.clan.guide.view.update_calibration_summary_23");
            else if (simulationTarget != null && (calibration.LayoutVersion != version || !calibration.HasTargetRecord("simulation", simulationTarget)))
                calibrationSummary.Text += PcrText.T("pcr.clan.guide.view.update_calibration_summary_24");
            if (calibration.LayoutVersion != version || period != null && string.CompareOrdinal(period, calibration.LayoutPeriod) > 0)
                calibrationSummary.Text += PcrText.T("pcr.clan.guide.view.update_calibration_summary_25");
        }
        if (!formal && simulationTarget == "2026-12 C4")
            calibrationSummary.Text += PcrText.T("pcr.clan.guide.view.update_calibration_summary_26");
    }
    private void Persist(bool confirm)
    {
        if (!loaded || loading || dailyPlan.IsLoading) throw new InvalidOperationException("原作业未成功载入，禁止覆盖。请保留原文件并重开。");
        var value = Capture();
        var replace = TakeReplacementChoice(value);
        var reviewedCapture = confirm ? CreateReviewedCapture(value) : null;
        loadedHash = PcrClanGuide.Save(value, statePath, loadedHash, configDirectory, repository, DateTimeOffset.Now,
            confirm, replace, out var currentOnly);
        string? warning = null;
        if (confirm && !currentOnly)
        {
            try { PcrClanGuide.SavePublicGuide(value, configDirectory, repository); }
            catch (Exception ex) { warning = ex.Message; }
        }
        FinishSave(value, reviewedCapture, confirm, currentOnly, warning);
    }
    private void FinishSave(PcrClanGuideDocument value, JObject? reviewedCapture, bool confirm, bool currentOnly, string? warning)
    {
        document = value;
        if (reviewedCapture != null) { bundle = reviewedCapture; SynchronizeSelection(); }
        RefreshSaveChoice();
        status.Text = currentOnly
            ? (confirm ? PcrText.T("pcr.clan.guide.view.finish_save_3") : PcrText.T("pcr.clan.guide.view.finish_save_2")) + PcrText.T("pcr.clan.guide.view.finish_save")
            : warning != null ? PcrText.T("pcr.clan.guide.view.finish_save_4") + warning
            : !confirm ? PcrText.T("pcr.clan.guide.view.finish_save_5")
            : executionLoaded && execution.Mode == PcrClanDailyExecution.Simulation ? PcrText.T("pcr.clan.guide.view.finish_save_6")
            : PcrText.T("pcr.clan.guide.view.finish_save_7");
        ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
    }
    public void ConfirmAndSave() => Persist(true);
    public void SaveDraft() => Persist(false);
    private void GuardExecution(Action action)
    { try { action(); } catch (Exception ex) { status.Text = PcrText.T("pcr.clan.guide.view.guard_execution", ex.Message); } }
    public void ChangeExecutionMode(string mode)
    {
        if (loading) throw new InvalidOperationException("正在载入公会战资料，请等待读取完成再修改模式或倍速。");
        try
        {
            if (!executionLoaded) throw new InvalidOperationException("会战模式未成功读取，禁止覆盖。请重新打开。");
            var value = new PcrClanDailyExecutionDocument { Mode = mode, BattleSpeed = mode == PcrClanDailyExecution.FormalDaily ? 2 : execution.BattleSpeed };
            executionHash = PcrClanDailyExecution.Save(value, PcrClanDailyExecution.PathFor(configDirectory), executionHash, ReadSavedModeStamp); execution = value;
        }
        catch
        {
            executionLoaded = false; SetExecutionDisplay(); ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
            throw;
        }
        SetExecutionDisplay(); ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
    }
    public void ChangeBattleSpeed(int speed)
    {
        if (loading) throw new InvalidOperationException("正在载入公会战资料，请等待读取完成再修改模式或倍速。");
        try
        {
            if (!executionLoaded || execution.Mode != PcrClanDailyExecution.Simulation)
                throw new InvalidOperationException("请在单次模拟模式设置倍速。");
            var value = new PcrClanDailyExecutionDocument { Mode = execution.Mode, BattleSpeed = speed };
            executionHash = PcrClanDailyExecution.Save(value, PcrClanDailyExecution.PathFor(configDirectory), executionHash, ReadSavedModeStamp); execution = value;
        }
        catch
        {
            executionLoaded = false; SetExecutionDisplay(); ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
            throw;
        }
        SetExecutionDisplay(); ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
    }
    private void SetExecutionDisplay()
    {
        replaceOriginal.IsChecked = false;
        if (executionLoaded && execution.Mode == PcrClanDailyExecution.Simulation) simulationDraft = false;
        var before = displaying; displaying = true;
        try
        {
            executionMode.SelectedItem = executionLoaded ? ((IEnumerable<Choice>)executionMode.ItemsSource!).Single(c => c.Value == execution.Mode) : null;
            battleSpeed.SelectedItem = executionLoaded ? ((IEnumerable<Choice>)battleSpeed.ItemsSource!).Single(c => c.Value == execution.BattleSpeed.ToString(CultureInfo.InvariantCulture)) : null;
            executionMode.IsEnabled = !loading;
            battleSpeed.IsEnabled = !loading && executionLoaded && execution.Mode == PcrClanDailyExecution.Simulation;
            battleSpeed.IsVisible = speedLabel.IsVisible = !executionLoaded || execution.Mode == PcrClanDailyExecution.Simulation;
            formalSpeed.IsVisible = executionLoaded && execution.Mode == PcrClanDailyExecution.FormalDaily;
        }
        finally { displaying = before; }
        formalControls.IsVisible = executionLoaded && execution.Mode == PcrClanDailyExecution.FormalDaily;
        dailyDetails.IsExpanded = formalControls.IsVisible || workspaceTabs.SelectedIndex == 2;
        UpdateWorkspace();
        if (!executionLoaded) executionSummary.Text = PcrText.T("pcr.clan.guide.view.set_execution_display");
        else if (execution.Mode == PcrClanDailyExecution.Simulation)
            executionSummary.Text = PcrText.T("pcr.clan.guide.view.set_execution_display_2", ExecutionHint, execution.BattleSpeed);
        UpdateCalibrationSummary();
    }
    public void PreviewDaily()
    {
        var request = PcrClanDailyExecution.BuildPlan(PcrClanDailyPlan.PathFor(configDirectory), statePath, configDirectory, repository, DateTimeOffset.Now);
        var preview = string.Join(Environment.NewLine, ((JObject)request["slot_plans"]!).Properties().Select(p => PcrText.T("pcr.clan.guide.view.preview_daily", p.Name, p.Value["period"], p.Value["phase"], p.Value["boss"], p.Value["package"], p.Value["team_label"], p.Value["source"]?["job_id"])))
            + Environment.NewLine + PcrText.T("pcr.clan.guide.view.preview_daily_2");
        try
        {
            var note = PcrClanDailyExecution.RequireCapabilities(request, repository);
            executionSummary.Text = preview + Environment.NewLine + note + PcrText.T("pcr.clan.guide.view.preview_daily_3");
        }
        catch (InvalidOperationException ex)
        {
            executionSummary.Text = preview + Environment.NewLine + PcrText.T("pcr.clan.guide.view.preview_daily_4") + ex.Message;
        }
    }
    private bool SameFormalAccount(JObject request) =>
        request["slot_plans"] is JObject { Count: 3 } slots && slots.Properties().All(row =>
            SameSnapshotPath((string?)row.Value["snapshot"]?["path"], document.SnapshotPath)
            && (string?)row.Value["snapshot"]?["sha256"] == document.SnapshotSha256);

    public void ConfirmDaily()
    {
        if (!executionLoaded || execution.Mode != PcrClanDailyExecution.FormalDaily) throw new InvalidOperationException("请先选择正式三刀模式；单次模拟确认不适用于三目标。");
        if (hasSaveConflict || simulationDraft)
            throw new InvalidOperationException("当前队伍仅供模拟，请先重新选择正式预设使用的作业。");
        if (!HasCurrentConfirmation) throw new InvalidOperationException("当前编辑尚未核对保存，请先保存或放弃编辑后重开。");
        var request = PcrClanDailyExecution.BuildPlan(PcrClanDailyPlan.PathFor(configDirectory), statePath, configDirectory, repository, DateTimeOffset.Now);
        if (!SameFormalAccount(request)) throw new InvalidOperationException("当前账号资料与正式预设不一致，请重新核对三队。");
        var value = new PcrClanDailyExecutionDocument { Mode = execution.Mode, BattleSpeed = 2, ConfirmedFor = (string?)request["confirmed_for"] };
        try
        {
            executionHash = PcrClanDailyExecution.Save(value, PcrClanDailyExecution.PathFor(configDirectory), executionHash, ReadSavedModeStamp); execution = value;
            _ = PcrClanDailyExecution.CreatePlan(configDirectory, repository, DateTimeOffset.Now); PreviewDaily();
        }
        catch
        {
            executionLoaded = false; SetExecutionDisplay(); ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
            throw;
        }
        status.Text = FormalAvailable ? PcrText.T("pcr.clan.guide.view.confirm_daily")
            : PcrText.T("pcr.clan.guide.view.confirm_daily_2");
    }
    public void LoadDailySlot(int slot) => dailyPlan.LoadSlot(slot);
    private void LoadReviewed(PcrClanGuideDocument value, string? expectedHash)
    {
        if (!loaded || loadedHash != expectedHash) throw new IOException("原作业已被其他窗口修改，请重开后载入；当前队伍未改变。");
        var nextBundle = PcrClanGuide.Bundle(value.BundlePath);
        // Decode before saving so a broken source image cannot replace the visible selection.
        using (var source = new Bitmap(new MemoryStream(PcrGuideData.ReadLocal((string)value.Job["source"]!["image_path"]!)))) { }
        var savedHash = PcrClanGuide.Save(value, statePath, expectedHash, configDirectory, repository, DateTimeOffset.Now, true);
        loaded = false;
        try
        {
            var (saved, readHash) = ReadSavedGuide(statePath);
            var plan = PcrClanGuide.CreatePlan(statePath, configDirectory, repository, DateTimeOffset.Now);
            if (readHash != savedHash || saved.SelectedJobId != value.SelectedJobId || saved.ConfirmedFor != (string?)plan["confirmed_for"])
                throw new IOException("当前模拟队写后核对失败，请重新打开。");
            loadedHash = readHash; bundle = nextBundle; cacheNotice.Text = ""; Display(saved); SynchronizeSelection(); loaded = true;
        }
        catch { document.ConfirmedFor = null; status.Text = PcrText.T("pcr.clan.guide.view.load_reviewed"); throw; }
        status.Text = PcrText.T("pcr.clan.guide.view.load_reviewed_2");
    }
    public void Reload()
    {
        loaded = false;
        cacheNotice.Text = "";
        try
        {
            var value = PcrClanGuide.Read(statePath, out loadedHash);
            Display(value);
            if (!string.IsNullOrEmpty(value.BundlePath))
            {
                bundle = PcrClanGuide.Bundle(value.BundlePath);
                SynchronizeSelection();
            }
            loaded = true; status.Text = HasCurrentConfirmation ? PcrText.T("pcr.clan.guide.view.reload") : PcrText.T("pcr.clan.guide.view.reload_2");
            dailyPlan.Reload();
            executionLoaded = false;
            execution = PcrClanDailyExecution.Read(PcrClanDailyExecution.PathFor(configDirectory), out executionHash);
            executionLoaded = true; SetExecutionDisplay(); ExecutionModeChanged?.Invoke(this, EventArgs.Empty);
        }
        catch (Exception ex) { status.Text = PcrText.T("pcr.axis.view.load_saved_state_2", ex.Message); }
    }
    private async void PickBundle()
    {
        try
        {
            var top = TopLevel.GetTopLevel(this); if (top == null) return;
            var files = await top.StorageProvider.OpenFilePickerAsync(new Avalonia.Platform.Storage.FilePickerOpenOptions { Title = PcrText.T("pcr.clan.guide.view.pick_bundle"), AllowMultiple = false });
            if (files.Count == 1) await LoadBundleAsync(files[0].Path.LocalPath);
        }
        catch (Exception ex) { SetVideoStatus(PcrText.T("pcr.clan.guide.view.pick_bundle_2", ex.Message)); }
    }
    private static JArray ReadCacheRecords(string path)
    {
        using var stream = new MemoryStream(PcrGuideData.ReadLocal(Path.GetFullPath(path)));
        using var text = new StreamReader(stream, new System.Text.UTF8Encoding(false, true));
        using var reader = new JsonTextReader(text) { DateParseHandling = DateParseHandling.None, MaxDepth = 32 };
        var records = JArray.Load(reader, new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
        if (reader.Read()) throw new InvalidDataException("缓存记录后有多余内容。");
        return records;
    }
    private (string Path, string Stamp, DateTimeOffset At, int Page)? FindCachedVideo(Uri uri, CancellationToken cancel)
    {
        var videoId = System.Text.RegularExpressions.Regex.Match(uri.AbsolutePath, @"^/video/(BV[0-9A-Za-z]{10})/?$");
        var pages = uri.Query.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries).Select(x => x.Split('=', 2))
            .Where(x => Uri.UnescapeDataString(x[0]) == "p").ToArray();
        if (!videoId.Success || pages.Length != 1 || pages[0].Length != 2
            || !System.Text.RegularExpressions.Regex.IsMatch(pages[0][1], @"^[0-9]{1,3}$")
            || !int.TryParse(pages[0][1], NumberStyles.None, CultureInfo.InvariantCulture, out var part) || part is < 1 or > 500) return null;
        var bvid = videoId.Groups[1].Value;
        var runtime = Path.GetFullPath(Path.Combine(repository, ".runtime")) + Path.DirectorySeparatorChar;
        var root = Path.Combine(runtime, "clan-guide-sources");
        if (!Directory.Exists(root)) return null;
        var candidates = new List<(string Path, string Stamp, DateTimeOffset At, int Page)>();
        foreach (var directory in Directory.EnumerateDirectories(root))
        {
            cancel.ThrowIfCancellationRequested();
            try
            {
                if ((File.GetAttributes(directory) & FileAttributes.ReparsePoint) != 0) continue;
                var path = Path.Combine(directory, "bundle.json"); var recognitionPath = Path.Combine(directory, "recognition.json");
                if (!File.Exists(path) || !File.Exists(recognitionPath)) continue;
                var stamp = PcrClanGuide.Stamp(path)!; var cached = PcrClanGuide.Bundle(path);
                if ((string?)cached["source"]?["bvid"] != bvid) continue;
                var matchingPages = ((JArray)cached["pages"]!).OfType<JObject>().Where(x => (int?)x["page"] == part).ToArray();
                if (matchingPages.Length != 1 || matchingPages[0]["cid"]?.Type != JTokenType.Integer || (long)matchingPages[0]["cid"]! <= 0) continue;
                var cid = (long)matchingPages[0]["cid"]!;
                var jobs = ((JArray)cached["jobs"]!).OfType<JObject>().Where(x => (int?)x["source"]?["page"] == part).ToArray();
                if (jobs.Length == 0) continue;
                var records = ReadCacheRecords(recognitionPath).OfType<JObject>().Where(x => (int?)x["page"] == part).ToArray();
                if (records.Length != 1 || records[0]["acquisition"] is not JObject acquisition
                    || (string?)acquisition["bvid"] != bvid || (int?)acquisition["page"] != part || (long?)acquisition["cid"] != cid
                    || acquisition["retrieved_at"]?.Type != JTokenType.String || records[0]["observations"] is not JArray observations) continue;
                var at = PcrGuideData.Observation((string)acquisition["retrieved_at"]!);
                if (at > DateTimeOffset.Now) continue;
                var recognitionStamp = PcrClanGuide.Stamp(recognitionPath);
                var valid = true;
                foreach (var job in jobs)
                {
                    cancel.ThrowIfCancellationRequested();
                    var source = job["source"] as JObject;
                    var image = (string?)source?["image_path"]; var id = (string?)source?["job_id"];
                    if (source == null || (string?)source["bvid"] != bvid || (long?)source["cid"] != cid || image == null || id == null
                        || source["at_seconds"]?.Type != JTokenType.Integer || !Path.IsPathFullyQualified(image)
                        || !Path.GetFullPath(image).StartsWith(runtime, StringComparison.OrdinalIgnoreCase)
                        || PcrClanGuide.Stamp(image) != (string?)source["image_sha256"]) { valid = false; break; }
                    var imageDir = Path.GetDirectoryName(image); var sourceDir = imageDir == null ? null : Path.GetDirectoryName(imageDir);
                    var sourceRoot = sourceDir == null ? null : Path.GetDirectoryName(sourceDir);
                    if (sourceDir == null || sourceRoot == null || !JToken.DeepEquals(PcrClanGuide.ReadJson(Path.Combine(sourceDir, "acquisition.json")), acquisition)
                        || PcrClanGuide.Stamp(Path.Combine(sourceRoot, "recognition.json")) != recognitionStamp) { valid = false; break; }
                    var matching = observations.OfType<JObject>().Where(x => JToken.DeepEquals(x["at_seconds"], source["at_seconds"])
                        && (string?)x["image_path"] == image).ToArray();
                    if (matching.Length != 1 || matching[0]["tables"] is not JArray tables
                        || tables.OfType<JObject>().Count(x => (string?)x["job_id"] == id) != 1) { valid = false; break; }
                }
                if (valid && PcrClanGuide.Stamp(path) == stamp) candidates.Add((path, stamp, at, part));
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception) { /* An incomplete or changed local cache is not a usable fallback. */ }
        }
        return candidates.OrderByDescending(x => x.At).ThenBy(x => x.Path, StringComparer.Ordinal).FirstOrDefault() is var found && found.Path != null ? found : null;
    }
    private async Task FetchVideo()
    {
        if (fetchCancel != null) { SetVideoStatus(PcrText.T("pcr.clan.guide.view.fetch_video")); return; }
        var url = video.Text?.Trim() ?? "";
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) || uri.Scheme != "https" || (uri.Host != "www.bilibili.com" && uri.Host != "bilibili.com") || uri.UserInfo != "") { SetVideoStatus(PcrText.T("pcr.clan.guide.view.fetch_video_2")); return; }
        using var cancel = new CancellationTokenSource(TimeSpan.FromMinutes(5)); fetchCancel = cancel; stopFetch.IsVisible = true;
        SetVideoStatus(PcrText.T("pcr.clan.guide.view.fetch_video_3"));
        var output = Path.Combine(repository, ".runtime", "clan-guide-sources", Guid.NewGuid().ToString("N"));
        using var child = new Process(); var started = false;
        try
        {
            child.StartInfo = new ProcessStartInfo { FileName = PcrRuntimePaths.ResolvePython(repository), WorkingDirectory = repository, UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = System.Text.Encoding.UTF8, StandardErrorEncoding = System.Text.Encoding.UTF8 };
            foreach (var arg in new[] { "-X", "utf8", "-B", Path.Combine(repository, "scripts", "prepare-clan-guide.py"), "--video-url", url, "--output", output }) child.StartInfo.ArgumentList.Add(arg);
            if (!child.Start()) throw new InvalidOperationException("视频获取程序未启动。");
            started = true;
            var stdout = child.StandardOutput.ReadToEndAsync(cancel.Token); var stderr = child.StandardError.ReadToEndAsync(cancel.Token);
            await child.WaitForExitAsync(cancel.Token); var text = await stdout; var error = await stderr;
            if (child.ExitCode != 0)
            {
                var detail = error.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).LastOrDefault() ?? "请检查网络后重试。";
                if (detail.Contains("HTTP Error 412", StringComparison.OrdinalIgnoreCase))
                {
                    SetVideoStatus(PcrText.T("pcr.clan.guide.view.fetch_video_4"));
                    var cached = await Task.Run(() => FindCachedVideo(uri, cancel.Token), cancel.Token);
                    if (cached is { } found && PcrClanGuide.Stamp(found.Path) == found.Stamp)
                    {
                        await LoadBundleAsync(found.Path, found.Page);
                        Invalidate();
                        cacheNotice.Text = PcrText.T("pcr.clan.guide.view.fetch_video_5", found.At.ToString("yyyy-MM-dd HH:mm:ss zzz"));
                        SetVideoStatus(PcrText.T("pcr.clan.guide.view.fetch_video_6"));
                        return;
                    }
                    detail = "B 站暂时拒绝自动获取（HTTP 412）；可稍后重试或导入已获取的作业包。";
                }
                else if (detail.StartsWith("ValueError: ", StringComparison.Ordinal)) detail = detail[12..];
                if (detail.Length > 300) detail = detail[..300] + "…";
                throw new InvalidOperationException(detail);
            }
            var last = text.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).LastOrDefault() ?? "";
            var result = JObject.Parse(last); var path = (string?)result["bundle_path"] ?? throw new InvalidDataException("视频获取未返回作业包。");
            if (Path.GetFullPath(path) != Path.Combine(output, "bundle.json")) throw new InvalidDataException("视频获取返回了其他目录。");
            await LoadBundleAsync(path);
        }
        catch (OperationCanceledException) { if (started && !child.HasExited) child.Kill(true); SetVideoStatus(PcrText.T("pcr.clan.guide.view.fetch_video_7")); }
        catch (Exception ex) { SetVideoStatus(PcrText.T("pcr.clan.guide.view.fetch_video_8", ex.Message)); }
        finally { fetchCancel = null; stopFetch.IsVisible = false; }
    }
}
