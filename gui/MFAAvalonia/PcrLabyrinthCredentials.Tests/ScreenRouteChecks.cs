using System;
using System.IO;
using System.Linq;
using MFAAvalonia.Configuration;
using MFAAvalonia.Pcr;
using MFAAvalonia.ViewModels.Pages;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

internal static class ScreenRouteChecks
{
    internal static void Run(string repository, Func<InstanceConfiguration, TaskQueueViewModel> owner,
        Action<bool, string> check)
    {
        const string flag = "PCR_LABYRINTH_SCREEN_CANDIDATE";
        var previous = Environment.GetEnvironmentVariable(flag);
        var adbPath = Path.Combine(repository, ".runtime", "fixture-adb.exe");
        const string serial = "127.0.0.1:5555";
        PcrLabyrinthCharacterCatalog.UseRepositoryRoot(repository);
        PcrLabyrinthEventCatalog.UseRepositoryRoot(repository);
        PcrLabyrinthSettings Load(string profile) => new(owner(new InstanceConfiguration(profile)));
        PcrLabyrinthSettings LoadPartial(string profile, JObject saved)
        {
            new InstanceConfiguration(profile).SetValueAndPersist(PcrLabyrinthSettings.Key, saved.ToString(Formatting.None));
            return Load(profile);
        }
        JObject Request(PcrLabyrinthSettings settings) => settings.BuildStartRequest(adbPath, serial, false, true);
        try
        {
            Environment.SetEnvironmentVariable(flag, null);
            var fresh = Load("fresh-screen-routing-check");
            check(!fresh.UseScreenRoute && !fresh.CanSwitchToScreen && fresh.IsSmartScoreRoute
                && !fresh.Area3Bosses.Any(b => b.Selected) && !fresh.Area5Bosses.Any(b => b.Selected)
                && fresh.ThirdChoice == "两者都行" && fresh.Reroll && fresh.Difficulty == "5" && fresh.TargetScore == "50000"
                && fresh.AutoScreening && (string?)fresh.Snapshot()["route"]?["score_action"] == "opening",
                "fresh_protocol_default_does_not_require_specific_bosses_or_events");
            var legacy = LoadPartial("legacy-screen-routing-check", new JObject { ["version"] = 1 });
            check(!legacy.UseScreenRoute && legacy.Area3Bosses.Any(b => b.Selected)
                && legacy.Area5Bosses.Any(b => b.Selected), "released_default_and_default_boss_lists_retained");
            var defaults = legacy.Snapshot();
            var withoutRoute = new JObject { ["difficulty"] = 2, ["goals"] = defaults["goals"]!.DeepClone() };
            var released = LoadPartial("released-missing-route", withoutRoute);
            check(!released.UseScreenRoute && JToken.DeepEquals(released.Snapshot()["route"], defaults["route"]),
                "released_partial_profile_keeps_both_default_filters");

            Environment.SetEnvironmentVariable(flag, "1");
            var migrated = LoadPartial("candidate-missing-route", withoutRoute);
            var migratedRequest = Request(migrated);
            check(migrated.UseScreenRoute && (int?)migratedRequest["settings"]?["difficulty"] == 2
                && JToken.DeepEquals(migratedRequest["settings"]?["goals"], withoutRoute["goals"]),
                "candidate_partial_profile_without_route_keeps_difficulty_and_goals_on_screen");
            foreach (var (present, missing) in new[] { ("area3_bosses", "area5_bosses"), ("area5_bosses", "area3_bosses") })
            {
                var saved = (JObject)withoutRoute.DeepClone();
                var selected = new JArray(defaults["route"]![present]![0]!.DeepClone());
                saved["route"] = new JObject { [present] = selected };
                var partial = LoadPartial("candidate-only-" + present, saved);
                var route = partial.Snapshot()["route"];
                check(!partial.UseScreenRoute && JToken.DeepEquals(route?[present], selected)
                    && route?[missing] is JArray { Count: 0 }, "candidate_keeps_only_explicit_" + present);
            }
            const string emptyProfile = "screen-routing-check";
            var natural = Load(emptyProfile);
            check(natural.UseScreenRoute, "candidate_fresh_profile_uses_natural_boss");
            var request = Request(natural);
            check((string?)request["access_mode"] == "screen" && request["credentials"] == null
                && request["account_id"] == null, "screen_request_needs_neither_id_nor_credentials");
            check((string?)request["connection"]?["adb_path"] == adbPath
                && (string?)request["connection"]?["serial"] == serial
                && (bool?)request["cpu_only"] == true && (bool?)request["webgpu"] == false,
                "screen_uses_selected_device_and_inference_settings");
            check(request["settings"]?["route"]?["area3_bosses"] is JArray { Count: 0 }
                && request["settings"]?["route"]?["area5_bosses"] is JArray { Count: 0 }
                && request["settings"]?["goals"] is JArray { Count: > 0 }, "screen_request_has_valid_natural_boss_settings");
            check((bool?)request["keep_old_run"] == true && (bool?)request["settings"]?["reroll"] == false,
                "screen_resumes_existing_run_and_never_rerolls_opening");

            // A corrupt fixture makes an eager reveal observable. Only a protocol request may open the blob.
            var config = new InstanceConfiguration(emptyProfile);
            config.SetValueAndPersist(PcrLabyrinthSettings.Key, natural.Snapshot().ToString(Formatting.None));
            const string opaque = "invalid-fixture-ciphertext";
            config.SetValueAndPersist(PcrLabyrinthSettings.CredentialsKey, opaque);
            var restored = Load(emptyProfile);
            var restoredRequest = Request(restored);
            check(restored.UseScreenRoute && restored.Username == "" && restored.Password == ""
                && !restored.CredentialsStatus.Contains("无法解密") && restoredRequest["credentials"] == null,
                "persisted_natural_route_leaves_protocol_credentials_unopened");
            restored.Save();
            check(InstanceConfiguration.ReadValueFromFile(emptyProfile, PcrLabyrinthSettings.CredentialsKey) == opaque,
                "saving_natural_settings_preserves_protocol_ciphertext");

            restored.Area3Bosses.First().Selected = true;
            var filtered = Load(emptyProfile);
            check(!filtered.UseScreenRoute && filtered.Area3Bosses.First().Selected,
                "explicit_boss_routes_to_protocol_after_reload");
            try
            {
                Request(filtered);
                throw new Exception("Filtered request accepted the fixture's missing account ID");
            }
            catch (InvalidOperationException) { }

            var firstAccount = filtered.SelectedAccount;
            filtered.AddAccount();
            check(filtered.SelectedAccount != firstAccount && filtered.UseScreenRoute
                && Request(filtered)["credentials"] == null, "new_account_has_independent_natural_route");
            filtered.SelectedAccount = firstAccount;
            check(!filtered.UseScreenRoute && filtered.Area3Bosses.First().Selected,
                "switching_back_restores_explicit_boss_filter");
            filtered.ExpectedPlayerId = "123456789";
            filtered.Username = "protocol-fixture-user";
            filtered.Password = "protocol-fixture-password";
            var protocol = Request(filtered);
            check(protocol["access_mode"] == null && (long?)protocol["account_id"] == 123456789L
                && (string?)protocol["credentials"]?["username"] == filtered.Username
                && (string?)protocol["credentials"]?["password"] == filtered.Password,
                "filtered_boss_request_keeps_protocol_login_and_player_id");

            Environment.SetEnvironmentVariable(flag, null);
            check(!Load(emptyProfile).UseScreenRoute, "candidate_deactivation_restores_released_route");
        }
        finally { Environment.SetEnvironmentVariable(flag, previous); }
    }
}
