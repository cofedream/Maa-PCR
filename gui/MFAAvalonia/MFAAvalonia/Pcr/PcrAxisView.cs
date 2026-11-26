using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Input;
using Avalonia.Layout;
using Avalonia.Markup.Xaml.MarkupExtensions;
using Avalonia.Media;
using Avalonia.Threading;
using MFAAvalonia.Helper;

namespace MFAAvalonia.Pcr;

// Saved axis configuration page. Saving is safe; the execution adapter stays
// fail-closed until in-battle UB tapping has real calibration and field tests.
// Character selection is inline and the five picks are auto-sorted by their
// normal-attack distance, so ①号位 (front) is the right-most card (see
// PcrAxisView.Picker.cs).
//
// The timeline itself is one table, matching the community axis sheets:
//   剩余 | 角色 (five position columns, ⑤..① from left to right) | AUTO | 操作
// The first body row is the fixed 开局 row (per-position opening SET and opening
// AUTO). Every following row is one UB step: the 剩余 cell holds that second, a
// position cell is picked for the UB actor, each position cell shows and toggles
// that step's absolute SET for the station (开/关), the AUTO cell shows and
// toggles the step's absolute AUTO (开/关), and the 操作 cell shows the action and
// removes the row. A new row starts from the previous row's SET/AUTO, and the saved
// document stores the per-step change relative to the previous row.
public sealed partial class PcrAxisView : UserControl
{
    private sealed record Choice(string Value, string Label)
    {
        public override string ToString() => Label;
    }

    private sealed class UnitCard
    {
        public Border Root { get; set; } = null!;
        public Button Header { get; } = new()
        {
            Padding = new Thickness(2), HorizontalContentAlignment = HorizontalAlignment.Left,
            HorizontalAlignment = HorizontalAlignment.Stretch, Classes = { "BasicTight" }
        };
        public Button Remove { get; } = new()
        {
            Content = "×", FontSize = 15, Padding = new Thickness(4, 0), IsVisible = false,
            HorizontalAlignment = HorizontalAlignment.Right, VerticalAlignment = VerticalAlignment.Top,
            Classes = { "BasicTight" }
        };
        public Image Avatar { get; } = new()
        {
            Width = 44, Height = 44, Stretch = Stretch.Uniform, Margin = new Thickness(0, 0, 6, 0), IsVisible = false
        };
        public TextBlock Name { get; } = new()
        {
            Text = "未选择角色", FontWeight = FontWeight.SemiBold, TextWrapping = TextWrapping.Wrap,
            VerticalAlignment = VerticalAlignment.Center, MaxWidth = 96
        };
        public TextBlock Order { get; } = new()
        {
            FontSize = 17, FontWeight = FontWeight.Bold, VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(0, 0, 3, 0)
        };
        public NumericUpDown Stars { get; } = new()
        {
            Minimum = 1, Maximum = 6, Value = 5, Increment = 1, FormatString = "0", MinWidth = 64, Width = 78
        };
        public PcrAxisUnit? Selected { get; set; }
    }

    // One position column of a step row. The upper button records the UB actor
    // for that second; the lower button cycles the SET change for that position.
    private sealed class PositionCell
    {
        public int Order { get; init; }
        public Border Root { get; set; } = null!;
        public Button Choose { get; } = new()
        {
            Padding = new Thickness(2), HorizontalContentAlignment = HorizontalAlignment.Left,
            HorizontalAlignment = HorizontalAlignment.Stretch, Classes = { "BasicTight" }
        };
        public Image Avatar { get; } = new()
        {
            Width = 24, Height = 24, Stretch = Stretch.Uniform, IsVisible = false
        };
        public TextBlock Name { get; } = new()
        {
            Text = "未选择", FontSize = 10.5, MaxWidth = 34, TextTrimming = TextTrimming.CharacterEllipsis,
            VerticalAlignment = VerticalAlignment.Center
        };
        public Border Badge { get; } = new()
        {
            IsVisible = false, Padding = new Thickness(2, 0), CornerRadius = new CornerRadius(4),
            VerticalAlignment = VerticalAlignment.Center,
            Child = new TextBlock { Text = "UB", FontSize = 9, FontWeight = FontWeight.Bold, Foreground = Brushes.White }
        };
        public Button Set { get; } = new()
        {
            Padding = new Thickness(2, 1), HorizontalContentAlignment = HorizontalAlignment.Center,
            HorizontalAlignment = HorizontalAlignment.Stretch, VerticalAlignment = VerticalAlignment.Stretch,
            Margin = new Thickness(4, 0, 0, 0), FontSize = 10.5, Classes = { "BasicTight" }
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
            // Keep the inner presenter stretched: centering the template grid itself
            // shrinks it to the text width and clips the last digit.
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
        public TextBlock ActionLabel { get; } = new()
        {
            Text = "UB", FontSize = 12, FontWeight = FontWeight.Bold,
            HorizontalAlignment = HorizontalAlignment.Center
        };
        public TextBlock ActionName { get; } = new()
        {
            Text = "未选角色", FontSize = 10.5, MaxWidth = 92, TextTrimming = TextTrimming.CharacterEllipsis,
            HorizontalAlignment = HorizontalAlignment.Center
        };
        public Button Delete { get; } = new()
        {
            Content = "删除", FontSize = 11, Padding = new Thickness(4, 1),
            HorizontalAlignment = HorizontalAlignment.Center, Classes = { "BasicTight" }
        };
        public Border SecondsCell { get; set; } = null!;
        public Border AutoCell { get; set; } = null!;
        // Marks a step whose UB is triggered by the BOSS instead of a team member.
        public Button Boss { get; } = new()
        {
            Content = "BOSS", FontSize = 11, FontWeight = FontWeight.SemiBold, Padding = new Thickness(4, 2),
            HorizontalAlignment = HorizontalAlignment.Stretch, HorizontalContentAlignment = HorizontalAlignment.Center,
            Classes = { "BasicTight" }
        };
        public Border BossCell { get; set; } = null!;
        public Border OperationCell { get; set; } = null!;
        public int? UnitId { get; set; }
        // Each row shows the absolute SET/AUTO state after that step (开/关 only).
        // The saved document keeps the change relative to the previous row, so
        // Capture/AddAxisRow translate between the two views.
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
    private readonly ComboBox battleSpeed = new()
    {
        ItemsSource = new[] { new Choice("1", "1 倍速"), new Choice("2", "2 倍速"), new Choice("4", "4 倍速") },
        SelectedIndex = 0, MinWidth = 120
    };
    private const int SecondsColumn = 0;
    private const int FirstRoleColumn = 1;
    private const int LastRoleColumn = 5;
    private const int BossColumn = 6;
    private const int AutoColumn = 7;
    private const int OperationColumn = 8;
    private readonly Grid axisTable = new()
    {
        // 剩余 | five 角色 columns | BOSS | AUTO | 操作
        ColumnDefinitions = new ColumnDefinitions("84,*,*,*,*,*,84,88,108")
    };
    private readonly Border axisFrame = new() { BorderThickness = new Thickness(1, 1, 0, 0) };
    private readonly TextBlock summary = Note("");
    private readonly TextBlock status = Note("");
    private bool openingAutoOn = true;
    private PcrAxisDocument document = new();
    private PcrAxisLibrarySession? library;
    private string? loadedHash;
    private bool loaded;
    private bool dirty;
    private bool displaying;
    private bool configBarBusy;
    private PcrAxisCatalog? catalog;
    private Button saveButton = null!;
    private Button draftButton = null!;
    private ComboBox configSelector = null!;
    private Button newConfigButton = null!;
    private Button renameConfigButton = null!;
    private Button deleteConfigButton = null!;
    private StackPanel renamePanel = null!;
    private TextBox renameBox = null!;
    private StackPanel deletePanel = null!;
    private TextBlock deleteConfirmText = null!;
    public string StatusText => status.Text ?? "";
    internal PcrAxisCatalog? Catalog => catalog;
    internal PcrAxisLibrarySession? Library => library;
    internal bool HasConfirmedPlan
    {
        get
        {
            if (!loaded) return false;
            var confirmed = document.ConfirmedFor;
            if (confirmed == null) return false;
            try { return confirmed == PcrAxisRunner.Fingerprint(document); }
            catch { return false; }
        }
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
        LoadInitial();
    }

    private static string DefaultRepository()
    {
        var value = PcrAlphaOwner.Repository;
        return string.IsNullOrWhiteSpace(value) ? PcrRuntimePaths.ResolveDataRepository(AppContext.BaseDirectory) : value;
    }

    private Control BuildPage()
    {
        return new ScrollViewer
        {
            Content = BuildContent(),
            Margin = new Thickness(16),
            HorizontalScrollBarVisibility = Avalonia.Controls.Primitives.ScrollBarVisibility.Disabled
        };
    }

    private StackPanel BuildContent()
    {
        var root = new StackPanel { Spacing = 10 };
        root.Children.Add(new TextBlock { Text = "打轴器", FontSize = 22, FontWeight = FontWeight.SemiBold });
        root.Children.Add(BuildConfigBar());
        root.Children.Add(Note("配置保存在本机，可以新建多个轴配置并在下拉框中切换；开始任务时使用当前选中的配置。切换配置时，当前未保存的修改会自动暂存为草稿（草稿不能开始任务），删除配置前会要求确认。"));
        root.Children.Add(Note("选择五人并编辑时间轴；“核对并保存轴”只保存配置。开始前请把游戏停在目标 BOSS 的魔物详情（挑战）页；开始后会按保存的五人编队、开战、套用开局 SET/倍速/AUTO 并读回，然后按轴表逐秒执行战斗内操作（UB、AUTO、SET、BOSS 标记），战斗结束后读取 RESULT 页并点“下一步”回到训练场列表。战斗内执行只支持 1 倍速或 2 倍速；轴步骤的剩余秒数最多 85（开局暂停后剩余时间不够，超过 85 的步会在开始前被拒绝）。"));
        root.Children.Add(Heading("五人队伍"));
        root.Children.Add(Note("按普攻距离自动站位：距离越小越靠前，①号位在最右侧。点角色加入队伍，再点已选角色或卡片上的 × 可移除；星级为手动设定，开始时无法核对游戏内星级。"));
        root.Children.Add(new TextBlock { Text = "已选择角色", FontWeight = FontWeight.SemiBold });
        var roster = new WrapPanel();
        for (var index = 0; index < unitCards.Length; index++) roster.Children.Add(BuildUnitCard(index));
        root.Children.Add(roster);
        root.Children.Add(BuildCharacterPicker());
        root.Children.Add(Heading("轴顺序编辑器"));
        AutomationProperties.SetName(battleSpeed, "战斗倍速");
        root.Children.Add(Buttons(Note("战斗倍速"), battleSpeed));
        axisFrame.Child = axisTable;
        axisFrame.Bind(Border.BorderBrushProperty, new DynamicResourceExtension("SukiBorderBrush"));
        root.Children.Add(axisFrame);
        var actions = new WrapPanel();
        actions.Children.Add(Button("＋添加步骤", AddStepFromButton));
        var sortButton = Button("按剩余秒数整理", SortSteps);
        ToolTip.SetTip(sortButton, "按剩余秒数从大到小重排；同一秒的多行保持现在的先后顺序");
        actions.Children.Add(sortButton);
        saveButton = Button("核对并保存轴", () => Persist(true));
        draftButton = Button("暂存草稿", () => Persist(false));
        actions.Children.Add(saveButton);
        actions.Children.Add(draftButton);
        actions.Children.Add(Button("重新载入", Reload));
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
        // right-most slot, matching the in-game formation display.
        var position = unitCards.Length - index;
        card.Order.Text = Circled(position);
        card.Order.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiPrimaryColor"));
        card.Name.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        var header = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 0, VerticalAlignment = VerticalAlignment.Center
        };
        header.Children.Add(card.Order);
        header.Children.Add(card.Avatar);
        header.Children.Add(card.Name);
        card.Header.Content = header;
        AutomationProperties.SetName(card.Header, $"第 {position} 位角色");
        card.Remove.Click += (_, _) =>
        {
            if (card.Selected is { } selected) RemoveUnit(selected.UnitId);
        };
        card.Remove.Bind(TemplatedControl.ForegroundProperty, new DynamicResourceExtension("SukiDangerColor"));
        AutomationProperties.SetName(card.Remove, $"移除第 {position} 位角色");
        ToolTip.SetTip(card.Remove, "移除该角色");
        var top = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto") };
        Grid.SetColumn(card.Header, 0);
        Grid.SetColumn(card.Remove, 1);
        top.Children.Add(card.Header);
        top.Children.Add(card.Remove);

        var details = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 5,
            Margin = new Thickness(0, 6, 0, 0), VerticalAlignment = VerticalAlignment.Center
        };
        var starLabel = Note("星级");
        starLabel.FontSize = 12;
        starLabel.VerticalAlignment = VerticalAlignment.Center;
        details.Children.Add(starLabel);
        details.Children.Add(card.Stars);
        AutomationProperties.SetName(card.Stars, $"第 {position} 人战斗星级");
        card.Stars.ValueChanged += (_, _) =>
        {
            if (displaying) return;
            if (card.Selected is { } unit) starsByUnit[unit.UnitId] = ReadStars(card);
            Invalidate();
        };

        var body = new StackPanel { Spacing = 2 };
        body.Children.Add(top);
        body.Children.Add(details);
        card.Root = new Border
        {
            Child = body, Width = 220, Padding = new Thickness(8),
            Margin = new Thickness(0, 0, 8, 8), BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(8)
        };
        card.Root.Bind(Border.BackgroundProperty, new DynamicResourceExtension("SukiCardBackground"));
        card.Root.Bind(Border.BorderBrushProperty, new DynamicResourceExtension("SukiBorderBrush"));
        return card.Root;
    }

    private void LoadInitial()
    {
        saveButton.IsEnabled = false;
        draftButton.IsEnabled = false;
        string? catalogError = null;
        try { catalog = PcrAxisCatalog.Load(repository); }
        catch (Exception ex) { catalog = null; catalogError = "角色目录不可用，不能保存：" + ex.Message; }
        try { library = PcrAxisLibrarySession.Load(configDirectory, statePath); }
        catch (Exception ex)
        {
            library = null;
            loaded = false;
            loadedHash = null;
            dirty = false;
            Display(new PcrAxisDocument());
            RefreshConfigBar();
            status.Text = "载入失败，原文件未改：" + ex.Message;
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
        loaded = false;
        loadedHash = null;
        dirty = false;
        saveButton.IsEnabled = false;
        draftButton.IsEnabled = false;
        renamePanel.IsVisible = false;
        deletePanel.IsVisible = false;
        try { library = PcrAxisLibrarySession.Load(configDirectory, statePath); }
        catch (Exception ex)
        {
            library = null;
            Display(new PcrAxisDocument());
            RefreshConfigBar();
            status.Text = "载入失败，原文件未改：" + ex.Message;
            return;
        }
        if (!TryLoadActiveFromLibrary(out var activeError))
        {
            status.Text = activeError!;
            return;
        }
        UpdateEditorEnablement();
        RefreshConfigBar();
        status.Text = catalog == null ? "角色目录不可用，不能保存；原配置未改。" : LoadedStatus();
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
            error = "当前配置载入失败，请在下拉框选择其他配置或重新载入：" + ex.Message;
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
        var enabled = catalog != null && loaded;
        saveButton.IsEnabled = enabled;
        draftButton.IsEnabled = enabled;
    }

    private string LoadedStatus()
    {
        if (library?.ActiveName is not { } name) return "还没有配置；点“新建配置”创建第一个打轴器配置。";
        return HasConfirmedPlan
            ? "已载入配置“" + name + "”的已核对保存的轴。开始前请把游戏停在目标 BOSS 的魔物详情（挑战）页；开始后会编队、开战、套用开局设置，并按轴表在战斗内逐秒执行，结束后读取 RESULT 页并返回训练场列表。"
            : "已载入配置“" + name + "”的草稿；请选择五人并编辑轴，核对后一次保存。";
    }

    private Control BuildConfigBar()
    {
        var panel = new StackPanel { Spacing = 5 };
        var line = new WrapPanel();
        var label = new TextBlock
        {
            Text = "配置", FontWeight = FontWeight.SemiBold, VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(0, 0, 6, 0)
        };
        line.Children.Add(label);
        configSelector = new ComboBox
        {
            MinWidth = 240, PlaceholderText = "还没有配置，请先新建",
            VerticalAlignment = VerticalAlignment.Center
        };
        AutomationProperties.SetName(configSelector, "打轴器配置选择");
        ToolTip.SetTip(configSelector, "选择要编辑和开始任务的打轴器配置");
        configSelector.SelectionChanged += (_, _) => { if (!configBarBusy) OnConfigSelectionChanged(); };
        line.Children.Add(configSelector);
        newConfigButton = Button("＋ 新建配置", CreateConfig);
        renameConfigButton = Button("重命名", BeginRenameConfig);
        deleteConfigButton = Button("删除", BeginDeleteConfig);
        foreach (var button in new[] { newConfigButton, renameConfigButton, deleteConfigButton })
        {
            button.Margin = new Thickness(6, 0, 0, 0);
            button.VerticalAlignment = VerticalAlignment.Center;
        }
        line.Children.Add(newConfigButton);
        line.Children.Add(renameConfigButton);
        line.Children.Add(deleteConfigButton);
        panel.Children.Add(line);

        renameBox = new TextBox { Width = 240, MaxLength = PcrAxisLibrarySession.MaxNameLength };
        AutomationProperties.SetName(renameBox, "打轴器配置名称");
        ToolTip.SetTip(renameBox, "1～" + PcrAxisLibrarySession.MaxNameLength + " 个字符，不能与其他配置重名");
        renamePanel = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 6, IsVisible = false
        };
        renamePanel.Children.Add(Note("新名称"));
        renamePanel.Children.Add(renameBox);
        renamePanel.Children.Add(Button("确定重命名", ConfirmRenameConfig));
        renamePanel.Children.Add(Button("取消", CancelRenameConfig));
        panel.Children.Add(renamePanel);

        deleteConfirmText = Note("");
        deletePanel = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 6, IsVisible = false
        };
        deleteConfirmText.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiDangerColor"));
        deletePanel.Children.Add(deleteConfirmText);
        deletePanel.Children.Add(Button("确认删除", ConfirmDeleteConfig));
        deletePanel.Children.Add(Button("取消", CancelDeleteConfig));
        panel.Children.Add(deletePanel);
        return panel;
    }

    private void RefreshConfigBar()
    {
        configBarBusy = true;
        try
        {
            var configs = library?.Configs ?? Array.Empty<PcrAxisConfig>();
            var items = configs.Select(config => new Choice(config.Id, config.Name)).ToList();
            configSelector.ItemsSource = items;
            configSelector.SelectedItem = items.FirstOrDefault(item => item.Value == library?.ActiveId);
            configSelector.IsEnabled = library != null;
            newConfigButton.IsEnabled = library != null && configs.Count < PcrAxisLibrarySession.MaxConfigs;
            renameConfigButton.IsEnabled = library?.ActiveId != null;
            deleteConfigButton.IsEnabled = library?.ActiveId != null;
            if (library?.ActiveId == null)
            {
                renamePanel.IsVisible = false;
                deletePanel.IsVisible = false;
            }
        }
        finally { configBarBusy = false; }
        RefreshSummary();
    }

    private void OnConfigSelectionChanged()
    {
        if (configSelector.SelectedItem is not Choice choice) return;
        if (choice.Value == library?.ActiveId) return;
        SwitchConfig(choice.Value);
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

    // Switching away from edited content keeps that content as a draft instead of
    // silently dropping it. A draft never satisfies the confirmed Start contract.
    private bool SaveDraftBeforeSwitch()
    {
        if (!dirty || !loaded) return true;
        if (catalog == null)
        {
            status.Text = "角色目录不可用，当前修改无法暂存，未切换配置。";
            return false;
        }
        try { Persist(false); }
        catch (Exception ex)
        {
            status.Text = "当前配置的修改暂存失败，未切换：" + ex.Message;
            return false;
        }
        return true;
    }

    internal void CreateConfig()
    {
        if (library == null) throw new InvalidOperationException("配置列表尚未载入，不能新建配置。");
        if (catalog == null) throw new InvalidOperationException("角色目录不可用，不能新建配置。");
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
            status.Text = "已新建配置“" + created.Name + "”；选择五人并编辑轴后请核对保存。";
            return;
        }
        if (!SaveDraftBeforeSwitch()) return;
        var (config, newStamp) = library.Create(library.DefaultNewName(), new PcrAxisDocument(), catalog);
        Display(new PcrAxisDocument());
        loadedHash = newStamp;
        loaded = true;
        dirty = false;
        UpdateEditorEnablement();
        RefreshConfigBar();
        status.Text = "已新建配置“" + config.Name + "”；选择五人并编辑轴后请核对保存。";
    }

    internal void SwitchConfig(string id)
    {
        if (library == null || id == library.ActiveId) return;
        if (!SaveDraftBeforeSwitch())
        {
            ResetConfigSelector();
            return;
        }
        PcrAxisDocument value;
        string stamp;
        try { (value, stamp) = library.Read(id); }
        catch (Exception ex)
        {
            status.Text = "切换配置失败：" + ex.Message;
            ResetConfigSelector();
            return;
        }
        try { library.Select(id); }
        catch (Exception ex)
        {
            status.Text = "切换配置失败：" + ex.Message;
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
        if (library?.ActiveName is not { } name)
            throw new InvalidOperationException("当前没有可重命名的配置。");
        renameBox.Text = name;
        renamePanel.IsVisible = true;
        deletePanel.IsVisible = false;
        renameBox.Focus();
        renameBox.SelectAll();
    }

    private void ConfirmRenameConfig()
    {
        if (library?.ActiveId is null) return;
        RenameConfig(renameBox.Text);
        renamePanel.IsVisible = false;
    }

    private void CancelRenameConfig() => renamePanel.IsVisible = false;

    internal void RenameConfig(string? name)
    {
        if (library?.ActiveId is not { } id)
            throw new InvalidOperationException("当前没有可重命名的配置。");
        var renamed = library.Rename(id, name);
        renamePanel.IsVisible = false;
        RefreshConfigBar();
        status.Text = "已重命名为“" + renamed + "”。";
    }

    private void BeginDeleteConfig()
    {
        if (library?.ActiveName is not { } name)
            throw new InvalidOperationException("当前没有可删除的配置。");
        deleteConfirmText.Text = "确定删除配置“" + name + "”？删除后不可恢复。";
        deletePanel.IsVisible = true;
        renamePanel.IsVisible = false;
    }

    private void ConfirmDeleteConfig()
    {
        DeleteConfig();
        deletePanel.IsVisible = false;
    }

    private void CancelDeleteConfig() => deletePanel.IsVisible = false;

    internal void DeleteConfig()
    {
        if (library?.ActiveId is not { } id)
            throw new InvalidOperationException("当前没有可删除的配置。");
        library.Delete(id);
        renamePanel.IsVisible = false;
        deletePanel.IsVisible = false;
        if (!TryLoadActiveFromLibrary(out var activeError)) status.Text = activeError!;
        else status.Text = LoadedStatus();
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
            var unitId = row.UnitId
                ?? throw new InvalidDataException("轴步骤尚未选择角色或 BOSS。");
            if (unitId != PcrAxisRunner.BossUnitId && !teamIds.Contains(unitId))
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
                UnitId = unitId,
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
            battleSpeed.SelectedItem = BattleChoices()
                .FirstOrDefault(choice => choice.Value == value.BattleSpeed.ToString(CultureInfo.InvariantCulture));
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
        if (!loaded) throw new InvalidOperationException("打轴器配置未成功载入，禁止覆盖。请重新载入。");
        if (library == null) throw new InvalidOperationException("打轴器配置列表未载入，不能保存。");
        if (catalog == null) throw new InvalidOperationException("角色目录不可用，不能保存。");
        var value = Capture();
        loadedHash = library.SaveActive(value, loadedHash, confirm, catalog);
        document = value;
        dirty = false;
        RefreshSummary(document);
        status.Text = confirm
            ? "已核对并保存。开始前请把游戏停在目标 BOSS 的魔物详情（挑战）页；开始后会编队、开战、套用开局设置，并按轴表在战斗内逐秒执行，结束后读取 RESULT 页并返回训练场列表。"
            : "草稿已保存，尚未确认执行。";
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
            row.Seconds.Text = seconds.ToString(CultureInfo.InvariantCulture);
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
            // unit_id 0 is the saved BOSS marker; a brand-new empty row has no actor.
            row.UnitId = !actorSelected ? null
                : step.UnitId == PcrAxisRunner.BossUnitId ? PcrAxisRunner.BossUnitId
                : step.UnitId > 0 ? step.UnitId : null;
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

    private void RebuildAxisTable()
    {
        axisTable.Children.Clear();
        axisTable.RowDefinitions.Clear();
        for (var index = 0; index < 3 + stepRows.Count; index++)
            axisTable.RowDefinitions.Add(new RowDefinition(GridLength.Auto));
        Place(TableCell(HeaderLabel("剩余")), 0, SecondsColumn, rowSpan: 2);
        Place(TableCell(HeaderLabel("角色")), 0, FirstRoleColumn, columnSpan: 5);
        Place(TableCell(HeaderLabel("BOSS")), 0, BossColumn, rowSpan: 2);
        Place(TableCell(HeaderLabel("AUTO")), 0, AutoColumn, rowSpan: 2);
        Place(TableCell(HeaderLabel("操作")), 0, OperationColumn, rowSpan: 2);
        for (var order = 1; order <= 5; order++)
            Place(TableCell(BuildPositionHeader(order), true, new Thickness(4, 3)), 1, ColumnOf(order));
        BuildOpeningRow(2);
        for (var index = 0; index < stepRows.Count; index++)
        {
            var row = stepRows[index];
            RefreshStepCells(row);
            var tableRow = 3 + index;
            Place(row.SecondsCell, tableRow, SecondsColumn);
            for (var order = 1; order <= 5; order++)
                Place(row.Positions[order].Root, tableRow, ColumnOf(order));
            Place(row.BossCell, tableRow, BossColumn);
            Place(row.AutoCell, tableRow, AutoColumn);
            Place(row.OperationCell, tableRow, OperationColumn);
        }
    }

    private static int ColumnOf(int order) => 6 - order;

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
            Text = "开局", FontWeight = FontWeight.SemiBold, FontSize = 12.5,
            HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center
        };
        Place(TableCell(label), tableRow, 0);
        var byOrder = ChosenUnits().ToDictionary(choice => choice.Order, choice => choice.Unit);
        for (var order = 1; order <= 5; order++)
        {
            byOrder.TryGetValue(order, out var unit);
            var state = unit != null && openingSetByUnit.GetValueOrDefault(unit.UnitId);
            var identity = new StackPanel
            {
                Orientation = Orientation.Horizontal, Spacing = 3, VerticalAlignment = VerticalAlignment.Center
            };
            var avatar = new Image
            {
                Width = 22, Height = 22, Stretch = Stretch.Uniform, IsVisible = unit != null,
                VerticalAlignment = VerticalAlignment.Center
            };
            if (unit != null) avatar.Source = IconOf(unit.UnitId);
            identity.Children.Add(avatar);
            var name = new TextBlock
            {
                Text = unit?.DisplayName ?? "未选择", FontSize = 10.5, MaxWidth = 36,
                TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center
            };
            name.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension(unit == null ? "SukiLowText" : "SukiText"));
            identity.Children.Add(name);
            var labelText = new TextBlock
            {
                Text = unit == null ? "—" : state ? "开" : "关", FontSize = 11.5, FontWeight = FontWeight.SemiBold,
                MinWidth = 34, TextAlignment = TextAlignment.Center, HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };
            var line = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto") };
            Grid.SetColumn(identity, 0);
            Grid.SetColumn(labelText, 1);
            line.Children.Add(identity);
            line.Children.Add(labelText);
            // The whole opening cell is one button so the click target is the full
            // cell, not just the small 开/关 label on the right.
            var toggle = new Button
            {
                Content = line, Padding = new Thickness(2, 2), HorizontalAlignment = HorizontalAlignment.Stretch,
                HorizontalContentAlignment = HorizontalAlignment.Stretch, Classes = { "BasicTight" }
            };
            AutomationProperties.SetName(toggle, $"开场 SET {order} 号位");
            ToolTip.SetTip(toggle, "开场 SET：点整格切换开/关");
            toggle.IsEnabled = unit != null;
            if (unit == null)
            {
                labelText.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
            }
            else
            {
                ApplyOpeningToggle(toggle, labelText, name, state);
            }
            var position = order;
            toggle.Click += (_, _) =>
            {
                if (displaying) return;
                ApplyOpeningToggle(toggle, labelText, name, ToggleOpeningSet(position));
            };
            Place(TableCell(toggle, false, new Thickness(2, 1)), tableRow, ColumnOf(order));
        }
        var autoText = new TextBlock
        {
            Text = openingAutoOn ? "开" : "关", FontSize = 12, FontWeight = FontWeight.SemiBold,
            VerticalAlignment = VerticalAlignment.Center
        };
        var autoButton = new Button
        {
            Content = autoText, Padding = new Thickness(4, 2), HorizontalAlignment = HorizontalAlignment.Stretch,
            HorizontalContentAlignment = HorizontalAlignment.Center, Classes = { "BasicTight" }
        };
        AutomationProperties.SetName(autoButton, "开场 AUTO");
        ToolTip.SetTip(autoButton, "开场 AUTO：点按切换开/关");
        ApplyOpeningToggle(autoButton, autoText, null, openingAutoOn);
        autoButton.Click += (_, _) =>
        {
            if (displaying) return;
            ApplyOpeningToggle(autoButton, autoText, null, ToggleOpeningAuto());
        };
        Place(TableCell(autoButton, false, new Thickness(6, 4)), tableRow, AutoColumn);
        var noBossNote = new TextBlock
        {
            Text = "—", FontSize = 11, HorizontalAlignment = HorizontalAlignment.Center,
            VerticalAlignment = VerticalAlignment.Center
        };
        noBossNote.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        AutomationProperties.SetName(noBossNote, "开局行没有 BOSS 触发");
        Place(TableCell(noBossNote, false, new Thickness(4, 3)), tableRow, BossColumn);
        var fixedNote = new TextBlock
        {
            Text = "固定项", FontSize = 10.5, HorizontalAlignment = HorizontalAlignment.Center,
            VerticalAlignment = VerticalAlignment.Center
        };
        fixedNote.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        Place(TableCell(fixedNote, false, new Thickness(4, 3)), tableRow, OperationColumn);
    }

    private void BuildStepControls(StepRow row)
    {
        row.SecondsCell = TableCell(row.Seconds, false, new Thickness(4, 3));
        row.AutoCell = TableCell(row.Auto, false, new Thickness(4, 4));
        row.BossCell = TableCell(row.Boss, false, new Thickness(4, 4));
        row.Boss.Bind(TemplatedControl.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        row.Boss.Bind(TemplatedControl.BorderBrushProperty, new DynamicResourceExtension("SukiPrimaryColor"));
        AutomationProperties.SetName(row.Boss, "轴步骤 BOSS UB");
        ToolTip.SetTip(row.Boss, "本步由 BOSS 触发 UB（与号位角色互斥）；再点一次取消");
        row.Boss.Click += (_, _) =>
        {
            if (displaying) return;
            SelectStepBoss(row);
        };
        row.Auto.Bind(TemplatedControl.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        AutomationProperties.SetName(row.Seconds, "轴剩余秒数");
        AutomationProperties.SetName(row.Auto, "轴 AUTO 切换");
        ToolTip.SetTip(row.Auto, "本行执行后的 AUTO：开 / 关 切换");
        ToolTip.SetTip(row.Seconds, "本步剩余秒数（0～89，从大到小；同一秒可多行，按行顺序执行；开局后实际可执行的最大秒数为 85）");
        for (var order = 1; order <= 5; order++) BuildStepPositionCell(row, order);
        row.ActionLabel.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiPrimaryColor"));
        row.ActionName.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiWarningColor"));
        var actionStack = new StackPanel { Spacing = 0, VerticalAlignment = VerticalAlignment.Center };
        actionStack.Children.Add(row.ActionLabel);
        actionStack.Children.Add(row.ActionName);
        var divider = new Border { Height = 1, Margin = new Thickness(2, 3) };
        divider.Bind(Border.BackgroundProperty, new DynamicResourceExtension("SukiBorderBrush"));
        row.Delete.Bind(TemplatedControl.ForegroundProperty, new DynamicResourceExtension("SukiDangerColor"));
        AutomationProperties.SetName(row.Delete, "删除轴步骤");
        ToolTip.SetTip(row.Delete, "删除这一步");
        var operation = new StackPanel { Spacing = 0 };
        operation.Children.Add(actionStack);
        operation.Children.Add(divider);
        operation.Children.Add(row.Delete);
        row.OperationCell = TableCell(operation, false, new Thickness(4, 3));
        // The remaining seconds live in 0..89 (a 90 second battle). Clamp while typing
        // and normalize again on commit so an out-of-range value can never stay.
        // The clamp is posted because rewriting Text inside TextChanged would be
        // dropped by the control's own text update.
        row.Seconds.TextChanged += (_, _) =>
        {
            if (displaying) return;
            if (int.TryParse(row.Seconds.Text, NumberStyles.Integer, CultureInfo.InvariantCulture, out var typed))
            {
                if (typed is < 0 or > 89)
                {
                    Dispatcher.UIThread.Post(() => { if (!displaying) ClampStepSeconds(row); });
                }
                else
                {
                    // Display() also queues a text-change notification because the
                    // step boxes are filled before their handlers are attached. When
                    // the parsed value is still the loaded value nothing was edited.
                    if (typed == row.LastValidSeconds) return;
                    row.LastValidSeconds = typed;
                }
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
        var chip = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 3 };
        chip.Children.Add(cell.Avatar);
        chip.Children.Add(cell.Name);
        chip.Children.Add(cell.Badge);
        cell.Badge.Bind(Border.BackgroundProperty, new DynamicResourceExtension("SukiPrimaryColor"));
        cell.Name.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        cell.Choose.Content = chip;
        cell.Choose.Bind(TemplatedControl.BorderBrushProperty, new DynamicResourceExtension("SukiPrimaryColor"));
        AutomationProperties.SetName(cell.Choose, $"轴步骤 {order} 号位 UB");
        ToolTip.SetTip(cell.Choose, "点该号位角色：本步由该号位放 UB；再点一次取消");
        cell.Choose.Click += (_, _) =>
        {
            if (displaying) return;
            SelectStepPosition(row, order);
        };
        cell.Set.Bind(TemplatedControl.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        AutomationProperties.SetName(cell.Set, $"轴步骤 {order} 号位 SET");
        ToolTip.SetTip(cell.Set, "该号位这一秒执行后的 SET：开 / 关 切换");
        cell.Set.Click += (_, _) =>
        {
            if (displaying) return;
            CycleStepSet(row, order);
        };
        // One line per position cell: the character on the left, the SET plan on
        // the right, matching the community axis sheets. The SET side has a fixed
        // width and stretches over the row height so the click target is the whole
        // right block, not just the text.
        var line = new Grid { ColumnDefinitions = new ColumnDefinitions("*,64") };
        Grid.SetColumn(cell.Choose, 0);
        Grid.SetColumn(cell.Set, 1);
        line.Children.Add(cell.Choose);
        line.Children.Add(cell.Set);
        cell.Root = TableCell(line, false, new Thickness(4, 2));
    }

    private void RefreshStepCells(StepRow row)
    {
        var byOrder = ChosenUnits().ToDictionary(choice => choice.Order, choice => choice.Unit);
        if (row.UnitId is { } currentUnit && currentUnit != PcrAxisRunner.BossUnitId
            && !byOrder.Values.Any(unit => unit.UnitId == currentUnit))
            row.UnitId = null;
        for (var order = 1; order <= 5; order++)
        {
            byOrder.TryGetValue(order, out var unit);
            var cell = row.Positions[order];
            cell.UnitId = unit?.UnitId;
            cell.Avatar.Source = unit == null ? null : IconOf(unit.UnitId);
            cell.Avatar.IsVisible = cell.Avatar.Source != null;
            cell.Name.Text = unit?.DisplayName ?? "未选择";
            ToolTip.SetTip(cell.Choose, unit == null
                ? "该号位未选择角色"
                : "点该号位角色：本步由 " + unit.DisplayName + " 放 UB；再点一次取消");
            cell.Choose.IsEnabled = unit != null;
            cell.Set.IsEnabled = unit != null;
            var selected = unit != null && row.UnitId == unit.UnitId;
            cell.Badge.IsVisible = selected;
            cell.Choose.BorderThickness = selected ? new Thickness(1) : new Thickness(0);
            UpdateSetButton(cell, row.SetsByOrder[order]);
        }
        var bossSelected = row.UnitId == PcrAxisRunner.BossUnitId;
        row.Boss.BorderThickness = bossSelected ? new Thickness(1) : new Thickness(0);
        if (bossSelected)
        {
            row.Boss.Bind(TemplatedControl.BackgroundProperty, new DynamicResourceExtension("SukiPrimaryColor"));
            row.Boss.Foreground = Brushes.White;
        }
        else
        {
            row.Boss.ClearValue(TemplatedControl.BackgroundProperty);
            row.Boss.Bind(TemplatedControl.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        }
        var actor = row.UnitId switch
        {
            null => null,
            PcrAxisRunner.BossUnitId => PcrAxisRunner.BossName,
            { } id => ChosenUnits().FirstOrDefault(choice => choice.Unit.UnitId == id).Unit?.DisplayName
        };
        row.ActionName.Text = actor ?? "未选角色";
        row.ActionName.Bind(TextBlock.ForegroundProperty,
            new DynamicResourceExtension(actor == null ? "SukiWarningColor" : "SukiText"));
        UpdateAutoButton(row);
    }

    private static void UpdateSetButton(PositionCell cell, bool state)
    {
        cell.Set.Content = state ? "SET 开" : "SET 关";
        cell.Set.Bind(TemplatedControl.ForegroundProperty,
            new DynamicResourceExtension(state ? "SukiPrimaryColor" : "SukiText"));
        cell.Set.Bind(TemplatedControl.BackgroundProperty,
            new DynamicResourceExtension(state ? "SukiPrimaryColor20" : "SukiPrimaryColor7"));
    }

    private static void UpdateAutoButton(StepRow row)
    {
        row.Auto.Content = row.AutoOn ? "开" : "关";
        row.Auto.Bind(TemplatedControl.ForegroundProperty,
            new DynamicResourceExtension(row.AutoOn ? "SukiPrimaryColor" : "SukiText"));
    }

    private static void ApplyOpeningToggle(Button button, TextBlock label, TextBlock? identityName, bool on)
    {
        label.Text = on ? "开" : "关";
        if (on)
        {
            button.Bind(TemplatedControl.BackgroundProperty, new DynamicResourceExtension("SukiPrimaryColor"));
            label.Foreground = Brushes.White;
            if (identityName != null) identityName.Foreground = Brushes.White;
        }
        else
        {
            button.ClearValue(TemplatedControl.BackgroundProperty);
            label.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiText"));
            identityName?.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        }
    }

    private void SelectStepBoss(StepRow row)
    {
        row.UnitId = row.UnitId == PcrAxisRunner.BossUnitId ? null : PcrAxisRunner.BossUnitId;
        RefreshStepCells(row);
        Invalidate();
    }

    private void SelectStepPosition(StepRow row, int order)
    {
        var cell = row.Positions[order];
        if (cell.UnitId is not { } unitId)
            throw new InvalidOperationException($"{Circled(order)}号位尚未选择角色。");
        // Clicking the current UB position again clears it, so a mis-click or a row
        // that should be SET-only can be cancelled without switching characters.
        row.UnitId = row.UnitId == unitId ? null : unitId;
        RefreshStepCells(row);
        Invalidate();
    }

    private void CycleStepSet(StepRow row, int order)
    {
        var cell = row.Positions[order];
        if (cell.UnitId is null)
            throw new InvalidOperationException($"{Circled(order)}号位尚未选择角色。");
        row.SetsByOrder[order] = !row.SetsByOrder[order];
        UpdateSetButton(cell, row.SetsByOrder[order]);
        Invalidate();
    }

    private void CycleStepAuto(StepRow row)
    {
        row.AutoOn = !row.AutoOn;
        UpdateAutoButton(row);
        Invalidate();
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
        card.Name.Text = unit?.DisplayName ?? "未选择角色";
        card.Avatar.Source = unit == null ? null : IconOf(unit.UnitId);
        card.Avatar.IsVisible = card.Avatar.Source != null;
        ToolTip.SetTip(card.Header, unit == null ? "未选择角色" : "已选择角色（按普攻距离自动站位）");
    }

    // Replacing a team member only invalidates a step's UB actor; per-row SET states
    // belong to the station, so they stay on the same column.
    private void RefreshStepsForTeam()
    {
        var ids = ChosenUnits().Select(choice => choice.Unit.UnitId).ToHashSet();
        var lost = 0;
        foreach (var row in stepRows)
        {
            if (row.UnitId is { } actor && actor != PcrAxisRunner.BossUnitId && !ids.Contains(actor))
            {
                row.UnitId = null;
                lost++;
            }
        }
        RebuildAxisTable();
        if (lost > 0) status.Text = "轴中有步骤的角色已不在五人队伍，请重新选择后再保存。";
    }

    private void Invalidate()
    {
        if (displaying) return;
        document.ConfirmedFor = null;
        dirty = true;
        RefreshSummary();
        status.Text = "内容已修改，请重新核对保存。";
    }

    private void RefreshSummary()
    {
        try { RefreshSummary(Capture()); }
        catch { RefreshSummary(document); }
    }

    private void RefreshSummary(PcrAxisDocument value)
    {
        var prefix = library?.ActiveName is { } name
            ? "配置“" + name + "”" + (dirty ? "（未保存修改）" : "") + " · "
            : "";
        try
        {
            summary.Text = prefix + (catalog == null
                ? "角色目录不可用，摘要不可用。"
                : PcrAxisRunner.Describe(value, catalog));
        }
        catch (Exception ex) { summary.Text = prefix + "摘要不可用：" + ex.Message; }
    }

    private int ReadBattleSpeed()
    {
        if (battleSpeed.SelectedItem is Choice choice
            && int.TryParse(choice.Value, NumberStyles.None, CultureInfo.InvariantCulture, out var speed))
            return speed;
        return 1;
    }

    // Remaining seconds are 0..89 (a 90 second battle). Text is clamped immediately
    // when it parses to an out-of-range number, and normalized again on commit so an
    // empty or malformed entry falls back to the last valid value.
    private static bool ClampStepSeconds(StepRow row)
    {
        if (!int.TryParse(row.Seconds.Text, NumberStyles.Integer, CultureInfo.InvariantCulture, out var parsed)) return false;
        var clamped = Math.Clamp(parsed, 0, 89);
        if (clamped == parsed) return false;
        row.Seconds.Text = clamped.ToString(CultureInfo.InvariantCulture);
        row.LastValidSeconds = clamped;
        return true;
    }

    private static void NormalizeStepSeconds(StepRow row)
    {
        var value = int.TryParse(row.Seconds.Text, NumberStyles.Integer, CultureInfo.InvariantCulture, out var parsed)
            ? Math.Clamp(parsed, 0, 89)
            : Math.Clamp(row.LastValidSeconds, 0, 89);
        row.LastValidSeconds = value;
        var text = value.ToString(CultureInfo.InvariantCulture);
        if (row.Seconds.Text != text) row.Seconds.Text = text;
    }

    private static int ReadSeconds(StepRow row)
        => int.TryParse(row.Seconds.Text, NumberStyles.Integer, CultureInfo.InvariantCulture, out var seconds)
            ? Math.Clamp(seconds, 0, 89)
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
            catch (Exception ex) { status.Text = "未完成：" + ex.Message; }
        };
        return button;
    }
}
