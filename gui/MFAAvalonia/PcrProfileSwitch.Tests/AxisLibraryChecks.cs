using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using MFAAvalonia.Pcr;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

// Offline checks for the multi-config axis library. Loading never writes; the first
// mutation imports a legacy axis-runner.json as "默认配置" and leaves the old file
// untouched. Every transition keeps the existing atomic-save/read-back contract and
// rejects a stale index, and Start reads only the confirmed active config.
internal static class AxisLibraryChecks
{
    internal static void Run(string sourceRoot, string directory)
    {
        var count = 0;
        void Check(bool value, string name)
        {
            if (!value) throw new InvalidOperationException("axis_library_" + name);
            count++;
        }
        void RejectData(Action action, string name)
        {
            try { action(); }
            catch (InvalidDataException) { count++; return; }
            throw new InvalidOperationException("axis_library_expected_invalid_data_" + name);
        }
        void RejectIo(Action action, string name)
        {
            try { action(); }
            catch (Exception ex) when (ex.GetBaseException() is IOException) { count++; return; }
            throw new InvalidOperationException("axis_library_expected_io_" + name);
        }
        void RejectStart(Action action, string name, string code)
        {
            try { action(); }
            catch (InvalidOperationException ex) when (ex.Message.Contains(code, StringComparison.Ordinal))
            { count++; return; }
            throw new InvalidOperationException("axis_library_expected_start_rejection_" + name);
        }

        var root = Path.Combine(Path.GetFullPath(directory), "axis-library", Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        var repository = Path.GetFullPath(sourceRoot);
        var catalog = PcrAxisCatalog.Load(repository);
        var team = catalog.Units.Take(5).Select(unit => unit.UnitId).ToArray();
        static string Key(int unitId) => unitId.ToString(CultureInfo.InvariantCulture);
        PcrAxisDocument Valid()
        {
            return new PcrAxisDocument
            {
                Units = team.ToList(),
                Stars = Enumerable.Repeat(5, 5).ToList(),
                BattleSpeed = 1,
                Auto = true,
                SetByUnit = team.ToDictionary(id => Key(id), _ => false, StringComparer.Ordinal),
                Axis = new List<PcrAxisStep>
                {
                    new() { RemainingSeconds = 80, UnitId = team[0], Action = PcrAxisRunner.UbAction }
                }
            };
        }
        string DirectoryOf(string name)
        {
            var path = Path.Combine(root, name);
            Directory.CreateDirectory(path);
            return path;
        }

        // 1. A fresh directory has no configs and loading writes nothing.
        var emptyDirectory = DirectoryOf("empty");
        var empty = PcrAxisLibrarySession.Load(emptyDirectory);
        Check(empty.Configs.Count == 0 && empty.ActiveId == null && empty.IndexStamp == null
            && !empty.IsLegacy, "empty_library_state");
        Check(!Directory.Exists(PcrAxisLibrarySession.DirectoryPath(emptyDirectory)),
            "loading_never_creates_library_directory");
        RejectStart(() => empty.ReadActive(), "empty_read_active", PcrAxisRunner.ConfigRequired);

        // Creating the first config writes one document and one index; the name is
        // generated and the document starts as an unconfirmed draft.
        var first = empty.Create("配置 1", new PcrAxisDocument(), catalog);
        Check(first.Config.Id.Length == 16 && first.Config.Name == "配置 1", "first_config_identity");
        Check(empty.Configs.Count == 1 && empty.ActiveId == first.Config.Id
            && empty.ActiveName == "配置 1", "first_config_is_active");
        Check(File.Exists(PcrAxisLibrarySession.IndexPath(emptyDirectory))
            && File.Exists(PcrAxisLibrarySession.ConfigPath(emptyDirectory, first.Config.Id)),
            "first_config_writes_index_and_document");
        var firstLoaded = PcrAxisLibrarySession.Load(emptyDirectory);
        var (firstDraft, firstStamp) = firstLoaded.ReadActive();
        Check(firstDraft.ConfirmedFor == null && firstStamp == first.Stamp, "first_config_round_trips_draft");
        Check(PcrAxisRunner.Read(PcrAxisLibrarySession.ConfigPath(emptyDirectory, first.Config.Id), out var fileStamp)
            .ConfirmedFor == null && fileStamp == first.Stamp, "first_config_file_is_draft");

        // 2. Create/save/select/rename/delete keep the index and active selection exact.
        var second = empty.Create("配置 2", Valid(), catalog);
        Check(empty.Configs.Count == 2 && empty.ActiveId == second.Config.Id, "second_config_is_active");
        empty.Select(first.Config.Id);
        Check(empty.ActiveId == first.Config.Id
            && PcrAxisLibrarySession.Load(emptyDirectory).ActiveId == first.Config.Id,
            "select_persists_active_config");
        Check(empty.Rename(first.Config.Id, "  我的轴  ") == "我的轴", "rename_trims_name");
        Check(PcrAxisLibrarySession.Load(emptyDirectory).ActiveName == "我的轴", "rename_persists");
        RejectData(() => empty.Rename(first.Config.Id, "配置 2"), "rename_duplicate_name");
        RejectData(() => empty.Rename(first.Config.Id, "   "), "rename_empty_name");
        RejectData(() => empty.Rename(first.Config.Id, new string('长', PcrAxisLibrarySession.MaxNameLength + 1)),
            "rename_too_long");
        RejectData(() => empty.Rename(first.Config.Id, "a\u0001"), "rename_control_character");
        RejectData(() => empty.Rename(new string('a', 16), "x"), "rename_unknown_config");

        var confirmed = Valid();
        var confirmedStamp = empty.SaveActive(confirmed, firstStamp, true, catalog);
        Check(confirmed.ConfirmedFor != null
            && PcrAxisRunner.Read(PcrAxisLibrarySession.ConfigPath(emptyDirectory, first.Config.Id), out var confirmedFileStamp)
                .ConfirmedFor == confirmed.ConfirmedFor
            && confirmedFileStamp == confirmedStamp, "confirmed_save_active_config");
        RejectData(() => empty.SaveActive(new PcrAxisDocument(), confirmedStamp, true, catalog),
            "confirmed_save_requires_five_units");

        // Selecting and deleting a config rewrites only the index.
        empty.Select(second.Config.Id);
        empty.Delete(second.Config.Id);
        Check(empty.Configs.Count == 1 && empty.ActiveId == first.Config.Id, "delete_falls_back_to_remaining_config");
        Check(!File.Exists(PcrAxisLibrarySession.ConfigPath(emptyDirectory, second.Config.Id)),
            "delete_removes_document");
        empty.Delete(first.Config.Id);
        Check(empty.Configs.Count == 0 && empty.ActiveId == null, "delete_last_leaves_empty_library");
        Check(File.Exists(PcrAxisLibrarySession.IndexPath(emptyDirectory)), "delete_last_keeps_empty_index");
        RejectStart(() => empty.ReadActive(), "deleted_last_read_active", PcrAxisRunner.ConfigRequired);

        // 3. Legacy migration: loading is read-only; the first mutation imports the
        // old document, keeps the old file bytes and preserves its confirmation.
        var legacyDirectory = DirectoryOf("legacy");
        var legacyPath = PcrAxisRunner.StatePath(legacyDirectory);
        var legacyDocument = Valid();
        PcrAxisRunner.Save(legacyDocument, legacyPath, null, true, catalog);
        var legacyBytes = File.ReadAllBytes(legacyPath);
        var legacy = PcrAxisLibrarySession.Load(legacyDirectory);
        Check(legacy.IsLegacy && legacy.Configs.Count == 1
            && legacy.Configs[0].Id == PcrAxisLibrarySession.LegacyConfigId
            && legacy.Configs[0].Name == "默认配置" && legacy.ActiveId == PcrAxisLibrarySession.LegacyConfigId,
            "legacy_single_config_visible");
        Check(!Directory.Exists(PcrAxisLibrarySession.DirectoryPath(legacyDirectory)),
            "legacy_load_does_not_write");
        Check(legacy.ReadActive().Document.ConfirmedFor == PcrAxisRunner.Fingerprint(legacyDocument),
            "legacy_read_active_keeps_confirmation");
        var migratedName = legacy.Rename(PcrAxisLibrarySession.LegacyConfigId, "旧配置");
        Check(legacy.IsLegacy == false && migratedName == "旧配置", "legacy_rename_migrates_library");
        Check(File.ReadAllBytes(legacyPath).SequenceEqual(legacyBytes), "legacy_file_is_untouched");
        Check(PcrAxisLibrarySession.Load(legacyDirectory).IsLegacy == false
            && PcrAxisLibrarySession.Load(legacyDirectory).ActiveId == PcrAxisLibrarySession.LegacyConfigId,
            "library_becomes_authoritative_after_migration");
        var imported = PcrAxisLibrarySession.Load(legacyDirectory).ReadActive();
        Check(imported.Document.ConfirmedFor == PcrAxisRunner.Fingerprint(legacyDocument),
            "legacy_import_preserves_confirmation");

        // A legacy document with an unconfirmed draft also imports as a draft.
        var legacyDraftDirectory = DirectoryOf("legacy-draft");
        var legacyDraftPath = PcrAxisRunner.StatePath(legacyDraftDirectory);
        var legacyDraft = Valid();
        PcrAxisRunner.Save(legacyDraft, legacyDraftPath, null, false, catalog);
        var legacyDraftSession = PcrAxisLibrarySession.Load(legacyDraftDirectory);
        var (legacyDraftRead, legacyDraftStamp) = legacyDraftSession.ReadActive();
        Check(legacyDraftRead.ConfirmedFor == null, "legacy_draft_reads_unconfirmed");
        legacyDraftSession.SaveActive(legacyDraft, legacyDraftStamp, false, catalog);
        Check(PcrAxisLibrarySession.Load(legacyDraftDirectory).IsLegacy == false,
            "legacy_draft_save_migrates_library");

        // 4. A stale session/index must never overwrite another window's change.
        var staleDirectory = DirectoryOf("stale");
        var staleA = PcrAxisLibrarySession.Load(staleDirectory);
        var staleB = PcrAxisLibrarySession.Load(staleDirectory);
        var staleCreated = staleA.Create("配置 1", new PcrAxisDocument(), catalog);
        RejectIo(() => staleB.Create("配置 2", new PcrAxisDocument(), catalog), "stale_create_rejected");
        RejectIo(() => staleB.Select(staleCreated.Config.Id), "stale_select_rejected");
        RejectIo(() => staleB.Rename(staleCreated.Config.Id, "改名"), "stale_rename_rejected");
        RejectIo(() => staleB.Delete(staleCreated.Config.Id), "stale_delete_rejected");
        RejectIo(() => staleB.SetEndMode(PcrAxisRunner.EndModeResult), "stale_end_mode_rejected");
        RejectIo(() => staleB.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneTraining),
            "stale_start_settings_rejected");
        RejectIo(() => staleB.SetBattleSeconds(70), "stale_battle_seconds_rejected");
        RejectIo(() => staleB.ClearBattleSeconds(), "stale_clear_battle_seconds_rejected");
        Check(PcrAxisLibrarySession.Load(staleDirectory).Configs.Count == 1, "stale_rejections_keep_one_config");
        var staleSaveA = PcrAxisLibrarySession.Load(staleDirectory);
        var staleSaveB = PcrAxisLibrarySession.Load(staleDirectory);
        var (staleDocument, staleStamp) = staleSaveA.ReadActive();
        staleDocument.BattleSpeed = 2;
        staleSaveA.SaveActive(staleDocument, staleStamp, false, catalog);
        RejectIo(() => staleSaveB.SaveActive(Valid(), staleStamp, false, catalog), "stale_save_rejected");

        // 5. Malformed index shapes are rejected before anything is trusted.
        var shapeDirectory = DirectoryOf("shape");
        Directory.CreateDirectory(PcrAxisLibrarySession.DirectoryPath(shapeDirectory));
        var indexPath = PcrAxisLibrarySession.IndexPath(shapeDirectory);
        void RejectIndex(string name, string json)
        {
            File.WriteAllText(indexPath, json, new UTF8Encoding(false));
            RejectData(() => PcrAxisLibrarySession.Load(shapeDirectory), "index_" + name);
        }
        const string validId = "0123456789abcdef";
        RejectIndex("unknown_field", "{\"version\":1,\"active\":null,\"configs\":[],\"extra\":true}");
        RejectIndex("version", "{\"version\":2,\"active\":null,\"configs\":[]}");
        RejectIndex("active_without_configs", "{\"version\":1,\"active\":\"" + validId + "\",\"configs\":[]}");
        RejectIndex("missing_active", "{\"version\":1,\"configs\":[{\"id\":\"" + validId + "\",\"name\":\"配置\"}]}");
        RejectIndex("unknown_active", "{\"version\":1,\"active\":\"ffffffffffffffff\",\"configs\":[{\"id\":\"" + validId + "\",\"name\":\"配置\"}]}");
        RejectIndex("bad_id", "{\"version\":1,\"active\":\"../x\",\"configs\":[{\"id\":\"../x\",\"name\":\"配置\"}]}");
        RejectIndex("duplicate_id", "{\"version\":1,\"active\":\"" + validId + "\",\"configs\":[{\"id\":\"" + validId + "\",\"name\":\"甲\"},{\"id\":\"" + validId + "\",\"name\":\"乙\"}]}");
        RejectIndex("duplicate_name", "{\"version\":1,\"active\":\"" + validId + "\",\"configs\":[{\"id\":\"" + validId + "\",\"name\":\"同名\"},{\"id\":\"fedcba9876543210\",\"name\":\"同名\"}]}");
        RejectIndex("empty_name", "{\"version\":1,\"active\":\"" + validId + "\",\"configs\":[{\"id\":\"" + validId + "\",\"name\":\"\"}]}");
        RejectIndex("padded_name", "{\"version\":1,\"active\":\"" + validId + "\",\"configs\":[{\"id\":\"" + validId + "\",\"name\":\" 配置\"}]}");
        RejectIndex("unknown_entry_field", "{\"version\":1,\"active\":\"" + validId + "\",\"configs\":[{\"id\":\"" + validId + "\",\"name\":\"配置\",\"extra\":1}]}");
        RejectIndex("unknown_end_mode", "{\"version\":1,\"active\":null,\"configs\":[],\"end_mode\":\"bogus\"}");
        RejectIndex("null_end_mode", "{\"version\":1,\"active\":null,\"configs\":[],\"end_mode\":null}");
        RejectIndex("non_string_end_mode", "{\"version\":1,\"active\":null,\"configs\":[],\"end_mode\":1}");
        File.WriteAllText(indexPath, "{\"version\":1,\"version\":1}", new UTF8Encoding(false));
        RejectData(() => PcrAxisLibrarySession.Load(shapeDirectory), "index_duplicate_property");

        // A syntactically valid index still fails closed if its active document is
        // missing, and the config limit is enforced before a new file is written.
        File.WriteAllText(indexPath, "{\"version\":1,\"active\":\"" + validId
            + "\",\"configs\":[{\"id\":\"" + validId + "\",\"name\":\"配置\"}]}", new UTF8Encoding(false));
        var missingDocument = PcrAxisLibrarySession.Load(shapeDirectory);
        Check(missingDocument.Configs.Count == 1 && missingDocument.ActiveId == validId,
            "valid_index_loads_without_reading_document");
        // An index written before the ending existed has no end_mode: it reads as 全流程.
        Check(missingDocument.EndMode == PcrAxisRunner.EndModeFull,
            "old_index_without_end_mode_defaults_to_full");
        RejectData(() => missingDocument.ReadActive(), "missing_active_document");
        var maxEntries = Enumerable.Range(0, PcrAxisLibrarySession.MaxConfigs)
            .Select(index => new JObject
            {
                ["id"] = index.ToString("x16", CultureInfo.InvariantCulture),
                ["name"] = "配置 " + index.ToString(CultureInfo.InvariantCulture)
            }).ToArray();
        File.WriteAllText(indexPath, new JObject
        {
            ["version"] = 1,
            ["active"] = maxEntries[0]["id"]!.DeepClone(),
            ["configs"] = new JArray(maxEntries)
        }.ToString(Formatting.Indented), new UTF8Encoding(false));
        var full = PcrAxisLibrarySession.Load(shapeDirectory);
        Check(full.Configs.Count == PcrAxisLibrarySession.MaxConfigs, "max_configs_loads");
        RejectData(() => full.Create("溢出配置", new PcrAxisDocument(), catalog), "create_rejects_max_configs");

        // 6. Start reads only the confirmed active config; switching selects the plan.
        var startDirectory = DirectoryOf("start");
        var startSession = PcrAxisLibrarySession.Load(startDirectory);
        Check(startSession.StartScene == PcrAxisRunner.DefaultStartScene,
            "start_requires_a_manually_selected_scene");
        startSession.SetStartSettings(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneTraining);
        var configured = startSession.Create("主配置", new PcrAxisDocument(), catalog);
        var configuredStamp = startSession.SaveActive(Valid(), configured.Stamp, true, catalog);
        var other = startSession.Create("备用配置", new PcrAxisDocument(), catalog);
        Check(startSession.ActiveId == other.Config.Id, "new_config_becomes_active");
        // Create a second confirmed plan with a different step count.
        var otherDocument = Valid();
        otherDocument.Axis.Add(new PcrAxisStep
            { RemainingSeconds = 70, UnitId = team[1], Action = PcrAxisRunner.UbAction });
        startSession.SaveActive(otherDocument, other.Stamp, true, catalog);
        var repositoryField = typeof(PcrAlphaOwner).GetField("repository",
            BindingFlags.Static | BindingFlags.NonPublic);
        Check(repositoryField != null, "owner_repository_field_available");
        var previousRepository = (string?)repositoryField!.GetValue(null) ?? "";
        try
        {
            repositoryField.SetValue(null, repository);
            var activeRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            var activeDocument = PcrAxisLibrarySession.Load(startDirectory).ReadActive().Document;
            Check(JToken.DeepEquals(activeRequest, PcrAxisRunner.CreateRequest(activeDocument, catalog)),
                "start_request_uses_active_config");
            Check(((JArray)activeRequest["axis"]!).Count == 2, "start_request_uses_active_axis");
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            count++;
            startSession.Select(configured.Config.Id);
            var switchedRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check(((JArray)switchedRequest["axis"]!).Count == 1, "start_request_follows_switched_config");
            Check((string?)switchedRequest["end_mode"] == PcrAxisRunner.EndModeFull,
                "start_request_defaults_to_full_end_mode");
            // The page-level ending travels into the Start request but never into the
            // document, so the same confirmed axis is sent with a different ending.
            startSession.SetEndMode(PcrAxisRunner.EndModePause01);
            var pauseRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((string?)pauseRequest["end_mode"] == PcrAxisRunner.EndModePause01
                && (string?)pauseRequest["confirmed_for"] == (string?)switchedRequest["confirmed_for"]
                && JToken.DeepEquals(pauseRequest["axis"], switchedRequest["axis"]),
                "start_request_carries_page_end_mode_only");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(pauseRequest), pauseRequest),
                "start_request_end_mode_round_trips");
            startSession.SetEndMode(PcrAxisRunner.EndModeResult);
            var resultRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((string?)resultRequest["end_mode"] == PcrAxisRunner.EndModeResult,
                "start_request_carries_result_end_mode");
            startSession.SetEndMode(PcrAxisRunner.EndModeFull);
            // The starting page/scene travel into the Start request the same way: only
            // the index changes, so the confirmed axis and its confirmation stay exact.
            startSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal);
            // 返时 is optional: a new library without the battle_seconds field (null in
            // memory) starts the standard 90-second flow from either page.
            Check(startSession.BattleSeconds == null
                && !JObject.Parse(File.ReadAllText(PcrAxisLibrarySession.IndexPath(startDirectory)))
                    .ContainsKey("battle_seconds"),
                "formal_new_library_has_no_battle_seconds_field");
            var defaultFormationRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((int?)defaultFormationRequest["battle_seconds"] == 90
                && (bool?)defaultFormationRequest["return_mode"] == false
                && (string?)defaultFormationRequest["start_page"] == PcrAxisRunner.StartPageFormation
                && (string?)defaultFormationRequest["start_scene"] == PcrAxisRunner.StartSceneClanFormal
                && (string?)defaultFormationRequest["confirmed_for"] == (string?)resultRequest["confirmed_for"]
                && JToken.DeepEquals(defaultFormationRequest["axis"], resultRequest["axis"]),
                "formal_unfilled_battle_seconds_request_defaults_to_90");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(defaultFormationRequest), defaultFormationRequest),
                "formal_unfilled_battle_seconds_request_round_trips");
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            count++;
            startSession.SetStartSettings(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneClanFormal);
            var defaultBossDetailRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((int?)defaultBossDetailRequest["battle_seconds"] == 90
                && (string?)defaultBossDetailRequest["start_page"] == PcrAxisRunner.StartPageBossDetail
                && (string?)defaultBossDetailRequest["start_scene"] == PcrAxisRunner.StartSceneClanFormal,
                "formal_unfilled_battle_seconds_allows_boss_detail_standard_flow");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(defaultBossDetailRequest), defaultBossDetailRequest),
                "formal_unfilled_boss_detail_request_round_trips");
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            count++;
            startSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal);
            startSession.SetBattleSeconds(90);
            var explicit130Request = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((int?)explicit130Request["battle_seconds"] == 90
                && (bool?)explicit130Request["return_mode"] == true
                && startSession.BattleSeconds == 90,
                "formal_explicit_130_marks_return_mode");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(explicit130Request), explicit130Request),
                "formal_explicit_130_return_mode_round_trips");
            startSession.SetStartSettings(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneClanFormal);
            RejectStart(() => PcrAxisRunner.CreateStartRequest(startDirectory),
                "formal_explicit_130_boss_detail_request", PcrAxisRunner.BattleSecondsStartPageInvalid);
            startSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal);
            var startSettingsRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((string?)startSettingsRequest["start_page"] == PcrAxisRunner.StartPageFormation
                && (string?)startSettingsRequest["start_scene"] == PcrAxisRunner.StartSceneClanFormal
                && (string?)startSettingsRequest["end_mode"] == PcrAxisRunner.EndModeFull
                && (int?)startSettingsRequest["battle_seconds"] == 90
                && (string?)startSettingsRequest["confirmed_for"] == (string?)resultRequest["confirmed_for"]
                && JToken.DeepEquals(startSettingsRequest["axis"], resultRequest["axis"]),
                "start_request_carries_page_start_settings_only");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(startSettingsRequest), startSettingsRequest),
                "start_request_start_settings_round_trips");
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            count++;
            startSession.SetBattleSeconds(70);
            var returnStartRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((int?)returnStartRequest["battle_seconds"] == 70
                && (string?)returnStartRequest["start_page"] == PcrAxisRunner.StartPageFormation
                && (string?)returnStartRequest["start_scene"] == PcrAxisRunner.StartSceneClanFormal
                && (string?)returnStartRequest["confirmed_for"] == (string?)resultRequest["confirmed_for"]
                && JToken.DeepEquals(returnStartRequest["axis"], resultRequest["axis"]),
                "start_request_carries_return_seconds_only");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(returnStartRequest), returnStartRequest),
                "start_request_return_seconds_round_trips");
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            count++;
            // Simulation is the second clan scene that uses the 返时栏: with the
            // stored T=70 and formation it starts with battle_seconds=70.
            startSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanSimulation);
            var simulationRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((int?)simulationRequest["battle_seconds"] == 70
                && (string?)simulationRequest["start_scene"] == PcrAxisRunner.StartSceneClanSimulation
                && (string?)simulationRequest["start_page"] == PcrAxisRunner.StartPageFormation
                && (string?)simulationRequest["confirmed_for"] == (string?)resultRequest["confirmed_for"],
                "simulation_start_request_carries_return_seconds");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(simulationRequest), simulationRequest),
                "simulation_start_request_round_trips");
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            count++;
            // T=70 simulation from boss_detail is refused like formal.
            startSession.SetStartSettings(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneClanSimulation);
            RejectStart(() => PcrAxisRunner.CreateStartRequest(startDirectory),
                "simulation_return_mode_boss_detail_request", PcrAxisRunner.BattleSecondsStartPageInvalid);
            RejectStart(() => PcrAxisRunner.RequireStartAllowed(startDirectory),
                "simulation_return_mode_boss_detail_start", PcrAxisRunner.BattleSecondsStartPageInvalid);
            // Explicit 130/90 simulation from boss_detail is return mode now, so it
            // is refused; the ordinary simulation is the unfilled field.
            startSession.SetBattleSeconds(90);
            RejectStart(() => PcrAxisRunner.CreateStartRequest(startDirectory),
                "simulation_explicit_130_boss_detail_request", PcrAxisRunner.BattleSecondsStartPageInvalid);
            startSession.ClearBattleSeconds();
            var simulationOrdinary = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((int?)simulationOrdinary["battle_seconds"] == 90
                && (bool?)simulationOrdinary["return_mode"] == false
                && (string?)simulationOrdinary["start_scene"] == PcrAxisRunner.StartSceneClanSimulation
                && (string?)simulationOrdinary["start_page"] == PcrAxisRunner.StartPageBossDetail
                && (string?)simulationOrdinary["confirmed_for"] == (string?)resultRequest["confirmed_for"],
                "simulation_ordinary_90_boss_detail_allowed");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(simulationOrdinary), simulationOrdinary),
                "simulation_ordinary_90_boss_detail_round_trips");
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            count++;
            // Unfilled is allowed for simulation too: the field cleared to null runs
            // the standard 90-second flow from the boss detail page.
            startSession.ClearBattleSeconds();
            Check(startSession.BattleSeconds == null, "simulation_unfilled_battle_seconds_stored_as_null");
            var simulationDefaultRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((int?)simulationDefaultRequest["battle_seconds"] == 90
                && (string?)simulationDefaultRequest["start_page"] == PcrAxisRunner.StartPageBossDetail
                && (string?)simulationDefaultRequest["start_scene"] == PcrAxisRunner.StartSceneClanSimulation
                && (string?)simulationDefaultRequest["confirmed_for"] == (string?)resultRequest["confirmed_for"],
                "simulation_unfilled_battle_seconds_defaults_to_90");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(simulationDefaultRequest), simulationDefaultRequest),
                "simulation_unfilled_90_request_round_trips");
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            count++;
            // Formal return mode from boss_detail is still refused.
            startSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal);
            startSession.SetBattleSeconds(70);
            startSession.SetStartSettings(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneClanFormal);
            RejectStart(() => PcrAxisRunner.CreateStartRequest(startDirectory),
                "return_mode_boss_detail_request", PcrAxisRunner.BattleSecondsStartPageInvalid);
            RejectStart(() => PcrAxisRunner.RequireStartAllowed(startDirectory),
                "return_mode_boss_detail_start", PcrAxisRunner.BattleSecondsStartPageInvalid);
            startSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal);
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            count++;
            // Training scenes ignore any stored T and stay fixed to 90.
            startSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneTraining);
            var trainingRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((int?)trainingRequest["battle_seconds"] == 90
                && (string?)trainingRequest["start_scene"] == PcrAxisRunner.StartSceneTraining
                && (string?)trainingRequest["confirmed_for"] == (string?)resultRequest["confirmed_for"],
                "training_start_request_ignores_stored_battle_seconds");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(trainingRequest), trainingRequest),
                "training_request_with_ignored_stored_value_round_trips");
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            count++;
            startSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal);
            startSession.ClearBattleSeconds();
            PcrAxisRunner.RequireStartAllowed(startDirectory);
            var clearedFormalRequest = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((int?)clearedFormalRequest["battle_seconds"] == 90
                && (string?)clearedFormalRequest["start_scene"] == PcrAxisRunner.StartSceneClanFormal
                && (string?)clearedFormalRequest["start_page"] == PcrAxisRunner.StartPageFormation
                && !JObject.Parse(File.ReadAllText(PcrAxisLibrarySession.IndexPath(startDirectory)))
                    .ContainsKey("battle_seconds"),
                "cleared_formal_battle_seconds_defaults_to_90_without_must_fill");
            count++;
            startSession.SetStartSettings(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneTraining);
            var trainingWithoutReturn = PcrAxisRunner.CreateStartRequest(startDirectory);
            Check((int?)trainingWithoutReturn["battle_seconds"] == 90,
                "training_without_battle_seconds_is_still_fixed_90");
            // A draft active config and a deleted last config both fail closed.
            startSession.Create("草稿配置", new PcrAxisDocument(), catalog);
            RejectStart(() => PcrAxisRunner.CreateStartRequest(startDirectory),
                "draft_active_config_rejected", PcrAxisRunner.ConfigRequired);
            RejectStart(() => PcrAxisRunner.RequireStartAllowed(startDirectory),
                "draft_active_config_requires_confirmation", PcrAxisRunner.ConfigRequired);
            var refusedDirectory = DirectoryOf("start-speed");
            var refused = PcrAxisLibrarySession.Load(refusedDirectory);
            var refusedConfig = refused.Create("四倍速", new PcrAxisDocument(), catalog);
            var refusedDocument = Valid();
            refusedDocument.BattleSpeed = 4;
            refused.SaveActive(refusedDocument, refusedConfig.Stamp, true, catalog);
            RejectStart(() => PcrAxisRunner.RequireStartAllowed(refusedDirectory),
                "library_speed_four_rejected", PcrAxisRunner.SpeedUnsupported);
            refused.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanSimulation);
            refused.SetBattleSeconds(70);
            RejectStart(() => PcrAxisRunner.RequireStartAllowed(refusedDirectory),
                "simulation_speed_four_rejected", PcrAxisRunner.SpeedUnsupported);
            var lateDirectory = DirectoryOf("start-late");
            var late = PcrAxisLibrarySession.Load(lateDirectory);
            var lateConfig = late.Create("晚轴", new PcrAxisDocument(), catalog);
            var lateDocument = Valid();
            lateDocument.Axis = new List<PcrAxisStep>
            {
                new() { RemainingSeconds = 86, UnitId = team[0], Action = PcrAxisRunner.UbAction }
            };
            late.SaveActive(lateDocument, lateConfig.Stamp, true, catalog);
            RejectStart(() => PcrAxisRunner.RequireStartAllowed(lateDirectory),
                "library_late_step_rejected", PcrAxisRunner.StepSecondsUnsupported);
            late.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanSimulation);
            late.SetBattleSeconds(70);
            RejectStart(() => PcrAxisRunner.RequireStartAllowed(lateDirectory),
                "simulation_late_step_rejected", PcrAxisRunner.StepSecondsUnsupported);
            var legacyStartDirectory = DirectoryOf("start-legacy");
            PcrAxisRunner.Save(Valid(), PcrAxisRunner.StatePath(legacyStartDirectory), null, true, catalog);
            var legacySession = PcrAxisLibrarySession.Load(legacyStartDirectory);
            Check(legacySession.StartScene == PcrAxisRunner.DefaultStartScene,
                "legacy_start_requires_scene_selection");
            legacySession.SetStartSettings(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneTraining);
            var legacyRequest = PcrAxisRunner.CreateStartRequest(legacyStartDirectory);
            Check((string?)legacyRequest["kind"] == PcrAxisRunner.Kind, "legacy_start_still_works");
            PcrAxisRunner.RequireStartAllowed(legacyStartDirectory);
            count++;
            // Simulation return mode: T=70 from formation is allowed; T=6 with no
            // executable row is refused before any request/input.
            var returnSimulationDirectory = DirectoryOf("start-return-simulation");
            var returnSimulation = PcrAxisLibrarySession.Load(returnSimulationDirectory);
            var returnSimulationConfig = returnSimulation.Create("模拟战返时", new PcrAxisDocument(), catalog);
            returnSimulation.SaveActive(Valid(), returnSimulationConfig.Stamp, true, catalog);
            returnSimulation.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanSimulation);
            var firstSimulationRequest = PcrAxisRunner.CreateStartRequest(returnSimulationDirectory);
            Check((int?)firstSimulationRequest["battle_seconds"] == 90
                && (string?)firstSimulationRequest["start_scene"] == PcrAxisRunner.StartSceneClanSimulation
                && (string?)firstSimulationRequest["start_page"] == PcrAxisRunner.StartPageFormation,
                "simulation_unfilled_at_first_start_defaults_to_90");
            PcrAxisRunner.RequireStartAllowed(returnSimulationDirectory);
            count++;
            returnSimulation.SetBattleSeconds(70);
            var returnSimulationRequest = PcrAxisRunner.CreateStartRequest(returnSimulationDirectory);
            Check((int?)returnSimulationRequest["battle_seconds"] == 70
                && (string?)returnSimulationRequest["start_scene"] == PcrAxisRunner.StartSceneClanSimulation
                && (string?)returnSimulationRequest["start_page"] == PcrAxisRunner.StartPageFormation,
                "simulation_return_70_formation_request_allowed");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(returnSimulationRequest), returnSimulationRequest),
                "simulation_return_70_request_round_trips");
            PcrAxisRunner.RequireStartAllowed(returnSimulationDirectory);
            count++;
            var zeroSimulationDirectory = DirectoryOf("start-zero-simulation");
            var zeroSimulation = PcrAxisLibrarySession.Load(zeroSimulationDirectory);
            var zeroSimulationConfig = zeroSimulation.Create("模拟战零步", new PcrAxisDocument(), catalog);
            var zeroSimulationDocument = Valid();
            zeroSimulationDocument.Axis = new List<PcrAxisStep>
            {
                new() { RemainingSeconds = 80, UnitId = team[0], Action = PcrAxisRunner.UbAction },
                new() { RemainingSeconds = 10, UnitId = team[1], Action = PcrAxisRunner.UbAction }
            };
            zeroSimulation.SaveActive(zeroSimulationDocument, zeroSimulationConfig.Stamp, true, catalog);
            zeroSimulation.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanSimulation);
            zeroSimulation.SetBattleSeconds(6);
            RejectStart(() => PcrAxisRunner.CreateStartRequest(zeroSimulationDirectory),
                "simulation_zero_executable_request", PcrAxisRunner.NoExecutableSteps);
            RejectStart(() => PcrAxisRunner.RequireStartAllowed(zeroSimulationDirectory),
                "simulation_zero_executable_start", PcrAxisRunner.NoExecutableSteps);
            zeroSimulation.SetBattleSeconds(90);
            var zeroSimulationOrdinary = PcrAxisRunner.CreateStartRequest(zeroSimulationDirectory);
            Check((int?)zeroSimulationOrdinary["battle_seconds"] == 90
                && (bool?)zeroSimulationOrdinary["return_mode"] == true,
                "simulation_explicit_130_return_mode_request_allowed");
            zeroSimulation.ClearBattleSeconds();
            var zeroSimulationUnfilled = PcrAxisRunner.CreateStartRequest(zeroSimulationDirectory);
            Check((int?)zeroSimulationUnfilled["battle_seconds"] == 90
                && (bool?)zeroSimulationUnfilled["return_mode"] == false,
                "simulation_zero_executable_unfilled_90_request_allowed");
            PcrAxisRunner.RequireStartAllowed(zeroSimulationDirectory);
            count++;
            // An index that explicitly stores battle_seconds: null reads as unfilled
            // too; formal and simulation both build the standard 90-second request.
            // Subsequent index writes still omit the field instead of writing null.
            var nullBattleDirectory = DirectoryOf("start-null-battle-seconds");
            var nullBattle = PcrAxisLibrarySession.Load(nullBattleDirectory);
            var nullBattleConfig = nullBattle.Create("返时空值", new PcrAxisDocument(), catalog);
            nullBattle.SaveActive(Valid(), nullBattleConfig.Stamp, true, catalog);
            nullBattle.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal);
            var nullBattleIndexPath = PcrAxisLibrarySession.IndexPath(nullBattleDirectory);
            var nullBattleIndex = JObject.Parse(File.ReadAllText(nullBattleIndexPath));
            nullBattleIndex["battle_seconds"] = JValue.CreateNull();
            File.WriteAllText(nullBattleIndexPath, nullBattleIndex.ToString(Formatting.Indented),
                new UTF8Encoding(false));
            var nullBattleReloaded = PcrAxisLibrarySession.Load(nullBattleDirectory);
            Check(nullBattleReloaded.BattleSeconds == null
                && nullBattleReloaded.StartScene == PcrAxisRunner.StartSceneClanFormal
                && nullBattleReloaded.StartPage == PcrAxisRunner.StartPageFormation,
                "index_explicit_null_battle_seconds_reads_unfilled");
            var nullFormalRequest = PcrAxisRunner.CreateStartRequest(nullBattleDirectory);
            Check((int?)nullFormalRequest["battle_seconds"] == 90
                && (string?)nullFormalRequest["start_scene"] == PcrAxisRunner.StartSceneClanFormal
                && (string?)nullFormalRequest["start_page"] == PcrAxisRunner.StartPageFormation,
                "index_null_battle_seconds_formal_defaults_to_90");
            Check(JToken.DeepEquals(PcrAxisRunner.RequireRequest(nullFormalRequest), nullFormalRequest),
                "index_null_battle_seconds_formal_request_round_trips");
            PcrAxisRunner.RequireStartAllowed(nullBattleDirectory);
            count++;
            nullBattleReloaded.SetStartSettings(PcrAxisRunner.StartPageBossDetail,
                PcrAxisRunner.StartSceneClanSimulation);
            Check(!JObject.Parse(File.ReadAllText(nullBattleIndexPath)).ContainsKey("battle_seconds"),
                "null_battle_seconds_is_omitted_on_next_index_write");
            var nullSimulationRequest = PcrAxisRunner.CreateStartRequest(nullBattleDirectory);
            Check((int?)nullSimulationRequest["battle_seconds"] == 90
                && (string?)nullSimulationRequest["start_scene"] == PcrAxisRunner.StartSceneClanSimulation
                && (string?)nullSimulationRequest["start_page"] == PcrAxisRunner.StartPageBossDetail,
                "index_null_battle_seconds_simulation_defaults_to_90");
            PcrAxisRunner.RequireStartAllowed(nullBattleDirectory);
            count++;
        }
        finally { repositoryField.SetValue(null, previousRepository); }
        Check(configuredStamp.Length == 64 && configured.Config.Name == "主配置", "configured_stamp_available");

        // 7. Config paths are built from validated 16-hex ids only.
        Check(PcrAxisLibrarySession.ConfigPath(emptyDirectory, "abcdef0123456789")
            .EndsWith("abcdef0123456789.json", StringComparison.Ordinal), "config_path_uses_id");
        RejectData(() => PcrAxisLibrarySession.ConfigPath(emptyDirectory, "../escape"), "config_path_rejects_traversal");
        RejectData(() => PcrAxisLibrarySession.ConfigPath(emptyDirectory, "ABCDEF0123456789"), "config_path_rejects_uppercase");

        // 8. The ending lives only in the index: it defaults to 全流程, is validated
        // fail-closed, never edits a document, and survives create/rename/select/delete.
        var endModeDirectory = DirectoryOf("end-mode");
        var endSession = PcrAxisLibrarySession.Load(endModeDirectory);
        Check(endSession.EndMode == PcrAxisRunner.EndModeFull, "end_mode_defaults_to_full");
        var endFirst = endSession.Create("结尾配置", new PcrAxisDocument(), catalog);
        var endFirstPath = PcrAxisLibrarySession.ConfigPath(endModeDirectory, endFirst.Config.Id);
        var endFirstBytes = File.ReadAllBytes(endFirstPath);
        var endIndex = JObject.Parse(File.ReadAllText(PcrAxisLibrarySession.IndexPath(endModeDirectory)));
        Check((int)endIndex["version"]! == 1
            && (string?)endIndex["end_mode"] == PcrAxisRunner.EndModeFull
            && endIndex.Properties().Select(property => property.Name).ToHashSet(StringComparer.Ordinal)
                .SetEquals(new[] { "version", "active", "configs", "start_page", "start_scene", "end_mode" }),
            "index_records_end_mode_without_version_bump");
        // The starting settings are written explicitly and the scene starts unset.
        Check((string?)endIndex["start_page"] == PcrAxisRunner.DefaultStartPage
            && (string?)endIndex["start_scene"] == PcrAxisRunner.DefaultStartScene,
            "index_records_start_settings_without_version_bump");
        RejectData(() => endSession.SetEndMode("bogus"), "end_mode_rejects_unknown_value");
        RejectData(() => endSession.SetEndMode(null), "end_mode_rejects_null");
        RejectData(() => endSession.SetEndMode("FULL"), "end_mode_rejects_wrong_case");
        Check(PcrAxisLibrarySession.Load(endModeDirectory).EndMode == PcrAxisRunner.EndModeFull,
            "rejected_end_mode_keeps_stored_value");
        endSession.SetEndMode(PcrAxisRunner.EndModePause01);
        Check(endSession.EndMode == PcrAxisRunner.EndModePause01
            && PcrAxisLibrarySession.Load(endModeDirectory).EndMode == PcrAxisRunner.EndModePause01,
            "end_mode_persists_across_sessions");
        Check(File.ReadAllBytes(endFirstPath).SequenceEqual(endFirstBytes),
            "end_mode_change_never_edits_document");
        endSession.Rename(endFirst.Config.Id, "结尾配置改名");
        Check(PcrAxisLibrarySession.Load(endModeDirectory).EndMode == PcrAxisRunner.EndModePause01,
            "rename_keeps_end_mode");
        var endSecond = endSession.Create("第二个配置", new PcrAxisDocument(), catalog);
        Check(endSession.EndMode == PcrAxisRunner.EndModePause01
            && PcrAxisLibrarySession.Load(endModeDirectory).EndMode == PcrAxisRunner.EndModePause01,
            "create_keeps_end_mode");
        endSession.Select(endFirst.Config.Id);
        Check(PcrAxisLibrarySession.Load(endModeDirectory).EndMode == PcrAxisRunner.EndModePause01,
            "select_keeps_end_mode");
        endSession.Delete(endSecond.Config.Id);
        Check(endSession.EndMode == PcrAxisRunner.EndModePause01
            && PcrAxisLibrarySession.Load(endModeDirectory).EndMode == PcrAxisRunner.EndModePause01,
            "delete_keeps_end_mode");
        // An old index without the field still loads, and a session that was written by
        // this transition keeps the value rather than silently reverting it.
        var oldEndDirectory = DirectoryOf("end-mode-old");
        Directory.CreateDirectory(PcrAxisLibrarySession.DirectoryPath(oldEndDirectory));
        File.WriteAllText(PcrAxisLibrarySession.IndexPath(oldEndDirectory),
            "{\"version\":1,\"active\":null,\"configs\":[]}", new UTF8Encoding(false));
        var oldEndSession = PcrAxisLibrarySession.Load(oldEndDirectory);
        Check(oldEndSession.EndMode == PcrAxisRunner.EndModeFull, "old_index_reads_as_full_end_mode");
        oldEndSession.SetEndMode(PcrAxisRunner.EndModeResult);
        Check(PcrAxisLibrarySession.Load(oldEndDirectory).EndMode == PcrAxisRunner.EndModeResult,
            "old_index_upgrades_to_explicit_end_mode");
        oldEndSession.SetEndMode(PcrAxisRunner.EndModeFull);
        Check(File.ReadAllText(PcrAxisLibrarySession.IndexPath(oldEndDirectory))
            .Contains("\"end_mode\": \"full\"", StringComparison.Ordinal), "end_mode_full_is_written_explicitly");

        // 9. The starting page/scene are page-level settings like the ending: the
        // scene starts unset and must be chosen manually, unknown values are rejected
        // before writing, saving is immediate, never edits a document, and survives
        // create/rename/select/delete.
        var startSettingsDirectory = DirectoryOf("start-settings");
        var startSettings = PcrAxisLibrarySession.Load(startSettingsDirectory);
        Check(startSettings.StartPage == PcrAxisRunner.DefaultStartPage
            && startSettings.StartScene == PcrAxisRunner.DefaultStartScene,
            "start_settings_default_to_boss_detail_and_auto");
        var startConfig = startSettings.Create("开始配置", new PcrAxisDocument(), catalog);
        var startConfigPath = PcrAxisLibrarySession.ConfigPath(startSettingsDirectory, startConfig.Config.Id);
        var startConfigBytes = File.ReadAllBytes(startConfigPath);
        var startIndex = JObject.Parse(File.ReadAllText(PcrAxisLibrarySession.IndexPath(startSettingsDirectory)));
        Check((int)startIndex["version"]! == 1
            && (string?)startIndex["start_page"] == PcrAxisRunner.StartPageBossDetail
            && (string?)startIndex["start_scene"] == PcrAxisRunner.DefaultStartScene,
            "new_index_writes_start_settings_explicitly");
        RejectData(() => startSettings.SetStartSettings("detail", PcrAxisRunner.StartSceneTraining),
            "start_settings_reject_unknown_page");
        RejectData(() => startSettings.SetStartSettings(null, PcrAxisRunner.StartSceneTraining),
            "start_settings_reject_null_page");
        RejectData(() => startSettings.SetStartSettings(PcrAxisRunner.StartPageFormation, "clan"),
            "start_settings_reject_unknown_scene");
        RejectData(() => startSettings.SetStartSettings(PcrAxisRunner.StartPageFormation, null),
            "start_settings_reject_null_scene");
        RejectData(() => startSettings.SetStartSettings("BOSS_DETAIL", PcrAxisRunner.StartSceneTraining),
            "start_settings_reject_wrong_case");
        RejectData(() => startSettings.SetStartSettings(PcrAxisRunner.StartPageFormation,
                PcrAxisRunner.LegacyStartSceneAuto),
            "start_settings_reject_legacy_auto_scene");
        Check(PcrAxisLibrarySession.Load(startSettingsDirectory).StartPage == PcrAxisRunner.DefaultStartPage
            && PcrAxisLibrarySession.Load(startSettingsDirectory).StartScene == PcrAxisRunner.DefaultStartScene,
            "rejected_start_settings_keep_stored_values");
        startSettings.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal);
        var reloadedStart = PcrAxisLibrarySession.Load(startSettingsDirectory);
        Check(startSettings.StartPage == PcrAxisRunner.StartPageFormation
            && startSettings.StartScene == PcrAxisRunner.StartSceneClanFormal
            && reloadedStart.StartPage == PcrAxisRunner.StartPageFormation
            && reloadedStart.StartScene == PcrAxisRunner.StartSceneClanFormal,
            "start_settings_persist_across_sessions");
        Check(File.ReadAllBytes(startConfigPath).SequenceEqual(startConfigBytes),
            "start_settings_change_never_edits_document");
        startSettings.Rename(startConfig.Config.Id, "开始配置改名");
        Check(PcrAxisLibrarySession.Load(startSettingsDirectory).StartPage == PcrAxisRunner.StartPageFormation,
            "rename_keeps_start_settings");
        var startSecond = startSettings.Create("第二个开始配置", new PcrAxisDocument(), catalog);
        Check(startSettings.StartPage == PcrAxisRunner.StartPageFormation
            && PcrAxisLibrarySession.Load(startSettingsDirectory).StartScene == PcrAxisRunner.StartSceneClanFormal,
            "create_keeps_start_settings");
        startSettings.SetStartSettings(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneTrainingGround);
        var changedStartIndex = JObject.Parse(File.ReadAllText(PcrAxisLibrarySession.IndexPath(startSettingsDirectory)));
        Check((string?)changedStartIndex["start_page"] == PcrAxisRunner.StartPageBossDetail
            && (string?)changedStartIndex["start_scene"] == PcrAxisRunner.StartSceneTrainingGround,
            "start_settings_written_explicitly");
        startSettings.Select(startConfig.Config.Id);
        Check(PcrAxisLibrarySession.Load(startSettingsDirectory).StartScene == PcrAxisRunner.StartSceneTrainingGround,
            "select_keeps_start_settings");
        startSettings.Delete(startSecond.Config.Id);
        Check(startSettings.StartPage == PcrAxisRunner.StartPageBossDetail
            && PcrAxisLibrarySession.Load(startSettingsDirectory).StartScene == PcrAxisRunner.StartSceneTrainingGround,
            "delete_keeps_start_settings");
        // A selection equal to the stored values must not rewrite the index.
        var beforeNoopBytes = File.ReadAllBytes(PcrAxisLibrarySession.IndexPath(startSettingsDirectory));
        startSettings.SetStartSettings(PcrAxisRunner.StartPageBossDetail, PcrAxisRunner.StartSceneTrainingGround);
        Check(File.ReadAllBytes(PcrAxisLibrarySession.IndexPath(startSettingsDirectory)).SequenceEqual(beforeNoopBytes),
            "unchanged_start_settings_do_not_rewrite_index");
        // An old index without the scene still loads as unselected, the legacy "auto"
        // value also migrates to unselected, and the next manual choice writes explicitly.
        var oldStartDirectory = DirectoryOf("start-settings-old");
        Directory.CreateDirectory(PcrAxisLibrarySession.DirectoryPath(oldStartDirectory));
        File.WriteAllText(PcrAxisLibrarySession.IndexPath(oldStartDirectory),
            "{\"version\":1,\"active\":null,\"configs\":[]}", new UTF8Encoding(false));
        var oldStartSession = PcrAxisLibrarySession.Load(oldStartDirectory);
        Check(oldStartSession.StartPage == PcrAxisRunner.StartPageBossDetail
            && oldStartSession.StartScene == PcrAxisRunner.DefaultStartScene,
            "old_index_reads_as_boss_detail_and_unselected_scene");
        File.WriteAllText(PcrAxisLibrarySession.IndexPath(oldStartDirectory),
            "{\"version\":1,\"active\":null,\"configs\":[],\"start_scene\":\"auto\"}",
            new UTF8Encoding(false));
        var autoStartSession = PcrAxisLibrarySession.Load(oldStartDirectory);
        Check(autoStartSession.StartScene == PcrAxisRunner.StartSceneUnset,
            "legacy_auto_scene_migrates_to_unselected");
        RejectData(() => PcrAxisRunner.RequireStartScene(autoStartSession.StartScene),
            "unselected_scene_blocks_start");
        autoStartSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneTraining);
        oldStartSession = PcrAxisLibrarySession.Load(oldStartDirectory);
        oldStartSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneTraining);
        var oldStartText = File.ReadAllText(PcrAxisLibrarySession.IndexPath(oldStartDirectory));
        Check(PcrAxisLibrarySession.Load(oldStartDirectory).StartPage == PcrAxisRunner.StartPageFormation
            && PcrAxisLibrarySession.Load(oldStartDirectory).StartScene == PcrAxisRunner.StartSceneTraining
            && oldStartText.Contains("\"start_page\": \"formation\"", StringComparison.Ordinal)
            && oldStartText.Contains("\"start_scene\": \"training\"", StringComparison.Ordinal),
            "old_index_upgrades_to_explicit_start_settings");
        // Malformed start fields are rejected before anything is trusted.
        var shapeStartDirectory = DirectoryOf("start-settings-shape");
        Directory.CreateDirectory(PcrAxisLibrarySession.DirectoryPath(shapeStartDirectory));
        var shapeStartIndex = PcrAxisLibrarySession.IndexPath(shapeStartDirectory);
        File.WriteAllText(shapeStartIndex, "{\"version\":1,\"active\":null,\"configs\":[],\"start_page\":\"detail\"}",
            new UTF8Encoding(false));
        RejectData(() => PcrAxisLibrarySession.Load(shapeStartDirectory), "index_unknown_start_page");
        File.WriteAllText(shapeStartIndex, "{\"version\":1,\"active\":null,\"configs\":[],\"start_scene\":\"clan\"}",
            new UTF8Encoding(false));
        RejectData(() => PcrAxisLibrarySession.Load(shapeStartDirectory), "index_unknown_start_scene");
        File.WriteAllText(shapeStartIndex, "{\"version\":1,\"active\":null,\"configs\":[],\"start_page\":1}",
            new UTF8Encoding(false));
        RejectData(() => PcrAxisLibrarySession.Load(shapeStartDirectory), "index_non_string_start_page");
        File.WriteAllText(shapeStartIndex, "{\"version\":1,\"active\":null,\"configs\":[],\"start_scene\":null}",
            new UTF8Encoding(false));
        RejectData(() => PcrAxisLibrarySession.Load(shapeStartDirectory), "index_non_string_start_scene");

        // 10. 返时 is optional page-level state in the index: missing = unfilled,
        // present must be an integer 6..90, saving is immediate, never edits a
        // document, survives every other index write, stale sessions are refused,
        // and the run-end helper removes the field while keeping other settings.
        var returnDirectory = DirectoryOf("return-time");
        var returnSession = PcrAxisLibrarySession.Load(returnDirectory);
        Check(returnSession.BattleSeconds == null, "battle_seconds_defaults_to_unfilled");
        var returnFirst = returnSession.Create("返时配置", new PcrAxisDocument(), catalog);
        var returnFirstPath = PcrAxisLibrarySession.ConfigPath(returnDirectory, returnFirst.Config.Id);
        returnSession.SaveActive(Valid(), returnFirst.Stamp, true, catalog);
        var returnDocBytes = File.ReadAllBytes(returnFirstPath);
        var returnIndexPath = PcrAxisLibrarySession.IndexPath(returnDirectory);
        var returnIndex = JObject.Parse(File.ReadAllText(returnIndexPath));
        Check(!returnIndex.ContainsKey("battle_seconds")
            && returnIndex.Properties().Select(property => property.Name).ToHashSet(StringComparer.Ordinal)
                .SetEquals(new[] { "version", "active", "configs", "start_page", "start_scene", "end_mode" }),
            "unfilled_battle_seconds_is_absent_from_index");
        // Invalid values are rejected before anything is written.
        var noBattleBytes = File.ReadAllBytes(returnIndexPath);
        foreach (var badSeconds in new[] { 5, 0, -1, 91, 130, int.MaxValue })
        {
            RejectData(() => returnSession.SetBattleSeconds(badSeconds), "battle_seconds_out_of_range_" + badSeconds);
        }
        Check(File.ReadAllBytes(returnIndexPath).SequenceEqual(noBattleBytes)
            && returnSession.BattleSeconds == null, "rejected_battle_seconds_never_write_index");
        returnSession.SetBattleSeconds(70);
        var returnReloaded = PcrAxisLibrarySession.Load(returnDirectory);
        Check(returnSession.BattleSeconds == 70 && returnReloaded.BattleSeconds == 70,
            "battle_seconds_persists_across_sessions");
        returnIndex = JObject.Parse(File.ReadAllText(returnIndexPath));
        Check(returnIndex["battle_seconds"]?.Type == JTokenType.Integer && (int)returnIndex["battle_seconds"]! == 70,
            "battle_seconds_written_as_index_integer");
        Check(File.ReadAllBytes(returnFirstPath).SequenceEqual(returnDocBytes),
            "battle_seconds_change_never_edits_document");
        // Setting the same value must not rewrite the index.
        var filledBytes = File.ReadAllBytes(returnIndexPath);
        returnSession.SetBattleSeconds(70);
        Check(File.ReadAllBytes(returnIndexPath).SequenceEqual(filledBytes),
            "unchanged_battle_seconds_does_not_rewrite_index");
        // Other page-level settings and every config transition keep battle_seconds.
        returnSession.SetEndMode(PcrAxisRunner.EndModePause01);
        returnSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal);
        Check(PcrAxisLibrarySession.Load(returnDirectory).BattleSeconds == 70
            && PcrAxisLibrarySession.Load(returnDirectory).EndMode == PcrAxisRunner.EndModePause01
            && PcrAxisLibrarySession.Load(returnDirectory).StartPage == PcrAxisRunner.StartPageFormation
            && PcrAxisLibrarySession.Load(returnDirectory).StartScene == PcrAxisRunner.StartSceneClanFormal,
            "other_settings_keep_battle_seconds");
        returnSession.Rename(returnFirst.Config.Id, "返时配置改名");
        Check(PcrAxisLibrarySession.Load(returnDirectory).BattleSeconds == 70, "rename_keeps_battle_seconds");
        var returnSecond = returnSession.Create("第二个返时配置", new PcrAxisDocument(), catalog);
        Check(PcrAxisLibrarySession.Load(returnDirectory).BattleSeconds == 70, "create_keeps_battle_seconds");
        returnSession.Select(returnFirst.Config.Id);
        Check(PcrAxisLibrarySession.Load(returnDirectory).BattleSeconds == 70, "select_keeps_battle_seconds");
        returnSession.Delete(returnSecond.Config.Id);
        Check(PcrAxisLibrarySession.Load(returnDirectory).BattleSeconds == 70, "delete_keeps_battle_seconds");
        Check(File.ReadAllBytes(returnFirstPath).SequenceEqual(returnDocBytes),
            "other_index_writes_never_edit_document");
        returnSession.SetBattleSeconds(6);
        Check(PcrAxisLibrarySession.Load(returnDirectory).BattleSeconds == 6, "battle_seconds_minimum_6_persists");
        returnSession.SetBattleSeconds(90);
        Check(PcrAxisLibrarySession.Load(returnDirectory).BattleSeconds == 90, "battle_seconds_maximum_90_persists");
        // Clearing removes the field and keeps every other page-level setting.
        returnSession.ClearBattleSeconds();
        var clearedIndex = JObject.Parse(File.ReadAllText(returnIndexPath));
        Check(PcrAxisLibrarySession.Load(returnDirectory).BattleSeconds == null
            && !clearedIndex.ContainsKey("battle_seconds")
            && (string?)clearedIndex["end_mode"] == PcrAxisRunner.EndModePause01
            && (string?)clearedIndex["start_page"] == PcrAxisRunner.StartPageFormation
            && (string?)clearedIndex["start_scene"] == PcrAxisRunner.StartSceneClanFormal
            && (string?)clearedIndex["active"] == returnFirst.Config.Id,
            "clear_battle_seconds_removes_only_the_field");
        var clearedBytes = File.ReadAllBytes(returnIndexPath);
        returnSession.ClearBattleSeconds();
        Check(File.ReadAllBytes(returnIndexPath).SequenceEqual(clearedBytes),
            "clearing_unfilled_battle_seconds_does_not_rewrite_index");
        // Malformed index shapes fail closed.
        var returnShapeDirectory = DirectoryOf("return-time-shape");
        Directory.CreateDirectory(PcrAxisLibrarySession.DirectoryPath(returnShapeDirectory));
        var returnShapeIndex = PcrAxisLibrarySession.IndexPath(returnShapeDirectory);
        void RejectReturnIndex(string name, string json)
        {
            File.WriteAllText(returnShapeIndex, json, new UTF8Encoding(false));
            RejectData(() => PcrAxisLibrarySession.Load(returnShapeDirectory), "index_battle_seconds_" + name);
        }
        RejectReturnIndex("string", "{\"version\":1,\"active\":null,\"configs\":[],\"battle_seconds\":\"70\"}");
        RejectReturnIndex("fraction", "{\"version\":1,\"active\":null,\"configs\":[],\"battle_seconds\":70.5}");
        RejectReturnIndex("bool", "{\"version\":1,\"active\":null,\"configs\":[],\"battle_seconds\":true}");
        RejectReturnIndex("below_min", "{\"version\":1,\"active\":null,\"configs\":[],\"battle_seconds\":5}");
        RejectReturnIndex("above_max", "{\"version\":1,\"active\":null,\"configs\":[],\"battle_seconds\":91}");
        RejectReturnIndex("overflow", "{\"version\":1,\"active\":null,\"configs\":[],\"battle_seconds\":99999999999999999999}");
        // An explicit JSON null is the unfilled state, just like a missing field.
        File.WriteAllText(returnShapeIndex, "{\"version\":1,\"active\":null,\"configs\":[],\"battle_seconds\":null}",
            new UTF8Encoding(false));
        Check(PcrAxisLibrarySession.Load(returnShapeDirectory).BattleSeconds == null,
            "index_battle_seconds_null_reads_unfilled");
        File.WriteAllText(returnShapeIndex, "{\"version\":1,\"active\":null,\"configs\":[],\"battle_seconds\":70}",
            new UTF8Encoding(false));
        Check(PcrAxisLibrarySession.Load(returnShapeDirectory).BattleSeconds == 70,
            "index_battle_seconds_integer_loads");
        // Old index without the field reads as unfilled.
        var oldReturnDirectory = DirectoryOf("return-time-old");
        Directory.CreateDirectory(PcrAxisLibrarySession.DirectoryPath(oldReturnDirectory));
        File.WriteAllText(PcrAxisLibrarySession.IndexPath(oldReturnDirectory),
            "{\"version\":1,\"active\":null,\"configs\":[]}", new UTF8Encoding(false));
        Check(PcrAxisLibrarySession.Load(oldReturnDirectory).BattleSeconds == null,
            "old_index_without_battle_seconds_reads_unfilled");

        // Run-end helper: loads fresh under the lock, removes the field and keeps
        // other page settings even when another session changed them meanwhile.
        var runEndDirectory = DirectoryOf("return-time-run-end");
        var runEndSession = PcrAxisLibrarySession.Load(runEndDirectory);
        var runEndConfig = runEndSession.Create("结束清空", new PcrAxisDocument(), catalog);
        runEndSession.SaveActive(Valid(), runEndConfig.Stamp, true, catalog);
        runEndSession.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanFormal);
        runEndSession.SetBattleSeconds(70);
        PcrAxisLibrarySession.Load(runEndDirectory).SetEndMode(PcrAxisRunner.EndModePause01);
        Check(PcrAxisLibrarySession.ClearBattleSecondsAfterRun(runEndDirectory), "run_end_helper_removes_battle_seconds");
        var runEndReloaded = PcrAxisLibrarySession.Load(runEndDirectory);
        var runEndIndex = JObject.Parse(File.ReadAllText(PcrAxisLibrarySession.IndexPath(runEndDirectory)));
        Check(runEndReloaded.BattleSeconds == null && !runEndIndex.ContainsKey("battle_seconds")
            && runEndReloaded.EndMode == PcrAxisRunner.EndModePause01
            && runEndReloaded.StartPage == PcrAxisRunner.StartPageFormation
            && runEndReloaded.StartScene == PcrAxisRunner.StartSceneClanFormal
            && runEndReloaded.ActiveId == runEndConfig.Config.Id,
            "run_end_helper_preserves_other_page_settings");
        var runEndBytes = File.ReadAllBytes(PcrAxisLibrarySession.IndexPath(runEndDirectory));
        Check(!PcrAxisLibrarySession.ClearBattleSecondsAfterRun(runEndDirectory)
            && File.ReadAllBytes(PcrAxisLibrarySession.IndexPath(runEndDirectory)).SequenceEqual(runEndBytes),
            "run_end_helper_without_value_writes_nothing");
        var runEndEmpty = DirectoryOf("return-time-run-end-empty");
        Check(!PcrAxisLibrarySession.ClearBattleSecondsAfterRun(runEndEmpty)
            && !Directory.Exists(PcrAxisLibrarySession.DirectoryPath(runEndEmpty)),
            "run_end_helper_without_library_writes_nothing");
        // Simulation runs clear through the same helper and keep the simulation scene.
        var simulationRunEndDirectory = DirectoryOf("return-time-run-end-simulation");
        var simulationRunEnd = PcrAxisLibrarySession.Load(simulationRunEndDirectory);
        var simulationRunEndConfig = simulationRunEnd.Create("模拟战结束清空", new PcrAxisDocument(), catalog);
        simulationRunEnd.SaveActive(Valid(), simulationRunEndConfig.Stamp, true, catalog);
        simulationRunEnd.SetStartSettings(PcrAxisRunner.StartPageFormation, PcrAxisRunner.StartSceneClanSimulation);
        simulationRunEnd.SetBattleSeconds(70);
        Check(PcrAxisLibrarySession.ClearBattleSecondsAfterRun(simulationRunEndDirectory),
            "simulation_run_end_helper_removes_battle_seconds");
        var simulationRunEndReloaded = PcrAxisLibrarySession.Load(simulationRunEndDirectory);
        Check(simulationRunEndReloaded.BattleSeconds == null
            && simulationRunEndReloaded.StartScene == PcrAxisRunner.StartSceneClanSimulation
            && simulationRunEndReloaded.ActiveId == simulationRunEndConfig.Config.Id
            && !File.ReadAllText(PcrAxisLibrarySession.IndexPath(simulationRunEndDirectory))
                .Contains("battle_seconds", StringComparison.Ordinal),
            "simulation_run_end_clears_only_battle_seconds");

        Check(PcrAlphaOwner.ControllerCreations == 0 && PcrAlphaOwner.AgentCreations == 0
            && PcrAlphaOwner.Grants == 0 && PcrAlphaOwner.SessionCreations == 0,
            "library_checks_create_no_controller_agent_grant_or_session");
        Console.WriteLine($"Axis library checks passed: {count}; fixture={root}; controller/agent/grant/session starts=0");
    }
}
