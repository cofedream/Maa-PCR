using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Markup.Xaml.MarkupExtensions;
using Avalonia.Media;
using MFAAvalonia.Helper;

namespace MFAAvalonia.Pcr;

// Saved axis configuration page. Saving is safe; the execution adapter stays
// fail-closed until in-battle UB tapping has real calibration and field tests.
// Character selection is inline and the five picks are auto-sorted by their
// normal-attack distance, so ①号位 (front) is the right-most card (see
// PcrAxisView.Picker.cs).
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
        public CheckBox Set { get; } = new() { Content = "SET" };
        public PcrAxisUnit? Selected { get; set; }
    }

    private sealed class StepRow
    {
        public StackPanel Root { get; set; } = null!;
        public WrapPanel Panel { get; set; } = new();
        public NumericUpDown Seconds { get; } = new()
        {
            Minimum = 0, Maximum = 89, Increment = 1, FormatString = "0", MinWidth = 92
        };
        public StackPanel UnitChoices { get; } = new()
        {
            Orientation = Orientation.Horizontal, Spacing = 2, VerticalAlignment = VerticalAlignment.Center
        };
        public int? UnitId { get; set; }
        public ComboBox Auto { get; } = new() { ItemsSource = new[] { "不变", "开", "关" }, SelectedIndex = 0, MinWidth = 92 };
        public Button Set { get; } = new() { MinWidth = 112, HorizontalContentAlignment = HorizontalAlignment.Center };
        public Dictionary<string, bool> SetByUnit { get; set; } = new(StringComparer.Ordinal);
        public Button Delete { get; } = new() { Content = "删除" };
        public Border SetPanel { get; set; } = null!;
        public StackPanel SetChoices { get; } = new() { Spacing = 6 };
    }

    private readonly string repository;
    private readonly string statePath;
    private readonly string configDirectory;
    private readonly UnitCard[] unitCards = Enumerable.Range(0, 5).Select(_ => new UnitCard()).ToArray();
    // Unsorted picks; positions are assigned by normal-attack distance and the
    // ①号位 (front) is drawn as the right-most card.
    private readonly List<PcrAxisUnit> selection = new();
    private readonly Dictionary<int, int> starsByUnit = new();
    private readonly Dictionary<int, bool> openingSetByUnit = new();
    private readonly List<StepRow> stepRows = new();
    private readonly ComboBox battleSpeed = new()
    {
        ItemsSource = new[] { new Choice("1", "1 倍速"), new Choice("2", "2 倍速"), new Choice("4", "4 倍速") },
        SelectedIndex = 1, MinWidth = 120
    };
    private readonly ComboBox openingAuto = new() { ItemsSource = new[] { "开", "关" }, SelectedIndex = 0, MinWidth = 92 };
    private readonly StackPanel axisRows = new() { Spacing = 4 };
    private readonly TextBlock summary = Note("");
    private readonly TextBlock status = Note("");
    private PcrAxisDocument document = new();
    private string? loadedHash;
    private bool loaded;
    private bool displaying;
    private PcrAxisCatalog? catalog;
    private Button saveButton = null!;
    private Button draftButton = null!;
    public string StatusText => status.Text ?? "";
    internal PcrAxisCatalog? Catalog => catalog;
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
        root.Children.Add(Note("选择五人并编辑时间轴；“核对并保存轴”只保存配置；执行适配尚未开放（需要战斗内 UB 点按校准与实机验证），点开始会失败并停止且不会操作游戏。"));
        root.Children.Add(Heading("五人队伍"));
        root.Children.Add(Note("按普攻距离自动站位：距离越小越靠前，①号位在最右侧。点角色加入队伍，再点已选角色或卡片上的 × 可移除；星级为手动设定，执行适配开放后会核对游戏内星级并在不一致时调整。"));
        root.Children.Add(new TextBlock { Text = "已选择角色", FontWeight = FontWeight.SemiBold });
        var roster = new WrapPanel();
        for (var index = 0; index < unitCards.Length; index++) roster.Children.Add(BuildUnitCard(index));
        root.Children.Add(roster);
        root.Children.Add(BuildCharacterPicker());
        AutomationProperties.SetName(battleSpeed, "战斗倍速");
        AutomationProperties.SetName(openingAuto, "开场 AUTO");
        root.Children.Add(Buttons(Note("战斗倍速"), battleSpeed, Note("开场 AUTO"), openingAuto));
        root.Children.Add(Heading("轴顺序编辑器"));
        root.Children.Add(Note("步骤按剩余秒数从大到小执行；秒数必须严格递减且不得重复。每步的角色按五人号位点选；点 SET 后按号位选择开、关或不变（不变表示该秒不切换）。"));
        root.Children.Add(axisRows);
        var actions = new WrapPanel();
        actions.Children.Add(Button("＋添加步骤", AddStepFromButton));
        actions.Children.Add(Button("按剩余秒数整理", SortSteps));
        saveButton = Button("核对并保存轴", () => Persist(true));
        draftButton = Button("暂存草稿", () => Persist(false));
        actions.Children.Add(saveButton);
        actions.Children.Add(draftButton);
        actions.Children.Add(Button("重新载入", Reload));
        root.Children.Add(actions);
        root.Children.Add(summary);
        root.Children.Add(status);
        battleSpeed.SelectionChanged += (_, _) => { if (!displaying) Invalidate(); };
        openingAuto.SelectionChanged += (_, _) => { if (!displaying) Invalidate(); };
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
        card.Remove.Bind(Avalonia.Controls.Primitives.TemplatedControl.ForegroundProperty,
            new DynamicResourceExtension("SukiDangerColor"));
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
        details.Children.Add(card.Set);
        AutomationProperties.SetName(card.Stars, $"第 {position} 人战斗星级");
        AutomationProperties.SetName(card.Set, $"第 {position} 人开场 SET");
        ToolTip.SetTip(card.Set, "开场 SET：勾选=开，不勾=关");
        card.Stars.ValueChanged += (_, _) =>
        {
            if (displaying) return;
            if (card.Selected is { } unit) starsByUnit[unit.UnitId] = ReadStars(card);
            Invalidate();
        };
        card.Set.IsCheckedChanged += (_, _) =>
        {
            if (displaying) return;
            if (card.Selected is { } unit) openingSetByUnit[unit.UnitId] = card.Set.IsChecked == true;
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
        try
        {
            var value = PcrAxisRunner.Read(statePath, out loadedHash);
            Display(value);
            loaded = true;
        }
        catch (Exception ex)
        {
            loaded = false;
            loadedHash = null;
            status.Text = "载入失败，原文件未改：" + ex.Message;
            return;
        }
        var enabled = catalog != null;
        saveButton.IsEnabled = enabled;
        draftButton.IsEnabled = enabled;
        status.Text = catalogError ?? LoadedStatus();
    }

    private void Reload()
    {
        loaded = false;
        loadedHash = null;
        saveButton.IsEnabled = false;
        draftButton.IsEnabled = false;
        try
        {
            var value = PcrAxisRunner.Read(statePath, out loadedHash);
            Display(value);
            loaded = true;
            var enabled = catalog != null;
            saveButton.IsEnabled = enabled;
            draftButton.IsEnabled = enabled;
            status.Text = catalog == null ? "角色目录不可用，不能保存；原配置未改。" : LoadedStatus();
        }
        catch (Exception ex) { status.Text = "载入失败，原文件未改：" + ex.Message; }
    }

    private string LoadedStatus() => HasConfirmedPlan
        ? "已载入已核对保存的轴。开始任务会先核对轴配置；执行适配尚未开放，不会操作游戏。"
        : "已载入草稿；请选择五人并编辑轴，核对后一次保存。";

    internal PcrAxisDocument Capture()
    {
        var value = new PcrAxisDocument
        {
            BattleSpeed = ReadBattleSpeed(),
            Auto = openingAuto.SelectedIndex != 1,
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
        value.Axis = new List<PcrAxisStep>();
        foreach (var row in stepRows)
        {
            var unitId = row.UnitId
                ?? throw new InvalidDataException("轴步骤尚未选择角色。");
            if (!teamIds.Contains(unitId)) throw new InvalidDataException("轴步骤的角色已不在五人队伍，请重新选择。");
            var sets = new Dictionary<string, bool>(StringComparer.Ordinal);
            foreach (var (key, state) in row.SetByUnit)
                if (TryParseUnitId(key, out var setId) && teamIds.Contains(setId)) sets[key] = state;
            value.Axis.Add(new PcrAxisStep
            {
                RemainingSeconds = Math.Clamp(ReadSeconds(row), 0, 89),
                UnitId = unitId,
                Action = PcrAxisRunner.UbAction,
                Auto = row.Auto.SelectedIndex switch { 1 => true, 2 => false, _ => null },
                SetByUnit = sets
            });
        }
        value.ConfirmedFor = null;
        return value;
    }

    internal void Display(PcrAxisDocument value)
    {
        value ??= new PcrAxisDocument();
        var wasDisplaying = displaying;
        displaying = true;
        try
        {
            document = value;
            var units = value.Units ?? new List<int>();
            var stars = value.Stars ?? new List<int>();
            var openingSets = value.SetByUnit ?? new Dictionary<string, bool>(StringComparer.Ordinal);
            battleSpeed.SelectedItem = BattleChoices()
                .FirstOrDefault(choice => choice.Value == value.BattleSpeed.ToString(CultureInfo.InvariantCulture));
            openingAuto.SelectedIndex = value.Auto ? 0 : 1;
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
                card.Set.IsChecked = unit != null && openingSetByUnit.GetValueOrDefault(unit.UnitId);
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
        }
        finally { displaying = wasDisplaying; }
        RefreshSummary(document);
    }

    internal void Persist(bool confirm)
    {
        if (!loaded) throw new InvalidOperationException("打轴器配置未成功载入，禁止覆盖。请重新载入。");
        if (catalog == null) throw new InvalidOperationException("角色目录不可用，不能保存。");
        var value = Capture();
        loadedHash = PcrAxisRunner.Save(value, statePath, loadedHash, confirm, catalog);
        document = value;
        RefreshSummary(document);
        status.Text = confirm
            ? "已核对并保存。开始任务会先核对轴配置；执行适配尚未开放，不会操作游戏。"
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
        Invalidate();
    }

    private void AddStepFromButton()
    {
        if (stepRows.Count >= PcrAxisRunner.MaxSteps)
            throw new InvalidOperationException("轴步骤不能超过 " + PcrAxisRunner.MaxSteps + " 条。");
        var previous = stepRows.Count == 0 ? 90 : ReadSeconds(stepRows[^1]);
        AddAxisRow(new PcrAxisStep { RemainingSeconds = Math.Max(0, previous - 1) });
        Invalidate();
    }

    private void AddAxisRow(PcrAxisStep step)
    {
        var row = new StepRow();
        var wasDisplaying = displaying;
        displaying = true;
        try
        {
            row.Seconds.Value = Math.Clamp(step.RemainingSeconds, 0, 89);
            row.SetByUnit = step.SetByUnit is { Count: > 0 } map
                ? new Dictionary<string, bool>(map, StringComparer.Ordinal)
                : new Dictionary<string, bool>(StringComparer.Ordinal);
            row.Auto.SelectedIndex = step.Auto is { } flag ? (flag ? 1 : 2) : 0;
            row.Panel = Buttons(Note("剩余"), row.Seconds, Note("角色"), row.UnitChoices, Note("UB"), Note("AUTO"),
                row.Auto, row.Set, row.Delete);
            row.SetPanel = new Border
            {
                IsVisible = false, Padding = new Thickness(10, 8), Margin = new Thickness(0, 0, 0, 6),
                BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(6)
            };
            row.SetPanel.Bind(Border.BorderBrushProperty, new DynamicResourceExtension("SukiBorderBrush"));
            row.SetPanel.Bind(Border.BackgroundProperty, new DynamicResourceExtension("SukiPrimaryColor5"));
            row.Root = new StackPanel { Spacing = 2 };
            row.Root.Children.Add(row.Panel);
            row.Root.Children.Add(row.SetPanel);
            SetStepUnit(row, step.UnitId == 0 ? null : step.UnitId);
            UpdateStepUnitChoices(row);
            UpdateStepSetLabel(row);
            AutomationProperties.SetName(row.Seconds, "轴剩余秒数");
            AutomationProperties.SetName(row.Auto, "轴 AUTO");
            AutomationProperties.SetName(row.Set, "轴 SET 切换");
            AutomationProperties.SetName(row.Delete, "删除轴步骤");
            ToolTip.SetTip(row.Set, "在本秒切换角色 SET：开、关或不变");
            row.Seconds.ValueChanged += (_, _) => { if (!displaying) Invalidate(); };
            row.Auto.SelectionChanged += (_, _) => { if (!displaying) Invalidate(); };
            row.Set.Click += (_, _) => ToggleSetEditor(row);
            row.Delete.Click += (_, _) => RemoveStep(row);
            stepRows.Add(row);
            axisRows.Children.Add(row.Root);
        }
        finally { displaying = wasDisplaying; }
    }

    private void RemoveStep(StepRow row)
    {
        if (!stepRows.Remove(row)) return;
        axisRows.Children.Remove(row.Root);
        RefreshStepsForTeam();
        Invalidate();
    }

    private void SortSteps()
    {
        var ordered = stepRows.OrderByDescending(ReadSeconds).ToList();
        stepRows.Clear();
        stepRows.AddRange(ordered);
        axisRows.Children.Clear();
        foreach (var row in stepRows) axisRows.Children.Add(row.Root);
        Invalidate();
    }

    private void ClearAxisRows()
    {
        axisRows.Children.Clear();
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

    private void SetStepUnit(StepRow row, int? unitId)
    {
        row.UnitId = unitId.HasValue && ChosenUnits().Any(choice => choice.Unit.UnitId == unitId.Value)
            ? unitId
            : null;
    }

    private void UpdateStepUnitChoices(StepRow row)
    {
        row.UnitChoices.Children.Clear();
        var chosen = ChosenUnits();
        if (chosen.Count == 0)
        {
            row.UnitChoices.Children.Add(Note("先在上方选择角色"));
            return;
        }
        foreach (var (order, unit) in chosen)
        {
            var content = new StackPanel
            {
                Orientation = Orientation.Horizontal, Spacing = 4, VerticalAlignment = VerticalAlignment.Center
            };
            var icon = IconOf(unit.UnitId);
            if (icon != null)
                content.Children.Add(new Image { Source = icon, Width = 22, Height = 22, Stretch = Stretch.Uniform });
            var label = new TextBlock
            {
                Text = Circled(order) + " " + unit.DisplayName, FontSize = 12, MaxWidth = 108,
                TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center
            };
            label.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiText"));
            content.Children.Add(label);
            var chip = new Button
            {
                Content = content, Padding = new Thickness(6, 2), Margin = new Thickness(0, 0, 4, 0),
                HorizontalContentAlignment = HorizontalAlignment.Left, Classes = { "BasicTight" }
            };
            chip.Bind(Avalonia.Controls.Primitives.TemplatedControl.BorderBrushProperty,
                new DynamicResourceExtension("SukiPrimaryColor"));
            chip.BorderThickness = row.UnitId == unit.UnitId ? new Thickness(1) : new Thickness(0);
            AutomationProperties.SetName(chip, "步骤角色：" + Circled(order) + " " + unit.DisplayName);
            chip.Click += (_, _) =>
            {
                SetStepUnit(row, unit.UnitId);
                UpdateStepUnitChoices(row);
                UpdateStepSetLabel(row);
                Invalidate();
            };
            row.UnitChoices.Children.Add(chip);
        }
    }

    private void UpdateStepSetLabel(StepRow row)
    {
        var parts = new List<string>();
        foreach (var (order, unit) in ChosenUnits())
            if (row.SetByUnit.TryGetValue(UnitKey(unit.UnitId), out var state))
                parts.Add(Circled(order) + (state ? "开" : "关"));
        row.Set.Content = parts.Count == 0 ? "SET 不变" : "SET " + string.Join(" ", parts);
        AutomationProperties.SetName(row.Set, "轴 SET 切换：" + (parts.Count == 0 ? "不变" : string.Join(" ", parts)));
    }

    // Replacing a team member invalidates steps and per-step SET entries that
    // referenced the old unit; the saved document only ever names team units.
    private void RefreshStepsForTeam()
    {
        var ids = ChosenUnits().Select(choice => choice.Unit.UnitId).ToHashSet();
        var lost = 0;
        var wasDisplaying = displaying;
        displaying = true;
        try
        {
            foreach (var row in stepRows)
            {
                row.SetByUnit = row.SetByUnit
                    .Where(pair => TryParseUnitId(pair.Key, out var id) && ids.Contains(id))
                    .ToDictionary(pair => pair.Key, pair => pair.Value, StringComparer.Ordinal);
                if (row.UnitId.HasValue && !ids.Contains(row.UnitId.Value))
                {
                    row.UnitId = null;
                    lost++;
                }
                SetStepUnit(row, row.UnitId);
                UpdateStepUnitChoices(row);
                UpdateStepSetLabel(row);
                row.SetPanel.IsVisible = false;
                row.SetPanel.Child = null;
                row.SetChoices.Children.Clear();
            }
        }
        finally { displaying = wasDisplaying; }
        if (lost > 0) status.Text = "轴中有步骤的角色已不在五人队伍，请重新选择后再保存。";
    }

    private void Invalidate()
    {
        if (displaying) return;
        document.ConfirmedFor = null;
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
        try { summary.Text = catalog == null ? "角色目录不可用，摘要不可用。" : PcrAxisRunner.Describe(value, catalog); }
        catch (Exception ex) { summary.Text = "摘要不可用：" + ex.Message; }
    }

    private int ReadBattleSpeed()
    {
        if (battleSpeed.SelectedItem is Choice choice
            && int.TryParse(choice.Value, NumberStyles.None, CultureInfo.InvariantCulture, out var speed))
            return speed;
        return 2;
    }

    private static int ReadSeconds(StepRow row) => (int)(row.Seconds.Value ?? 0m);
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
