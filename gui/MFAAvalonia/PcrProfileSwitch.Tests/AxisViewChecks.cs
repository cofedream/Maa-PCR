using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using Avalonia.Controls;
using MFAAvalonia.Pcr;

// The 打轴器 page is the only writer of the axis document. This check constructs the
// real view through its internal test constructor, edits five units and the axis
// order, saves once and verifies the fail-closed Start boundary afterwards.
internal static class AxisViewChecks
{
    internal static void Run(string sourceRoot, string directory)
    {
        var count = 0;
        void Check(bool value, string name)
        {
            if (!value) throw new InvalidOperationException("axis_view_" + name);
            count++;
        }
        void RejectStart(Action action, string name)
        {
            try { action(); }
            catch (InvalidOperationException ex) when (ex.Message.Contains(PcrAxisRunner.ExecutionUnavailable, StringComparison.Ordinal))
            { count++; return; }
            throw new InvalidOperationException("axis_view_expected_execution_unavailable_" + name);
        }
        void RejectConfig(Action action, string name)
        {
            try { action(); }
            catch (InvalidOperationException ex) when (ex.Message.Contains(PcrAxisRunner.ConfigRequired, StringComparison.Ordinal))
            { count++; return; }
            throw new InvalidOperationException("axis_view_expected_config_required_" + name);
        }

        var root = Path.Combine(Path.GetFullPath(directory), "axis-view", Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        var repository = Path.GetFullPath(sourceRoot);
        var configDirectory = Path.Combine(root, "config");
        var statePath = PcrAxisRunner.StatePath(configDirectory);
        var viewType = typeof(PcrAxisRunner).Assembly.GetType("MFAAvalonia.Pcr.PcrAxisView", true)!;
        var constructor = viewType.GetConstructor(BindingFlags.Instance | BindingFlags.NonPublic, null,
            new[] { typeof(string), typeof(string), typeof(string) }, null);
        Check(constructor != null, "internal_test_constructor_available");
        var view = constructor!.Invoke(new object?[] { repository, statePath, configDirectory });
        var catalog = (PcrAxisCatalog?)viewType.GetProperty("Catalog",
            BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(view);
        Check(catalog is { Units.Count: >= 300 }, "view_loads_character_catalog");
        Check(!File.Exists(statePath), "opening_view_writes_no_state");

        var select = viewType.GetMethod("SelectUnit", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var add = viewType.GetMethod("AddStep", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var capture = viewType.GetMethod("Capture", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var persist = viewType.GetMethod("Persist", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var units = catalog!.Units.Take(5).Select(unit => unit.UnitId).ToArray();
        // SelectUnit takes the 0-based position: 0 = ①号位 (front, right-most card).
        for (var index = 0; index < 5; index++) select.Invoke(view, new object?[] { index, units[index] });
        var cardsField = viewType.GetField("unitCards", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var cards = (Array)cardsField.GetValue(view)!;
        Check(cards.Length == 5, "view_has_five_unit_cards");
        for (var index = 0; index < 5; index++)
        {
            var card = cards.GetValue(index)!;
            var cardType = card.GetType();
            var expectedUnit = units[4 - index];
            var selected = (PcrAxisUnit?)cardType.GetProperty("Selected")!.GetValue(card);
            Check(selected?.UnitId == expectedUnit, "unit_card_" + index + "_has_selected_unit");
            Check(((TextBlock)cardType.GetProperty("Name")!.GetValue(card)!).Text == selected!.DisplayName,
                "unit_card_" + index + "_shows_display_name_without_id");
            Check(selected.IconPath is { Length: > 0 }
                && ((Image)cardType.GetProperty("Avatar")!.GetValue(card)!).Source != null,
                "unit_card_" + index + "_shows_avatar");
        }
        add.Invoke(view, new object?[] { new PcrAxisStep
        {
            RemainingSeconds = 80, UnitId = units[0], Action = PcrAxisRunner.UbAction
        } });
        add.Invoke(view, new object?[] { new PcrAxisStep
        {
            RemainingSeconds = 70, UnitId = units[1], Action = PcrAxisRunner.UbAction,
            SetByUnit = new System.Collections.Generic.Dictionary<string, bool>(StringComparer.Ordinal)
                { [units[1].ToString()] = true }
        } });
        // Clicking a step's SET button builds the per-unit editor; cancelling and
        // clicking SET again rebuilds it. A rebuild must not re-add a control that
        // still has a visual parent ("already has a visual parent" crash).
        var stepRows = (System.Collections.IList)viewType
            .GetField("stepRows", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(view)!;
        var toggleSetEditor = viewType
            .GetMethod("ToggleSetEditor", BindingFlags.Instance | BindingFlags.NonPublic)!;
        Check(stepRows.Count == 2, "set_editor_rows_available");
        var firstRow = stepRows[0]!;
        var firstSetPanel = (Border)firstRow.GetType().GetProperty("SetPanel")!.GetValue(firstRow)!;
        toggleSetEditor.Invoke(view, new[] { firstRow });
        Check(firstSetPanel.IsVisible && firstSetPanel.Child != null, "set_editor_opens");
        toggleSetEditor.Invoke(view, new[] { firstRow });
        Check(!firstSetPanel.IsVisible, "set_editor_cancels");
        toggleSetEditor.Invoke(view, new[] { firstRow });
        Check(firstSetPanel.IsVisible && firstSetPanel.Child != null, "set_editor_reopens");
        toggleSetEditor.Invoke(view, new[] { firstRow });
        Check(!firstSetPanel.IsVisible, "set_editor_closed_before_team_change");
        var captured = (PcrAxisDocument)capture.Invoke(view, null)!;
        Check(captured.Units.SequenceEqual(units), "captures_five_units_in_order");
        Check(captured.Stars.Count == 5 && captured.Stars.All(star => star is >= 1 and <= 6), "captures_five_stars");
        Check(captured.SetByUnit.Count == 5
            && units.All(unitId => captured.SetByUnit.ContainsKey(unitId.ToString())), "captures_opening_sets");
        Check(captured.Axis.Count == 2 && captured.Axis[0].RemainingSeconds == 80
            && captured.Axis[1].RemainingSeconds == 70 && captured.Axis[0].UnitId == units[0],
            "captures_axis_in_editor_order");
        PcrAxisRunner.Validate(captured, catalog);

        persist.Invoke(view, new object?[] { true });
        var saved = PcrAxisRunner.Read(statePath, out _);
        Check(saved.ConfirmedFor != null && saved.ConfirmedFor == PcrAxisRunner.Fingerprint(saved),
            "view_saves_confirmed_axis");
        Check(saved.Units.SequenceEqual(units) && saved.Stars.Count == 5, "saved_file_round_trips_team");
        Check(saved.Axis.Count == 2 && saved.Axis[0].RemainingSeconds == 80
            && saved.Axis[1].RemainingSeconds == 70, "saved_file_round_trips_axis_order");
        RejectStart(() => PcrAxisRunner.RequireStartAllowed(statePath, repository),
            "saved_view_config_still_stops_before_execution");

        select.Invoke(view, new object?[] { 4, catalog.Units[5].UnitId });
        // Replacing a team member obsoletes the expanded SET editor; the next SET
        // click must rebuild it instead of reusing its stale visual parent.
        toggleSetEditor.Invoke(view, new[] { firstRow });
        Check(firstSetPanel.IsVisible && firstSetPanel.Child != null, "set_editor_reopens_after_team_change");
        toggleSetEditor.Invoke(view, new[] { firstRow });
        Check(!firstSetPanel.IsVisible, "set_editor_closes_after_team_change");
        persist.Invoke(view, new object?[] { false });
        Check(PcrAxisRunner.Read(statePath, out _).ConfirmedFor == null, "draft_save_clears_confirmation");
        RejectConfig(() => PcrAxisRunner.RequireStartAllowed(statePath, repository),
            "draft_view_config_requires_confirmation");

        // Picking sorts the team by normal-attack distance: the smallest distance
        // is ①号位 (front, right-most card); clicking a picked character removes it.
        var pickRoot = Path.Combine(Path.GetFullPath(directory), "axis-view-pick", Guid.NewGuid().ToString("N"));
        var pickConfig = Path.Combine(pickRoot, "config");
        var pickView = constructor.Invoke(new object?[] { repository, PcrAxisRunner.StatePath(pickConfig), pickConfig });
        var pickCatalog = (PcrAxisCatalog?)viewType.GetProperty("Catalog",
            BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(pickView);
        var toggle = viewType.GetMethod("ToggleCandidate", BindingFlags.Instance | BindingFlags.NonPublic)!;
        int[] ByPosition(IEnumerable<PcrAxisUnit> source) => (pickCatalog!.HasUnitFacts
                ? source.OrderBy(unit => unit.SearchAreaWidth > 0 ? unit.SearchAreaWidth : int.MaxValue)
                    .ThenBy(unit => unit.UnitId)
                : source)
            .Select(unit => unit.UnitId).ToArray();
        var picks = pickCatalog!.Units.Skip(30).Take(3).ToArray();
        foreach (var pick in picks) toggle.Invoke(pickView, new object?[] { pick });
        var pickedDocument = (PcrAxisDocument)capture.Invoke(pickView, null)!;
        Check(pickedDocument.Units.SequenceEqual(ByPosition(picks)), "picks_sort_by_normal_attack_distance");
        toggle.Invoke(pickView, new object?[] { picks[1] });
        var afterRemove = (PcrAxisDocument)capture.Invoke(pickView, null)!;
        Check(afterRemove.Units.SequenceEqual(ByPosition(picks.Where(pick => pick != picks[1]))),
            "removing_pick_keeps_distance_order");

        Check(PcrAlphaOwner.ControllerCreations == 0 && PcrAlphaOwner.AgentCreations == 0
            && PcrAlphaOwner.Grants == 0 && PcrAlphaOwner.SessionCreations == 0,
            "view_creates_no_controller_agent_grant_or_session");
        Console.WriteLine($"Axis view checks passed: {count}; fixture={root}; controller/agent/grant/session starts=0");
    }
}
