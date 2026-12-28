using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using MFAAvalonia.Pcr;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

// Offline checks for the fourth fixed profile's saved data and execution request.
// The request is data only: nothing here creates a device, session or Agent.
internal static class AxisRunnerChecks
{
    internal static void Run(string sourceRoot, string directory)
    {
        var count = 0;
        void Check(bool value, string name)
        {
            if (!value) throw new InvalidOperationException("axis_runner_" + name);
            count++;
        }
        void Reject(Action action, string name)
        {
            try { action(); }
            catch (InvalidDataException) { count++; return; }
            throw new InvalidOperationException("axis_runner_expected_invalid_data_" + name);
        }
        void RejectStart(Action action, string name, string code)
        {
            try { action(); }
            catch (InvalidOperationException ex) when (ex.Message.Contains(code, StringComparison.Ordinal)) { count++; return; }
            throw new InvalidOperationException("axis_runner_expected_start_rejection_" + name);
        }
        void RejectIo(Action action, string name)
        {
            try { action(); }
            catch (Exception ex) when (ex.GetBaseException() is IOException) { count++; return; }
            throw new InvalidOperationException("axis_runner_expected_io_rejection_" + name);
        }

        var root = Path.Combine(Path.GetFullPath(directory), "axis-runner", Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        var repository = Path.GetFullPath(sourceRoot);

        // The checkout roster is the only unit source; roster 1001 keeps the battle id 100101.
        var catalog = PcrAxisCatalog.Load(repository);
        Check(catalog.Units.Count >= 300, "catalog_has_roster");
        Check(catalog.Units.Count(unit => unit.IconPath is { Length: > 0 } && File.Exists(unit.IconPath)) >= 300,
            "catalog_has_packed_character_icons");
        Check(catalog.Units.All(unit => unit.ToString() == unit.DisplayName), "unit_labels_hide_battle_ids");
        // Normal-attack distances come from the locally downloaded CN master database;
        // the checkout may not have it (data/ is downloaded at runtime).
        var factsDirectory = Path.Combine(repository, "data", "labyrinth", "master-cn");
        var sharedFactsDirectory = Path.Combine(repository, "data", "master-cn");
        if (Directory.Exists(factsDirectory) || Directory.Exists(sharedFactsDirectory))
        {
            Check(catalog.HasUnitFacts, "catalog_loads_local_unit_facts");
            Check(catalog.Find(100101)?.SearchAreaWidth == 200, "catalog_distance_100101");
            Check(catalog.Find(100201)?.SearchAreaWidth == 800, "catalog_distance_100201");
            Check(catalog.Find(100101)?.Playable == true, "catalog_marks_playable_unit");
            Check(catalog.Find(191301)?.Playable == false, "catalog_excludes_npc_unit");
            Check(catalog.Find(403101)?.Playable == false, "catalog_excludes_enemy_unit");
        }
        else
        {
            Check(!catalog.HasUnitFacts && catalog.Units.All(unit => unit.SearchAreaWidth == 0),
                "catalog_without_master_database_has_no_distances");
        }
        Check(catalog.HasAttributes && catalog.Find(100101)?.Attribute == 1, "catalog_loads_unit_attributes");
        Check(catalog.Find(100201)?.Attribute == 4, "catalog_attribute_values");
        var first = catalog.Find(100101);
        Check(first != null, "catalog_finds_100101");
        Check(first!.DisplayName.Contains("日和", StringComparison.Ordinal), "catalog_display_name_contains_日和");
        Check(catalog.Find(1001 * 100 + 1)?.UnitId == 100101 && catalog.NameOf(100101) == first!.DisplayName,
            "catalog_maps_roster_id_to_battle_unit_id");
        Check(catalog.Resolve("100101") == 100101, "resolve_unit_id");
        Check(catalog.Resolve(first!.DisplayName) == 100101, "resolve_display_name");
        Check(catalog.Resolve(first!.Name) == 100101, "resolve_roster_name");
        Reject(() => catalog.Resolve("涅比亚"), "ambiguous_display_name");
        Reject(() => catalog.Resolve("不存在的角色xyz"), "unknown_display_name");
        Reject(() => catalog.Resolve("  "), "empty_text");

        var team = catalog.Units.Take(5).Select(unit => unit.UnitId).ToArray();
        var outside = catalog.Units[5].UnitId;
        static string Key(int unitId) => unitId.ToString(CultureInfo.InvariantCulture);
        static PcrAxisStep Step(int seconds, int unitId, string action = PcrAxisRunner.UbAction) => new()
        {
            RemainingSeconds = seconds,
            UnitId = unitId,
            Action = action
        };
        static PcrAxisStep DelayStep(int seconds, long delayMs) => new()
        {
            RemainingSeconds = seconds,
            UnitId = PcrAxisRunner.DelayUnitId,
            DelayMs = delayMs,
            Action = PcrAxisRunner.UbAction
        };
        PcrAxisDocument Valid() => new()
        {
            Units = team.ToList(),
            Stars = Enumerable.Repeat(5, 5).ToList(),
            BattleSpeed = 2,
            Auto = true,
            SetByUnit = team.ToDictionary(id => Key(id), _ => false, StringComparer.Ordinal),
            Axis = new List<PcrAxisStep> { Step(80, team[0]) }
        };

        PcrAxisRunner.Validate(Valid(), catalog);
        count++;
        void Invalid(Action<PcrAxisDocument> change, string name)
        {
            var document = Valid();
            change(document);
            Reject(() => PcrAxisRunner.Validate(document, catalog), name);
        }
        Invalid(document => document.Units = document.Units.Take(4).ToList(), "four_units");
        Invalid(document => document.Units[1] = document.Units[0], "duplicate_unit");
        Invalid(document => document.Units[0] = int.MaxValue, "unknown_unit");
        Invalid(document => document.Stars[0] = 7, "seven_stars");
        Invalid(document => document.Stars[0] = 0, "zero_star");
        Invalid(document => document.BattleSpeed = 3, "speed_three");
        Invalid(document => document.SetByUnit.Remove(Key(document.Units[0])), "missing_set_key");
        Invalid(document => document.Axis = new List<PcrAxisStep> { Step(90, team[0]) }, "axis_seconds_ninety");
        // Real axes may run several ordered actions on the same second; equal seconds
        // are allowed while the row order is preserved, but time must not go backwards.
        var sameSecond = Valid();
        sameSecond.Axis = new List<PcrAxisStep> { Step(80, team[0]), Step(80, team[1]), Step(70, team[2]) };
        PcrAxisRunner.Validate(sameSecond, catalog);
        Check(sameSecond.Axis.Select(step => step.RemainingSeconds).SequenceEqual(new[] { 80, 80, 70 }),
            "same_second_axis_rows_keep_order");
        // 跳秒 steps use the reserved unit_id 0 with a delay of at least 200 ms and
        // no upper limit; character steps still need a team id and no delay.
        var delayStep = Valid();
        delayStep.Axis = new List<PcrAxisStep> { DelayStep(80, 200), Step(70, team[0]) };
        PcrAxisRunner.Validate(delayStep, catalog);
        Check(delayStep.Axis[0].UnitId == PcrAxisRunner.DelayUnitId && PcrAxisRunner.DelayUnitId == 0
            && delayStep.Axis[0].DelayMs == 200, "delay_axis_step_allowed");
        foreach (var delayMs in new long[] { 1000, 1001, 5000, long.MaxValue })
        {
            var largeDelayStep = Valid();
            largeDelayStep.Axis = new List<PcrAxisStep> { DelayStep(80, delayMs) };
            PcrAxisRunner.Validate(largeDelayStep, catalog);
            Check(largeDelayStep.Axis[0].DelayMs == delayMs, "delay_above_old_cap_allowed_" + delayMs);
        }
        Invalid(document => document.Axis = new List<PcrAxisStep> { DelayStep(80, 199) }, "delay_below_min");
        Invalid(document => document.Axis = new List<PcrAxisStep> { DelayStep(80, 0) }, "delay_zero");
        Invalid(document => document.Axis = new List<PcrAxisStep>
        {
            new() { RemainingSeconds = 80, UnitId = team[0], DelayMs = 200 }
        }, "delay_on_character_step");
        Invalid(document => document.Axis = new List<PcrAxisStep>
        {
            new() { RemainingSeconds = 80, UnitId = PcrAxisRunner.DelayUnitId }
        }, "delay_step_without_delay");
        Invalid(document => document.Axis = new List<PcrAxisStep> { Step(80, -1) }, "negative_axis_unit");
        Invalid(document => document.Axis = new List<PcrAxisStep> { Step(80, team[0]), Step(85, team[1]) },
            "non_decreasing_axis_seconds");
        Invalid(document => document.Axis = new List<PcrAxisStep> { Step(80, team[0], "set") }, "axis_action_set");
        Invalid(document => document.Axis = new List<PcrAxisStep> { Step(80, outside) }, "axis_step_unit_not_in_team");
        Invalid(document => document.Axis = new List<PcrAxisStep>
        {
            new PcrAxisStep
            {
                RemainingSeconds = 80,
                UnitId = team[0],
                SetByUnit = new Dictionary<string, bool>(StringComparer.Ordinal) { [Key(outside)] = true }
            }
        }, "axis_step_set_key_not_in_team");
        Invalid(document => document.Axis = Enumerable.Range(0, 91).Select(_ => Step(80, team[0])).ToList(),
            "too_many_axis_steps");
        Invalid(document => document.Axis = new List<PcrAxisStep> { null! }, "null_axis_step");

        // Shape (unknown fields, duplicate properties, bad confirmation) must reject before
        // anything is trusted; a saved valid file reads back with its file hash as stamp.
        JObject Json() => JObject.FromObject(Valid());
        void RejectRead(string name, Action<JObject> change, string label)
        {
            var value = Json();
            change(value);
            var path = Path.Combine(root, name);
            File.WriteAllText(path, value.ToString(Formatting.None), new UTF8Encoding(false));
            Reject(() => PcrAxisRunner.Read(path, out _), label);
        }
        RejectRead("unknown-top.json", value => value["extra"] = true, "unknown_top_level_field");
        RejectRead("unknown-step.json", value => value["axis"]![0]!["extra"] = true, "unknown_step_field");
        RejectRead("confirmed-short.json", value => value["confirmed_for"] = "deadbeef", "short_confirmation");
        RejectRead("confirmed-chars.json", value => value["confirmed_for"] = new string('x', 64), "non_hex_confirmation");
        RejectRead("units-string.json", value => value["units"]![0] = "100101", "string_unit_id");
        var duplicate = Path.Combine(root, "duplicate-property.json");
        File.WriteAllText(duplicate, "{\"version\":2,\"version\":2}", new UTF8Encoding(false));
        Reject(() => PcrAxisRunner.Read(duplicate, out _), "duplicate_json_property");
        var validPath = Path.Combine(root, "valid.json");
        File.WriteAllText(validPath, Json().ToString(Formatting.Indented), new UTF8Encoding(false));
        var validBytes = File.ReadAllBytes(validPath);
        var read = PcrAxisRunner.Read(validPath, out var readStamp);
        Check(readStamp == PcrClanGuide.Hash(validBytes) && readStamp!.Length == 64, "read_stamp_is_file_hash");
        Check(read.Units.SequenceEqual(team) && read.Stars.SequenceEqual(Enumerable.Repeat(5, 5))
            && read.BattleSpeed == 2 && read.Auto, "read_round_trips_team");
        Check(read.Axis.Count == 1 && read.Axis[0].RemainingSeconds == 80 && read.Axis[0].UnitId == team[0]
            && read.Axis[0].Action == PcrAxisRunner.UbAction && read.Axis[0].DelayMs == null,
            "read_round_trips_axis");
        Check(read.ConfirmedFor == null, "read_absent_confirmation_is_null");
        var delayJson = Json();
        var delayRow = (JObject)delayJson["axis"]![0]!;
        delayRow["unit_id"] = PcrAxisRunner.DelayUnitId;
        delayRow["delay_ms"] = 5000;
        var delayPath = Path.Combine(root, "delay.json");
        File.WriteAllText(delayPath, delayJson.ToString(Formatting.Indented), new UTF8Encoding(false));
        var delayRead = PcrAxisRunner.Read(delayPath, out _);
        PcrAxisRunner.Validate(delayRead, catalog);
        Check(delayRead.Axis[0].UnitId == PcrAxisRunner.DelayUnitId && delayRead.Axis[0].DelayMs == 5000,
            "read_round_trips_large_delay_step");
        RejectRead("delay-on-character.json", value => value["axis"]![0]!["delay_ms"] = 200,
            "delay_on_character_step_read");
        RejectRead("delay-missing.json", value =>
        {
            value["axis"]![0]!["unit_id"] = PcrAxisRunner.DelayUnitId;
            value["axis"]![0]!["delay_ms"] = JValue.CreateNull();
        }, "delay_missing_on_delay_step_read");
        RejectRead("delay-range.json", value =>
        {
            value["axis"]![0]!["unit_id"] = PcrAxisRunner.DelayUnitId;
            value["axis"]![0]!["delay_ms"] = 199;
        }, "delay_out_of_range_read");
        RejectRead("delay-key-on-v1.json", value =>
        {
            value["version"] = 1;
            value["axis"]![0]!["delay_ms"] = 200;
        }, "v1_rejects_delay_field");
        RejectRead("version-four.json", value => value["version"] = 4, "unsupported_version");
        // A development v3 document carried a per-axis capture_backend. Reading now
        // downgrades it to v2 and drops the stale confirmation, so the axis must be
        // re-confirmed before it can start again.
        var captureJson = Json();
        captureJson["version"] = 3;
        captureJson["capture_backend"] = PcrAxisRunner.RawGzipBackend;
        captureJson["confirmed_for"] = new string('a', 64);
        var capturePath = Path.Combine(root, "legacy-v3.json");
        File.WriteAllText(capturePath, captureJson.ToString(Formatting.Indented), new UTF8Encoding(false));
        var downgraded = PcrAxisRunner.Read(capturePath, out _);
        Check(downgraded.Version == PcrAxisDocument.CurrentVersion && downgraded.ConfirmedFor == null,
            "v3_document_downgrades_to_v2");
        // v1 documents (BOSS time points with a fixed delay) migrate on read; the old
        // confirmation can no longer match, so the migrated axis must be re-confirmed.
        var legacyJson = Json();
        legacyJson["version"] = 1;
        ((JObject)legacyJson["axis"]![0]!).Remove("delay_ms");
        var legacyPath = Path.Combine(root, "legacy-v1.json");
        File.WriteAllText(legacyPath, legacyJson.ToString(Formatting.Indented), new UTF8Encoding(false));
        var migrated = PcrAxisRunner.Read(legacyPath, out _);
        Check(migrated.Version == PcrAxisDocument.CurrentVersion && migrated.Axis[0].DelayMs == null
            && migrated.Axis[0].UnitId == team[0], "v1_character_step_migrates_to_v2");
        legacyJson["axis"]![0]!["unit_id"] = PcrAxisRunner.DelayUnitId;
        File.WriteAllText(legacyPath, legacyJson.ToString(Formatting.Indented), new UTF8Encoding(false));
        var migratedDelay = PcrAxisRunner.Read(legacyPath, out _);
        PcrAxisRunner.Validate(migratedDelay, catalog);
        Check(migratedDelay.Version == PcrAxisDocument.CurrentVersion
            && migratedDelay.Axis[0].UnitId == PcrAxisRunner.DelayUnitId
            && migratedDelay.Axis[0].DelayMs == PcrAxisRunner.LegacyDelayMs
            && migratedDelay.ConfirmedFor == null, "v1_boss_row_migrates_to_delay_step");
        var document = Valid();
        var fingerprint = PcrAxisRunner.Fingerprint(document);
        Check(fingerprint.Length == 64 && PcrAxisRunner.Fingerprint(document) == fingerprint, "fingerprint_is_stable");
        var extended = Valid();
        extended.Axis.Add(Step(70, extended.Units[1]));
        Check(PcrAxisRunner.Fingerprint(extended) != fingerprint, "fingerprint_changes_with_axis");
        var confirmedPath = Path.Combine(root, "confirmed.json");
        var savedHash = PcrAxisRunner.Save(document, confirmedPath, null, true, catalog);
        Check(document.ConfirmedFor == fingerprint, "confirmed_save_stamps_fingerprint");
        Check(savedHash.Length == 64 && PcrClanGuide.Stamp(confirmedPath) == savedHash, "confirmed_save_returns_file_hash");
        var saved = PcrAxisRunner.Read(confirmedPath, out var savedStamp);
        Check(savedStamp == savedHash && saved.ConfirmedFor == fingerprint, "confirmed_read_round_trips_stamp");
        Check(PcrAxisRunner.Fingerprint(saved) == saved.ConfirmedFor, "confirmed_read_recomputes_same_fingerprint");
        Check(saved.Units.SequenceEqual(team) && saved.Axis.Count == 1 && saved.Axis[0].RemainingSeconds == 80,
            "confirmed_read_round_trips_document");
        var draftPath = Path.Combine(root, "draft.json");
        var draft = Valid();
        var draftHash = PcrAxisRunner.Save(draft, draftPath, null, false, catalog);
        Check(draft.ConfirmedFor == null && draftHash.Length == 64 && File.Exists(draftPath),
            "draft_save_leaves_confirmation_null");
        Check(PcrAxisRunner.Read(draftPath, out _).ConfirmedFor == null, "draft_read_has_no_confirmation");
        var stalePath = Path.Combine(root, "stale.json");
        var stale = Valid();
        PcrAxisRunner.Save(stale, stalePath, null, true, catalog);
        var staleBytes = File.ReadAllBytes(stalePath);
        RejectIo(() => PcrAxisRunner.Save(stale, stalePath, new string('0', 64), true, catalog),
            "stale_expected_hash_rejected");
        Check(File.ReadAllBytes(stalePath).SequenceEqual(staleBytes), "stale_expected_hash_keeps_old_bytes");
        var readbackSave = typeof(PcrAxisRunner).GetMethod("Save", BindingFlags.NonPublic | BindingFlags.Static, null,
            new[] { typeof(PcrAxisDocument), typeof(string), typeof(string), typeof(bool), typeof(PcrAxisCatalog),
                typeof(Func<string, string>) }, null);
        Check(readbackSave != null, "internal_save_overload_available");
        Func<string, string?> wrongReadback = _ => new string('d', 64);
        var readbackPath = Path.Combine(root, "readback.json");
        RejectIo(() => readbackSave!.Invoke(null, new object?[] { Valid(), readbackPath, null, true, catalog, wrongReadback }),
            "post_write_readback_rejected");

        var requestDocument = PcrAxisRunner.Read(confirmedPath, out _);
        var request = PcrAxisRunner.CreateRequest(requestDocument, catalog);
        Check(request["version"]?.Type == JTokenType.Integer && (int)request["version"]! == 1, "request_version_is_one");
        Check((string?)request["kind"] == "axis_runner", "request_kind");
        var requestUnits = request["units"] as JArray;
        Check(requestUnits is { Count: 5 }, "request_lists_five_units");
        Check(requestUnits!.All(row => row["unit_id"]?.Type == JTokenType.Integer && (int)row["unit_id"]! > 0
            && !string.IsNullOrWhiteSpace((string?)row["name"])), "request_unit_rows_have_id_and_name");
        Check((int)requestUnits[0]!["unit_id"]! == team[0] && (string?)requestUnits[0]!["name"] == catalog.NameOf(team[0]),
            "request_names_match_catalog");
        var requestStars = request["stars"] as JArray;
        Check(requestStars is { Count: 5 } && requestStars.All(star => (int)star! == 5), "request_lists_five_stars");
        Check(request["battle_speed"]?.Type == JTokenType.Integer && (int)request["battle_speed"]! == 2,
            "request_has_battle_speed");
        var requestAxis = request["axis"] as JArray;
        Check(requestAxis is { Count: 1 }, "request_lists_axis");
        var axisRow = requestAxis![0]!;
        Check((int)axisRow["remaining_seconds"]! == 80 && (int)axisRow["unit_id"]! == team[0]
            && (string?)axisRow["action"] == PcrAxisRunner.UbAction, "request_axis_row_uses_ub");
        Check((string?)axisRow["name"] == catalog.NameOf(team[0]), "request_axis_row_names_character");
        Check(axisRow["delay_ms"]?.Type == JTokenType.Null, "request_character_row_delay_is_null");
        var delayRequestDocument = Valid();
        delayRequestDocument.Axis.Add(DelayStep(70, 5000));
        var delayConfirmedPath = Path.Combine(root, "confirmed-delay.json");
        PcrAxisRunner.Save(delayRequestDocument, delayConfirmedPath, null, true, catalog);
        var delayRequest = PcrAxisRunner.CreateRequest(PcrAxisRunner.Read(delayConfirmedPath, out _), catalog);
        var delayRequestRow = delayRequest["axis"]![1]!;
        Check((int)delayRequestRow["unit_id"]! == PcrAxisRunner.DelayUnitId
            && (long)delayRequestRow["delay_ms"]! == 5000
            && (string?)delayRequestRow["name"] == PcrAxisRunner.DelayName,
            "request_axis_row_keeps_large_delay");
        Check((string?)request["confirmed_for"] == requestDocument.ConfirmedFor, "request_carries_confirmation");
        Check(PcrAxisRunner.Adapter == "axis_runner_v1"
            && (string?)request["adapter"] == PcrAxisRunner.Adapter, "request_adapter");
        Check(request["execution_available"]?.Type == JTokenType.Boolean && (bool)request["execution_available"]!,
            "request_execution_available");
        Check(request["battle_seconds"]?.Type == JTokenType.Integer && (int)request["battle_seconds"]! == 90
            && PcrAxisRunner.BattleSecondsStandard == 90 && PcrAxisRunner.MinBattleSeconds == 6
            && PcrAxisRunner.MaxBattleSeconds == 90, "request_defaults_to_standard_battle_seconds");
        Check(!JObject.FromObject(requestDocument).ContainsKey("battle_seconds")
            && PcrAxisRunner.Fingerprint(requestDocument) == requestDocument.ConfirmedFor,
            "battle_seconds_is_request_only_and_never_in_the_document_or_fingerprint");
        Check(PcrAxisRunner.Kind == "axis_runner" && !request.ContainsKey("blocked_reason"),
            "request_has_no_blocked_reason");
        // The ending is a page-level request field with default "full". Its three
        // values, dropdown order and labels are the contract the Python side reads.
        Check(PcrAxisRunner.EndModePause01 == "pause_01" && PcrAxisRunner.EndModeResult == "result"
            && PcrAxisRunner.EndModeFull == "full", "end_mode_values");
        Check(PcrAxisRunner.EndModes.SequenceEqual(new[]
                { PcrAxisRunner.EndModePause01, PcrAxisRunner.EndModeResult, PcrAxisRunner.EndModeFull }),
            "end_mode_dropdown_order");
        Check(PcrAxisRunner.EndModeLabel(PcrAxisRunner.EndModePause01) == "01暂停"
            && PcrAxisRunner.EndModeLabel(PcrAxisRunner.EndModeResult) == "结算页"
            && PcrAxisRunner.EndModeLabel(PcrAxisRunner.EndModeFull) == "全流程", "end_mode_labels");
        Check(PcrAxisRunner.EndModeDescription(PcrAxisRunner.EndModePause01)
                .Contains("01 秒", StringComparison.Ordinal)
            && PcrAxisRunner.EndModeDescription(PcrAxisRunner.EndModePause01)
                .Contains("伤害合计", StringComparison.Ordinal)
            && PcrAxisRunner.EndModeDescription(PcrAxisRunner.EndModeResult)
                .Contains("结算页", StringComparison.Ordinal)
            && PcrAxisRunner.EndModeDescription(PcrAxisRunner.EndModeFull)
                .Contains("训练场列表", StringComparison.Ordinal),
            "end_mode_descriptions_match_the_selection");
        Reject(() => PcrAxisRunner.EndModeLabel("pause"), "end_mode_label_rejects_unknown");
        Reject(() => PcrAxisRunner.EndModeDescription("pause"), "end_mode_description_rejects_unknown");
        Reject(() => PcrAxisRunner.RequireEndMode("bogus"), "end_mode_require_rejects_unknown");
        Reject(() => PcrAxisRunner.RequireEndMode(null), "end_mode_require_rejects_null");
        Check((string?)request["end_mode"] == PcrAxisRunner.EndModeFull, "request_defaults_to_full_end_mode");
        foreach (var mode in PcrAxisRunner.EndModes)
        {
            var modeRequest = PcrAxisRunner.CreateRequest(requestDocument, catalog, mode);
            Check((string?)modeRequest["end_mode"] == mode, "request_carries_end_mode_" + mode);
            Check(!JObject.FromObject(requestDocument).ContainsKey("end_mode"),
                "document_never_carries_end_mode_" + mode);
        }
        Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, "pause"),
            "request_rejects_unknown_end_mode");
        RejectStart(() => PcrAxisRunner.CreateRequest(Valid(), catalog), "unconfirmed_request_rejected",
            PcrAxisRunner.ConfigRequired);

        // The starting page/scene are page-level request fields. The scene has no
        // automatic/default selection: the player must choose a concrete scene and
        // the legacy "auto" value is no longer accepted.
        Check(PcrAxisRunner.StartPageBossDetail == "boss_detail"
            && PcrAxisRunner.StartPageFormation == "formation", "start_page_values");
        Check(PcrAxisRunner.StartPages.SequenceEqual(new[]
                { PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartPageBossDetail }),
            "start_page_dropdown_order");
        Check(PcrAxisRunner.DefaultStartPage == PcrAxisRunner.StartPageBossDetail
            && PcrAxisRunner.IsStartPage(PcrAxisRunner.StartPageBossDetail)
            && PcrAxisRunner.IsStartPage(PcrAxisRunner.StartPageFormation)
            && !PcrAxisRunner.IsStartPage("detail"), "start_page_default_and_values");
        Check(PcrAxisRunner.StartSceneUnset == "" && PcrAxisRunner.LegacyStartSceneAuto == "auto"
            && PcrAxisRunner.StartSceneTraining == "training"
            && PcrAxisRunner.StartSceneClanSimulation == "clan_simulation"
            && PcrAxisRunner.StartSceneClanFormal == "clan_formal"
            && PcrAxisRunner.StartSceneTrainingGround == "training_ground", "start_scene_values");
        Check(PcrAxisRunner.StartScenes.SequenceEqual(new[]
            {
                PcrAxisRunner.StartSceneTraining, PcrAxisRunner.StartSceneClanSimulation,
                PcrAxisRunner.StartSceneClanFormal, PcrAxisRunner.StartSceneTrainingGround
            }), "start_scene_dropdown_order");
        Check(PcrAxisRunner.DefaultStartScene == PcrAxisRunner.StartSceneUnset
            && PcrAxisRunner.StartScenes.All(PcrAxisRunner.IsStartScene)
            && !PcrAxisRunner.IsStartScene(PcrAxisRunner.DefaultStartScene)
            && !PcrAxisRunner.IsStartScene(PcrAxisRunner.LegacyStartSceneAuto)
            && !PcrAxisRunner.IsStartScene("clan"), "start_scene_default_and_values");
        Check(PcrAxisRunner.StartPageLabel(PcrAxisRunner.StartPageFormation) == "队伍编组页面"
            && PcrAxisRunner.StartPageLabel(PcrAxisRunner.StartPageBossDetail) == "魔物详情页面",
            "start_page_labels");
        Check(PcrAxisRunner.StartSceneLabel(PcrAxisRunner.StartSceneTraining) == "训练模式"
            && PcrAxisRunner.StartSceneLabel(PcrAxisRunner.StartSceneClanSimulation) == "公会战模拟战"
            && PcrAxisRunner.StartSceneLabel(PcrAxisRunner.StartSceneClanFormal) == "公会战正式战"
            && PcrAxisRunner.StartSceneLabel(PcrAxisRunner.StartSceneTrainingGround) == "大家的训练场",
            "start_scene_labels");
        Check(PcrAxisRunner.StartDescription(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneTraining)
                .Contains("队伍编组", StringComparison.Ordinal)
            && PcrAxisRunner.StartDescription(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneTrainingGround)
                .Contains("魔物详情", StringComparison.Ordinal)
            && PcrAxisRunner.StartDescription(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneTrainingGround)
                .Contains("大家的训练场", StringComparison.Ordinal),
            "start_description_explains_page_and_scene");
        foreach (var page in PcrAxisRunner.StartPages)
        {
            var formalHint = PcrAxisRunner.StartDescription(page, PcrAxisRunner.StartSceneClanFormal);
            var simulationHint = PcrAxisRunner.StartDescription(page, PcrAxisRunner.StartSceneClanSimulation);
            Check(formalHint.Contains("程序自动点“战斗开始”")
                && formalHint.Contains("自动确认消耗挑战次数")
                && formalHint.Contains("返时刀填游戏内“使用延长时间”的总时长并从编队页开始")
                && formalHint.Contains("并确认返还时间")
                && !formalHint.Contains("手动点“战斗开始”")
                && !formalHint.Contains("返还确认由你手动点“战斗”")
                && !formalHint.Contains("必须填写") && !formalHint.Contains("每次正式战开始前都要填写")
                && !formalHint.Contains("默认")
                && !formalHint.Contains("留空") && !formalHint.Contains("程序内按")
                && !formalHint.Contains("90 秒") && !formalHint.Contains("1:30")
                && !formalHint.Contains("暂不支持补偿刀") && !formalHint.Contains("仅支持 90 秒普通刀")
                && formalHint.Length < 180
                && formalHint.Split(Environment.NewLine).Length == 2,
                "formal_auto_starts_and_explains_return_time_" + page);
            Check(simulationHint.Contains("自动点“模拟战开始”")
                && simulationHint.Contains("返时刀填游戏内“使用延长时间”的总时长并从编队页开始")
                && simulationHint.Contains("并直接进入战斗")
                && !simulationHint.Contains("并确认返还时间")
                && !simulationHint.Contains("返还确认由你手动点“战斗”")
                && !simulationHint.Contains("普通刀") && !simulationHint.Contains("必须填写")
                && !simulationHint.Contains("默认")
                && !simulationHint.Contains("留空") && !simulationHint.Contains("程序内按")
                && !simulationHint.Contains("90 秒") && !simulationHint.Contains("1:30")
                && simulationHint.Length < 180
                && simulationHint.Split(Environment.NewLine).Length == 2,
                "simulation_explains_return_time_flow_" + page);
            Check(new[] { formalHint, simulationHint }.All(hint => hint.Contains("支援")
                && hint.Contains("自动确认一次") && hint.Contains("可能消耗玛那")), "one_support_warning_" + page);
            foreach (var scene in new[] { PcrAxisRunner.StartSceneTraining, PcrAxisRunner.StartSceneTrainingGround })
            {
                var trainingHint = PcrAxisRunner.StartDescription(page, scene);
                Check(trainingHint.Contains(PcrAxisRunner.StartSceneLabel(scene))
                    && !trainingHint.Contains("返时栏")
                    && (page == PcrAxisRunner.StartPageFormation
                        ? trainingHint.Contains("手动点“战斗开始”") && !trainingHint.Contains("自动开战")
                        : trainingHint.Contains("识别到训练专属标记后自动开战") && trainingHint.Contains("手动开战")),
                    "training_requires_positive_detail_or_manual_start_" + page + "_" + scene);
            }
        }
        Check(PcrAxisRunner.StartDescription(PcrAxisRunner.StartPageBossDetail,
                PcrAxisRunner.DefaultStartScene).Contains("必须手动选择", StringComparison.Ordinal)
            && PcrAxisRunner.StartDescription(PcrAxisRunner.StartPageFormation,
                PcrAxisRunner.LegacyStartSceneAuto).Contains("必须手动选择", StringComparison.Ordinal),
            "start_description_prompts_for_a_manual_scene");
        Reject(() => PcrAxisRunner.StartPageLabel("detail"), "start_page_label_rejects_unknown");
        Reject(() => PcrAxisRunner.StartSceneLabel("training_mode"), "start_scene_label_rejects_unknown");
        Reject(() => PcrAxisRunner.StartDescription("detail", PcrAxisRunner.StartSceneTraining),
            "start_description_rejects_unknown_page");
        Reject(() => PcrAxisRunner.StartDescription(PcrAxisRunner.StartPageBossDetail, "clan"),
            "start_description_rejects_unknown_scene");
        Reject(() => PcrAxisRunner.RequireStartPage("detail"), "start_page_require_rejects_unknown");
        Reject(() => PcrAxisRunner.RequireStartPage(null), "start_page_require_rejects_null");
        Reject(() => PcrAxisRunner.RequireStartScene("clan"), "start_scene_require_rejects_unknown");
        Reject(() => PcrAxisRunner.RequireStartScene(PcrAxisRunner.LegacyStartSceneAuto),
            "start_scene_require_rejects_legacy_auto");
        Reject(() => PcrAxisRunner.RequireStartScene(PcrAxisRunner.StartSceneUnset),
            "start_scene_require_rejects_unselected");
        Reject(() => PcrAxisRunner.RequireStartScene(null), "start_scene_require_rejects_null");
        Check((string?)request["start_page"] == PcrAxisRunner.DefaultStartPage
            && (string?)request["start_scene"] == PcrAxisRunner.StartSceneTraining,
            "request_default_carries_an_explicit_training_scene");
        foreach (var page in PcrAxisRunner.StartPages)
        {
            foreach (var scene in PcrAxisRunner.StartScenes)
            {
                var startRequest = PcrAxisRunner.CreateRequest(requestDocument, catalog,
                    PcrAxisRunner.EndModeFull, page, scene);
                Check((string?)startRequest["start_page"] == page
                    && (string?)startRequest["start_scene"] == scene,
                    "request_carries_start_settings_" + page + "_" + scene);
                Check(!JObject.FromObject(requestDocument).ContainsKey("start_page")
                    && !JObject.FromObject(requestDocument).ContainsKey("start_scene"),
                    "document_never_carries_start_settings_" + page + "_" + scene);
            }
        }
        Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull, "detail"),
            "request_rejects_unknown_start_page");
        Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.DefaultStartPage, "clan"), "request_rejects_unknown_start_scene");
        Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.DefaultStartPage, PcrAxisRunner.LegacyStartSceneAuto),
            "request_rejects_legacy_auto_scene");
        Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.DefaultStartPage, PcrAxisRunner.DefaultStartScene),
            "request_rejects_unselected_scene");

        // RequireRequest/CreateStartRequest resolve the repository like the production
        // Owner. The test host has no repository binding file, so point that one field
        // at the checkout for these assertions and restore it afterwards.
        var repositoryField = typeof(PcrAlphaOwner).GetField("repository",
            BindingFlags.Static | BindingFlags.NonPublic);
        Check(repositoryField != null, "owner_repository_field_available");
        var previousRepository = (string?)repositoryField!.GetValue(null) ?? "";
        void WithCheckoutRepository(Action action)
        {
            try { repositoryField.SetValue(null, repository); action(); }
            finally { repositoryField.SetValue(null, previousRepository); }
        }

        // The Agent receives this same canonical request through the pipeline parameter;
        // only the request this contract would rebuild is accepted back.
        WithCheckoutRepository(() =>
        {
            var roundTrip = PcrAxisRunner.RequireRequest((JObject)request.DeepClone());
            Check(JToken.DeepEquals(roundTrip, request), "request_round_trips_directly");
            var fromPipelineText = PcrAxisRunner.RequireRequest(JObject.Parse(request.ToString(Formatting.None)));
            Check(JToken.DeepEquals(fromPipelineText, request), "request_round_trips_through_pipeline_text");
            var largeDelayFromPipeline = PcrAxisRunner.RequireRequest(
                JObject.Parse(delayRequest.ToString(Formatting.None)));
            Check(JToken.DeepEquals(largeDelayFromPipeline, delayRequest),
                "large_delay_request_round_trips_through_pipeline_text");
            void RejectRequest(Action<JObject> change, string name)
            {
                var value = (JObject)request.DeepClone();
                change(value);
                Reject(() => PcrAxisRunner.RequireRequest(value), name);
            }
            RejectRequest(value => value.Remove("adapter"), "request_missing_key");
            RejectRequest(value => value["extra"] = true, "request_extra_key");
            // The old development build sent the scheme in the request; the settings
            // card owns it now, so an unknown field must stay rejected.
            RejectRequest(value => value["capture_backend"] = PcrAxisRunner.RawGzipBackend,
                "request_rejects_capture_backend");
            RejectRequest(value => value["version"] = 2, "request_wrong_version");
            RejectRequest(value => value["kind"] = "daily", "request_wrong_kind");
            RejectRequest(value => value["adapter"] = "axis_runner_v2", "request_wrong_adapter");
            RejectRequest(value => value["execution_available"] = false, "request_execution_flag_false");
            RejectRequest(value => value.Remove("end_mode"), "request_missing_end_mode");
            RejectRequest(value => value["end_mode"] = "bogus", "request_unknown_end_mode");
            RejectRequest(value => value["end_mode"] = 1, "request_non_string_end_mode");
            RejectRequest(value => value.Remove("start_page"), "request_missing_start_page");
            RejectRequest(value => value.Remove("start_scene"), "request_missing_start_scene");
            RejectRequest(value => value["start_page"] = "detail", "request_unknown_start_page");
            RejectRequest(value => value["start_scene"] = "clan", "request_unknown_start_scene");
            RejectRequest(value => value["start_scene"] = PcrAxisRunner.LegacyStartSceneAuto,
                "request_legacy_auto_scene");
            RejectRequest(value => value["start_page"] = 1, "request_non_string_start_page");
            RejectRequest(value => value["start_scene"] = true, "request_non_string_start_scene");
            // Every page/scene combination the GUI can save is canonical and survives
            // the pipeline round trip unchanged.
            foreach (var page in PcrAxisRunner.StartPages)
            {
                foreach (var scene in PcrAxisRunner.StartScenes)
                {
                    var startSettingsRequest = PcrAxisRunner.CreateRequest(requestDocument, catalog,
                        PcrAxisRunner.EndModeFull, page, scene);
                    Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)startSettingsRequest.DeepClone()),
                            startSettingsRequest),
                        "start_settings_request_round_trips_" + page + "_" + scene);
                }
            }
            // A request built with another known ending is still canonical: the Agent
            // receives the ending the GUI saved, and the rebuild keeps it.
            var resultRequest = PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeResult);
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)resultRequest.DeepClone()), resultRequest),
                "result_end_mode_request_round_trips");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(
                    JObject.Parse(resultRequest.ToString(Formatting.None))), resultRequest),
                "result_end_mode_request_round_trips_through_pipeline_text");
            RejectRequest(value => value["units"]![0]!["name"] = "tampered", "request_tampered_unit_name");
            RejectRequest(value => value["axis"]![0]!["remaining_seconds"] = 79, "request_tampered_axis_row");
            RejectRequest(value => value["axis"]![0]!["delay_ms"] = 200, "request_delay_on_character_row");
            RejectRequest(value => value["confirmed_for"] = new string('0', 64), "request_tampered_confirmation");
            var delayTampered = (JObject)delayRequest.DeepClone();
            delayTampered["axis"]![1]!["delay_ms"] = 300;
            Reject(() => PcrAxisRunner.RequireRequest(delayTampered), "request_tampered_delay");
        });

        // ---- 返时刀: page-level request field battle_seconds (T) ----
        // Accepted input: countdown 6..90 or three-digit clock 101..130 (<=60 is
        // identical in both forms); 61..90 displays as 101..130; nothing clamps.
        Check(PcrAxisRunner.DisplayBattleSeconds(6) == 6 && PcrAxisRunner.DisplayBattleSeconds(49) == 49
            && PcrAxisRunner.DisplayBattleSeconds(60) == 60 && PcrAxisRunner.DisplayBattleSeconds(61) == 101
            && PcrAxisRunner.DisplayBattleSeconds(70) == 110 && PcrAxisRunner.DisplayBattleSeconds(90) == 130,
            "battle_seconds_display_clock");
        Check(PcrAxisRunner.BattleSecondsInputText(null) == "" && PcrAxisRunner.BattleSecondsInputText(49) == "49"
            && PcrAxisRunner.BattleSecondsInputText(70) == "110" && PcrAxisRunner.BattleSecondsInputText(90) == "130",
            "battle_seconds_input_text");
        foreach (var (text, expected) in new (string, int?)[]
        {
            ("6", 6), ("49", 49), ("60", 60), ("61", 61), ("90", 90), ("101", 61), ("110", 70), ("130", 90),
            (" 70 ", 70), ("", null), ("   ", null)
        })
        {
            Check(PcrAxisRunner.TryParseBattleSecondsInput(text, out var parsed) && parsed == expected,
                "battle_seconds_parse_" + (text.Trim().Length == 0 ? "empty" : text.Trim()));
        }
        var invalidInputs = new[] { "91", "100", "131", "5", "0", "-6", "+70", "1:10", "1:1", "abc", "70a", "12.5", "999" };
        for (var index = 0; index < invalidInputs.Length; index++)
        {
            Check(!PcrAxisRunner.TryParseBattleSecondsInput(invalidInputs[index], out var parsed) && parsed == null,
                "battle_seconds_reject_" + index);
        }
        Check(PcrAxisRunner.BattleTargetSeconds(85, 70) == 65 && PcrAxisRunner.BattleTargetSeconds(20, 70) == 0
            && PcrAxisRunner.BattleTargetSeconds(0, 70) == -20 && PcrAxisRunner.BattleTargetSeconds(85, 90) == 85
            && PcrAxisRunner.BattleTargetSeconds(0, 90) == 0, "battle_targets_shift_only_in_return_mode");
        Check(PcrAxisRunner.IsBattleStepExecutable(85, 70) && !PcrAxisRunner.IsBattleStepExecutable(20, 70)
            && !PcrAxisRunner.IsBattleStepExecutable(0, 70) && PcrAxisRunner.IsBattleStepExecutable(21, 70)
            && PcrAxisRunner.IsBattleStepExecutable(0, 90) && PcrAxisRunner.IsBattleStepExecutable(85, 90),
            "battle_step_executable_requires_positive_target_in_return_mode");
        Check(PcrAxisRunner.CountExecutableBattleSteps(new[] { 85, 80, 70, 50, 30, 20, 10, 0 }, 70) == 5
            && PcrAxisRunner.CountExecutableBattleSteps(new[] { 85, 80, 70, 50, 30, 20, 10, 0 }, 90) == 8,
            "battle_executable_counts");
        Check(PcrAxisRunner.FormatBattleClock(70) == "1:10" && PcrAxisRunner.FormatBattleClock(65) == "1:05"
            && PcrAxisRunner.FormatBattleClock(49) == "0:49" && PcrAxisRunner.FormatBattleClock(6) == "0:06"
            && PcrAxisRunner.FormatBattleClock(90) == "1:30", "battle_clock_text");
        Check(PcrAxisRunner.BattlePreviewHeader(70, 12, 15) == "返时 1:10 → 整体前移 20 秒，可执行 12/15 步"
            && PcrAxisRunner.BattlePreviewHeader(70, 5, 8) == "返时 1:10 → 整体前移 20 秒，可执行 5/8 步"
            && PcrAxisRunner.BattlePreviewRow(85, 70) == "本次 1:05"
            && PcrAxisRunner.BattlePreviewRow(20, 70) == "本场不执行"
            && PcrAxisRunner.BattlePreviewRow(0, 70) == "本场不执行", "battle_preview_texts");

        // Formal and simulation support T=6..90: T=70 must start from formation,
        // while T=90 keeps the old ordinary behavior on both pages. Training scenes
        // always send 90 and reject anything else.
        Check(PcrAxisRunner.SupportsBattleSeconds(PcrAxisRunner.StartSceneClanFormal)
            && PcrAxisRunner.SupportsBattleSeconds(PcrAxisRunner.StartSceneClanSimulation)
            && !PcrAxisRunner.SupportsBattleSeconds(PcrAxisRunner.StartSceneTraining)
            && !PcrAxisRunner.SupportsBattleSeconds(PcrAxisRunner.StartSceneTrainingGround)
            && !PcrAxisRunner.SupportsBattleSeconds(PcrAxisRunner.DefaultStartScene)
            && !PcrAxisRunner.SupportsBattleSeconds(PcrAxisRunner.LegacyStartSceneAuto),
            "supports_battle_seconds_only_for_clan_formal_and_simulation");
        // Unfilled (null) clan 返时 runs the standard 90 seconds; explicit values
        // stay unchanged and training scenes ignore any stored value.
        Check(PcrAxisRunner.ResolveBattleSeconds(PcrAxisRunner.StartSceneClanFormal, null) == 90
            && PcrAxisRunner.ResolveBattleSeconds(PcrAxisRunner.StartSceneClanSimulation, null) == 90
            && PcrAxisRunner.ResolveBattleSeconds(PcrAxisRunner.StartSceneClanFormal, 90) == 90
            && PcrAxisRunner.ResolveBattleSeconds(PcrAxisRunner.StartSceneClanSimulation, 90) == 90
            && PcrAxisRunner.ResolveBattleSeconds(PcrAxisRunner.StartSceneClanFormal, 70) == 70
            && PcrAxisRunner.ResolveBattleSeconds(PcrAxisRunner.StartSceneClanSimulation, 70) == 70
            && PcrAxisRunner.ResolveBattleSeconds(PcrAxisRunner.StartSceneTraining, null) == 90
            && PcrAxisRunner.ResolveBattleSeconds(PcrAxisRunner.StartSceneTrainingGround, null) == 90
            && PcrAxisRunner.ResolveBattleSeconds(PcrAxisRunner.StartSceneTraining, 70) == 90
            && PcrAxisRunner.ResolveBattleSeconds(PcrAxisRunner.StartSceneTrainingGround, 70) == 90,
            "unfilled_clan_battle_seconds_defaults_to_90_and_training_stays_fixed");
        Check(typeof(PcrAxisRunner).GetField("BattleSecondsRequired") == null
            && typeof(PcrAxisRunner).GetFields(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static)
                .Where(field => field.IsLiteral)
                .All(field => field.GetRawConstantValue() is not string text
                    || !text.Contains("axis_runner_battle_seconds_required", StringComparison.Ordinal)),
            "battle_seconds_required_code_and_message_removed");
        var returnRequest = PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal, 70);
        Check((int?)returnRequest["battle_seconds"] == 70
            && (bool?)returnRequest["return_mode"] == true
            && (string?)returnRequest["start_page"] == PcrAxisRunner.StartPageFormation
            && (string?)returnRequest["start_scene"] == PcrAxisRunner.StartSceneClanFormal
            && (string?)returnRequest["confirmed_for"] == requestDocument.ConfirmedFor
            && JToken.DeepEquals(returnRequest["axis"], request["axis"])
            && JToken.DeepEquals(returnRequest["units"], request["units"]),
            "return_mode_request_changes_only_battle_seconds");
        Check(!JObject.FromObject(requestDocument).ContainsKey("battle_seconds")
            && PcrAxisRunner.Fingerprint(requestDocument) == requestDocument.ConfirmedFor,
            "return_mode_never_rewrites_document_or_confirmation");
        var simulationReturnRequest = PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanSimulation, 70);
        Check((int?)simulationReturnRequest["battle_seconds"] == 70
            && (bool?)simulationReturnRequest["return_mode"] == true
            && (string?)simulationReturnRequest["start_page"] == PcrAxisRunner.StartPageFormation
            && (string?)simulationReturnRequest["start_scene"] == PcrAxisRunner.StartSceneClanSimulation
            && (string?)simulationReturnRequest["confirmed_for"] == requestDocument.ConfirmedFor
            && JToken.DeepEquals(simulationReturnRequest["axis"], request["axis"])
            && JToken.DeepEquals(simulationReturnRequest["units"], request["units"]),
            "simulation_return_mode_request_changes_only_battle_seconds");
        foreach (var clanScene in new[]
                 { PcrAxisRunner.StartSceneClanFormal, PcrAxisRunner.StartSceneClanSimulation })
        {
            foreach (var page in PcrAxisRunner.StartPages)
            {
                var ordinary = PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
                    page, clanScene, 90);
                Check((int?)ordinary["battle_seconds"] == 90 && (bool?)ordinary["return_mode"] == false,
                    "clan_scene_ordinary_90_allows_" + clanScene + "_" + page);
                if (page == PcrAxisRunner.StartPageBossDetail)
                {
                    Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
                        page, clanScene, 70), "return_mode_rejects_boss_detail_" + clanScene);
                }
            }
        }
        // Explicit 130 (T=90) is return mode: formation-page start, round-trips,
        // and the immediate build rejects a boss-detail start while blank 90 stays ordinary.
        var explicit130Request = PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal, 90, true);
        Check((int?)explicit130Request["battle_seconds"] == 90
            && (bool?)explicit130Request["return_mode"] == true,
            "explicit_130_formal_request_is_return_mode");
        var explicit130Simulation = PcrAxisRunner.CreateRequest(requestDocument, catalog,
            PcrAxisRunner.EndModeFull, PcrAxisRunner.StartPageFormation,
            PcrAxisRunner.StartSceneClanSimulation, 90, true);
        Check((int?)explicit130Simulation["battle_seconds"] == 90
            && (bool?)explicit130Simulation["return_mode"] == true,
            "explicit_130_simulation_request_is_return_mode");
        Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneClanFormal, 90, true),
            "explicit_130_rejects_boss_detail_formal");
        Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneClanSimulation, 90, true),
            "explicit_130_rejects_boss_detail_simulation");
        Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal, 70, false),
            "ordinary_mode_requires_standard_90");
        foreach (var scene in PcrAxisRunner.StartScenes.Where(scene => !PcrAxisRunner.SupportsBattleSeconds(scene)))
        {
            foreach (var page in PcrAxisRunner.StartPages)
            {
                Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
                    page, scene, 70), "training_scene_rejects_return_" + scene + "_" + page);
                var nonFormal = PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
                    page, scene, 90);
                Check((int?)nonFormal["battle_seconds"] == 90,
                    "training_scene_request_is_fixed_90_" + scene + "_" + page);
            }
        }
        string? trainingReturnMessage = null;
        try
        {
            PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
                PcrAxisRunner.DefaultStartPage, PcrAxisRunner.StartSceneTraining, 70);
        }
        catch (InvalidDataException ex) { trainingReturnMessage = ex.Message; }
        Check(trainingReturnMessage != null
            && trainingReturnMessage.Contains("只有公会战正式战与模拟战可填返时", StringComparison.Ordinal)
            && trainingReturnMessage.Contains("训练模式和大家的训练场固定按 90 秒执行", StringComparison.Ordinal)
            && trainingReturnMessage.EndsWith(PcrAxisRunner.BattleSecondsInvalid, StringComparison.Ordinal),
            "training_return_rejection_message_is_actionable");
        string? simulationBossDetailMessage = null;
        try
        {
            PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
                PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneClanSimulation, 70);
        }
        catch (InvalidDataException ex) { simulationBossDetailMessage = ex.Message; }
        Check(simulationBossDetailMessage != null
            && simulationBossDetailMessage.Contains("返时刀需从队伍编组页开始", StringComparison.Ordinal)
            && simulationBossDetailMessage.Contains("使用延长时间", StringComparison.Ordinal)
            && simulationBossDetailMessage.Contains("队伍编组页面", StringComparison.Ordinal)
            && simulationBossDetailMessage.EndsWith(PcrAxisRunner.BattleSecondsStartPageInvalid, StringComparison.Ordinal),
            "simulation_boss_detail_return_message_is_actionable");
        foreach (var clanScene in new[]
                 { PcrAxisRunner.StartSceneClanFormal, PcrAxisRunner.StartSceneClanSimulation })
        {
            foreach (var badSeconds in new[] { 5, 0, -1, 91, 130, 131 })
            {
                Reject(() => PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
                    PcrAxisRunner.StartPageFormation, clanScene, badSeconds),
                    "request_rejects_battle_seconds_" + clanScene + "_" + badSeconds);
            }
        }
        string? rangeMessage = null;
        try
        {
            PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
                PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal, 91);
        }
        catch (InvalidDataException ex) { rangeMessage = ex.Message; }
        Check(rangeMessage != null
            && rangeMessage.Contains("6～90 或 101～130", StringComparison.Ordinal)
            && rangeMessage.Contains("不要带冒号", StringComparison.Ordinal)
            && rangeMessage.EndsWith(PcrAxisRunner.BattleSecondsInvalid, StringComparison.Ordinal),
            "battle_seconds_range_message_is_short_and_keeps_code");
        var minimumRequest = PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal, 6);
        Check((int?)minimumRequest["battle_seconds"] == 6, "formal_accepts_minimum_battle_seconds");
        var simulationMinimumRequest = PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanSimulation, 6);
        Check((int?)simulationMinimumRequest["battle_seconds"] == 6,
            "simulation_accepts_minimum_battle_seconds");
        var zeroStepDocument = Valid();
        zeroStepDocument.Axis = new List<PcrAxisStep> { Step(80, team[0]), Step(10, team[1]) };
        zeroStepDocument.ConfirmedFor = PcrAxisRunner.Fingerprint(zeroStepDocument);
        var zeroRequest = PcrAxisRunner.CreateRequest(zeroStepDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal, 6);
        Check((int?)zeroRequest["battle_seconds"] == 6 && ((JArray)zeroRequest["axis"]!).Count == 2,
            "request_contract_allows_return_mode_with_no_executable_row");
        var simulationZeroRequest = PcrAxisRunner.CreateRequest(zeroStepDocument, catalog, PcrAxisRunner.EndModeFull,
            PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanSimulation, 6);
        Check((int?)simulationZeroRequest["battle_seconds"] == 6
            && ((JArray)simulationZeroRequest["axis"]!).Count == 2,
            "simulation_contract_allows_return_mode_with_no_executable_row");
        WithCheckoutRepository(() =>
        {
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)explicit130Request.DeepClone()),
                    explicit130Request), "explicit_130_formal_return_mode_request_round_trips");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)explicit130Simulation.DeepClone()),
                    explicit130Simulation), "explicit_130_simulation_return_mode_request_round_trips");
            var mismatchedMode = (JObject)returnRequest.DeepClone();
            mismatchedMode["return_mode"] = false;
            Reject(() => PcrAxisRunner.RequireRequest(mismatchedMode),
                "return_seconds_70_requires_return_mode_true");
            var nonBooleanMode = (JObject)explicit130Request.DeepClone();
            nonBooleanMode["return_mode"] = "true";
            Reject(() => PcrAxisRunner.RequireRequest(nonBooleanMode),
                "return_mode_must_be_boolean");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)returnRequest.DeepClone()), returnRequest),
                "return_request_round_trips");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)minimumRequest.DeepClone()), minimumRequest),
                "minimum_return_request_round_trips");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)zeroRequest.DeepClone()), zeroRequest),
                "no_executable_request_round_trips_contract_only");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)simulationReturnRequest.DeepClone()),
                    simulationReturnRequest), "simulation_return_request_round_trips");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)simulationMinimumRequest.DeepClone()),
                    simulationMinimumRequest), "simulation_minimum_return_request_round_trips");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)simulationZeroRequest.DeepClone()),
                    simulationZeroRequest), "simulation_no_executable_request_round_trips_contract_only");
            void RejectRequest(Action<JObject> change, string name)
            {
                var value = (JObject)returnRequest.DeepClone();
                change(value);
                Reject(() => PcrAxisRunner.RequireRequest(value), name);
            }
            RejectRequest(value => value.Remove("battle_seconds"), "request_missing_battle_seconds");
            var nonFormalReturn = (JObject)request.DeepClone();
            nonFormalReturn["battle_seconds"] = 70;
            Reject(() => PcrAxisRunner.RequireRequest(nonFormalReturn), "request_non_formal_return_seconds");
            RejectRequest(value => value["battle_seconds"] = 5, "request_battle_seconds_below_min");
            RejectRequest(value => value["battle_seconds"] = 91, "request_battle_seconds_above_max");
            RejectRequest(value => value["battle_seconds"] = "70", "request_battle_seconds_string");
            RejectRequest(value => value["battle_seconds"] = true, "request_battle_seconds_bool");
            RejectRequest(value => value["battle_seconds"] = 70.5, "request_battle_seconds_fraction");
            RejectRequest(value => value["battle_seconds"] = JValue.CreateNull(), "request_battle_seconds_null");
            RejectRequest(value => value["start_page"] = PcrAxisRunner.StartPageBossDetail,
                "request_return_on_boss_detail_page");
            void RejectSimulationRequest(Action<JObject> change, string name)
            {
                var value = (JObject)simulationReturnRequest.DeepClone();
                change(value);
                Reject(() => PcrAxisRunner.RequireRequest(value), name);
            }
            RejectSimulationRequest(value => value.Remove("battle_seconds"),
                "simulation_request_missing_battle_seconds");
            RejectSimulationRequest(value => value["start_page"] = PcrAxisRunner.StartPageBossDetail,
                "simulation_request_return_on_boss_detail_page");
            RejectSimulationRequest(value => value["battle_seconds"] = 5,
                "simulation_request_battle_seconds_below_min");
            RejectSimulationRequest(value => value["battle_seconds"] = 91,
                "simulation_request_battle_seconds_above_max");
            var trainingGroundReturn = (JObject)request.DeepClone();
            trainingGroundReturn["start_scene"] = PcrAxisRunner.StartSceneTrainingGround;
            trainingGroundReturn["battle_seconds"] = 70;
            Reject(() => PcrAxisRunner.RequireRequest(trainingGroundReturn),
                "request_training_ground_return_seconds");
            var ordinaryFormal = PcrAxisRunner.CreateRequest(requestDocument, catalog, PcrAxisRunner.EndModeFull,
                PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneClanFormal, 90);
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)ordinaryFormal.DeepClone()), ordinaryFormal),
                "ordinary_formal_boss_detail_request_round_trips");
            var tamperedOrdinary = (JObject)ordinaryFormal.DeepClone();
            tamperedOrdinary["battle_seconds"] = 70;
            Reject(() => PcrAxisRunner.RequireRequest(tamperedOrdinary),
                "ordinary_boss_detail_tampered_to_return_rejected");
            var ordinarySimulation = PcrAxisRunner.CreateRequest(requestDocument, catalog,
                PcrAxisRunner.EndModeFull, PcrAxisRunner.StartPageBossDetail,
                PcrAxisRunner.StartSceneClanSimulation, 90);
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)ordinarySimulation.DeepClone()),
                    ordinarySimulation), "ordinary_simulation_boss_detail_request_round_trips");
            var tamperedSimulationOrdinary = (JObject)ordinarySimulation.DeepClone();
            tamperedSimulationOrdinary["battle_seconds"] = 70;
            Reject(() => PcrAxisRunner.RequireRequest(tamperedSimulationOrdinary),
                "ordinary_simulation_boss_detail_tampered_to_return_rejected");
        });

        var missingPath = PcrAxisRunner.StatePath(Path.Combine(root, "state-missing"));
        Check(missingPath.EndsWith("axis-runner.json", StringComparison.Ordinal), "state_path_is_axis_runner_json");
        Check(!File.Exists(missingPath), "state_fixture_starts_absent");
        RejectStart(() => PcrAxisRunner.RequireStartAllowed(missingPath, repository), "missing_state_requires_config",
            PcrAxisRunner.ConfigRequired);
        Check(!File.Exists(missingPath), "start_check_never_creates_state");
        var invalidDirectory = Path.Combine(root, "state-invalid");
        Directory.CreateDirectory(invalidDirectory);
        var invalidPath = PcrAxisRunner.StatePath(invalidDirectory);
        var invalidDocument = Valid();
        invalidDocument.Units = invalidDocument.Units.Take(4).ToList();
        File.WriteAllText(invalidPath, JObject.FromObject(invalidDocument).ToString(Formatting.Indented),
            new UTF8Encoding(false));
        RejectStart(() => PcrAxisRunner.RequireStartAllowed(invalidPath, repository),
            "validation_invalid_state_requires_config", PcrAxisRunner.ConfigRequired);
        var draftStatePath = PcrAxisRunner.StatePath(Path.Combine(root, "state-draft"));
        PcrAxisRunner.Save(Valid(), draftStatePath, null, false, catalog);
        RejectStart(() => PcrAxisRunner.RequireStartAllowed(draftStatePath, repository),
            "unconfirmed_state_requires_config", PcrAxisRunner.ConfigRequired);
        var confirmedStatePath = PcrAxisRunner.StatePath(Path.Combine(root, "state-confirmed"));
        var confirmedDirectory = Path.Combine(root, "state-confirmed");
        PcrAxisRunner.Save(Valid(), confirmedStatePath, null, true, catalog);
        PcrAxisRunner.RequireStartAllowed(confirmedStatePath, repository);
        Check(true, "confirmed_state_allows_start");
        PcrAxisLibrarySession.Load(confirmedDirectory).SetStartSettings(
            PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneTraining);
        WithCheckoutRepository(() =>
        {
            var startRequest = PcrAxisRunner.CreateStartRequest(confirmedDirectory);
            var expectedRequest = PcrAxisRunner.CreateRequest(
                PcrAxisRunner.Read(confirmedStatePath, out _), catalog);
            Check(JToken.DeepEquals(startRequest, expectedRequest),
                "start_request_matches_create_request");
            Check(startRequest["execution_available"]?.Type == JTokenType.Boolean
                && (bool)startRequest["execution_available"]!
                && (string?)startRequest["adapter"] == PcrAxisRunner.Adapter
                && !startRequest.ContainsKey("blocked_reason")
                && (string?)startRequest["confirmed_for"] == (string?)expectedRequest["confirmed_for"],
                "start_request_is_executable");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(startRequest), startRequest),
                "start_request_round_trips");
            RejectStart(() => PcrAxisRunner.CreateStartRequest(Path.Combine(root, "state-missing")),
                "start_request_missing_config", PcrAxisRunner.ConfigRequired);
            RejectStart(() => PcrAxisRunner.CreateStartRequest(Path.Combine(root, "state-draft")),
                "start_request_draft_config", PcrAxisRunner.ConfigRequired);
        });

        var speedOnePath = PcrAxisRunner.StatePath(Path.Combine(root, "state-speed-one"));
        var speedOneDocument = Valid();
        speedOneDocument.BattleSpeed = 1;
        PcrAxisRunner.Save(speedOneDocument, speedOnePath, null, true, catalog);
        PcrAxisRunner.RequireStartAllowed(speedOnePath, repository);
        Check(true, "speed_one_allows_start");
        var speedFourPath = PcrAxisRunner.StatePath(Path.Combine(root, "state-speed-four"));
        var speedFourDocument = Valid();
        speedFourDocument.BattleSpeed = 4;
        PcrAxisRunner.Save(speedFourDocument, speedFourPath, null, true, catalog);
        var savedSpeedFour = PcrAxisRunner.Read(speedFourPath, out _);
        Check(savedSpeedFour.BattleSpeed == 4
            && savedSpeedFour.ConfirmedFor == PcrAxisRunner.Fingerprint(savedSpeedFour), "speed_four_saved_confirmed");
        RejectStart(() => PcrAxisRunner.RequireStartAllowed(speedFourPath, repository),
            "speed_four_start_rejected", PcrAxisRunner.SpeedUnsupported);
        Check(PcrAxisRunner.SpeedUnsupported == "[axis_runner_speed_unsupported]", "speed_unsupported_code");
        string? speedFourMessage = null;
        try { PcrAxisRunner.RequireStartAllowed(speedFourPath, repository); }
        catch (InvalidOperationException ex) { speedFourMessage = ex.Message; }
        Check(speedFourMessage != null
            && speedFourMessage.Contains("1 倍速或 2 倍速", StringComparison.Ordinal)
            && speedFourMessage.Contains("4 倍速", StringComparison.Ordinal)
            && speedFourMessage.Contains("重新核对保存", StringComparison.Ordinal)
            && speedFourMessage.EndsWith(PcrAxisRunner.SpeedUnsupported, StringComparison.Ordinal),
            "speed_four_message_tells_how_to_fix");
        // Contract unchanged: 4x still validates and still builds the canonical request.
        PcrAxisRunner.Validate(savedSpeedFour, catalog);
        count++;
        var speedFourRequest = PcrAxisRunner.CreateRequest(savedSpeedFour, catalog);
        Check((int)speedFourRequest["battle_speed"]! == 4, "speed_four_request_keeps_battle_speed");
        WithCheckoutRepository(() =>
        {
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest((JObject)speedFourRequest.DeepClone()), speedFourRequest),
                "speed_four_request_still_accepted");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(JObject.Parse(speedFourRequest.ToString(Formatting.None))),
                speedFourRequest), "speed_four_pipeline_request_still_accepted");
        });
        // The opening pause leaves about 85 seconds; a confirmed step above it is
        // refused at start, while the saved format and request still accept 0..89.
        var lateDocument = Valid();
        lateDocument.Axis = new List<PcrAxisStep> { Step(86, team[0]), Step(80, team[1]) };
        var latePath = PcrAxisRunner.StatePath(Path.Combine(root, "state-step-seconds"));
        PcrAxisRunner.Save(lateDocument, latePath, null, true, catalog);
        RejectStart(() => PcrAxisRunner.RequireStartAllowed(latePath, repository),
            "step_seconds_start_rejected", PcrAxisRunner.StepSecondsUnsupported);
        Check(PcrAxisRunner.StepSecondsUnsupported == "[axis_runner_step_seconds_unsupported]",
            "step_seconds_code");
        string? stepSecondsMessage = null;
        try { PcrAxisRunner.RequireStartAllowed(latePath, repository); }
        catch (InvalidOperationException ex) { stepSecondsMessage = ex.Message; }
        Check(stepSecondsMessage != null
            && stepSecondsMessage.Contains("85", StringComparison.Ordinal)
            && stepSecondsMessage.Contains("重新核对保存", StringComparison.Ordinal)
            && stepSecondsMessage.EndsWith(PcrAxisRunner.StepSecondsUnsupported, StringComparison.Ordinal),
            "step_seconds_message_tells_how_to_fix");
        var edgeDocument = Valid();
        edgeDocument.Axis = new List<PcrAxisStep> { Step(85, team[0]) };
        var edgePath = PcrAxisRunner.StatePath(Path.Combine(root, "state-step-edge"));
        PcrAxisRunner.Save(edgeDocument, edgePath, null, true, catalog);
        PcrAxisRunner.RequireStartAllowed(edgePath, repository);
        Check(true, "step_at_85_allows_start");
        var savedLate = PcrAxisRunner.Read(latePath, out _);
        PcrAxisRunner.Validate(savedLate, catalog);
        count++;
        Check(((JArray)PcrAxisRunner.CreateRequest(savedLate, catalog)["axis"]!).Count == 2,
            "late_axis_request_still_built");

        Check(PcrAlphaOwner.ControllerCreations == 0, "no_controller_created");
        Check(PcrAlphaOwner.AgentCreations == 0, "no_agent_created");
        Check(PcrAlphaOwner.Grants == 0, "no_grant_created");
        Check(PcrAlphaOwner.SessionCreations == 0, "no_session_created");
        Check(PcrAxisRunner.ProfileId == "pcr-axis-v1", "profile_id");
        Check(PcrAxisRunner.ProfileName == "打轴器", "profile_name");

        // Synthetic master database: metadata, checksum and bounded row filtering.
        var factsRoot = Path.Combine(root, "unit-facts");
        Directory.CreateDirectory(factsRoot);
        var scratchDatabase = Path.Combine(factsRoot, "candidate.db");
        SqliteFixture.Execute(scratchDatabase,
            "create table unit_data(unit_id integer primary key, search_area_width integer)");
        SqliteFixture.Execute(scratchDatabase,
            "insert into unit_data values(100101,200),(100201,0),(100301,250),(100199,180),(100401,9999)");
        SqliteFixture.Execute(scratchDatabase, "create table chara_identity(unit_id integer primary key)");
        SqliteFixture.Execute(scratchDatabase, "insert into chara_identity values(100101),(100301)");
        var scratchSha = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(scratchDatabase))).ToLowerInvariant();
        File.Move(scratchDatabase, Path.Combine(factsRoot, "master_cn." + scratchSha + ".db"));
        File.WriteAllText(Path.Combine(factsRoot, "master_cn.metadata.json"),
            new JObject { ["version"] = "202601010000", ["sha256"] = scratchSha }.ToString(Formatting.None),
            new UTF8Encoding(false));
        var factsType = typeof(PcrAxisRunner).Assembly.GetType("MFAAvalonia.Pcr.PcrAxisUnitFacts", true)!;
        var loadFacts = factsType.GetMethod("Load", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public)!;
        var facts = loadFacts.Invoke(null, new object?[] { factsRoot })!;
        var widths = (IReadOnlyDictionary<int, int>)factsType.GetProperty("SearchAreaWidths",
            BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public)!.GetValue(facts)!;
        Check(widths.Count == 2 && widths[100101] == 200 && widths[100301] == 250,
            "unit_facts_reads_and_filters_distances");
        var playableUnits = (IReadOnlySet<int>?)factsType.GetProperty("PlayableUnitIds",
            BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public)!.GetValue(facts);
        Check(playableUnits is { Count: 2 } && playableUnits.Contains(100101) && !playableUnits.Contains(100201),
            "unit_facts_reads_playable_units");

        var catalogFixture = Path.Combine(root, "shared-character-catalog");
        var rosterDirectory = Path.Combine(catalogFixture, "assets", "character-pack");
        Directory.CreateDirectory(rosterDirectory);
        var rosterFile = Path.Combine(rosterDirectory, "characters.json");
        File.WriteAllText(rosterFile,
            """{"schemaVersion":2,"characters":[{"id":"1001","name":"Test One","attribute":"WIND"},{"id":"1002","name":"Test Two","attribute":null},{"id":"1003","name":"Test Three"}]}""");
        var guideDirectory = Path.Combine(catalogFixture, "assets", "guide");
        Directory.CreateDirectory(guideDirectory);
        File.WriteAllText(Path.Combine(guideDirectory, "account-progress-202601010000.json"),
            """{"unit_attributes":{"100101":1,"100201":4,"100301":1},"attribute_names":{"1":"火","4":"光"}}""");

        void CopyFactsTo(string target)
        {
            Directory.CreateDirectory(target);
            File.Copy(Path.Combine(factsRoot, "master_cn.metadata.json"),
                Path.Combine(target, "master_cn.metadata.json"));
            var databaseName = "master_cn." + scratchSha + ".db";
            File.Copy(Path.Combine(factsRoot, databaseName), Path.Combine(target, databaseName));
        }

        var migratedFacts = Path.Combine(catalogFixture, "data", "master-cn");
        CopyFactsTo(migratedFacts);
        var migratedCatalog = PcrAxisCatalog.Load(catalogFixture);
        Check(migratedCatalog.Find(100101)?.SearchAreaWidth == 200
            && migratedCatalog.Find(100201)?.Playable == false,
            "catalog_uses_migrated_shared_master");
        Check(migratedCatalog.Find(100101)?.Attribute == 3
            && migratedCatalog.Find(100201)?.Attribute == 0
            && migratedCatalog.Find(100301)?.Attribute == 0
            && migratedCatalog.AttributeNames.TryGetValue(3, out var wind) && wind == "风",
            "catalog_uses_shared_attributes_and_keeps_unknown");
        File.WriteAllText(rosterFile,
            """{"schemaVersion":1,"characters":[{"id":"1001","name":"Test One","attribute":3}]}""");
        Check(PcrAxisCatalog.Load(catalogFixture).Find(100101)?.Attribute == 3,
            "catalog_accepts_legacy_roster_format");

        File.WriteAllText(Path.Combine(migratedFacts, "master_cn.metadata.json"), "{}");
        CopyFactsTo(Path.Combine(catalogFixture, "data", "labyrinth", "master-cn"));
        Check(PcrAxisCatalog.Load(catalogFixture).Find(100101)?.SearchAreaWidth == 200,
            "catalog_falls_back_to_verified_legacy_master");
        File.WriteAllText(rosterFile,
            """{"schemaVersion":2,"characters":[{"id":"1001","name":"Test One"}]}""");
        Check(PcrAxisCatalog.Load(catalogFixture).Find(100101)?.Attribute == 1,
            "catalog_reads_guide_attributes_for_legacy_roster");

        File.WriteAllText(Path.Combine(factsRoot, "master_cn.metadata.json"),
            new JObject { ["version"] = "202601010000", ["sha256"] = new string('0', 64) }.ToString(Formatting.None),
            new UTF8Encoding(false));
        try
        {
            loadFacts.Invoke(null, new object?[] { factsRoot });
            throw new InvalidOperationException("axis_runner_expected_invalid_facts_metadata");
        }
        catch (TargetInvocationException ex) when (ex.InnerException is InvalidDataException)
        {
            count++;
        }

        Console.WriteLine($"Axis runner checks passed: {count}; fixture={root}; controller/agent/grant/session starts=0");
    }
}

// Creates a throwaway SQLite file with the system SQLite library for the facts test.
internal static class SqliteFixture
{
    private const int Ok = 0;
    private const int Row = 100;
    private const int Done = 101;

    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    private static extern int sqlite3_open_v2(byte[] filename, out IntPtr database, int flags, IntPtr vfs);

    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    private static extern int sqlite3_prepare_v2(IntPtr database, byte[] sql, int bytes, out IntPtr statement, IntPtr tail);

    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    private static extern int sqlite3_step(IntPtr statement);

    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    private static extern int sqlite3_finalize(IntPtr statement);

    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
    private static extern int sqlite3_close_v2(IntPtr database);

    internal static void Execute(string path, string sql)
    {
        IntPtr database = IntPtr.Zero;
        IntPtr statement = IntPtr.Zero;
        try
        {
            var name = Encoding.UTF8.GetBytes(path + "\0");
            if (sqlite3_open_v2(name, out database, 6, IntPtr.Zero) != Ok)
                throw new InvalidOperationException("sqlite_fixture_open");
            var query = Encoding.UTF8.GetBytes(sql + "\0");
            if (sqlite3_prepare_v2(database, query, query.Length, out statement, IntPtr.Zero) != Ok)
                throw new InvalidOperationException("sqlite_fixture_prepare");
            while (true)
            {
                var step = sqlite3_step(statement);
                if (step == Done) break;
                if (step != Row) throw new InvalidOperationException("sqlite_fixture_step_" + step);
            }
            sqlite3_finalize(statement);
            statement = IntPtr.Zero;
        }
        finally
        {
            if (statement != IntPtr.Zero) sqlite3_finalize(statement);
            if (database != IntPtr.Zero) sqlite3_close_v2(database);
        }
    }
}
