using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using Avalonia;
using Avalonia.Controls;
using Avalonia.LogicalTree;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using MFAAvalonia.Pcr;

// The 打轴器 page is the only writer of the axis document. This check constructs the
// real view through its internal test constructor, edits five units and the axis
// table (开局 row, per-position UB pick, per-step SET/AUTO, team changes), saves once
// and verifies the Start request built afterwards. It also renders the page
// to a PNG so the table layout can be reviewed without opening the whole GUI.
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
        // The picker keeps its filters/search in a narrow left column and limits the
        // candidate grid width so the page can be scrolled beside it.
        var searchBox = (TextBox)viewType
            .GetField("characterSearch", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(view)!;
        Check(searchBox.Width == 206, "picker_search_is_narrow_left_column");
        var candidates = (WrapPanel)viewType
            .GetField("candidatePanel", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(view)!;
        Check(candidates.GetLogicalParent() is ScrollViewer { MaxWidth: 620d }, "picker_candidates_width_limited");

        var select = viewType.GetMethod("SelectUnit", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var add = viewType.GetMethod("AddStep", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var capture = viewType.GetMethod("Capture", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var persist = viewType.GetMethod("Persist", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var toggleOpeningSet = viewType.GetMethod("ToggleOpeningSet", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var toggleOpeningAuto = viewType.GetMethod("ToggleOpeningAuto", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var selectStepPosition = viewType.GetMethod("SelectStepPosition", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var selectStepBoss = viewType.GetMethod("SelectStepBoss", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var cycleStepSet = viewType.GetMethod("CycleStepSet", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var cycleStepAuto = viewType.GetMethod("CycleStepAuto", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var normalizeSeconds = viewType.GetMethod("NormalizeStepSeconds", BindingFlags.Static | BindingFlags.NonPublic)!;
        // 战斗倍速 defaults to 1x and sits between the 轴顺序编辑器 heading and the table.
        var speedBox = (ComboBox)viewType
            .GetField("battleSpeed", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(view)!;
        Check(speedBox.SelectedIndex == 0, "battle_speed_defaults_to_one");
        Check(((PcrAxisDocument)capture.Invoke(view, null)!).BattleSpeed == 1, "capture_default_battle_speed");
        var speedParent = speedBox.GetLogicalParent() as Control;
        var rootPanel = speedParent?.GetLogicalParent() as StackPanel;
        var axisFrame = (Control)viewType
            .GetField("axisFrame", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(view)!;
        var heading = rootPanel?.Children.OfType<TextBlock>().FirstOrDefault(text => text.Text == "轴顺序编辑器");
        Check(speedParent != null && rootPanel != null && heading != null
            && heading.GetLogicalParent() == rootPanel
            && rootPanel.Children.IndexOf(speedParent) < rootPanel.Children.IndexOf(axisFrame)
            && rootPanel.Children.IndexOf(heading) < rootPanel.Children.IndexOf(speedParent),
            "battle_speed_sits_between_heading_and_axis_table");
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

        var axisTable = (Grid)viewType.GetField("axisTable", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(view)!;
        Check(axisTable.RowDefinitions.Count == 3, "empty_table_starts_with_header_and_opening_row");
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
        var stepRows = (System.Collections.IList)viewType
            .GetField("stepRows", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(view)!;
        Check(stepRows.Count == 2, "axis_rows_available");
        Check(axisTable.RowDefinitions.Count == 5, "table_has_one_row_per_step");
        // Two header rows (5 labels + 5 position headers), the fixed 开局 row (9 cells)
        // and one nine-cell row per step (seconds, five stations, BOSS, AUTO, 操作).
        Check(axisTable.Children.Count == 10 + 9 + 2 * 9, "table_builds_header_opening_and_steps");
        var tableTexts = axisTable.GetLogicalDescendants().OfType<TextBlock>()
            .Select(text => text.Text ?? "").ToArray();
        Check(tableTexts.Contains("剩余") && tableTexts.Contains("角色") && tableTexts.Contains("BOSS")
            && tableTexts.Contains("AUTO") && tableTexts.Contains("操作") && tableTexts.Contains("开局"),
            "table_headers_match_axis_sheet_columns");
        Check(!tableTexts.Contains("不变"), "table_has_no_unchanged_option");

        var firstRow = stepRows[0]!;
        var firstRowType = firstRow.GetType();
        var positions = (Array)firstRowType.GetProperty("Positions")!.GetValue(firstRow)!;
        Check(positions.Length == 6, "five_position_cells_are_addressable_by_order");
        // The 角色 header row shows only the station numbers 5..1; the character
        // identity lives in the body cells, left of each SET plan.
        var positionHeaders = axisTable.Children.OfType<Border>()
            .Where(cell => Grid.GetRow(cell) == 1 && Grid.GetColumn(cell) is >= 1 and <= 5)
            .Select(cell => (cell.Child as TextBlock)?.Text ?? "")
            .OrderBy(text => text, StringComparer.Ordinal)
            .ToArray();
        Check(positionHeaders.SequenceEqual(new[] { "1", "2", "3", "4", "5" }),
            "position_headers_show_numbers_only");
        // Each 开局 cell is a single button covering the whole cell, so the 开/关
        // target is not just the small label on the right.
        var openingCells = axisTable.Children.OfType<Border>()
            .Where(cell => Grid.GetRow(cell) == 2 && Grid.GetColumn(cell) is >= 1 and <= 5).ToArray();
        Check(openingCells.Length == 5
            && openingCells.All(cell => cell.Child is Button { Content: Grid { Children.Count: 2 } }),
            "opening_cell_is_one_full_width_button");
        var layoutCell = positions.GetValue(3)!;
        var layoutCellType = layoutCell.GetType();
        var layoutLine = (Grid)((Border)layoutCellType.GetProperty("Root")!.GetValue(layoutCell)!).Child!;
        Check(layoutLine.ColumnDefinitions.Count == 2 && layoutLine.Children.Count == 2
            && ReferenceEquals(layoutLine.Children[0], layoutCellType.GetProperty("Choose")!.GetValue(layoutCell))
            && ReferenceEquals(layoutLine.Children[1], layoutCellType.GetProperty("Set")!.GetValue(layoutCell))
            && Grid.GetRow(layoutLine.Children[0]) == Grid.GetRow(layoutLine.Children[1]),
            "position_cell_is_left_right_character_and_set");

        // The fixed 开局 row edits each position's opening SET and the opening AUTO.
        Check((bool)toggleOpeningSet.Invoke(view, new object?[] { 2 })!, "opening_set_toggles_on");
        var withOpening = (PcrAxisDocument)capture.Invoke(view, null)!;
        Check(withOpening.SetByUnit.TryGetValue(units[1].ToString(), out var openingSet) && openingSet,
            "opening_set_captured_by_position");
        Check(!(bool)toggleOpeningAuto.Invoke(view, null)!, "opening_auto_toggles_off");
        Check(!((PcrAxisDocument)capture.Invoke(view, null)!).Auto, "opening_auto_captured");
        Check((bool)toggleOpeningAuto.Invoke(view, null)!, "opening_auto_toggles_back");

        // Picking a position cell selects the UB actor for that row (clicking it again
        // cancels); the SET button to its right toggles the step's absolute 开/关.
        selectStepPosition.Invoke(view, new object?[] { firstRow, 3 });
        Check(firstRowType.GetProperty("UnitId")!.GetValue(firstRow) is int actorId && actorId == units[2],
            "position_click_selects_ub_actor");
        var chosenCell = positions.GetValue(3)!;
        var chosenCellType = chosenCell.GetType();
        Check(((Border)chosenCellType.GetProperty("Badge")!.GetValue(chosenCell)!).IsVisible,
            "selected_position_shows_ub_badge");
        // Clicking the current UB position again cancels it instead of forcing a switch.
        selectStepPosition.Invoke(view, new object?[] { firstRow, 3 });
        Check(firstRowType.GetProperty("UnitId")!.GetValue(firstRow) == null,
            "position_click_toggles_ub_actor_off");
        Check(!((Border)chosenCellType.GetProperty("Badge")!.GetValue(chosenCell)!).IsVisible,
            "cancelled_position_hides_ub_badge");
        selectStepPosition.Invoke(view, new object?[] { firstRow, 3 });
        Check(firstRowType.GetProperty("UnitId")!.GetValue(firstRow) is int reselectedId && reselectedId == units[2],
            "position_click_reselects_ub_actor");
        var setButton = (Button)chosenCellType.GetProperty("Set")!.GetValue(chosenCell)!;
        Check((setButton.Content as string) == "SET 关", "set_button_shows_absolute_state");
        cycleStepSet.Invoke(view, new object?[] { firstRow, 3 });
        Check((setButton.Content as string) == "SET 开", "set_button_toggles_on");
        var afterOn = (PcrAxisDocument)capture.Invoke(view, null)!;
        Check(afterOn.Axis[0].SetByUnit.TryGetValue(units[2].ToString(), out var onState) && onState,
            "set_toggle_records_change");
        cycleStepSet.Invoke(view, new object?[] { firstRow, 3 });
        Check((setButton.Content as string) == "SET 关", "set_button_toggles_off");
        var backToOpening = (PcrAxisDocument)capture.Invoke(view, null)!;
        Check(!backToOpening.Axis[0].SetByUnit.ContainsKey(units[2].ToString()),
            "set_toggle_back_to_opening_writes_no_change");

        // The AUTO cell shows and toggles the step's absolute 开/关; a delta is saved
        // only when it differs from the previous row (the opening state first).
        var autoButton = (Button)firstRowType.GetProperty("Auto")!.GetValue(firstRow)!;
        Check((autoButton.Content as string) == "开", "auto_button_shows_opening_state");
        Check(((PcrAxisDocument)capture.Invoke(view, null)!).Axis[0].Auto == null,
            "auto_initial_row_inherits_opening");
        cycleStepAuto.Invoke(view, new object[] { firstRow });
        Check((autoButton.Content as string) == "关", "auto_button_toggles_off");
        Check(((PcrAxisDocument)capture.Invoke(view, null)!).Axis[0].Auto == false, "auto_toggle_records_change");
        cycleStepAuto.Invoke(view, new object[] { firstRow });
        Check((autoButton.Content as string) == "开", "auto_button_toggles_back");
        Check(((PcrAxisDocument)capture.Invoke(view, null)!).Axis[0].Auto == null,
            "auto_toggle_back_to_opening_writes_no_change");

        // BOSS UB steps live in their own column, exclusive with the five stations.
        var secondRow = stepRows[1]!;
        var secondRowType = secondRow.GetType();
        var bossButton = (Button)secondRowType.GetProperty("Boss")!.GetValue(secondRow)!;
        Check((bossButton.Content as string) == "BOSS", "boss_button_label");
        selectStepBoss.Invoke(view, new object?[] { secondRow });
        Check(secondRowType.GetProperty("UnitId")!.GetValue(secondRow) is int bossId
            && bossId == PcrAxisRunner.BossUnitId, "boss_click_selects_boss_actor");
        Check(bossButton.BorderThickness.Top == 1, "boss_selected_is_highlighted");
        Check(((TextBlock)secondRowType.GetProperty("ActionName")!.GetValue(secondRow)!).Text == "BOSS",
            "boss_action_shows_boss_name");
        var bossCaptured = (PcrAxisDocument)capture.Invoke(view, null)!;
        Check(bossCaptured.Axis[1].UnitId == PcrAxisRunner.BossUnitId, "capture_boss_step");
        PcrAxisRunner.Validate(bossCaptured, catalog);
        selectStepBoss.Invoke(view, new object?[] { secondRow });
        Check(secondRowType.GetProperty("UnitId")!.GetValue(secondRow) == null, "boss_click_toggles_off");
        selectStepBoss.Invoke(view, new object?[] { secondRow });

        // A new row copies the previous row's SET/AUTO; an untouched copied row
        // records no change and can be removed again.
        var addStepFromButton = viewType.GetMethod("AddStepFromButton", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var removeStep = viewType.GetMethod("RemoveStep", BindingFlags.Instance | BindingFlags.NonPublic)!;
        addStepFromButton.Invoke(view, null);
        Check(stepRows.Count == 3, "new_row_added");
        var addedRow = stepRows[2]!;
        var addedRowType = addedRow.GetType();
        var addedSets = (bool[])addedRowType.GetProperty("SetsByOrder")!.GetValue(addedRow)!;
        Check((bool)addedRowType.GetProperty("AutoOn")!.GetValue(addedRow)! && addedSets[2]
            && !addedSets[1] && !addedSets[3], "new_row_copies_previous_set_and_auto");
        selectStepPosition.Invoke(view, new object?[] { addedRow, 3 });
        var withCopiedRow = (PcrAxisDocument)capture.Invoke(view, null)!;
        Check(withCopiedRow.Axis.Count == 3 && withCopiedRow.Axis[2].Auto == null
            && withCopiedRow.Axis[2].SetByUnit.Count == 0, "copied_row_writes_no_change");
        Check(withCopiedRow.Axis[2].RemainingSeconds == 69, "new_row_uses_previous_second_minus_one");
        removeStep.Invoke(view, new object?[] { addedRow });
        Check(stepRows.Count == 2, "copied_row_removed");

        var captured = (PcrAxisDocument)capture.Invoke(view, null)!;
        Check(captured.Units.SequenceEqual(units), "captures_five_units_in_order");
        Check(captured.Stars.Count == 5 && captured.Stars.All(star => star is >= 1 and <= 6), "captures_five_stars");
        Check(captured.SetByUnit.Count == 5
            && units.All(unitId => captured.SetByUnit.ContainsKey(unitId.ToString())), "captures_opening_sets");
        Check(captured.Axis.Count == 2 && captured.Axis[0].RemainingSeconds == 80
            && captured.Axis[1].RemainingSeconds == 70, "captures_axis_in_editor_order");
        Check(captured.Axis[0].UnitId == units[2], "captures_selected_ub_position");
        Check(captured.Axis[1].UnitId == PcrAxisRunner.BossUnitId, "captures_boss_step");
        Check(captured.Axis[1].SetByUnit.TryGetValue(units[1].ToString(), out var secondSet) && secondSet,
            "captures_step_set_from_row");
        PcrAxisRunner.Validate(captured, catalog);

        persist.Invoke(view, new object?[] { true });
        var saved = PcrAxisRunner.Read(statePath, out _);
        Check(saved.ConfirmedFor != null && saved.ConfirmedFor == PcrAxisRunner.Fingerprint(saved),
            "view_saves_confirmed_axis");
        Check(saved.Units.SequenceEqual(units) && saved.Stars.Count == 5, "saved_file_round_trips_team");
        Check(saved.Axis.Count == 2 && saved.Axis[0].RemainingSeconds == 80
            && saved.Axis[1].RemainingSeconds == 70, "saved_file_round_trips_axis_order");
        Check(saved.Axis[0].UnitId == units[2] && saved.Axis[0].Auto == null,
            "saved_file_round_trips_selected_position_and_auto");
        Check(saved.Axis[1].UnitId == PcrAxisRunner.BossUnitId, "saved_file_round_trips_boss_step");
        PcrAxisRunner.RequireStartAllowed(statePath, repository);
        Check(true, "saved_view_config_allows_start");
        // CreateStartRequest resolves the repository like the production Owner; point
        // that one field at the checkout for this assertion and restore it afterwards.
        var repositoryField = typeof(PcrAlphaOwner).GetField("repository",
            BindingFlags.Static | BindingFlags.NonPublic);
        Check(repositoryField != null, "owner_repository_field_available");
        var previousRepository = (string?)repositoryField!.GetValue(null) ?? "";
        try
        {
            repositoryField.SetValue(null, repository);
            var startRequest = PcrAxisRunner.CreateStartRequest(configDirectory);
            Check((string?)startRequest["kind"] == PcrAxisRunner.Kind
                && (string?)startRequest["adapter"] == PcrAxisRunner.Adapter
                && (bool?)startRequest["execution_available"] == true
                && !startRequest.ContainsKey("blocked_reason")
                && (string?)startRequest["confirmed_for"] == saved.ConfirmedFor,
                "saved_view_builds_executable_request");
        }
        finally { repositoryField.SetValue(null, previousRepository); }

        // Replacing the character in a position a step uses clears that step's actor
        // (a stale unit id is never kept); picking it again restores the row.
        select.Invoke(view, new object?[] { 2, catalog.Units[5].UnitId });
        Check(firstRowType.GetProperty("UnitId")!.GetValue(firstRow) == null,
            "team_change_clears_missing_actor");
        Check(axisTable.RowDefinitions.Count == 5 && stepRows.Count == 2, "team_change_keeps_table_rows");
        select.Invoke(view, new object?[] { 2, units[2] });
        selectStepPosition.Invoke(view, new object?[] { firstRow, 3 });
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

        // Real axes can fire several ordered actions on the same remaining second
        // (UB -> SET/AUTO change -> next UB). Equal seconds are valid and the row order
        // is the execution order; sorting must keep same-second rows in place.
        add.Invoke(view, new object?[] { new PcrAxisStep
        {
            RemainingSeconds = 70, UnitId = units[3], Action = PcrAxisRunner.UbAction
        } });
        var sameSecond = (PcrAxisDocument)capture.Invoke(view, null)!;
        Check(sameSecond.Axis.Count == 3 && sameSecond.Axis[1].RemainingSeconds == 70
            && sameSecond.Axis[2].RemainingSeconds == 70, "capture_allows_same_second_rows");
        Check(sameSecond.Axis[1].UnitId == PcrAxisRunner.BossUnitId && sameSecond.Axis[2].UnitId == units[3],
            "same_second_rows_keep_execution_order");
        PcrAxisRunner.Validate(sameSecond, catalog);
        var sortSteps = viewType.GetMethod("SortSteps", BindingFlags.Instance | BindingFlags.NonPublic)!;
        sortSteps.Invoke(view, null);
        var sorted = (PcrAxisDocument)capture.Invoke(view, null)!;
        Check(sorted.Axis.Count == 3 && sorted.Axis[0].RemainingSeconds == 80
            && sorted.Axis[1].UnitId == PcrAxisRunner.BossUnitId && sorted.Axis[2].UnitId == units[3],
            "sort_is_stable_for_same_second_rows");
        persist.Invoke(view, new object?[] { false });

        // Render the page from the saved draft (two rows share the 70s second) for a
        // manual layout review; opening a fresh view also proves the round-trip.
        var theme = Application.Current!.Styles.OfType<SukiUI.SukiTheme>().FirstOrDefault();
        if (theme != null) theme.ThemeColor = SukiUI.Enums.SukiColor.Blue;
        var page = (UserControl)constructor.Invoke(new object?[] { repository, statePath, configDirectory });
        page.Background = Avalonia.Media.Brushes.White;
        var host = new Window
        {
            Content = page, Width = 1180, Height = 1500,
            ShowInTaskbar = false, ShowActivated = false, Opacity = 0
        };
        host.Show();
        try
        {
            Dispatcher.UIThread.RunJobs();
            page.Measure(new Size(1180, 1500));
            page.Arrange(new Rect(0, 0, 1180, 1500));
            page.UpdateLayout();
            Dispatcher.UIThread.RunJobs();
            using var bitmap = new RenderTargetBitmap(new PixelSize(1180, 1500), new Vector(96, 96));
            bitmap.Render(page);
            bitmap.Save(Path.Combine(root, "axis-view.png"));
        }
        finally { host.Close(); }
        Check(File.Exists(Path.Combine(root, "axis-view.png")), "table_page_renders_to_image");

        // 剩余秒数：固定两字符框、无加减箭头；输入超出 0～89 立即压回边界，非法文本回退。
        var secondsBox = (TextBox)firstRowType.GetProperty("Seconds")!.GetValue(firstRow)!;
        Check(secondsBox.Width == 72 && secondsBox.Height == 32
            && secondsBox.TextAlignment == Avalonia.Media.TextAlignment.Center,
            "seconds_fixed_width_two_digit_box");
        secondsBox.Text = "130";
        Dispatcher.UIThread.RunJobs();
        Check(secondsBox.Text == "89", "seconds_typing_beyond_max_clamps_to_89");
        secondsBox.Text = "abc";
        normalizeSeconds.Invoke(view, new object?[] { firstRow });
        Check(secondsBox.Text == "89", "seconds_invalid_text_falls_back_to_valid_value");

        Check(PcrAlphaOwner.ControllerCreations == 0 && PcrAlphaOwner.AgentCreations == 0
            && PcrAlphaOwner.Grants == 0 && PcrAlphaOwner.SessionCreations == 0,
            "view_creates_no_controller_agent_grant_or_session");
        Console.WriteLine($"Axis view checks passed: {count}; fixture={root}; controller/agent/grant/session starts=0");
    }
}
