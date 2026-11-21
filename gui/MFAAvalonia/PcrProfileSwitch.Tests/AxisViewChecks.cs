using System;
using System.IO;
using System.Linq;
using System.Reflection;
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
        for (var index = 0; index < 5; index++) select.Invoke(view, new object?[] { index, units[index] });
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
        persist.Invoke(view, new object?[] { false });
        Check(PcrAxisRunner.Read(statePath, out _).ConfirmedFor == null, "draft_save_clears_confirmation");
        RejectConfig(() => PcrAxisRunner.RequireStartAllowed(statePath, repository),
            "draft_view_config_requires_confirmation");

        Check(PcrAlphaOwner.ControllerCreations == 0 && PcrAlphaOwner.AgentCreations == 0
            && PcrAlphaOwner.Grants == 0 && PcrAlphaOwner.SessionCreations == 0,
            "view_creates_no_controller_agent_grant_or_session");
        Console.WriteLine($"Axis view checks passed: {count}; fixture={root}; controller/agent/grant/session starts=0");
    }
}
