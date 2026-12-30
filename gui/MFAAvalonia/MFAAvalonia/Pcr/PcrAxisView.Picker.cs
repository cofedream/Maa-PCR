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
    // Keep the picker narrow: the filters and search sit in a left column and the
    // candidate grid is width-limited, so the page can still be wheel-scrolled by
    // pointing at the empty area beside it.
    private const int CandidatePanelMaxWidth = 620;
    private readonly TextBox characterSearch = new() { Watermark = PcrText.T("pcr.axis.view.picker.pcr_axis_view"), Width = 206 };
    private readonly TextBlock selectionNote = new()
    {
        TextWrapping = TextWrapping.Wrap, FontSize = 11.5, VerticalAlignment = VerticalAlignment.Center
    };
    private readonly TextBlock positionNote = new() { TextWrapping = TextWrapping.Wrap, IsVisible = false };
    private readonly WrapPanel attributeTabs = new();
    private readonly List<(Button Button, int Attribute)> attributeButtons = new();
    private readonly WrapPanel candidatePanel = new();
    private readonly TextBlock candidateEmpty = new() { Text = PcrText.T("pcr.axis.view.picker.pcr_axis_view_2"), IsVisible = false };
    private readonly List<(Button Button, PcrAxisUnit Unit, Border Check)> candidateButtons = new();
    private bool candidatesStarted;
    private bool attributeTabsBuilt;
    private int candidateBuildIndex;
    private int attributeFilter;

    private Control BuildCharacterPicker()
    {
        var panel = new StackPanel { Spacing = 6 };
        var columns = new Grid
        {
            ColumnDefinitions = new ColumnDefinitions("220,*"), ColumnSpacing = 16
        };
        var left = new StackPanel { Spacing = 6 };
        left.Children.Add(new TextBlock
        {
            Text = PcrText.T("pcr.axis.view.picker.build_character_picker"), FontSize = 12.5, FontWeight = FontWeight.SemiBold
        });
        left.Children.Add(attributeTabs);
        left.Children.Add(characterSearch);
        left.Children.Add(selectionNote);
        Grid.SetColumn(left, 0);
        var right = new StackPanel { Spacing = 4 };
        right.Children.Add(new ScrollViewer
        {
            Content = candidatePanel, MaxHeight = 250, MaxWidth = CandidatePanelMaxWidth,
            HorizontalAlignment = HorizontalAlignment.Left,
            HorizontalScrollBarVisibility = Avalonia.Controls.Primitives.ScrollBarVisibility.Disabled
        });
        right.Children.Add(candidateEmpty);
        Grid.SetColumn(right, 1);
        columns.Children.Add(left);
        columns.Children.Add(right);
        panel.Children.Add(columns);
        panel.Children.Add(positionNote);
        selectionNote.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        positionNote.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiWarningColor"));
        candidateEmpty.Bind(TextBlock.ForegroundProperty, new DynamicResourceExtension("SukiLowText"));
        AutomationProperties.SetName(characterSearch, PcrText.T("pcr.axis.view.picker.pcr_axis_view"));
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
        AddTab(PcrText.T("pcr.axis.view.picker.ensure_attribute_tabs"), 0);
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
            AutomationProperties.SetName(tab, PcrText.T("pcr.axis.view.picker.add_tab", label));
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
        candidateEmpty.Text = PcrText.T("pcr.axis.view.picker.pcr_axis_view_2");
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
        AutomationProperties.SetName(button, PcrText.T("pcr.axis.view.picker.append_candidate", unit.DisplayName));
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
            status.Text = PcrText.T("pcr.axis.view.picker.toggle_candidate");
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
            ? PcrText.T("pcr.axis.view.picker.update_selection_note")
            : PcrText.T("pcr.axis.view.picker.update_selection_note_2", selection.Count);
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
            positionNote.Text = PcrText.T("pcr.axis.view.picker.refresh_position_facts_note")
                + (string.IsNullOrWhiteSpace(catalog.UnitFactsError) ? "" : "（" + catalog.UnitFactsError + "）");
            positionNote.IsVisible = true;
            return;
        }
        var hidden = catalog.Units.Count(unit => !unit.Playable || unit.SearchAreaWidth <= 0);
        if (hidden > 0)
        {
            positionNote.Text = PcrText.T("pcr.axis.view.picker.refresh_position_facts_note_2", hidden);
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
            ToolTip.SetTip(button, isSelected ? PcrText.T("pcr.axis.view.picker.apply_candidate_filter") : unit.DisplayName);
        }
        var loading = candidateBuildIndex < (catalog?.Units.Count ?? 0);
        candidateEmpty.Text = loading ? PcrText.T("pcr.axis.view.picker.pcr_axis_view_2") : PcrText.T("pcr.axis.view.picker.apply_candidate_filter_2");
        candidateEmpty.IsVisible = shown == 0;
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
