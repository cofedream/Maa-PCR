using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using MFAAvalonia.Helper;

namespace MFAAvalonia.Pcr;

// Saved axis configuration page. Saving is safe; the execution adapter stays
// fail-closed until in-battle UB tapping has real calibration and field tests.
public sealed class PcrAxisView : UserControl
{
    private const string SetFormatError = "SET 切换填写序号=开或序号=关。";
    private sealed record Choice(string Value, string Label)
    {
        public override string ToString() => Label;
    }
    private sealed record AxisUnitChoice(int UnitId, string Label)
    {
        public override string ToString() => Label;
    }
    private sealed class UnitRow
    {
        public TextBlock Index { get; } = new();
        public ComboBox Unit { get; } = new() { MinWidth = 220, PlaceholderText = "选择角色" };
        public NumericUpDown Stars { get; } = new() { Minimum = 1, Maximum = 6, Value = 5, Increment = 1, FormatString = "0", MinWidth = 120 };
        public ComboBox Set { get; } = new() { ItemsSource = new[] { "关", "开" }, SelectedIndex = 0, MinWidth = 100 };
    }
    private sealed class StepRow
    {
        public WrapPanel Panel { get; set; } = new();
        public NumericUpDown Seconds { get; } = new() { Minimum = 0, Maximum = 89, Increment = 1, FormatString = "0", MinWidth = 100 };
        public ComboBox Unit { get; } = new() { MinWidth = 200, PlaceholderText = "选择角色" };
        public ComboBox Auto { get; } = new() { ItemsSource = new[] { "不变", "开", "关" }, SelectedIndex = 0, MinWidth = 100 };
        public TextBox Set { get; } = new() { Watermark = "可选：1=开;3=关（按上方角色序号）", MinWidth = 240 };
        public Button Delete { get; } = new() { Content = "删除" };
    }

    private readonly string repository;
    private readonly string statePath;
    private readonly string configDirectory;
    private readonly UnitRow[] unitRows = Enumerable.Range(0, 5).Select(_ => new UnitRow()).ToArray();
    private readonly List<StepRow> stepRows = new();
    private readonly TextBox unitSearch = new() { Watermark = "搜索角色名/别名/编号", MinWidth = 300 };
    private readonly ComboBox battleSpeed = new()
    {
        ItemsSource = new[] { new Choice("1", "1 倍速"), new Choice("2", "2 倍速"), new Choice("4", "4 倍速") },
        SelectedIndex = 1, MinWidth = 120
    };
    private readonly ComboBox openingAuto = new() { ItemsSource = new[] { "开", "关" }, SelectedIndex = 0, MinWidth = 100 };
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
        Content = new ScrollViewer
        {
            Content = BuildContent(),
            Margin = new Thickness(16),
            HorizontalScrollBarVisibility = Avalonia.Controls.Primitives.ScrollBarVisibility.Disabled
        };
        LoadInitial();
    }

    private static string DefaultRepository()
    {
        var value = PcrAlphaOwner.Repository;
        return string.IsNullOrWhiteSpace(value) ? PcrRuntimePaths.ResolveDataRepository(AppContext.BaseDirectory) : value;
    }

    private StackPanel BuildContent()
    {
        var root = new StackPanel { Spacing = 10 };
        root.Children.Add(new TextBlock { Text = "打轴器", FontSize = 22, FontWeight = FontWeight.SemiBold });
        root.Children.Add(Note("选择五人并编辑时间轴；“核对并保存轴”只保存配置；执行适配尚未开放（需要战斗内 UB 点按校准与实机验证），点开始会失败并停止且不会操作游戏。"));
        root.Children.Add(Heading("五人队伍"));
        root.Children.Add(Note("五人顺序与轴中的角色序号对应。角色来自原角色目录；可先搜索再选择。"));
        AutomationProperties.SetName(unitSearch, "搜索角色名/别名/编号");
        root.Children.Add(unitSearch);
        var roster = new Grid
        {
            ColumnDefinitions = new ColumnDefinitions("Auto,*,Auto,Auto"),
            RowDefinitions = new RowDefinitions("Auto,Auto,Auto,Auto,Auto,Auto"),
            ColumnSpacing = 10, RowSpacing = 6
        };
        foreach (var (text, column) in new[] { ("顺序", 0), ("角色 / 形态", 1), ("战斗星级", 2), ("开场 SET", 3) })
        {
            var label = Note(text);
            Grid.SetColumn(label, column);
            roster.Children.Add(label);
        }
        for (var index = 0; index < unitRows.Length; index++)
        {
            var row = unitRows[index];
            row.Index.Text = (index + 1).ToString(CultureInfo.InvariantCulture);
            row.Index.VerticalAlignment = VerticalAlignment.Center;
            Grid.SetRow(row.Index, index + 1);
            roster.Children.Add(row.Index);
            foreach (var (control, column) in new (Control, int)[] { (row.Unit, 1), (row.Stars, 2), (row.Set, 3) })
            {
                Grid.SetColumn(control, column);
                Grid.SetRow(control, index + 1);
                roster.Children.Add(control);
            }
            AutomationProperties.SetName(row.Unit, $"第 {index + 1} 人角色");
            AutomationProperties.SetName(row.Stars, $"第 {index + 1} 人战斗星级");
            AutomationProperties.SetName(row.Set, $"第 {index + 1} 人开场 SET");
            row.Unit.SelectionChanged += (_, _) =>
            {
                if (displaying) return;
                Invalidate();
                RefreshStepUnitLists();
            };
            row.Stars.ValueChanged += (_, _) => { if (!displaying) Invalidate(); };
            row.Set.SelectionChanged += (_, _) => { if (!displaying) Invalidate(); };
        }
        root.Children.Add(roster);
        AutomationProperties.SetName(battleSpeed, "战斗倍速");
        AutomationProperties.SetName(openingAuto, "开场 AUTO");
        root.Children.Add(Buttons(Note("战斗倍速"), battleSpeed, Note("开场 AUTO"), openingAuto));
        root.Children.Add(Heading("轴顺序编辑器"));
        root.Children.Add(Note("步骤按剩余秒数从大到小执行；秒数必须严格递减且不得重复。SET 切换按上方角色序号填写，留空表示不变。"));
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
        unitSearch.PropertyChanged += (_, e) => { if (e.Property == TextBox.TextProperty && !displaying) RefreshUnitChoices(); };
        return root;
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
        var orderUnits = new List<int?>();
        foreach (var row in unitRows)
        {
            var unit = row.Unit.SelectedItem as PcrAxisUnit;
            orderUnits.Add(unit?.UnitId);
            if (unit == null) continue;
            value.Units.Add(unit.UnitId);
            value.Stars.Add(ReadStars(row));
            value.SetByUnit[UnitKey(unit.UnitId)] = row.Set.SelectedIndex == 1;
        }
        value.Axis = new List<PcrAxisStep>();
        foreach (var row in stepRows)
        {
            var unitChoice = row.Unit.SelectedItem as AxisUnitChoice
                ?? throw new InvalidDataException("轴步骤尚未选择角色。");
            value.Axis.Add(new PcrAxisStep
            {
                RemainingSeconds = Math.Clamp(ReadSeconds(row), 0, 89),
                UnitId = unitChoice.UnitId,
                Action = PcrAxisRunner.UbAction,
                Auto = row.Auto.SelectedIndex switch { 1 => true, 2 => false, _ => null },
                SetByUnit = ParseSetText(row.Set.Text, orderUnits)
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
            unitSearch.Text = "";
            var units = value.Units ?? new List<int>();
            var stars = value.Stars ?? new List<int>();
            var openingSets = value.SetByUnit ?? new Dictionary<string, bool>(StringComparer.Ordinal);
            battleSpeed.SelectedItem = BattleChoices()
                .FirstOrDefault(choice => choice.Value == value.BattleSpeed.ToString(CultureInfo.InvariantCulture));
            openingAuto.SelectedIndex = value.Auto ? 0 : 1;
            for (var index = 0; index < unitRows.Length; index++)
            {
                var row = unitRows[index];
                var unit = index < units.Count ? catalog?.Find(units[index]) : null;
                row.Unit.ItemsSource = FilteredUnits(unit);
                row.Unit.SelectedItem = unit;
                row.Stars.Value = index < stars.Count ? Math.Clamp(stars[index], 1, 6) : 5;
                row.Set.SelectedIndex = unit != null && openingSets.TryGetValue(UnitKey(unit.UnitId), out var openingSet)
                    ? (openingSet ? 1 : 0) : 0;
            }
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

    internal void SelectUnit(int index, int unitId)
    {
        if (index is < 0 or >= 5) throw new ArgumentOutOfRangeException(nameof(index));
        if (catalog == null) throw new InvalidOperationException("角色目录不可用，不能选择角色。");
        var unit = catalog.Find(unitId)
            ?? throw new InvalidDataException("角色未对应原角色目录：" + unitId.ToString(CultureInfo.InvariantCulture));
        var row = unitRows[index];
        if (!UnitItems(row.Unit).Contains(unit))
        {
            var wasDisplaying = displaying;
            displaying = true;
            try
            {
                var items = UnitItems(row.Unit).ToList();
                items.Insert(0, unit);
                row.Unit.ItemsSource = items;
            }
            finally { displaying = wasDisplaying; }
        }
        row.Unit.SelectedItem = unit;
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
            var choices = ChosenUnitChoices();
            row.Unit.ItemsSource = choices;
            row.Unit.SelectedItem = choices.FirstOrDefault(choice => choice.UnitId == step.UnitId);
            row.Auto.SelectedIndex = step.Auto is { } flag ? (flag ? 1 : 2) : 0;
            var orderUnits = unitRows.Select(unitRow => (unitRow.Unit.SelectedItem as PcrAxisUnit)?.UnitId).ToList();
            row.Set.Text = FormatSet(step.SetByUnit, orderUnits);
            row.Panel = Buttons(Note("剩余"), row.Seconds, row.Unit, Note("UB"), Note("AUTO"), row.Auto, row.Set, row.Delete);
            AutomationProperties.SetName(row.Seconds, "轴剩余秒数");
            AutomationProperties.SetName(row.Unit, "轴角色");
            AutomationProperties.SetName(row.Auto, "轴 AUTO");
            AutomationProperties.SetName(row.Set, "轴 SET 切换");
            AutomationProperties.SetName(row.Delete, "删除轴步骤");
            row.Seconds.ValueChanged += (_, _) => { if (!displaying) Invalidate(); };
            row.Unit.SelectionChanged += (_, _) => { if (!displaying) Invalidate(); };
            row.Auto.SelectionChanged += (_, _) => { if (!displaying) Invalidate(); };
            row.Set.PropertyChanged += (_, e) =>
            {
                if (e.Property == TextBox.TextProperty && !displaying) Invalidate();
            };
            row.Delete.Click += (_, _) => RemoveStep(row);
            stepRows.Add(row);
            axisRows.Children.Add(row.Panel);
        }
        finally { displaying = wasDisplaying; }
    }

    private void RemoveStep(StepRow row)
    {
        if (!stepRows.Remove(row)) return;
        axisRows.Children.Remove(row.Panel);
        RefreshStepUnitLists();
        Invalidate();
    }

    private void SortSteps()
    {
        var ordered = stepRows.OrderByDescending(ReadSeconds).ToList();
        stepRows.Clear();
        stepRows.AddRange(ordered);
        axisRows.Children.Clear();
        foreach (var row in stepRows) axisRows.Children.Add(row.Panel);
        Invalidate();
    }

    private void ClearAxisRows()
    {
        axisRows.Children.Clear();
        stepRows.Clear();
    }

    private void RefreshUnitChoices()
    {
        var wasDisplaying = displaying;
        displaying = true;
        try
        {
            foreach (var row in unitRows)
            {
                var selected = row.Unit.SelectedItem as PcrAxisUnit;
                row.Unit.ItemsSource = FilteredUnits(selected);
                if (selected != null) row.Unit.SelectedItem = selected;
            }
        }
        finally { displaying = wasDisplaying; }
    }

    private void RefreshStepUnitLists()
    {
        var wasDisplaying = displaying;
        var lost = 0;
        displaying = true;
        try
        {
            var choices = ChosenUnitChoices();
            foreach (var row in stepRows)
            {
                var unitId = (row.Unit.SelectedItem as AxisUnitChoice)?.UnitId;
                row.Unit.ItemsSource = choices;
                var selected = unitId.HasValue
                    ? choices.FirstOrDefault(choice => choice.UnitId == unitId.Value) : null;
                if (unitId.HasValue && selected == null) lost++;
                row.Unit.SelectedItem = selected;
            }
        }
        finally { displaying = wasDisplaying; }
        // Replacing a team member invalidates steps that referenced the old unit.
        if (lost > 0) status.Text = "轴中有步骤的角色已不在五人队伍，请重新选择后再保存。";
    }

    private IReadOnlyList<PcrAxisUnit> FilteredUnits(PcrAxisUnit? selected)
    {
        if (catalog == null) return Array.Empty<PcrAxisUnit>();
        var query = unitSearch.Text?.Trim() ?? "";
        if (query.Length == 0) return catalog.Units;
        var matches = catalog.Units.Where(unit => Matches(unit, query)).ToList();
        if (selected != null && !matches.Contains(selected)) matches.Insert(0, selected);
        return matches;
    }

    private static bool Matches(PcrAxisUnit unit, string query)
        => unit.UnitId.ToString(CultureInfo.InvariantCulture).Contains(query, StringComparison.Ordinal)
            || unit.DisplayName.Contains(query, StringComparison.OrdinalIgnoreCase)
            || unit.Name.Contains(query, StringComparison.OrdinalIgnoreCase)
            || unit.SearchText.Contains(query, StringComparison.OrdinalIgnoreCase);

    private AxisUnitChoice[] ChosenUnitChoices()
    {
        var choices = new List<AxisUnitChoice>();
        for (var index = 0; index < unitRows.Length; index++)
        {
            if (unitRows[index].Unit.SelectedItem is PcrAxisUnit unit)
                choices.Add(new AxisUnitChoice(unit.UnitId,
                    (index + 1).ToString(CultureInfo.InvariantCulture) + ". " + unit.DisplayName));
        }
        return choices.ToArray();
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
    private static int ReadStars(UnitRow row) => (int)Math.Clamp(row.Stars.Value ?? 5m, 1m, 6m);
    private static string UnitKey(int unitId) => unitId.ToString(CultureInfo.InvariantCulture);
    private IEnumerable<Choice> BattleChoices() => battleSpeed.ItemsSource as IEnumerable<Choice> ?? Array.Empty<Choice>();
    private static IEnumerable<PcrAxisUnit> UnitItems(ComboBox combo)
        => combo.ItemsSource as IEnumerable<PcrAxisUnit> ?? Array.Empty<PcrAxisUnit>();

    private Dictionary<string, bool> ParseSetText(string? text, IReadOnlyList<int?> orderUnits)
    {
        var values = new Dictionary<string, bool>(StringComparer.Ordinal);
        var trimmed = text?.Trim() ?? "";
        if (trimmed.Length == 0) return values;
        foreach (var piece in trimmed.Split(new[] { ';', '；' },
                     StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
        {
            var parts = piece.Split('=');
            if (parts.Length != 2) throw new InvalidDataException(SetFormatError);
            var orderText = parts[0].Trim();
            var stateText = parts[1].Trim();
            if (orderText.Length == 0 || orderText.Any(character => character is < '0' or > '9')
                || !int.TryParse(orderText, NumberStyles.None, CultureInfo.InvariantCulture, out var order)
                || order < 1 || order > orderUnits.Count
                || stateText is not ("开" or "关"))
                throw new InvalidDataException(SetFormatError);
            var unitId = orderUnits[order - 1]
                ?? throw new InvalidDataException("SET 切换的序号对应角色尚未选择。");
            var key = UnitKey(unitId);
            if (values.ContainsKey(key)) throw new InvalidDataException(SetFormatError);
            values[key] = stateText == "开";
        }
        return values;
    }

    private static string FormatSet(IReadOnlyDictionary<string, bool>? map, IReadOnlyList<int?> orderUnits)
    {
        if (map is not { Count: > 0 }) return "";
        var parts = new List<string>();
        for (var index = 0; index < orderUnits.Count; index++)
        {
            var unitId = orderUnits[index];
            if (unitId is null) continue;
            if (!map.TryGetValue(UnitKey(unitId.Value), out var enabled)) continue;
            parts.Add((index + 1).ToString(CultureInfo.InvariantCulture) + "=" + (enabled ? "开" : "关"));
        }
        return string.Join(";", parts);
    }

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
