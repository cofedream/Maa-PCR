using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Data;
using Avalonia.Input;
using Avalonia.Layout;
using Avalonia.Markup.Xaml.MarkupExtensions;
using Avalonia.Media;
using Avalonia.Threading;
using Avalonia.VisualTree;
using Newtonsoft.Json.Linq;
using MFAAvalonia.Helper;

namespace MFAAvalonia.Pcr;

// Saved axis configuration page. Saving is safe; the execution adapter stays
// fail-closed until in-battle UB tapping has real calibration and field tests.
// Character selection is inline and the five picks are auto-sorted by their
// normal-attack distance, so ①号位 (front) is the right-most card (see
// PcrAxisView.Picker.cs).
//
// The timeline is one compact table, close to the community SET axis sheets:
//   剩余 | UB/跳秒 | ⑤ ④ ③ ② ① | AUTO | 操作
// The header shows the character avatar above each station number. Every body row
// is one step with exactly one trigger: a character UB (pick one of the five) or a
// 跳秒 delay (wait delay_ms after the recorded second, then apply this row's
// SET/AUTO and skip the UB check). The five station cells show ○ (SET on) and
// × (SET off) after the step. The first body row is the fixed 开局 row (per-station
// opening SET and opening AUTO). A new row starts from the previous row's SET/AUTO,
// and the saved document stores the per-step change relative to the previous row.
public sealed partial class PcrAxisView : UserControl
{
    private sealed record Choice(string Value, string Label)
    {
        public override string ToString() => Label;
    }

    // One picked slot. The card is deliberately compact and stacks three centred rows
    // — 排序+图标 / 角色名称 / 角色星级 — so five picks read as one small row instead
    // of five wide cards, and the name gets its own line.
    private sealed class UnitCard
    {
        public Border Root { get; set; } = null!;
        public Button Header { get; } = new()
        {
            Padding = new Thickness(0), HorizontalContentAlignment = HorizontalAlignment.Center,
            HorizontalAlignment = HorizontalAlignment.Center, Classes = { "BasicTight" }
        };
        public Button Remove { get; } = new()
        {
            Content = "×", FontSize = 14, Padding = new Thickness(2, 0), IsVisible = false,
            HorizontalAlignment = HorizontalAlignment.Right, VerticalAlignment = VerticalAlignment.Top,
            Classes = { "BasicTight" }
        };
        public Image Avatar { get; } = new()
        {
            Width = 40, Height = 40, Stretch = Stretch.Uniform, IsVisible = false
        };
        public TextBlock Name { get; } = new()
        {
            Text = PcrText.T("pcr.axis.view.unit_card"), FontSize = 11.5, FontWeight = FontWeight.SemiBold,
            TextWrapping = TextWrapping.Wrap, TextAlignment = TextAlignment.Center,
            HorizontalAlignment = HorizontalAlignment.Center,
            Margin = new Thickness(0, 3, 0, 0), MaxWidth = 130
        };
        public TextBlock Order { get; } = new()
        {
            FontSize = 15, FontWeight = FontWeight.Bold, VerticalAlignment = VerticalAlignment.Center
        };
        public NumericUpDown Stars { get; } = new()
        {
            Minimum = 1, Maximum = 6, Value = 5, Increment = 1, FormatString = "0", MinWidth = 60, Width = 66
        };
        public PcrAxisUnit? Selected { get; set; }
    }

    // One position column of a step row: only the SET state after the step.
    private sealed class PositionCell
    {
        public int Order { get; init; }
        public Border Root { get; set; } = null!;
        public Button Toggle { get; } = new()
        {
            Padding = new Thickness(0), HorizontalAlignment = HorizontalAlignment.Stretch,
            HorizontalContentAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Stretch,
            Classes = { "BasicTight" }
        };
        public int? UnitId { get; set; }
    }

    private sealed class StepRow
    {
        // A plain fixed-size text box: SukiUI's numeric control wraps the digit field
        // in a tall card with inner margins, which clipped two digit values at some
        // scale factors. Two digits need a fixed, predictable box.
        public TextBox Seconds { get; } = new()
        {
            Width = 72, Height = 32, Padding = new Thickness(0), MaxLength = 3,
            TextAlignment = TextAlignment.Center,
            HorizontalContentAlignment = HorizontalAlignment.Stretch,
            VerticalContentAlignment = VerticalAlignment.Center,
            HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center,
            FontSize = 13
        };
        public PositionCell[] Positions { get; } = CreatePositions();
        public Button Auto { get; } = new()
        {
            Padding = new Thickness(4, 2), HorizontalAlignment = HorizontalAlignment.Stretch,
            HorizontalContentAlignment = HorizontalAlignment.Center, Classes = { "BasicTight" }
        };
        // One trigger per row: a character UB (UnitId) or a 跳秒 delay (DelayMs).
        public Button Trigger { get; } = new()
        {
            Padding = new Thickness(2), HorizontalAlignment = HorizontalAlignment.Stretch,
            HorizontalContentAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Stretch,
            Classes = { "BasicTight" }
        };
        public Button Delete { get; } = new()
        {
            Content = PcrText.T("pcr.axis.view.step_row"), FontSize = 11, Padding = new Thickness(4, 1),
            HorizontalAlignment = HorizontalAlignment.Center, Classes = { "BasicTight" }
        };
        public Border SecondsCell { get; set; } = null!;
        public Border TriggerCell { get; set; } = null!;
        public Border AutoCell { get; set; } = null!;
        public Border OperationCell { get; set; } = null!;
        public int? UnitId { get; set; }
        public int? DelayMs { get; set; }
        // Each row shows the absolute SET/AUTO state after that step; the saved
        // document keeps the change relative to the previous row, so Capture and
        // AddAxisRow translate between the two views.
        public bool[] SetsByOrder { get; } = new bool[6];
        public bool AutoOn { get; set; }
        public int LastValidSeconds { get; set; }

        private static PositionCell[] CreatePositions()
        {
            var cells = new PositionCell[6];
            for (var order = 1; order <= 5; order++) cells[order] = new PositionCell { Order = order };
            return cells;
        }
    }

    private readonly string repository;
    private readonly string statePath;
    private readonly string configDirectory;
    private readonly UnitCard[] unitCards = Enumerable.Range(0, 5).Select(_ => new UnitCard()).ToArray();
    // Unsorted picks; positions are assigned by normal-attack distance and the
    // ①号位 (front) is drawn as the right-most card and the right-most column.
    private readonly List<PcrAxisUnit> selection = new();
    private readonly Dictionary<int, int> starsByUnit = new();
    private readonly Dictionary<int, bool> openingSetByUnit = new();
    private readonly List<StepRow> stepRows = new();
    // 战斗内打轴按游戏秒逐秒读数，4 倍速做不到，所以这里只提供 1 倍速和 2 倍速。
    private readonly ComboBox battleSpeed = new()
    {
        ItemsSource = new[] { new Choice("1", PcrText.T("pcr.axis.view.pcr_axis_view")), new Choice("2", PcrText.T("pcr.axis.view.pcr_axis_view_2")) },
        SelectedIndex = 0, MinWidth = 120
    };
    private const int SecondsColumn = 0;
    private const int TriggerColumn = 1;
    private const int FirstRoleColumn = 2;
    private const int LastRoleColumn = 6;
    private const int AutoColumn = 7;
    private const int OperationColumn = 8;
    private readonly Grid axisTable = new()
    {
        // 剩余 | UB/跳秒 | five ⑤..① columns (avatar + station number) | AUTO | 操作
        ColumnDefinitions = new ColumnDefinitions("100,96,64,64,64,64,64,88,72")
    };
    private readonly Border axisFrame = new() { BorderThickness = new Thickness(1, 1, 0, 0) };
    private readonly TextBlock summary = Note("");
    private readonly TextBlock status = Note("");
    private ScrollViewer pageScroll = null!;
    private Grid dialogOverlay = null!;
    private Border dialogCard = null!;
    internal ScrollViewer PageScroll => pageScroll;
    private bool openingAutoOn = true;
    private PcrAxisDocument document = new();
    private PcrAxisLibrarySession? library;
    private string? loadedHash;
    private bool loaded;
    private bool dirty;
    private bool displaying;
    private bool configBarBusy;
    private bool endModeBusy;
    private bool startModeBusy;
    private PcrAxisCatalog? catalog;
    private Button saveButton = null!;
    private ComboBox configSelector = null!;
    private ComboBox startPageSelector = null!;
    private ComboBox startSceneSelector = null!;
    private ComboBox endModeSelector = null!;
    private TextBlock startNote = null!;
    private TextBlock endModeNote = null!;
    private Button newConfigButton = null!;
    private Button renameConfigButton = null!;
    private Button deleteConfigButton = null!;
    private StackPanel renamePanel = null!;
    private TextBox renameBox = null!;
    private StackPanel deletePanel = null!;
    private TextBlock deleteConfirmText = null!;
    // The rename/delete buttons open an inline confirm panel. The config the panel was
    // opened for is captured here, so Confirm* always acts on that exact config even if
    // the active config changed while the panel was open. RefreshConfigBar (called by
    // switch/create/delete/reload) closes the panels, but the captured id stays until
    // the confirm/cancel runs, so a stale click can never hit the newly active config.
    private string? renameTargetId;
    private string? deleteTargetId;
    public string StatusText => status.Text ?? "";
    internal PcrAxisCatalog? Catalog => catalog;
    internal PcrAxisLibrarySession? Library => library;
    private bool HasVisibleTeam => catalog != null && document.Units is { Count: 5 }
        && unitCards.Reverse().Select(card => card.Selected?.UnitId ?? 0).SequenceEqual(document.Units);

    internal bool HasConfirmedPlan
    {
        get
        {
            if (!loaded || !HasVisibleTeam) return false;
            var confirmed = document.ConfirmedFor;
            if (confirmed == null) return false;
            try { return confirmed == PcrAxisRunner.Fingerprint(document); }
            catch { return false; }
        }
    }

    // Start must bind the visible team, saved axis and all three page settings.
    // The page settings live in the index, outside the document fingerprint.
    internal PcrAxisStartGuard RequireStartGuard()
    {
        if (!loaded || library?.ActiveId is not { } activeId)
            throw new InvalidOperationException(
                "打轴器还没有可执行的配置，任务尚未开始。请先在打轴器页新建配置、选好五人和轴并点“核对保存”。");
        var name = library.ActiveName ?? activeId;
        if (dirty)
            throw new InvalidOperationException(
                "打轴器页面上的配置“" + name + "”有未保存的修改，开始会运行上次保存的轴，因此拒绝开始。"
                + "请先点“核对保存”；如果要放弃修改，请点“还原”后再开始任务。");
        if (catalog == null || document.ConfirmedFor != null && !HasVisibleTeam)
            throw new InvalidOperationException(
                "打轴器角色目录不可用或页面未显示完整五人。请更新角色图鉴，点“还原”并核对队伍后再开始。");
        if (!HasConfirmedPlan)
            throw new InvalidOperationException(
                "打轴器页面上的配置“" + name + "”尚未核对保存，不能开始任务。请核对五人和轴后点“核对保存”。");
        PcrAxisLibrarySession current;
        try { current = PcrAxisLibrarySession.Load(configDirectory, statePath); }
        catch (Exception ex)
        {
            throw new InvalidOperationException(
                "打轴器配置列表载入失败，任务尚未开始：" + ex.Message + " 请在打轴器页点“还原”后重试。", ex);
        }
        if (current.ActiveId != activeId || (configSelector.SelectedItem as Choice)?.Value != activeId)
            throw new InvalidOperationException(
                "打轴器配置已在其他窗口切换：页面显示“" + name + "”，配置列表当前启用的是“"
                + (current.ActiveName ?? "另一个配置") + "”。请在打轴器页点“还原”刷新后再开始任务。");
        if (!PcrAxisRunner.IsStartScene(current.StartScene))
            throw new InvalidOperationException(
                "打轴器尚未选择开始场景，任务尚未开始。请先在打轴器页的“开始设置”里手动选择场景（训练模式、公会战模拟战、公会战正式战或大家的训练场），再重新开始。");
        if ((startPageSelector.SelectedItem as Choice)?.Value != current.StartPage
            || (startSceneSelector.SelectedItem as Choice)?.Value != current.StartScene
            || (endModeSelector.SelectedItem as Choice)?.Value != current.EndMode)
            throw new InvalidOperationException(
                "打轴器的开始页面、开始场景或结束设置已变化。请点“还原”，核对开始和结束设置后再开始。");
        string stamp;
        try { (_, stamp) = current.Read(activeId); }
        catch (Exception ex)
        {
            throw new InvalidOperationException(
                "打轴器配置“" + name + "”读取失败，任务尚未开始：" + ex.Message
                + " 请在打轴器页点“还原”后重试。", ex);
        }
        if (!string.Equals(stamp, loadedHash, StringComparison.Ordinal))
            throw new InvalidOperationException(
                "打轴器配置“" + name + "”已在其他窗口修改，页面还是旧内容，因此拒绝开始。"
                + "请在打轴器页点“还原”重新载入并核对后再开始任务。");
        return new PcrAxisStartGuard(activeId, name, PcrAxisRunner.CreateRequest(
            document, catalog, current.EndMode, current.StartPage, current.StartScene));
    }

    public PcrAxisView() : this(null) { }
    public PcrAxisView(string? repository) : this(repository ?? DefaultRepository(), PcrAxisRunner.DefaultStatePath, AppPaths.ConfigDirectory) { }
    internal PcrAxisView(string repository, string statePath, string configDirectory)
    {
        this.repository = Path.GetFullPath(string.IsNullOrWhiteSpace(repository) ? DefaultRepository() : repository);
        this.configDirectory = Path.GetFullPath(configDirectory);
        this.statePath = Path.GetFullPath(string.IsNullOrWhiteSpace(statePath)
            ? PcrAxisRunner.StatePath(this.configDirectory) : statePath);
        Content = BuildPage();
        AttachedToVisualTree += (_, _) => StartCandidateLoading();
        LoadSavedState();
    }

    private static string DefaultRepository()
    {
        var value = PcrAlphaOwner.Repository;
        return string.IsNullOrWhiteSpace(value) ? PcrRuntimePaths.ResolveDataRepository(AppContext.BaseDirectory) : value;
    }

    private Control BuildPage()
    {
        pageScroll = new ScrollViewer
        {
            Content = BuildContent(),
            Margin = new Thickness(16),
            HorizontalScrollBarVisibility = Avalonia.Controls.Primitives.ScrollBarVisibility.Disabled
        };
        // 导出/导入使用页面内弹窗（半透明遮罩＋居中卡片），不另开系统窗口。
        dialogCard = new Border
        {
            MaxWidth = 660, Padding = new Thickness(16), CornerRadius = new CornerRadius(12),
            BorderThickness = new Thickness(1),
            HorizontalAlignment = HorizontalAlignment.Center,
            VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(12)
        };
        dialogCard.Bind(Border.BackgroundProperty, new DynamicResourceExtension("SukiCardBackground"));
        dialogCard.Bind(Border.BorderBrushProperty, new DynamicResourceExtension("SukiBorderBrush"));
        var dim = new Border { Background = new SolidColorBrush(Color.FromArgb(140, 0, 0, 0)) };
        var centre = new Grid { Children = { dialogCard } };
        dialogOverlay = new Grid { IsVisible = false, Children = { dim, centre } };
        SizeChanged += (_, _) => { if (dialogOverlay.IsVisible) FitExchangeDialog(); };
        var layout = new Grid();
        layout.Children.Add(pageScroll);
        layout.Children.Add(dialogOverlay);
        return layout;
    }

    private StackPanel BuildContent()
    {
        var root = new StackPanel { Spacing = 10 };
        var captureScheme = new PcrCaptureSchemeSelector { Name = "PcrAxisScreenshotSchemeSelector" };
        captureScheme.Bind(PcrCaptureSchemeSelector.BackendProperty,
            new Binding("PcrSettings.ScreenshotBackend") { Mode = BindingMode.TwoWay });
        AutomationProperties.SetName(captureScheme, PcrText.T("pcr.axis.view.build_content"));
        root.Children.Add(captureScheme);
        root.Children.Add(BuildSettingsRow());
        root.Children.Add(BuildConfigBar());
        root.Children.Add(Note(PcrText.T("pcr.axis.view.build_content_2")));
        root.Children.Add(Note(PcrText.T("pcr.axis.view.build_content_3")));
        root.Children.Add(Heading(PcrText.T("pcr.axis.view.build_content_4")));
        root.Children.Add(Note(PcrText.T("pcr.axis.view.build_content_5")));
        root.Children.Add(new TextBlock { Text = PcrText.T("pcr.axis.view.build_content_6"), FontWeight = FontWeight.SemiBold });
        var roster = new WrapPanel();
        for (var index = 0; index < unitCards.Length; index++) roster.Children.Add(BuildUnitCard(index));
        root.Children.Add(roster);
        root.Children.Add(BuildCharacterPicker());
        root.Children.Add(Heading(PcrText.T("pcr.axis.view.build_content_7")));
        root.Children.Add(Note(PcrText.T("pcr.axis.view.build_content_8")));
        axisFrame.Child = axisTable;
        axisFrame.Bind(Border.BorderBrushProperty, new DynamicResourceExtension("SukiBorderBrush"));
        root.Children.Add(axisFrame);
        var actions = new WrapPanel();
        actions.Children.Add(Button(PcrText.T("pcr.axis.view.build_content_9"), AddStepFromButton));
        var sortButton = Button(PcrText.T("pcr.axis.view.build_content_10"), SortSteps);
        ToolTip.SetTip(sortButton, PcrText.T("pcr.axis.view.build_content_11"));
        actions.Children.Add(sortButton);
        saveButton = Button(PcrText.T("pcr.axis.view.build_content_12"), () => Persist(true));
        actions.Children.Add(saveButton);
        var revertButton = Button(PcrText.T("pcr.axis.view.build_content_13"), Reload);
        ToolTip.SetTip(revertButton, PcrText.T("pcr.axis.view.build_content_14"));
        actions.Children.Add(revertButton);
        AutomationProperties.SetName(battleSpeed, PcrText.T("pcr.axis.view.build_content_15"));
        // WrapPanel 会把每个子元素拉到行高，标签不垂直居中的话文字会贴顶，
        // 和下拉框里的文字不在同一条水平线上。战斗倍速放在“还原”右侧。
        var speedLabel = Note(PcrText.T("pcr.axis.view.build_content_15"));
        speedLabel.VerticalAlignment = VerticalAlignment.Center;
        var speedGroup = Buttons(speedLabel, battleSpeed);
        speedGroup.Margin = new Thickness(8, 0, 0, 0);
        actions.Children.Add(speedGroup);
        root.Children.Add(actions);
        root.Children.Add(summary);
        root.Children.Add(status);
        battleSpeed.SelectionChanged += (_, _) => { if (!displaying) Invalidate(); };
        RebuildAxisTable();
        return root;
    }

    private Border BuildUnitCard(int index)
    {
        var card = unitCards[index];
        // The card row reads ⑤④③②① left to right: ①号位 (front-most) is the
        // right-most slot, matching the in-game formation display. Each card stacks
        // three centred rows — 排序+图标 / 角色名称 / 角色星级 — and stays narrow, so
        // the five picks fit in one compact strip above the picker.
        var position = unitCards.Length - index;
        card.Order.Text = Circled(position);
        card.Order.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiPrimaryColor"));
        card.Name.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        var identity = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 4, VerticalAlignment = VerticalAlignment.Center
        };
        identity.Children.Add(card.Order);
        identity.Children.Add(card.Avatar);
        card.Header.Content = identity;
        AutomationProperties.SetName(card.Header, PcrText.T("pcr.axis.view.build_unit_card", position));
        card.Remove.Click += (_, _) =>
        {
            if (card.Selected is { } selected) RemoveUnit(selected.UnitId);
        };
        card.Remove.Bind(TemplatedControl.ForegroundProperty, new DynamicResourceExtension("SukiDangerColor"));
        AutomationProperties.SetName(card.Remove, PcrText.T("pcr.axis.view.build_unit_card_2", position));
        ToolTip.SetTip(card.Remove, PcrText.T("pcr.axis.view.build_unit_card_3"));
        // 排序+图标居中，× 叠在右上角，不占一行的高度。空槽位也保留头像那一行的高度，
        // 这样同一行里已选和未选的卡片高度一致。
        var top = new Grid { MinHeight = 40 };
        top.Children.Add(card.Header);
        top.Children.Add(card.Remove);

        var details = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 4,
            HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center
        };
        var starLabel = Note(PcrText.T("pcr.axis.view.build_unit_card_4"));
        starLabel.FontSize = 11;
        starLabel.VerticalAlignment = VerticalAlignment.Center;
        details.Children.Add(starLabel);
        details.Children.Add(card.Stars);
        AutomationProperties.SetName(card.Stars, PcrText.T("pcr.axis.view.build_unit_card_5", position));
        card.Stars.ValueChanged += (_, _) =>
        {
            if (displaying) return;
            if (card.Selected is { } unit) starsByUnit[unit.UnitId] = ReadStars(card);
            Invalidate();
        };

        var body = new StackPanel { Spacing = 2 };
        body.Children.Add(top);
        body.Children.Add(card.Name);
        body.Children.Add(details);
        card.Root = new Border
        {
            Child = body, Width = 144, Padding = new Thickness(6),
            Margin = new Thickness(0, 0, 6, 6), BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(8)
        };
        card.Root.Bind(Border.BackgroundProperty, new DynamicResourceExtension("SukiCardBackground"));
        card.Root.Bind(Border.BorderBrushProperty, new DynamicResourceExtension("SukiBorderBrush"));
        return card.Root;
    }

    private void LoadSavedState()
    {
        saveButton.IsEnabled = false;
        string? catalogError = null;
        var previousCatalog = catalog;
        try { catalog = PcrAxisCatalog.Load(repository); }
        catch (Exception ex) { catalog = null; catalogError = PcrText.T("pcr.axis.view.load_saved_state", ex.Message); }
        if (previousCatalog != null && previousCatalog.SourceSha256 != catalog?.SourceSha256)
        {
            // Candidate buttons capture unit objects. Rebuild them together with
            // the five cards when a pack was replaced or became unreadable.
            candidatePanel.Children.Clear();
            candidateButtons.Clear();
            candidateBuildIndex = 0;
            candidatesStarted = false;
            attributeTabs.Children.Clear();
            attributeButtons.Clear();
            attributeTabsBuilt = false;
            attributeFilter = 0;
            icons.Clear();
        }
        try { library = PcrAxisLibrarySession.Load(configDirectory, statePath); }
        catch (Exception ex)
        {
            library = null;
            loaded = false;
            loadedHash = null;
            dirty = false;
            Display(new PcrAxisDocument());
            RefreshConfigBar();
            status.Text = PcrText.T("pcr.axis.view.load_saved_state_2", ex.Message);
            return;
        }
        if (!TryLoadActiveFromLibrary(out var activeError))
        {
            status.Text = activeError!;
            return;
        }
        UpdateEditorEnablement();
        RefreshConfigBar();
        status.Text = catalogError ?? LoadedStatus();
    }

    private void Reload()
    {
        CloseExchangeDialogs();
        loaded = false;
        loadedHash = null;
        dirty = false;
        saveButton.IsEnabled = false;
        renamePanel.IsVisible = false;
        deletePanel.IsVisible = false;
        LoadSavedState();
        if (this.IsAttachedToVisualTree()) StartCandidateLoading();
    }

    // Keeps the library list usable when the active document alone is damaged, so
    // another config can still be selected without touching the broken file.
    private bool TryLoadActiveFromLibrary(out string? error)
    {
        error = null;
        try
        {
            LoadActiveFromLibrary();
            return true;
        }
        catch (Exception ex)
        {
            loaded = false;
            loadedHash = null;
            dirty = false;
            Display(new PcrAxisDocument());
            UpdateEditorEnablement();
            RefreshConfigBar();
            error = PcrText.T("pcr.axis.view.try_load_active_from_library", ex.Message);
            return false;
        }
    }

    // Loads the active config document into the editor. An empty library (or a
    // deleted last config) leaves the editor blank and disabled until 新建配置.
    private void LoadActiveFromLibrary()
    {
        if (library?.ActiveId is not { } activeId)
        {
            Display(new PcrAxisDocument());
            loaded = false;
            loadedHash = null;
            dirty = false;
            UpdateEditorEnablement();
            RefreshConfigBar();
            return;
        }
        var (value, stamp) = library.Read(activeId);
        Display(value);
        loadedHash = stamp;
        loaded = true;
        dirty = false;
        UpdateEditorEnablement();
        RefreshConfigBar();
    }

    private void UpdateEditorEnablement()
    {
        saveButton.IsEnabled = catalog != null && loaded;
    }

    private string LoadedStatus()
    {
        if (library?.ActiveName is not { } name) return PcrText.T("pcr.axis.view.loaded_status");
        return HasConfirmedPlan
            ? PcrText.T("pcr.axis.view.loaded_status_2", name)
            : PcrText.T("pcr.axis.view.loaded_status_3", name);
    }

    // Page-level starting settings sit left of the ending in one row; both are stored
    // in the library index, so switching them never edits the five-person team, the
    // axis, or its confirmation.
    private Control BuildSettingsRow()
    {
        var panel = new StackPanel { Spacing = 5 };
        var line = new WrapPanel();
        var startLabel = new TextBlock
        {
            Text = PcrText.T("pcr.axis.view.build_settings_row"), FontWeight = FontWeight.SemiBold, VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(0, 0, 6, 0)
        };
        line.Children.Add(startLabel);
        startPageSelector = new ComboBox
        {
            MinWidth = 150, VerticalAlignment = VerticalAlignment.Center
        };
        AutomationProperties.SetName(startPageSelector, PcrText.T("pcr.axis.view.build_settings_row_2"));
        ToolTip.SetTip(startPageSelector, PcrText.T("pcr.axis.view.build_settings_row_3"));
        startPageSelector.SelectionChanged += (_, _) => { if (!startModeBusy) OnStartSettingsSelectionChanged(); };
        line.Children.Add(startPageSelector);
        startSceneSelector = new ComboBox
        {
            MinWidth = 170, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(6, 0, 0, 0),
            PlaceholderText = PcrText.T("pcr.axis.view.build_settings_row_4")
        };
        AutomationProperties.SetName(startSceneSelector, PcrText.T("pcr.axis.view.build_settings_row_5"));
        ToolTip.SetTip(startSceneSelector, PcrText.T("pcr.axis.view.build_settings_row_6"));
        startSceneSelector.SelectionChanged += (_, _) => { if (!startModeBusy) OnStartSettingsSelectionChanged(); };
        line.Children.Add(startSceneSelector);
        var label = new TextBlock
        {
            Text = PcrText.T("pcr.axis.view.build_settings_row_7"), FontWeight = FontWeight.SemiBold, VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(18, 0, 6, 0)
        };
        line.Children.Add(label);
        endModeSelector = new ComboBox
        {
            MinWidth = 200, VerticalAlignment = VerticalAlignment.Center
        };
        AutomationProperties.SetName(endModeSelector, PcrText.T("pcr.axis.view.build_settings_row_8"));
        ToolTip.SetTip(endModeSelector, PcrText.T("pcr.axis.view.build_settings_row_9"));
        endModeSelector.SelectionChanged += (_, _) => { if (!endModeBusy) OnEndModeSelectionChanged(); };
        line.Children.Add(endModeSelector);
        panel.Children.Add(line);
        // Each explanation follows its own current selection instead of listing every
        // option: the starting note explains page+scene, the ending note the ending.
        startNote = Note("");
        panel.Children.Add(startNote);
        endModeNote = Note("");
        panel.Children.Add(endModeNote);
        RefreshStartSettingsSelectors();
        RefreshEndModeSelector();
        return panel;
    }

    private void RefreshStartSettingsSelectors()
    {
        startModeBusy = true;
        try
        {
            var pageItems = PcrAxisRunner.StartPages
                .Select(page => new Choice(page, PcrAxisRunner.StartPageLabel(page))).ToList();
            startPageSelector.ItemsSource = pageItems;
            var page = library?.StartPage ?? PcrAxisRunner.DefaultStartPage;
            startPageSelector.SelectedItem = pageItems.FirstOrDefault(item => item.Value == page);
            startPageSelector.IsEnabled = library != null;
            var sceneItems = PcrAxisRunner.StartScenes
                .Select(scene => new Choice(scene, PcrAxisRunner.StartSceneLabel(scene))).ToList();
            startSceneSelector.ItemsSource = sceneItems;
            var scene = library?.StartScene ?? PcrAxisRunner.DefaultStartScene;
            startSceneSelector.SelectedItem = sceneItems.FirstOrDefault(item => item.Value == scene);
            startSceneSelector.IsEnabled = library != null;
            startNote.Text = PcrAxisRunner.StartDescription(page, scene);
        }
        finally { startModeBusy = false; }
    }

    private void ResetStartSettingsSelectors()
    {
        startModeBusy = true;
        try
        {
            var pageItems = startPageSelector.ItemsSource as IEnumerable<Choice> ?? Array.Empty<Choice>();
            var page = library?.StartPage ?? PcrAxisRunner.DefaultStartPage;
            startPageSelector.SelectedItem = pageItems.FirstOrDefault(item => item.Value == page);
            var sceneItems = startSceneSelector.ItemsSource as IEnumerable<Choice> ?? Array.Empty<Choice>();
            var scene = library?.StartScene ?? PcrAxisRunner.DefaultStartScene;
            startSceneSelector.SelectedItem = sceneItems.FirstOrDefault(item => item.Value == scene);
            startNote.Text = PcrAxisRunner.StartDescription(page, scene);
        }
        finally { startModeBusy = false; }
    }

    private void RefreshEndModeSelector()
    {
        endModeBusy = true;
        try
        {
            var items = PcrAxisRunner.EndModes
                .Select(mode => new Choice(mode, PcrAxisRunner.EndModeLabel(mode))).ToList();
            endModeSelector.ItemsSource = items;
            var current = library?.EndMode ?? PcrAxisRunner.EndModeFull;
            endModeSelector.SelectedItem = items.FirstOrDefault(item => item.Value == current);
            endModeSelector.IsEnabled = library != null;
            endModeNote.Text = PcrAxisRunner.EndModeDescription(current);
        }
        finally { endModeBusy = false; }
    }

    private void ResetEndModeSelector()
    {
        endModeBusy = true;
        try
        {
            var items = endModeSelector.ItemsSource as IEnumerable<Choice> ?? Array.Empty<Choice>();
            var current = library?.EndMode ?? PcrAxisRunner.EndModeFull;
            endModeSelector.SelectedItem = items.FirstOrDefault(item => item.Value == current);
            endModeNote.Text = PcrAxisRunner.EndModeDescription(current);
        }
        finally { endModeBusy = false; }
    }

    // The ending is a page-level setting: selecting one saves it immediately through
    // the library index. The document and its confirmation stay untouched, so Start
    // keeps the same axis and only the ending changes. A stale library is reported
    // and the selector falls back to the still-loaded value.
    private void OnEndModeSelectionChanged()
    {
        if (endModeSelector.SelectedItem is not Choice choice) return;
        if (library == null)
        {
            status.Text = PcrText.T("pcr.axis.view.on_end_mode_selection_changed");
            ResetEndModeSelector();
            return;
        }
        if (choice.Value == library.EndMode) return;
        try { library.SetEndMode(choice.Value); }
        catch (Exception ex)
        {
            status.Text = PcrText.T("pcr.axis.view.on_end_mode_selection_changed_2", ex.Message);
            ResetEndModeSelector();
            return;
        }
        status.Text = PcrText.T("pcr.axis.view.on_end_mode_selection_changed_3", PcrAxisRunner.EndModeLabel(choice.Value));
        RefreshConfigBar();
    }

    // The starting page/scene are page-level settings saved together: selecting one
    // writes the combination through the library index and leaves the document and its
    // confirmation untouched. A stale library is reported and the selectors fall back
    // to the still-loaded values.
    private void OnStartSettingsSelectionChanged()
    {
        if (startPageSelector.SelectedItem is not Choice page) return;
        var scene = (startSceneSelector.SelectedItem as Choice)?.Value ?? PcrAxisRunner.StartSceneUnset;
        if (library == null)
        {
            status.Text = PcrText.T("pcr.axis.view.on_start_settings_selection_changed");
            ResetStartSettingsSelectors();
            return;
        }
        if (page.Value == library.StartPage && scene == library.StartScene) return;
        try { library.SetStartSettings(page.Value, scene); }
        catch (Exception ex)
        {
            status.Text = PcrText.T("pcr.axis.view.on_start_settings_selection_changed_2", ex.Message);
            ResetStartSettingsSelectors();
            return;
        }
        status.Text = PcrText.T("pcr.axis.view.on_start_settings_selection_changed_3", PcrAxisRunner.StartPageLabel(page.Value),
            scene == PcrAxisRunner.StartSceneUnset ? PcrText.T("pcr.axis.view.on_start_settings_selection_changed_4") : PcrAxisRunner.StartSceneLabel(scene));
        RefreshConfigBar();
    }

    private Control BuildConfigBar()
    {
        var panel = new StackPanel { Spacing = 5 };
        var line = new WrapPanel();
        var label = new TextBlock
        {
            Text = PcrText.T("pcr.axis.view.build_config_bar"), FontWeight = FontWeight.SemiBold, VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(0, 0, 6, 0)
        };
        line.Children.Add(label);
        configSelector = new ComboBox
        {
            MinWidth = 240, PlaceholderText = PcrText.T("pcr.axis.view.build_config_bar_2"),
            VerticalAlignment = VerticalAlignment.Center
        };
        AutomationProperties.SetName(configSelector, PcrText.T("pcr.axis.view.build_config_bar_3"));
        ToolTip.SetTip(configSelector, PcrText.T("pcr.axis.view.build_config_bar_4"));
        configSelector.SelectionChanged += (_, _) => { if (!configBarBusy) OnConfigSelectionChanged(); };
        line.Children.Add(configSelector);
        newConfigButton = Button(PcrText.T("pcr.axis.view.build_config_bar_5"), RequestCreateConfig);
        renameConfigButton = Button(PcrText.T("pcr.axis.view.build_config_bar_6"), BeginRenameConfig);
        deleteConfigButton = Button(PcrText.T("pcr.axis.view.step_row"), BeginDeleteConfig);
        exportButton = Button(PcrText.T("pcr.axis.view.build_config_bar_7"), OpenExportDialog);
        importButton = Button(PcrText.T("pcr.axis.view.build_config_bar_8"), RequestOpenImportDialog);
        foreach (var button in new[]
            { newConfigButton, renameConfigButton, deleteConfigButton, exportButton, importButton })
        {
            button.Margin = new Thickness(6, 0, 0, 0);
            button.VerticalAlignment = VerticalAlignment.Center;
        }
        line.Children.Add(newConfigButton);
        line.Children.Add(renameConfigButton);
        line.Children.Add(deleteConfigButton);
        line.Children.Add(exportButton);
        line.Children.Add(importButton);
        panel.Children.Add(line);

        renameBox = new TextBox { Width = 240, MaxLength = PcrAxisLibrarySession.MaxNameLength };
        AutomationProperties.SetName(renameBox, PcrText.T("pcr.axis.view.build_config_bar_9"));
        ToolTip.SetTip(renameBox, PcrText.T("pcr.axis.view.build_config_bar_10", PcrAxisLibrarySession.MaxNameLength));
        renamePanel = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 6, IsVisible = false
        };
        renamePanel.Children.Add(Note(PcrText.T("pcr.axis.view.build_config_bar_11")));
        renamePanel.Children.Add(renameBox);
        renamePanel.Children.Add(Button(PcrText.T("pcr.axis.view.build_config_bar_12"), ConfirmRenameConfig));
        renamePanel.Children.Add(Button(PcrText.T("pcr.axis.view.build_config_bar_13"), CancelRenameConfig));
        panel.Children.Add(renamePanel);

        deleteConfirmText = Note("");
        deletePanel = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 6, IsVisible = false
        };
        deleteConfirmText.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiDangerColor"));
        deletePanel.Children.Add(deleteConfirmText);
        deletePanel.Children.Add(Button(PcrText.T("pcr.axis.view.build_config_bar_14"), ConfirmDeleteConfig));
        deletePanel.Children.Add(Button(PcrText.T("pcr.axis.view.build_config_bar_13"), CancelDeleteConfig));
        panel.Children.Add(deletePanel);
        return panel;
    }

    private void RefreshConfigBar()
    {
        configBarBusy = true;
        try
        {
            // Any refresh follows a switch/create/delete/reload (or a page-level
            // settings change): an already-open rename/delete panel may no longer
            // describe the active config, so it is always closed here.
            renamePanel.IsVisible = false;
            deletePanel.IsVisible = false;
            var configs = library?.Configs ?? Array.Empty<PcrAxisConfig>();
            var items = configs.Select(config => new Choice(config.Id, config.Name)).ToList();
            configSelector.ItemsSource = items;
            configSelector.SelectedItem = items.FirstOrDefault(item => item.Value == library?.ActiveId);
            configSelector.IsEnabled = library != null;
            newConfigButton.IsEnabled = library != null && configs.Count < PcrAxisLibrarySession.MaxConfigs;
            renameConfigButton.IsEnabled = library?.ActiveId != null;
            deleteConfigButton.IsEnabled = library?.ActiveId != null;
            importButton.IsEnabled = library != null && catalog != null;
            exportButton.IsEnabled = catalog != null;
        }
        finally { configBarBusy = false; }
        RefreshStartSettingsSelectors();
        RefreshEndModeSelector();
        RefreshSummary();
    }

    private void OnConfigSelectionChanged()
    {
        if (configSelector.SelectedItem is not Choice choice) return;
        if (choice.Value == library?.ActiveId) return;
        RequestSwitchConfig(choice.Value);
    }

    private void ResetConfigSelector()
    {
        configBarBusy = true;
        try
        {
            var items = configSelector.ItemsSource as IEnumerable<Choice> ?? Array.Empty<Choice>();
            configSelector.SelectedItem = items.FirstOrDefault(item => item.Value == library?.ActiveId);
        }
        finally { configBarBusy = false; }
    }

    // The config-bar requests that leave the current document ask once when it has
    // unsaved edits; the answer either confirms the edits or drops them at the switch.
    internal void RequestSwitchConfig(string id)
    {
        if (library == null || id == library.ActiveId) return;
        RequestLeaveCurrentConfig(() => SwitchConfig(id), resetSelectorOnCancel: true);
    }

    internal void RequestCreateConfig() => RequestLeaveCurrentConfig(CreateConfig);

    private void RequestOpenImportDialog() => RequestLeaveCurrentConfig(OpenImportDialog);

    // Switching away from edited content drops that content: the only save is the
    // confirmed one, so the request paths ask first (RequestSwitchConfig), while this
    // action is the answer after the question (including "不保存并继续").
    internal void CreateConfig()
    {
        if (library == null) throw new InvalidOperationException("配置列表尚未载入，不能新建配置。");
        if (catalog == null) throw new InvalidOperationException("角色目录不可用，不能新建配置。");
        CloseExchangeDialogs();
        if (library.ActiveId == null)
        {
            // The first config adopts anything already picked in the blank editor.
            var draft = Capture();
            var (created, stamp) = library.Create(library.DefaultNewName(), draft, catalog);
            document = draft;
            loadedHash = stamp;
            loaded = true;
            dirty = false;
            RefreshSummary(document);
            UpdateEditorEnablement();
            RefreshConfigBar();
            status.Text = PcrText.T("pcr.axis.view.create_config", created.Name);
            return;
        }
        var (config, newStamp) = library.Create(library.DefaultNewName(), new PcrAxisDocument(), catalog);
        Display(new PcrAxisDocument());
        loadedHash = newStamp;
        loaded = true;
        dirty = false;
        UpdateEditorEnablement();
        RefreshConfigBar();
        status.Text = PcrText.T("pcr.axis.view.create_config", config.Name);
    }

    internal void SwitchConfig(string id)
    {
        if (library == null || id == library.ActiveId) return;
        CloseExchangeDialogs();
        PcrAxisDocument value;
        string stamp;
        try { (value, stamp) = library.Read(id); }
        catch (Exception ex)
        {
            status.Text = PcrText.T("pcr.axis.view.switch_config", ex.Message);
            ResetConfigSelector();
            return;
        }
        try { library.Select(id); }
        catch (Exception ex)
        {
            status.Text = PcrText.T("pcr.axis.view.switch_config", ex.Message);
            ResetConfigSelector();
            return;
        }
        Display(value);
        loadedHash = stamp;
        loaded = true;
        dirty = false;
        UpdateEditorEnablement();
        RefreshConfigBar();
        status.Text = LoadedStatus();
    }

    private void BeginRenameConfig()
    {
        if (library?.ActiveId is not { } id || library.ActiveName is not { } name)
            throw new InvalidOperationException("当前没有可重命名的配置。");
        renameTargetId = id;
        renameBox.Text = name;
        renamePanel.IsVisible = true;
        deletePanel.IsVisible = false;
        renameBox.Focus();
        renameBox.SelectAll();
    }

    private void ConfirmRenameConfig()
    {
        if (renameTargetId is not { } id)
        {
            renamePanel.IsVisible = false;
            return;
        }
        RenameConfigAt(id, renameBox.Text);
    }

    private void CancelRenameConfig()
    {
        renameTargetId = null;
        renamePanel.IsVisible = false;
    }

    internal void RenameConfig(string? name) => RenameConfigAt(library?.ActiveId, name);

    // Renames exactly the config the panel was opened for (or the active one for the
    // direct call), so a config switch while the panel is open can never rename the
    // config the user is now looking at.
    private void RenameConfigAt(string? id, string? name)
    {
        if (library == null || id == null)
            throw new InvalidOperationException("当前没有可重命名的配置。");
        var renamed = library.Rename(id, name);
        renameTargetId = null;
        renamePanel.IsVisible = false;
        RefreshConfigBar();
        status.Text = PcrText.T("pcr.axis.view.rename_config_at", renamed);
    }

    private void BeginDeleteConfig()
    {
        if (library?.ActiveId is not { } id || library.ActiveName is not { } name)
            throw new InvalidOperationException("当前没有可删除的配置。");
        deleteTargetId = id;
        deleteConfirmText.Text = PcrText.T("pcr.axis.view.begin_delete_config", name);
        deletePanel.IsVisible = true;
        renamePanel.IsVisible = false;
    }

    private void ConfirmDeleteConfig()
    {
        if (deleteTargetId is not { } id)
        {
            deletePanel.IsVisible = false;
            return;
        }
        DeleteConfigAt(id);
    }

    private void CancelDeleteConfig()
    {
        deleteTargetId = null;
        deletePanel.IsVisible = false;
    }

    internal void DeleteConfig() => DeleteConfigAt(library?.ActiveId);

    // Deletes exactly the config the panel was opened for (or the active one for the
    // direct call). Deleting another config keeps the currently shown document and its
    // unsaved edits untouched instead of reloading the active config over them.
    private void DeleteConfigAt(string? id)
    {
        if (library == null || id == null)
            throw new InvalidOperationException("当前没有可删除的配置。");
        var deleted = library.Configs.FirstOrDefault(config => config.Id == id)
            ?? throw new InvalidDataException("打轴器配置不存在，请点“还原”。");
        var wasActive = library.ActiveId == id;
        CloseExchangeDialogs();
        library.Delete(id);
        deleteTargetId = null;
        if (renameTargetId == id) renameTargetId = null;
        renamePanel.IsVisible = false;
        deletePanel.IsVisible = false;
        if (wasActive)
        {
            if (!TryLoadActiveFromLibrary(out var activeError)) status.Text = activeError!;
            else status.Text = LoadedStatus();
            return;
        }
        RefreshConfigBar();
        status.Text = PcrText.T("pcr.axis.view.delete_config_at", deleted.Name);
    }

    internal PcrAxisDocument Capture()
    {
        var value = new PcrAxisDocument
        {
            BattleSpeed = ReadBattleSpeed(),
            Auto = openingAutoOn,
            SetByUnit = new Dictionary<string, bool>(StringComparer.Ordinal)
        };
        for (var position = 1; position <= unitCards.Length; position++)
        {
            var card = unitCards[unitCards.Length - position];
            if (card.Selected is not { } unit) continue;
            value.Units.Add(unit.UnitId);
            value.Stars.Add(starsByUnit.GetValueOrDefault(unit.UnitId, 5));
            value.SetByUnit[UnitKey(unit.UnitId)] = openingSetByUnit.GetValueOrDefault(unit.UnitId);
        }
        var teamIds = ChosenUnits().Select(choice => choice.Unit.UnitId).ToHashSet();
        var byOrder = ChosenUnits().ToDictionary(choice => choice.Order, choice => choice.Unit);
        // The editor shows absolute states; the saved step keeps only the change
        // from the previous row (opening state first), which is the document format.
        var running = new bool[6];
        for (var order = 1; order <= 5; order++) running[order] = OpeningSetForOrder(order);
        var runningAuto = openingAutoOn;
        value.Axis = new List<PcrAxisStep>();
        foreach (var row in stepRows)
        {
            if (row.UnitId != null && row.DelayMs != null)
                throw new InvalidDataException("轴步骤只能选择角色 UB 或跳秒。");
            if (row.UnitId is null && row.DelayMs is null)
                throw new InvalidDataException("轴步骤尚未选择触发（角色 UB 或跳秒）。");
            if (row.UnitId is { } actor && !teamIds.Contains(actor))
                throw new InvalidDataException("轴步骤的角色已不在五人队伍，请重新选择。");
            var sets = new Dictionary<string, bool>(StringComparer.Ordinal);
            for (var order = 1; order <= 5; order++)
            {
                if (!byOrder.TryGetValue(order, out var unit)) continue;
                if (row.SetsByOrder[order] != running[order]) sets[UnitKey(unit.UnitId)] = row.SetsByOrder[order];
            }
            value.Axis.Add(new PcrAxisStep
            {
                RemainingSeconds = Math.Clamp(ReadSeconds(row), 0, 89),
                UnitId = row.UnitId ?? PcrAxisRunner.DelayUnitId,
                DelayMs = row.UnitId is null ? row.DelayMs : null,
                Action = PcrAxisRunner.UbAction,
                Auto = row.AutoOn != runningAuto ? row.AutoOn : (bool?)null,
                SetByUnit = sets
            });
            Array.Copy(row.SetsByOrder, running, 6);
            runningAuto = row.AutoOn;
        }
        value.ConfirmedFor = null;
        return value;
    }

    internal void Display(PcrAxisDocument value)
    {
        value ??= new PcrAxisDocument();
        var wasDisplaying = displaying;
        displaying = true;
        dirty = false;
        try
        {
            document = value;
            var units = value.Units ?? new List<int>();
            var stars = value.Stars ?? new List<int>();
            var openingSets = value.SetByUnit ?? new Dictionary<string, bool>(StringComparer.Ordinal);
            // 旧配置可能存着已经不提供的 4 倍速，载入时收敛到最近的可用倍速。
            var loadedSpeed = OfferedBattleSpeed(value.BattleSpeed);
            battleSpeed.SelectedItem = BattleChoices()
                .FirstOrDefault(choice => choice.Value == loadedSpeed.ToString(CultureInfo.InvariantCulture));
            openingAutoOn = value.Auto;
            selection.Clear();
            starsByUnit.Clear();
            openingSetByUnit.Clear();
            for (var position = 1; position <= unitCards.Length; position++)
            {
                var index = position - 1;
                var card = unitCards[unitCards.Length - position];
                var unit = index < units.Count ? catalog?.Find(units[index]) : null;
                var star = unit != null && index < stars.Count ? Math.Clamp(stars[index], 1, 6) : 5;
                if (unit != null)
                {
                    starsByUnit[unit.UnitId] = star;
                    openingSetByUnit[unit.UnitId] = openingSets.TryGetValue(UnitKey(unit.UnitId), out var openingSet)
                        && openingSet;
                    selection.Add(unit);
                }
                SetCardUnit(unitCards.Length - position, unit);
                card.Stars.Value = star;
            }
            UpdateSelectionNote();
            ApplyCandidateFilter();
            RefreshPositionFactsNote();
            ClearAxisRows();
            foreach (var step in value.Axis ?? new List<PcrAxisStep>())
            {
                if (step == null || stepRows.Count >= PcrAxisRunner.MaxSteps) continue;
                AddAxisRow(step);
            }
            RebuildAxisTable();
        }
        finally { displaying = wasDisplaying; }
        RefreshSummary(document);
    }

    internal void Persist(bool confirm)
    {
        if (!loaded) throw new InvalidOperationException("打轴器配置未成功载入，禁止覆盖。请点“还原”。");
        if (library == null) throw new InvalidOperationException("打轴器配置列表未载入，不能保存。");
        if (catalog == null) throw new InvalidOperationException("角色目录不可用，不能保存。");
        var value = Capture();
        loadedHash = library.SaveActive(value, loadedHash, confirm, catalog);
        document = value;
        dirty = false;
        RefreshSummary(document);
        status.Text = confirm
            ? PcrText.T("pcr.axis.view.persist")
            : PcrText.T("pcr.axis.view.persist_2");
    }

    // index is the 0-based position (0 = ①号位, the front/right-most slot).
    internal void SelectUnit(int index, int unitId)
    {
        if (index is < 0 or >= 5) throw new ArgumentOutOfRangeException(nameof(index));
        if (catalog == null) throw new InvalidOperationException("角色目录不可用，不能选择角色。");
        var unit = catalog.Find(unitId)
            ?? throw new InvalidDataException("角色未对应原角色目录：" + unitId.ToString(CultureInfo.InvariantCulture));
        SetCardUnit(unitCards.Length - 1 - index, unit);
        starsByUnit.TryAdd(unit.UnitId, 5);
        openingSetByUnit.TryAdd(unit.UnitId, false);
        RebuildSelectionFromCards();
        RefreshStepsForTeam();
        UpdateSelectionNote();
    }

    internal void AddStep(PcrAxisStep step)
    {
        if (step is null) throw new ArgumentNullException(nameof(step));
        if (stepRows.Count >= PcrAxisRunner.MaxSteps)
            throw new InvalidOperationException("轴步骤不能超过 " + PcrAxisRunner.MaxSteps + " 条。");
        AddAxisRow(step);
        RebuildAxisTable();
        Invalidate();
    }

    private void AddStepFromButton()
    {
        if (stepRows.Count >= PcrAxisRunner.MaxSteps)
            throw new InvalidOperationException("轴步骤不能超过 " + PcrAxisRunner.MaxSteps + " 条。");
        var previous = stepRows.Count == 0 ? 90 : ReadSeconds(stepRows[^1]);
        AddAxisRow(new PcrAxisStep { RemainingSeconds = Math.Max(0, previous - 1) }, actorSelected: false);
        RebuildAxisTable();
        Invalidate();
    }

    private void AddAxisRow(PcrAxisStep step, bool actorSelected = true)
    {
        var row = new StepRow();
        var wasDisplaying = displaying;
        displaying = true;
        try
        {
            var seconds = Math.Clamp(step.RemainingSeconds, 0, 89);
            row.Seconds.Text = SecondsForDisplay(seconds).ToString(CultureInfo.InvariantCulture);
            row.LastValidSeconds = seconds;
            // New rows start from the previous row's SET/AUTO so the user only edits
            // what actually changes; the opening row is the seed for the first row.
            SeedStepState(row);
            if (step.SetByUnit is { Count: > 0 } map)
            {
                var byUnit = ChosenUnits().ToDictionary(choice => choice.Unit.UnitId, choice => choice.Order);
                foreach (var (key, state) in map)
                    if (TryParseUnitId(key, out var unitId) && byUnit.TryGetValue(unitId, out var order))
                        row.SetsByOrder[order] = state;
            }
            if (step.Auto is { } auto) row.AutoOn = auto;
            // A character trigger or a 跳秒 delay; a brand-new empty row has neither.
            if (!actorSelected)
            {
                row.UnitId = null;
                row.DelayMs = null;
            }
            else if (step.UnitId == PcrAxisRunner.DelayUnitId)
            {
                row.UnitId = null;
                row.DelayMs = step.DelayMs ?? PcrAxisRunner.LegacyDelayMs;
            }
            else
            {
                row.UnitId = step.UnitId > 0 ? step.UnitId : null;
                row.DelayMs = null;
            }
            BuildStepControls(row);
            stepRows.Add(row);
        }
        finally { displaying = wasDisplaying; }
    }

    private void SeedStepState(StepRow row)
    {
        if (stepRows.Count > 0)
        {
            Array.Copy(stepRows[^1].SetsByOrder, row.SetsByOrder, 6);
            row.AutoOn = stepRows[^1].AutoOn;
            return;
        }
        for (var order = 1; order <= 5; order++) row.SetsByOrder[order] = OpeningSetForOrder(order);
        row.AutoOn = openingAutoOn;
    }

    private bool OpeningSetForOrder(int order)
    {
        var unit = ChosenUnits().FirstOrDefault(choice => choice.Order == order).Unit;
        return unit != null && openingSetByUnit.GetValueOrDefault(unit.UnitId);
    }

    private Control BuildPositionHeader(int order) => new TextBlock
    {
        Text = order.ToString(CultureInfo.InvariantCulture), FontWeight = FontWeight.Bold, FontSize = 12.5,
        HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center,
        TextAlignment = TextAlignment.Center
    };

    // The first header row shows the character at each station, so the identity is
    // read once here instead of inside every body cell.
    private Control BuildPositionAvatar(int order)
    {
        var unit = ChosenUnits().FirstOrDefault(choice => choice.Order == order).Unit;
        if (unit == null || IconOf(unit.UnitId) is not { } icon)
        {
            var empty = new TextBlock
            {
                Text = "—", FontSize = 12, HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };
            empty.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
            return empty;
        }
        return new Image
        {
            Width = 26, Height = 26, Stretch = Stretch.Uniform, Source = icon,
            HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center
        };
    }

    private void RebuildAxisTable()
    {
        axisTable.Children.Clear();
        axisTable.RowDefinitions.Clear();
        for (var index = 0; index < 3 + stepRows.Count; index++)
            axisTable.RowDefinitions.Add(new RowDefinition(GridLength.Auto));
        Place(TableCell(HeaderLabel(PcrText.T("pcr.axis.view.rebuild_axis_table"))), 0, SecondsColumn, rowSpan: 2);
        Place(TableCell(HeaderLabel(PcrText.T("pcr.axis.view.rebuild_axis_table_2"))), 0, TriggerColumn, rowSpan: 2);
        Place(TableCell(HeaderLabel("AUTO")), 0, AutoColumn, rowSpan: 2);
        Place(TableCell(HeaderLabel(PcrText.T("pcr.axis.view.rebuild_axis_table_3"))), 0, OperationColumn, rowSpan: 2);
        for (var order = 1; order <= 5; order++)
        {
            Place(TableCell(BuildPositionAvatar(order), true, new Thickness(3, 2)), 0, ColumnOf(order));
            Place(TableCell(BuildPositionHeader(order), true, new Thickness(3, 2)), 1, ColumnOf(order));
        }
        BuildOpeningRow(2);
        for (var index = 0; index < stepRows.Count; index++)
        {
            var row = stepRows[index];
            RefreshStepCells(row);
            var tableRow = 3 + index;
            Place(row.SecondsCell, tableRow, SecondsColumn);
            Place(row.TriggerCell, tableRow, TriggerColumn);
            for (var order = 1; order <= 5; order++)
                Place(row.Positions[order].Root, tableRow, ColumnOf(order));
            Place(row.AutoCell, tableRow, AutoColumn);
            Place(row.OperationCell, tableRow, OperationColumn);
        }
    }

    private static int ColumnOf(int order) => 7 - order;

    private void Place(Control control, int row, int column, int rowSpan = 1, int columnSpan = 1)
    {
        Grid.SetRow(control, row);
        Grid.SetColumn(control, column);
        Grid.SetRowSpan(control, rowSpan);
        Grid.SetColumnSpan(control, columnSpan);
        axisTable.Children.Add(control);
    }

    private void BuildOpeningRow(int tableRow)
    {
        var label = new TextBlock
        {
            Text = PcrText.T("pcr.axis.view.build_opening_row"), FontWeight = FontWeight.SemiBold, FontSize = 12.5,
            HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center
        };
        Place(TableCell(label), tableRow, SecondsColumn);
        var noTrigger = new TextBlock
        {
            Text = "---", FontSize = 12, HorizontalAlignment = HorizontalAlignment.Center,
            VerticalAlignment = VerticalAlignment.Center
        };
        noTrigger.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        AutomationProperties.SetName(noTrigger, PcrText.T("pcr.axis.view.build_opening_row_2"));
        Place(TableCell(noTrigger, false, new Thickness(3, 3)), tableRow, TriggerColumn);
        var byOrder = ChosenUnits().ToDictionary(choice => choice.Order, choice => choice.Unit);
        for (var order = 1; order <= 5; order++)
        {
            byOrder.TryGetValue(order, out var unit);
            var state = unit != null && openingSetByUnit.GetValueOrDefault(unit.UnitId);
            var text = new TextBlock
            {
                FontSize = 18, FontWeight = FontWeight.SemiBold, TextAlignment = TextAlignment.Center,
                HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center
            };
            var toggle = new Button
            {
                Content = text, Padding = new Thickness(0), HorizontalAlignment = HorizontalAlignment.Stretch,
                HorizontalContentAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Stretch,
                Classes = { "BasicTight" }
            };
            AutomationProperties.SetName(toggle, PcrText.T("pcr.axis.view.build_opening_row_3", order));
            ToolTip.SetTip(toggle, PcrText.T("pcr.axis.view.build_opening_row_4"));
            toggle.IsEnabled = unit != null;
            ApplySetVisual(toggle, text, state);
            var position = order;
            toggle.Click += (_, _) =>
            {
                if (displaying) return;
                ApplySetVisual(toggle, text, ToggleOpeningSet(position));
            };
            Place(TableCell(toggle, false, new Thickness(3, 3)), tableRow, ColumnOf(order));
        }
        // The opening AUTO uses the same plain 开/关 text button as every step row so
        // the fixed 开局 row does not look like a different control.
        var autoButton = new Button
        {
            Padding = new Thickness(4, 2), HorizontalAlignment = HorizontalAlignment.Stretch,
            HorizontalContentAlignment = HorizontalAlignment.Center, Classes = { "BasicTight" }
        };
        AutomationProperties.SetName(autoButton, PcrText.T("pcr.axis.view.build_opening_row_5"));
        ToolTip.SetTip(autoButton, PcrText.T("pcr.axis.view.build_opening_row_6"));
        ApplyAutoButton(autoButton, openingAutoOn);
        autoButton.Click += (_, _) =>
        {
            if (displaying) return;
            ApplyAutoButton(autoButton, ToggleOpeningAuto());
        };
        Place(TableCell(autoButton, false, new Thickness(4, 4)), tableRow, AutoColumn);
        var fixedNote = new TextBlock
        {
            Text = PcrText.T("pcr.axis.view.build_opening_row_7"), FontSize = 10.5, HorizontalAlignment = HorizontalAlignment.Center,
            VerticalAlignment = VerticalAlignment.Center
        };
        fixedNote.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        Place(TableCell(fixedNote, false, new Thickness(4, 3)), tableRow, OperationColumn);
    }

    private void BuildStepControls(StepRow row)
    {
        row.SecondsCell = TableCell(row.Seconds, false, new Thickness(4, 3));
        row.AutoCell = TableCell(row.Auto, false, new Thickness(4, 4));
        row.TriggerCell = TableCell(row.Trigger, false, new Thickness(3, 3));
        row.Trigger.Bind(TemplatedControl.BorderBrushProperty, new DynamicResourceExtension("SukiPrimaryColor"));
        AutomationProperties.SetName(row.Trigger, PcrText.T("pcr.axis.view.build_step_controls"));
        ToolTip.SetTip(row.Trigger, PcrText.T("pcr.axis.view.build_step_controls_2"));
        row.Trigger.Click += (_, _) =>
        {
            if (displaying) return;
            OpenTriggerDialog(row);
        };
        row.Auto.Bind(TemplatedControl.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        AutomationProperties.SetName(row.Seconds, PcrText.T("pcr.axis.view.build_step_controls_3"));
        AutomationProperties.SetName(row.Auto, PcrText.T("pcr.axis.view.build_step_controls_4"));
        ToolTip.SetTip(row.Auto, PcrText.T("pcr.axis.view.build_step_controls_5"));
        ToolTip.SetTip(row.Seconds, string.Join("\n", new[]
        {
            PcrText.T("pcr.axis.view.build_step_controls_6"),
            PcrText.T("pcr.axis.view.build_step_controls_7"),
            PcrText.T("pcr.axis.view.build_step_controls_8"),
            PcrText.T("pcr.axis.view.build_step_controls_9"),
            PcrText.T("pcr.axis.view.build_step_controls_10")
        }));
        for (var order = 1; order <= 5; order++) BuildStepPositionCell(row, order);
        row.Delete.Bind(TemplatedControl.ForegroundProperty, new DynamicResourceExtension("SukiDangerColor"));
        AutomationProperties.SetName(row.Delete, PcrText.T("pcr.axis.view.build_step_controls_11"));
        ToolTip.SetTip(row.Delete, PcrText.T("pcr.axis.view.build_step_controls_12"));
        row.OperationCell = TableCell(row.Delete, false, new Thickness(4, 3));
        // Stored seconds stay 0..89 (a 90 second battle). The field shows clock
        // notation above 60: stored 61..89 displays as 101..129 while 1..60 stays
        // unchanged. Typing 101..129 converts back to 61..89. Normalize on commit
        // and after a valid edit; the rewrite is posted because changing Text
        // inside TextChanged would be dropped by the control's own text update.
        row.Seconds.TextChanged += (_, _) =>
        {
            if (displaying) return;
            if (int.TryParse(row.Seconds.Text, NumberStyles.Integer, CultureInfo.InvariantCulture, out var typed))
            {
                var value = ParseSecondsInput(typed);
                if (value == row.LastValidSeconds
                    && row.Seconds.Text == SecondsForDisplay(value).ToString(CultureInfo.InvariantCulture))
                    return;
                row.LastValidSeconds = value;
                if (row.Seconds.Text != SecondsForDisplay(value).ToString(CultureInfo.InvariantCulture))
                    Dispatcher.UIThread.Post(() => { if (!displaying) NormalizeStepSeconds(row); });
            }
            Invalidate();
        };
        row.Seconds.LostFocus += (_, _) => NormalizeStepSeconds(row);
        row.Seconds.KeyDown += (_, e) =>
        {
            if (e.Key == Key.Enter) NormalizeStepSeconds(row);
        };
        row.Auto.Click += (_, _) =>
        {
            if (displaying) return;
            CycleStepAuto(row);
        };
        row.Delete.Click += (_, _) => RemoveStep(row);
    }

    private void BuildStepPositionCell(StepRow row, int order)
    {
        var cell = row.Positions[order];
        var text = new TextBlock
        {
            FontSize = 18, FontWeight = FontWeight.SemiBold, TextAlignment = TextAlignment.Center,
            HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center
        };
        cell.Toggle.Content = text;
        cell.Toggle.Bind(TemplatedControl.BorderBrushProperty, new DynamicResourceExtension("SukiBorderBrush"));
        AutomationProperties.SetName(cell.Toggle, PcrText.T("pcr.axis.view.build_step_position_cell", order));
        ToolTip.SetTip(cell.Toggle, PcrText.T("pcr.axis.view.build_step_position_cell_2"));
        cell.Toggle.Click += (_, _) =>
        {
            if (displaying) return;
            ToggleStepSet(row, order);
        };
        cell.Root = TableCell(cell.Toggle, false, new Thickness(3, 3));
    }

    private void RefreshStepCells(StepRow row)
    {
        var byOrder = ChosenUnits().ToDictionary(choice => choice.Order, choice => choice.Unit);
        if (row.UnitId is { } currentUnit && !byOrder.Values.Any(unit => unit.UnitId == currentUnit))
            row.UnitId = null;
        for (var order = 1; order <= 5; order++)
        {
            byOrder.TryGetValue(order, out var unit);
            var cell = row.Positions[order];
            cell.UnitId = unit?.UnitId;
            cell.Toggle.IsEnabled = unit != null;
            if (cell.Toggle.Content is TextBlock text) ApplySetVisual(cell.Toggle, text, row.SetsByOrder[order]);
        }
        RefreshTriggerCell(row);
        UpdateAutoButton(row);
    }

    // ○ = SET on (連点), × = SET off (不点); the step cell shows the state after
    // the step, matching the community SET axis sheets.
    private static void ApplySetVisual(Button button, TextBlock label, bool on)
    {
        label.Text = on ? "○" : "×";
        label.Bind(TextBlock.ForegroundProperty,
            new DynamicResourceExtension(on ? "SukiPrimaryColor" : "SukiText"));
        button.Bind(TemplatedControl.BackgroundProperty,
            new DynamicResourceExtension(on ? "SukiPrimaryColor20" : "SukiPrimaryColor7"));
    }

    private void RefreshTriggerCell(StepRow row)
    {
        var line = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 2,
            HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center
        };
        if (row.DelayMs is { } delay)
        {
            var text = new TextBlock
            {
                Text = PcrText.T("pcr.axis.view.refresh_trigger_cell", delay), FontSize = 10.5, FontWeight = FontWeight.SemiBold,
                VerticalAlignment = VerticalAlignment.Center
            };
            text.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiPrimaryColor"));
            line.Children.Add(text);
            ToolTip.SetTip(row.Trigger, PcrText.T("pcr.axis.view.refresh_trigger_cell_2", delay));
            AutomationProperties.SetName(row.Trigger, PcrText.T("pcr.axis.view.refresh_trigger_cell_3", delay));
        }
        else if (row.UnitId is { } unitId)
        {
            var picked = ChosenUnits().FirstOrDefault(choice => choice.Unit.UnitId == unitId);
            line.Children.Add(new Image
            {
                Width = 22, Height = 22, Stretch = Stretch.Uniform,
                Source = picked.Unit == null ? null : IconOf(unitId),
                IsVisible = picked.Unit != null, VerticalAlignment = VerticalAlignment.Center
            });
            var order = new TextBlock
            {
                Text = picked.Unit == null ? "—" : Circled(picked.Order),
                FontSize = 11.5, FontWeight = FontWeight.SemiBold, VerticalAlignment = VerticalAlignment.Center
            };
            order.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiText"));
            line.Children.Add(order);
            ToolTip.SetTip(row.Trigger, PcrText.T("pcr.axis.view.refresh_trigger_cell_5", picked.Unit?.DisplayName ?? PcrText.T("pcr.axis.view.refresh_trigger_cell_4")));
            AutomationProperties.SetName(row.Trigger, PcrText.T("pcr.axis.view.refresh_trigger_cell_6", picked.Unit?.DisplayName ?? ""));
        }
        else
        {
            var text = new TextBlock { Text = PcrText.T("pcr.axis.view.refresh_trigger_cell_7"), FontSize = 10.5, VerticalAlignment = VerticalAlignment.Center };
            text.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiWarningColor"));
            line.Children.Add(text);
            ToolTip.SetTip(row.Trigger, PcrText.T("pcr.axis.view.refresh_trigger_cell_8"));
            AutomationProperties.SetName(row.Trigger, PcrText.T("pcr.axis.view.refresh_trigger_cell_9"));
        }
        row.Trigger.Content = line;
        row.Trigger.BorderThickness = row.UnitId is not null || row.DelayMs is not null ? new Thickness(1) : new Thickness(0);
    }

    private static void UpdateAutoButton(StepRow row) => ApplyAutoButton(row.Auto, row.AutoOn);

    // Opening AUTO and per-step AUTO share one visual: a plain 开/关 text button.
    private static void ApplyAutoButton(Button button, bool on)
    {
        button.Content = on ? PcrText.T("pcr.axis.view.apply_auto_button_2") : PcrText.T("pcr.axis.view.apply_auto_button");
        button.Bind(TemplatedControl.ForegroundProperty,
            new DynamicResourceExtension(on ? "SukiPrimaryColor" : "SukiText"));
    }

    private void CycleStepAuto(StepRow row)
    {
        row.AutoOn = !row.AutoOn;
        UpdateAutoButton(row);
        Invalidate();
    }

    private void ToggleStepSet(StepRow row, int order)
    {
        row.SetsByOrder[order] = !row.SetsByOrder[order];
        var cell = row.Positions[order];
        if (cell.Toggle.Content is TextBlock text) ApplySetVisual(cell.Toggle, text, row.SetsByOrder[order]);
        Invalidate();
    }

    private void SelectStepTrigger(StepRow row, int? unitId, int? delayMs)
    {
        if (unitId != null && delayMs != null)
            throw new InvalidOperationException("一个轴步骤只能选择角色 UB 或跳秒。");
        if (unitId is { } chosen && ChosenUnits().All(choice => choice.Unit.UnitId != chosen))
            throw new InvalidOperationException("该角色不在五人队伍中。");
        if (delayMs is { } delay && delay is < PcrAxisRunner.MinDelayMs or > PcrAxisRunner.MaxDelayMs)
            throw new InvalidOperationException("跳秒延迟需为 " + PcrAxisRunner.MinDelayMs + "～" + PcrAxisRunner.MaxDelayMs + " 毫秒。");
        row.UnitId = unitId;
        row.DelayMs = delayMs;
        RefreshStepCells(row);
        Invalidate();
    }

    private sealed class TriggerChoice
    {
        public int? UnitId { get; set; }
        public int? DelayMs { get; set; }
    }

    private async void OpenTriggerDialog(StepRow row)
    {
        if (displaying) return;
        if (TopLevel.GetTopLevel(this) is not Window owner) return;
        var choice = new TriggerChoice();
        var dialog = BuildTriggerWindow(row, choice);
        var accepted = await dialog.ShowDialog<bool?>(owner);
        if (accepted != true) return;
        if (choice.UnitId is { } unitId) SelectStepTrigger(row, unitId, null);
        else if (choice.DelayMs is { } delay) SelectStepTrigger(row, null, delay);
    }

    private Window BuildTriggerWindow(StepRow row, TriggerChoice choice)
    {
        var root = new StackPanel { Spacing = 10, Margin = new Thickness(16) };
        var window = new Window
        {
            Title = PcrText.T("pcr.axis.view.build_trigger_window"), Width = 470, SizeToContent = SizeToContent.Height, CanResize = false,
            WindowStartupLocation = WindowStartupLocation.CenterOwner, Content = root
        };
        root.Children.Add(new TextBlock
        {
            Text = PcrText.T("pcr.axis.view.build_trigger_window_2"),
            TextWrapping = TextWrapping.Wrap
        });
        var picks = ChosenUnits().OrderBy(choice => choice.Order).ToArray();
        if (picks.Length == 0) root.Children.Add(Note(PcrText.T("pcr.axis.view.build_trigger_window_3")));
        var cards = new WrapPanel();
        foreach (var (order, unit) in picks)
        {
            var card = new Button
            {
                Padding = new Thickness(6), Margin = new Thickness(0, 0, 8, 8), Classes = { "BasicTight" },
                Content = BuildTriggerCardContent(order, unit)
            };
            AutomationProperties.SetName(card, PcrText.T("pcr.axis.view.build_trigger_window_4", Circled(order), unit.DisplayName));
            card.Click += (_, _) => { choice.UnitId = unit.UnitId; window.Close(true); };
            cards.Children.Add(card);
        }
        root.Children.Add(cards);
        var delayLine = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        delayLine.Children.Add(new TextBlock { Text = PcrText.T("pcr.axis.view.build_trigger_window_5"), VerticalAlignment = VerticalAlignment.Center });
        var delayBox = new NumericUpDown
        {
            Minimum = PcrAxisRunner.MinDelayMs, Maximum = PcrAxisRunner.MaxDelayMs, Increment = 50,
            Value = row.DelayMs ?? PcrAxisRunner.MinDelayMs, FormatString = "0", Width = 130
        };
        AutomationProperties.SetName(delayBox, PcrText.T("pcr.axis.view.build_trigger_window_6"));
        delayLine.Children.Add(delayBox);
        var useDelay = new Button { Content = PcrText.T("pcr.axis.view.build_trigger_window_7"), VerticalAlignment = VerticalAlignment.Center };
        useDelay.Click += (_, _) =>
        {
            var value = delayBox.Value is { } current ? (int)current : PcrAxisRunner.MinDelayMs;
            choice.DelayMs = Math.Clamp(value, PcrAxisRunner.MinDelayMs, PcrAxisRunner.MaxDelayMs);
            window.Close(true);
        };
        delayLine.Children.Add(useDelay);
        root.Children.Add(delayLine);
        var hint = new TextBlock
        {
            Text = PcrText.T("pcr.axis.view.build_trigger_window_8"),
            TextWrapping = TextWrapping.Wrap
        };
        hint.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        root.Children.Add(hint);
        var cancel = new Button { Content = PcrText.T("pcr.axis.view.build_config_bar_13"), HorizontalAlignment = HorizontalAlignment.Right };
        cancel.Click += (_, _) => window.Close(false);
        root.Children.Add(cancel);
        return window;
    }

    private Control BuildTriggerCardContent(int order, PcrAxisUnit unit)
    {
        var panel = new StackPanel { Spacing = 2 };
        panel.Children.Add(new Image
        {
            Width = 40, Height = 40, Stretch = Stretch.Uniform, Source = IconOf(unit.UnitId),
            HorizontalAlignment = HorizontalAlignment.Center
        });
        var name = new TextBlock
        {
            Text = unit.DisplayName, FontSize = 11.5, MaxWidth = 84, TextWrapping = TextWrapping.Wrap,
            HorizontalAlignment = HorizontalAlignment.Center
        };
        name.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        panel.Children.Add(name);
        var orderText = new TextBlock
        {
            Text = Circled(order), FontSize = 11, HorizontalAlignment = HorizontalAlignment.Center
        };
        orderText.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        panel.Children.Add(orderText);
        return panel;
    }

    private bool ToggleOpeningSet(int order)
    {
        var unit = ChosenUnits().FirstOrDefault(choice => choice.Order == order).Unit
            ?? throw new InvalidOperationException($"{Circled(order)}号位尚未选择角色。");
        var next = !openingSetByUnit.GetValueOrDefault(unit.UnitId);
        openingSetByUnit[unit.UnitId] = next;
        Invalidate();
        return next;
    }

    private bool ToggleOpeningAuto()
    {
        openingAutoOn = !openingAutoOn;
        Invalidate();
        return openingAutoOn;
    }

    private void RemoveStep(StepRow row)
    {
        if (!stepRows.Remove(row)) return;
        RebuildAxisTable();
        Invalidate();
    }

    private void SortSteps()
    {
        // LINQ OrderByDescending is stable, so rows sharing the same second keep their
        // current execution order instead of being shuffled.
        var ordered = stepRows.OrderByDescending(ReadSeconds).ToList();
        stepRows.Clear();
        stepRows.AddRange(ordered);
        RebuildAxisTable();
        Invalidate();
    }

    private void ClearAxisRows()
    {
        stepRows.Clear();
    }

    private IReadOnlyList<(int Order, PcrAxisUnit Unit)> ChosenUnits()
    {
        var units = new List<(int Order, PcrAxisUnit Unit)>();
        for (var position = 1; position <= unitCards.Length; position++)
            if (unitCards[unitCards.Length - position].Selected is { } unit) units.Add((position, unit));
        return units;
    }

    private void SetCardUnit(int index, PcrAxisUnit? unit)
    {
        var card = unitCards[index];
        card.Selected = unit;
        card.Remove.IsVisible = unit != null;
        card.Name.Text = unit?.DisplayName ?? PcrText.T("pcr.axis.view.unit_card");
        card.Avatar.Source = unit == null ? null : IconOf(unit.UnitId);
        card.Avatar.IsVisible = card.Avatar.Source != null;
        ToolTip.SetTip(card.Header, unit == null ? PcrText.T("pcr.axis.view.unit_card") : PcrText.T("pcr.axis.view.set_card_unit"));
    }

    // Replacing a team member only invalidates a step's UB actor; per-row SET states
    // belong to the station, so they stay on the same column.
    private void RefreshStepsForTeam()
    {
        var ids = ChosenUnits().Select(choice => choice.Unit.UnitId).ToHashSet();
        var lost = 0;
        foreach (var row in stepRows)
        {
            if (row.UnitId is { } actor && !ids.Contains(actor))
            {
                row.UnitId = null;
                lost++;
            }
        }
        RebuildAxisTable();
        if (lost > 0) status.Text = PcrText.T("pcr.axis.view.refresh_steps_for_team");
    }

    private void Invalidate()
    {
        if (displaying) return;
        document.ConfirmedFor = null;
        dirty = true;
        RefreshSummary();
        status.Text = PcrText.T("pcr.axis.view.invalidate");
    }

    private void RefreshSummary()
    {
        try { RefreshSummary(Capture()); }
        catch { RefreshSummary(document); }
    }

    private void RefreshSummary(PcrAxisDocument value)
    {
        var prefix = library?.ActiveName is { } name
            ? PcrText.T("pcr.axis.view.refresh_summary", name, dirty ? PcrText.T("pcr.axis.view.refresh_summary_2") : "")
            : "";
        try
        {
            summary.Text = prefix + (catalog == null
                ? PcrText.T("pcr.axis.view.refresh_summary_3")
                : PcrAxisRunner.Describe(value, catalog));
        }
        catch (Exception ex) { summary.Text = prefix + PcrText.T("pcr.axis.view.refresh_summary_4", ex.Message); }
    }

    // 下拉框只提供 1 倍速和 2 倍速；旧配置里的 4 倍速（或其它未提供值）
    // 在载入时收敛到最近的可用值，不再落到未选中而读回默认 1 倍速。
    private static int OfferedBattleSpeed(int speed) => speed >= 2 ? 2 : 1;

    // 只提供 1 倍速和 2 倍速；未选中时按默认的 1 倍速读。
    private int ReadBattleSpeed()
    {
        if (battleSpeed.SelectedItem is Choice choice
            && int.TryParse(choice.Value, NumberStyles.None, CultureInfo.InvariantCulture, out var speed))
            return speed;
        return 1;
    }

    // Remaining seconds are stored as 0..89 (a 90 second battle). The field shows
    // clock notation for values above 60: 61..89 -> 101..129, while 0..60 stays
    // unchanged. Typing either 61..89 or 101..129 stores 61..89; values above 89
    // outside 101..129 are not saveable and clamp to 89.
    private static int SecondsForDisplay(int seconds)
        => seconds is > 60 and <= 89 ? seconds + 40 : seconds;

    private static int ParseSecondsInput(int typed)
    {
        if (typed < 0) return 0;
        if (typed <= 89) return typed;
        if (typed is >= 101 and <= 129) return typed - 40;
        return 89;
    }

    private static void NormalizeStepSeconds(StepRow row)
    {
        var value = int.TryParse(row.Seconds.Text, NumberStyles.Integer, CultureInfo.InvariantCulture,
            out var raw) ? ParseSecondsInput(raw) : Math.Clamp(row.LastValidSeconds, 0, 89);
        row.LastValidSeconds = value;
        var text = SecondsForDisplay(value).ToString(CultureInfo.InvariantCulture);
        if (row.Seconds.Text != text) row.Seconds.Text = text;
    }

    private static int ReadSeconds(StepRow row)
        => int.TryParse(row.Seconds.Text, NumberStyles.Integer, CultureInfo.InvariantCulture, out var raw)
            ? ParseSecondsInput(raw)
            : Math.Clamp(row.LastValidSeconds, 0, 89);
    private static int ReadStars(UnitCard card) => (int)Math.Clamp(card.Stars.Value ?? 5m, 1m, 6m);
    private static string UnitKey(int unitId) => unitId.ToString(CultureInfo.InvariantCulture);
    private IEnumerable<Choice> BattleChoices() => battleSpeed.ItemsSource as IEnumerable<Choice> ?? Array.Empty<Choice>();

    private static bool TryParseUnitId(string text, out int unitId)
        => int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out unitId)
            && unitId is >= 1 and <= 100_000_000;

    private static bool Matches(PcrAxisUnit unit, string query)
        => unit.UnitId.ToString(CultureInfo.InvariantCulture).Contains(query, StringComparison.Ordinal)
            || unit.DisplayName.Contains(query, StringComparison.OrdinalIgnoreCase)
            || unit.Name.Contains(query, StringComparison.OrdinalIgnoreCase)
            || unit.SearchText.Contains(query, StringComparison.OrdinalIgnoreCase);

    private static string Circled(int value) => value switch
    {
        1 => "①", 2 => "②", 3 => "③", 4 => "④", 5 => "⑤",
        _ => value.ToString(CultureInfo.InvariantCulture)
    };

    private static TextBlock Note(string text) => new() { Text = text, TextWrapping = TextWrapping.Wrap };
    private static TextBlock Heading(string text) => new()
    {
        Text = text, FontSize = 16, FontWeight = FontWeight.SemiBold, Margin = new Thickness(0, 8, 0, 0)
    };
    private static TextBlock HeaderLabel(string text) => new()
    {
        Text = text, FontWeight = FontWeight.SemiBold, HorizontalAlignment = HorizontalAlignment.Center,
        VerticalAlignment = VerticalAlignment.Center, TextAlignment = TextAlignment.Center
    };
    private static Border TableCell(Control? content, bool header = false, Thickness? padding = null)
    {
        var cell = new Border
        {
            Child = content,
            Padding = padding ?? new Thickness(6, 4),
            BorderThickness = new Thickness(0, 0, 1, 1),
            VerticalAlignment = VerticalAlignment.Stretch
        };
        cell.Bind(Border.BorderBrushProperty, new DynamicResourceExtension("SukiBorderBrush"));
        if (header) cell.Bind(Border.BackgroundProperty, new DynamicResourceExtension("SukiCardBackground"));
        return cell;
    }
    private static WrapPanel Buttons(params Control[] controls)
    {
        var panel = new WrapPanel();
        foreach (var control in controls)
        {
            control.Margin = new Thickness(0, 0, 8, 5);
            panel.Children.Add(control);
        }
        return panel;
    }
    private Button Button(string label, Action action)
    {
        var button = new Button { Content = label };
        AutomationProperties.SetName(button, label);
        button.Click += (_, _) =>
        {
            try { action(); }
            catch (Exception ex) { status.Text = PcrText.T("pcr.axis.view.button", ex.Message); }
        };
        return button;
    }
}

// Snapshot handed from the axis page to the task-queue Start entry: the config the
// page currently shows and whose saved document it verified as clean and confirmed.
// The Start entry refuses to run when the page cannot produce this snapshot.
public sealed record PcrAxisStartGuard(string ConfigId, string ConfigName, JObject Request);
