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
            Environment.SetEnvironmentVariable(flag, "1");
            var fresh = Load("fresh-protocol-routing-check");
            check(!fresh.NeedsLoginChoice && fresh.IsSmartScoreRoute
                && !fresh.Area3Bosses.Any(b => b.Selected) && !fresh.Area5Bosses.Any(b => b.Selected)
                && fresh.ThirdChoice == "两者都行" && fresh.Reroll && fresh.Difficulty == "5" && fresh.TargetScore == "50000"
                && fresh.AutoScreening && (string?)fresh.Snapshot()["route"]?["score_action"] == "continuous",
                "the_old_environment_flag_cannot_enable_screen_play");
            fresh.ExpectedPlayerId = "123";
            check((string?)Request(fresh)["access_mode"] == "protocol" && (bool?)Request(fresh)["keep_old_run"] == false,
                "fresh_start_requires_protocol");
            var goal = new JArray(new JObject { ["guild_id"]=3, ["clears"]=2 });
            foreach (var mode in new[] { "value", "template", "screen" })
            {
                var profile = "retired-route-" + mode;
                var draft = new JObject { ["version"]=1, ["difficulty"]=2, ["goals"]=goal.DeepClone(),
                    ["route"]=new JObject { ["mode"]=mode == "screen" ? "stable" : mode,
                        ["area3_bosses"]=new JArray(), ["area5_bosses"]=new JArray() } };
                if (mode == "screen") draft["access_mode"] = mode;
                var old = LoadPartial(profile, draft);
                check(old.NeedsLoginChoice && old.Difficulty == "2" &&
                    (int?)old.Snapshot()["goals"]?[0]?["guild_id"] == 3, "old_route_waits_for_login_choice_" + mode);
                old.ExpectedPlayerId = "123";
                old.SelectedRoute = "智能冲分";
                try { Request(old); check(false, "login_must_be_explicit"); }
                catch (InvalidOperationException ex) { check(ex.Message.Contains("登录方式"), "login_choice_required"); }
                old = Load(profile);
                check(old.NeedsLoginChoice && !old.Reroll && !old.CheckSettlement && old.ScoreMaxRestarts == "0",
                    "changing_the_route_does_not_enable_login_or_retirement");
                old.ConfirmProtocolCommand.Execute(null);
                old.ExpectedPlayerId = "123";
                old.ReconcileLegacy = true;
                check((bool?)Request(old)["reconcile_legacy"] == true, "legacy_review_uses_read_only_request");
                var saved = Load(profile);
                check(!saved.NeedsLoginChoice && !saved.ReconcileLegacy &&
                    (string?)Request(saved)["access_mode"] == "protocol" && (bool?)Request(saved)["keep_old_run"] == false,
                    "selection_persists_and_read_only_does_not_leak_to_another_session");
            }
            foreach (var area in new[] { 3, 5 }) {
                var saved = fresh.Snapshot();
                saved["route"]!["mode"] = "value";
                saved["strategy"]!.Value<JObject>()!.Remove("shop_planning");
                var first = (area == 3 ? fresh.Area3Bosses : fresh.Area5Bosses).First().Id;
                saved["route"]![$"area{area}_bosses"] = new JArray(first);
                var partial = LoadPartial($"existing-filter-{area}", saved);
                check(!partial.NeedsLoginChoice && (area == 3 ? partial.Area3Bosses : partial.Area5Bosses).First().Selected,
                    "existing_protocol_boss_selection_retained");
            }
        }
        finally { Environment.SetEnvironmentVariable(flag, previous); }
    }
}
