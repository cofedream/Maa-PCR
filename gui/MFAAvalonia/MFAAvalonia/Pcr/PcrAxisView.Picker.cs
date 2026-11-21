using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Markup.Xaml.MarkupExtensions;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Threading;

namespace MFAAvalonia.Pcr;

// Inline character selection and per-step SET editing for the axis page. Picks
// are auto-sorted by normal-attack distance so the front (①号位) is drawn on the
// right; picking a selected character again removes it.
public sealed partial class PcrAxisView
{
    private const int IconPixelSize = 64;
    private const int CandidateChunkSize = 60;
    private readonly Dictionary<int, Bitmap?> icons = new();
    private readonly TextBox characterSearch = new() { Watermark = "输入角色名称搜索", MinWidth = 300 };
    private readonly TextBlock selectionNote = new() { TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Center };
    private readonly TextBlock positionNote = new() { TextWrapping = TextWrapping.Wrap, IsVisible = false };
    private readonly WrapPanel attributeTabs = new();
    private readonly List<(Button Button, int Attribute)> attributeButtons = new();
    private readonly WrapPanel candidatePanel = new();
    private readonly TextBlock candidateEmpty = new() { Text = "正在载入角色…", IsVisible = false };
    private readonly List<(Button Button, PcrAxisUnit Unit, Border Check)> candidateButtons = new();
    private bool candidatesStarted;
    private bool attributeTabsBuilt;
    private int candidateBuildIndex;
    private int attributeFilter;

    private Control BuildCharacterPicker()
    {
        var panel = new StackPanel { Spacing = 6 };
        panel.Children.Add(attributeTabs);
        var searchRow = new WrapPanel();
        searchRow.Children.Add(characterSearch);
        searchRow.Children.Add(selectionNote);
        panel.Children.Add(searchRow);
        panel.Children.Add(positionNote);
        panel.Children.Add(new ScrollViewer
        {
            Content = candidatePanel, MaxHeight = 250,
            HorizontalScrollBarVisibility = Avalonia.Controls.Primitives.ScrollBarVisibility.Disabled
        });
        panel.Children.Add(candidateEmpty);
        selectionNote.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        positionNote.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiWarningColor"));
        candidateEmpty.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        AutomationProperties.SetName(characterSearch, "输入角色名称搜索");
        characterSearch.PropertyChanged += (_, e) =>
        {
            if (e.Property == TextBox.TextProperty) ApplyCandidateFilter();
        };
        UpdateSelectionNote();
        return panel;
    }

    // Element tabs mirror the in-game box filter: 全部 / 火 / 水 / 风 / 光 / 暗.
    private void EnsureAttributeTabs()
    {
        if (attributeTabsBuilt || catalog is not { HasAttributes: true }) return;
        attributeTabsBuilt = true;
        AddTab("全部", 0);
        foreach (var (id, name) in catalog.AttributeNames.OrderBy(pair => pair.Key))
            AddTab(name, id);
        RefreshAttributeTabStyles();
        return;

        void AddTab(string label, int value)
        {
            var tab = new Button
            {
                Content = label, Padding = new Thickness(12, 4), Margin = new Thickness(0, 0, 6, 4),
                FontSize = 12, Classes = { "BasicTight" }
            };
            AutomationProperties.SetName(tab, "属性筛选：" + label);
            tab.Click += (_, _) =>
            {
                attributeFilter = value;
                RefreshAttributeTabStyles();
                ApplyCandidateFilter();
            };
            attributeTabs.Children.Add(tab);
            attributeButtons.Add((tab, value));
        }
    }

    private void RefreshAttributeTabStyles()
    {
        foreach (var (button, value) in attributeButtons)
        {
            var selected = value == attributeFilter;
            button.Bind(Avalonia.Controls.Primitives.TemplatedControl.BackgroundProperty,
                new DynamicResourceExtension(selected ? "SukiPrimaryColor" : "SukiPrimaryColor5"));
            button.ClearValue(Avalonia.Controls.Primitives.TemplatedControl.ForegroundProperty);
            if (selected) button.Foreground = Brushes.White;
            else button.Bind(Avalonia.Controls.Primitives.TemplatedControl.ForegroundProperty,
                new DynamicResourceExtension("SukiText"));
        }
    }

    private void StartCandidateLoading()
    {
        if (candidatesStarted || catalog == null) return;
        EnsureAttributeTabs();
        candidatesStarted = true;
        candidateEmpty.Text = "正在载入角色…";
        candidateEmpty.IsVisible = true;
        Dispatcher.UIThread.Post(BuildCandidateChunk, DispatcherPriority.Background);
    }

    // Build in background chunks so switching to the axis page never blocks on
    // decoding hundreds of avatars.
    private void BuildCandidateChunk()
    {
        if (catalog == null) return;
        var units = catalog.Units;
        var limit = Math.Min(candidateBuildIndex + CandidateChunkSize, units.Count);
        for (; candidateBuildIndex < limit; candidateBuildIndex++)
        {
            // NPC/enemy units and units without a normal-attack distance cannot be
            // used in a player team; they stay out of the candidate list.
            var unit = units[candidateBuildIndex];
            if (catalog.HasUnitFacts && (!unit.Playable || unit.SearchAreaWidth <= 0)) continue;
            AppendCandidate(unit);
        }
        ApplyCandidateFilter();
        if (candidateBuildIndex < units.Count)
            Dispatcher.UIThread.Post(BuildCandidateChunk, DispatcherPriority.Background);
    }

    private void AppendCandidate(PcrAxisUnit unit)
    {
        var label = new TextBlock
        {
            Text = unit.DisplayName, FontSize = 11, TextAlignment = TextAlignment.Center,
            TextWrapping = TextWrapping.Wrap, MaxWidth = 92
        };
        label.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiText"));
        var content = new StackPanel { Spacing = 2, HorizontalAlignment = HorizontalAlignment.Center };
        var avatar = new Grid { Width = 48, Height = 48 };
        var icon = IconOf(unit.UnitId);
        if (icon != null)
            avatar.Children.Add(new Image { Source = icon, Width = 48, Height = 48, Stretch = Stretch.Uniform });
        var check = new Border
        {
            IsVisible = false, Padding = new Thickness(3, 0), CornerRadius = new CornerRadius(9),
            HorizontalAlignment = HorizontalAlignment.Right, VerticalAlignment = VerticalAlignment.Top,
            Child = new TextBlock { Text = "✓", FontSize = 14, FontWeight = FontWeight.Bold, Foreground = Brushes.White }
        };
        check.Bind(Border.BackgroundProperty, new DynamicResourceExtension("SukiPrimaryColor"));
        avatar.Children.Add(check);
        content.Children.Add(avatar);
        content.Children.Add(label);
        var button = new Button
        {
            Content = content, Width = 104, Margin = new Thickness(3), Padding = new Thickness(4),
            HorizontalContentAlignment = HorizontalAlignment.Center, Classes = { "BasicTight" }
        };
        AutomationProperties.SetName(button, "选择角色：" + unit.DisplayName);
        button.Click += (_, _) => ToggleCandidate(unit);
        candidatePanel.Children.Add(button);
        candidateButtons.Add((button, unit, check));
    }

    private void ToggleCandidate(PcrAxisUnit unit)
    {
        if (selection.Any(selected => selected.UnitId == unit.UnitId))
        {
            RemoveUnit(unit.UnitId);
            return;
        }
        if (selection.Count >= unitCards.Length)
        {
            status.Text = "已选满五人；先点已选角色或卡片上的 × 移除一名。";
            return;
        }
        selection.Add(unit);
        RefreshCardsFromSelection();
        RefreshStepsForTeam();
        Invalidate();
    }

    private void RemoveUnit(int unitId)
    {
        if (selection.RemoveAll(unit => unit.UnitId == unitId) == 0) return;
        RefreshCardsFromSelection();
        RefreshStepsForTeam();
        Invalidate();
    }

    // Positions are assigned by normal-attack distance: the smallest distance is
    // ①号位 (front, drawn right-most), matching the in-game formation sort.
    private IReadOnlyList<PcrAxisUnit> OrderedSelection()
    {
        if (selection.Count <= 1 || catalog is not { HasUnitFacts: true }) return selection;
        return selection
            .OrderBy(unit => unit.SearchAreaWidth > 0 ? unit.SearchAreaWidth : int.MaxValue)
            .ThenBy(unit => unit.UnitId)
            .ToList();
    }

    private void RefreshCardsFromSelection()
    {
        var wasDisplaying = displaying;
        displaying = true;
        try
        {
            var ordered = OrderedSelection();
            for (var position = 1; position <= unitCards.Length; position++)
            {
                var card = unitCards[unitCards.Length - position];
                var unit = position <= ordered.Count ? ordered[position - 1] : null;
                SetCardUnit(unitCards.Length - position, unit);
                card.Stars.Value = unit == null ? 5 : starsByUnit.GetValueOrDefault(unit.UnitId, 5);
                card.Set.IsChecked = unit != null && openingSetByUnit.GetValueOrDefault(unit.UnitId);
            }
        }
        finally { displaying = wasDisplaying; }
        UpdateSelectionNote();
        ApplyCandidateFilter();
    }

    private void RebuildSelectionFromCards()
    {
        selection.Clear();
        for (var position = 1; position <= unitCards.Length; position++)
            if (unitCards[unitCards.Length - position].Selected is { } unit) selection.Add(unit);
    }

    private void UpdateSelectionNote()
    {
        selectionNote.Text = selection.Count == 0
            ? "已选 0/5：点角色按普攻距离自动站位（①号位在最右侧）。"
            : $"已选 {selection.Count}/5：按普攻距离从小到大自动站位（①号位在最右侧）；再点已选角色或卡片上的 × 可移除。";
    }

    private void RefreshPositionFactsNote()
    {
        if (catalog == null)
        {
            positionNote.IsVisible = false;
            return;
        }
        if (!catalog.HasUnitFacts)
        {
            positionNote.Text = "未读取到本地游戏数据库的普攻距离，暂时无法按距离自动站位；请先在黎明界完成一次游戏数据库更新。"
                + (string.IsNullOrWhiteSpace(catalog.UnitFactsError) ? "" : "（" + catalog.UnitFactsError + "）");
            positionNote.IsVisible = true;
            return;
        }
        var hidden = catalog.Units.Count(unit => !unit.Playable || unit.SearchAreaWidth <= 0);
        if (hidden > 0)
        {
            positionNote.Text = "已隐藏 " + hidden + " 个无法编队的角色（本服尚未实装、NPC 或敌方单位）；"
                + "旧配置里如果还有这些角色，会显示但排在最后。";
            positionNote.IsVisible = true;
            return;
        }
        positionNote.IsVisible = false;
    }

    private void ApplyCandidateFilter()
    {
        if (!candidatesStarted) return;
        var query = characterSearch.Text?.Trim() ?? "";
        var selected = selection.Select(unit => unit.UnitId).ToHashSet();
        var shown = 0;
        foreach (var (button, unit, check) in candidateButtons)
        {
            var match = (attributeFilter == 0 || unit.Attribute == attributeFilter)
                && (query.Length == 0 || Matches(unit, query));
            button.IsVisible = match;
            if (!match) continue;
            shown++;
            var isSelected = selected.Contains(unit.UnitId);
            check.IsVisible = isSelected;
            ToolTip.SetTip(button, isSelected ? "已选：再点移除" : unit.DisplayName);
        }
        var loading = candidateBuildIndex < (catalog?.Units.Count ?? 0);
        candidateEmpty.Text = loading ? "正在载入角色…" : "没有匹配的角色";
        candidateEmpty.IsVisible = shown == 0;
    }

    private void ToggleSetEditor(StepRow row)
    {
        if (row.SetPanel.IsVisible)
        {
            row.SetPanel.IsVisible = false;
            return;
        }
        BuildSetEditor(row);
        row.SetPanel.IsVisible = true;
        Dispatcher.UIThread.Post(() => row.SetPanel.BringIntoView(), DispatcherPriority.Background);
    }

    private void BuildSetEditor(StepRow row)
    {
        var chosen = ChosenUnits();
        // The editor is rebuilt on every SET click, so its controls are created
        // fresh here: reusing a panel that is still parented by the previous body
        // would fail with "already has a visual parent".
        var choices = new StackPanel { Spacing = 6 };
        var body = new StackPanel { Spacing = 6 };
        body.Children.Add(new TextBlock
        {
            Text = "本秒 SET 切换（不变表示该秒不切换）", FontSize = 12, FontWeight = FontWeight.SemiBold
        });
        var footer = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 8, HorizontalAlignment = HorizontalAlignment.Right
        };
        var cancel = new Button { Content = "取消" };
        cancel.Click += (_, _) => row.SetPanel.IsVisible = false;
        footer.Children.Add(cancel);
        if (chosen.Count == 0)
        {
            body.Children.Add(Note("先在上方选择五人角色。"));
        }
        else
        {
            var group = "axis-set-" + Guid.NewGuid().ToString("N");
            var selections = new List<(int UnitId, RadioButton On, RadioButton Off)>();
            foreach (var (order, unit) in chosen)
            {
                var state = row.SetByUnit.TryGetValue(UnitKey(unit.UnitId), out var value) ? value : (bool?)null;
                var unitGroup = group + "-" + unit.UnitId.ToString(System.Globalization.CultureInfo.InvariantCulture);
                var line = new StackPanel
                {
                    Orientation = Orientation.Horizontal, Spacing = 10,
                    VerticalAlignment = VerticalAlignment.Center
                };
                var icon = IconOf(unit.UnitId);
                if (icon != null)
                    line.Children.Add(new Image { Source = icon, Width = 24, Height = 24, Stretch = Stretch.Uniform });
                line.Children.Add(new TextBlock
                {
                    Text = Circled(order) + " " + unit.DisplayName, Width = 170, TextWrapping = TextWrapping.Wrap,
                    VerticalAlignment = VerticalAlignment.Center
                });
                var unchanged = new RadioButton { Content = "不变", GroupName = unitGroup, IsChecked = state == null };
                var on = new RadioButton { Content = "开", GroupName = unitGroup, IsChecked = state == true };
                var off = new RadioButton { Content = "关", GroupName = unitGroup, IsChecked = state == false };
                line.Children.Add(unchanged);
                line.Children.Add(on);
                line.Children.Add(off);
                choices.Children.Add(line);
                selections.Add((unit.UnitId, on, off));
            }
            body.Children.Add(choices);
            var confirm = new Button { Content = "确定" };
            confirm.Click += (_, _) =>
            {
                var map = new Dictionary<string, bool>(StringComparer.Ordinal);
                foreach (var (unitId, on, off) in selections)
                {
                    if (on.IsChecked == true) map[UnitKey(unitId)] = true;
                    else if (off.IsChecked == true) map[UnitKey(unitId)] = false;
                }
                row.SetByUnit = map;
                UpdateStepSetLabel(row);
                row.SetPanel.IsVisible = false;
                Invalidate();
            };
            footer.Children.Add(confirm);
        }
        body.Children.Add(footer);
        row.SetPanel.Child = body;
    }

    private Bitmap? IconOf(int unitId)
    {
        if (icons.TryGetValue(unitId, out var cached)) return cached;
        Bitmap? icon = null;
        if (catalog?.Find(unitId)?.IconPath is { Length: > 0 } path)
        {
            try
            {
                using var stream = File.OpenRead(path);
                icon = Bitmap.DecodeToWidth(stream, IconPixelSize, BitmapInterpolationMode.HighQuality);
            }
            catch
            {
                icon = null;
            }
        }
        icons[unitId] = icon;
        return icon;
    }
}
