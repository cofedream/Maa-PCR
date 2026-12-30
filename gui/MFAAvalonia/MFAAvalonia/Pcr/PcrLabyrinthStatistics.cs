using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace MFAAvalonia.Pcr;

public sealed record PcrLabyrinthRunStatistics(string Title, string Result, string Detail, string Comparison, string Activity, string Forecast)
{
    public bool HasComparison => Comparison.Length > 0;
    public bool HasActivity => Activity.Length > 0;
    public bool HasForecast => Forecast.Length > 0;
}

// Read only the current protocol player's summaries, never the transaction journal or credentials.
public sealed partial class PcrLabyrinthStatistics(PcrLabyrinthSettings owner) : ObservableObject
{
    private const int RecentCount = 20;
    private const string TimeFormat = "yyyy-MM-dd'T'HH:mm:ss.ffffff'Z'";
    private const string FileTimeFormat = "yyyyMMdd'T'HHmmssffffff'Z'";
    private static readonly Regex FilePattern = new(@"\A[0-9]{8}T[0-9]{12}Z-[0-9a-f]{32}\.json\z",
        RegexOptions.CultureInvariant | RegexOptions.NonBacktracking);
    private CancellationTokenSource? pending;

    [ObservableProperty] private bool expanded;
    [ObservableProperty] private bool reading;
    [ObservableProperty] private string summary = "";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(HasGoals))] private string goalSummary = "";
    [ObservableProperty] private string goalDetails = "";
    public bool HasGoals => GoalSummary.Length > 0;
    [ObservableProperty] private IReadOnlyList<PcrLabyrinthRunStatistics> rows = [];

    internal void Clear() => Expanded = false;
    partial void OnExpandedChanged(bool value)
    {
        if (value) {
            RefreshCommand.Execute(null);
            return;
        }
        pending?.Cancel();
        pending = null;
        Reading = false;
        Summary = GoalSummary = GoalDetails = "";
        Rows = [];
    }

    [RelayCommand(AllowConcurrentExecutions = true)]
    private async Task RefreshAsync()
    {
        if (Reading || !Expanded) return;
        GoalSummary = GoalDetails = "";
        Rows = [];
        if (!owner.CanReadStatistics || !long.TryParse(owner.ExpectedPlayerId, NumberStyles.None,
                CultureInfo.InvariantCulture, out var player) || player <= 0) {
            Summary = PcrText.T("pcr.labyrinth.statistics.refresh_async");
            return;
        }
        var server = owner.Server;
        var root = PcrAlphaOwner.Repository;
        using var request = new CancellationTokenSource();
        pending = request;
        Reading = true;
        Summary = PcrText.T("pcr.labyrinth.statistics.refresh_async_2");
        try {
            var (entries, skipped, goals) = await Task.Run(() => Read(root, server, player, request.Token), request.Token);
            if (!ReferenceEquals(pending, request)) return;
            (GoalSummary, GoalDetails) = goals;
            var cleared = entries.Count(row => row.Outcome == "cleared");
            var failed = entries.Count(row => row.Outcome == "failed");
            var retired = entries.Count(row => row.Outcome == "score_retired");
            var scores = entries.Where(row => row.Score.HasValue).Select(row => row.Score!.Value).ToArray();
            Summary = entries.Count == 0 ? PcrText.T("pcr.labyrinth.statistics.refresh_async_3")
                : PcrText.T("pcr.labyrinth.statistics.refresh_async_4", entries.Count, cleared, failed)
                    + (retired > 0 ? PcrText.T("pcr.labyrinth.statistics.refresh_async_5", retired) : "")
                    + PcrText.T("pcr.labyrinth.statistics.refresh_async_6", entries.Count - cleared - failed - retired);
            if (scores.Length > 0)
                Summary += PcrText.T("pcr.labyrinth.statistics.refresh_async_7", scores.Length, scores.Average().ToString("N0"), scores.Max().ToString("N0"));
            if (skipped > 0) Summary += PcrText.T("pcr.labyrinth.statistics.refresh_async_8", skipped);
            Rows = entries.Select(row => row.Display(owner.Goals.Single(g => g.GuildId == row.GuildId).Name)).ToArray();
        } catch (OperationCanceledException) when (request.IsCancellationRequested) {
            // The player changed or the panel closed before the previous read completed.
        } catch (Exception) {
            if (ReferenceEquals(pending, request)) Summary = PcrText.T("pcr.labyrinth.statistics.refresh_async_9");
        } finally {
            if (ReferenceEquals(pending, request)) {
                pending = null;
                Reading = false;
            }
        }
    }

    private sealed record Entry(DateTimeOffset Ended, int GuildId, int Difficulty, string Mode, string Outcome,
        int? Score, int? Estimate, int Target, int Duration, int Battles, int ExWins, int Retries, string Comparison, string Activity,
        string Forecast, int? Theoretical)
    {
        public PcrLabyrinthRunStatistics Display(string guild)
        {
            var elapsed = TimeSpan.FromMilliseconds(Duration);
            var result = Outcome switch {
                "cleared" => Score.HasValue ? PcrText.T("pcr.labyrinth.statistics.display", Score.Value.ToString("N0")) : PcrText.T("pcr.labyrinth.statistics.display_2"),
                "failed" => PcrText.T("pcr.labyrinth.statistics.display_4"), "score_retired" => PcrText.T("pcr.labyrinth.statistics.display_3"), _ => PcrText.T("pcr.labyrinth.statistics.display_5")
            };
            var detail = PcrText.T("pcr.labyrinth.statistics.display_6", (int)elapsed.TotalMinutes, elapsed.Seconds.ToString("D2"), Battles, ExWins, Retries);
            if (Estimate.HasValue && Forecast.Length == 0) detail += PcrText.T("pcr.labyrinth.statistics.display_7", Estimate.Value.ToString("N0"));
            if (Target > 0 && Forecast.Length == 0) detail += PcrText.T("pcr.labyrinth.statistics.display_8", Target.ToString("N0"));
            if (Theoretical.HasValue) detail += PcrText.T("pcr.labyrinth.statistics.display_9", Theoretical.Value.ToString("N0"));
            return new(PcrText.T("pcr.labyrinth.statistics.display_10", Ended.LocalDateTime.ToString("yyyy-MM-dd HH:mm"), guild, Difficulty, Mode), result, detail, Comparison, Activity, Forecast);
        }
    }

    private static (List<Entry>, int, (string, string)) Read(string root, string server, long player, CancellationToken token)
    {
        if (!Path.IsPathFullyQualified(root)) throw new InvalidDataException();
        var key = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(
            "laby-stats-v1:" + player.ToString(CultureInfo.InvariantCulture))));
        var path = root;
        string[] parts = server == "cn-bilibili"
            ? [".runtime", "labyrinth-work", "ledger", "statistics", key]
            : [".runtime", "labyrinth-work", "servers", server, "ledger", "statistics", key];
        foreach (var component in parts) {
            path = Path.Combine(path, component);
            if (!Directory.Exists(path)) return ([], 0, ("", ""));
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException();
        }
        var entries = new List<Entry>();
        var skipped = 0;
        foreach (var file in new DirectoryInfo(path).EnumerateFiles("*.json")
            .Where(file => FilePattern.IsMatch(file.Name))
            .OrderByDescending(file => file.Name, StringComparer.Ordinal).Take(RecentCount)) {
            token.ThrowIfCancellationRequested();
            try {
                if ((file.Attributes & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException();
                using var stream = file.Open(FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
                if (stream.Length is <= 0 or > 262144) throw new InvalidDataException();
                using var document = JsonDocument.Parse(stream,
                    new JsonDocumentOptions { MaxDepth = 32, AllowDuplicateProperties = false });
                entries.Add(Parse(document.RootElement, file.Name));
            } catch (Exception ex) when (ex is JsonException or InvalidDataException or InvalidOperationException
                or KeyNotFoundException or UnauthorizedAccessException or IOException) {
                skipped++;
            }
        }
        var goals = Goals(path, token, ref skipped);
        return (entries, skipped, goals);
    }

    private static string ActivitySummary(JsonElement data)
    {
        if (!data.TryGetProperty("events", out var events) || events.ValueKind != JsonValueKind.Array) return "";
        int confirmed = 0, unchanged = 0, skipped = 0, reused = 0, bought = 0, refreshed = 0, priced = 0;
        int model = 0, timed = 0, rules = 0;
        int ready = 0, simulated = 0, adopted = 0, trials = 0;
        int payments = 0, earned = 0, bossTeam = 0;
        var errors = new List<int>();
        var fallbackReasons = new Dictionary<string, int>();
        long spent = 0, selectionMs = 0;
        var reasons = new Dictionary<string, int>();
        foreach (var item in events.EnumerateArray()) {
            if (item.ValueKind != JsonValueKind.Object || !item.TryGetProperty("kind", out var kind)
                || kind.ValueKind != JsonValueKind.String) continue;
            // "input" and "shop" describe an attempted action or a plan. Only the readbacks show spending.
            var type = kind.GetString();
            if (type == "formation" && item.TryGetProperty("selection", out var selection)
                && selection.ValueKind == JsonValueKind.String) {
                if (selection.GetString() == "model") {
                    model++;
                    if (item.TryGetProperty("precomputed", out var hit) && hit.ValueKind == JsonValueKind.True) ready++;
                    if (item.TryGetProperty("simulation", out var sim) && sim.ValueKind == JsonValueKind.String) {
                        var label = sim.GetString() switch {
                            "adopted" => "", "warming" => PcrText.T("pcr.labyrinth.statistics.activity_summary"), "busy" => PcrText.T("pcr.labyrinth.statistics.activity_summary_3"), "no_win" => PcrText.T("pcr.labyrinth.statistics.activity_summary_2"),
                            "timeout" => PcrText.T("pcr.labyrinth.statistics.activity_summary_5"), "failed" => PcrText.T("pcr.labyrinth.statistics.activity_summary_6"), "frontline" => PcrText.T("pcr.labyrinth.statistics.activity_summary_4"),
                            "enhancements" => PcrText.T("pcr.labyrinth.statistics.activity_summary_7"), "unavailable" => PcrText.T("pcr.labyrinth.statistics.activity_summary_8"), _ => null
                        };
                        if (label != null) {
                            simulated++;
                            if (label == "") adopted++;
                            else fallbackReasons[label] = fallbackReasons.GetValueOrDefault(label) + 1;
                            if (item.TryGetProperty("trials", out var n) && n.ValueKind == JsonValueKind.Number
                                && n.TryGetInt32(out var count) && count is >= 1 and <= 256) trials += count;
                        }
                    }
                    if (item.TryGetProperty("decision_ms", out var ms) && ms.ValueKind == JsonValueKind.Number
                        && ms.TryGetInt32(out var elapsed) && elapsed is >= 0 and <= 120000) {
                        timed++;
                        selectionMs += elapsed;
                    }
                } else if (selection.GetString() == "rules") {
                    rules++;
                    var fallback = item.TryGetProperty("fallback", out var why) && why.ValueKind == JsonValueKind.String
                        ? why.GetString() : null;
                    var label = fallback switch {
                        "disabled" => PcrText.T("pcr.labyrinth.statistics.activity_summary_10"), "not_installed" => PcrText.T("pcr.labyrinth.statistics.activity_summary_9"),
                        "unreadable" => PcrText.T("pcr.labyrinth.statistics.activity_summary_11"), "database" => PcrText.T("pcr.labyrinth.statistics.activity_summary_12"),
                        "runtime" => PcrText.T("pcr.labyrinth.statistics.activity_summary_14"), "inventory" => PcrText.T("pcr.labyrinth.statistics.activity_summary_15"), "enemy" => PcrText.T("pcr.labyrinth.statistics.activity_summary_13"),
                        "effective" => PcrText.T("pcr.labyrinth.statistics.activity_summary_17"), "unsupported" => PcrText.T("pcr.labyrinth.statistics.activity_summary_16"),
                        "timeout" => PcrText.T("pcr.labyrinth.statistics.activity_summary_19"), "selection" => PcrText.T("pcr.labyrinth.statistics.activity_summary_18"),
                        _ => null
                    };
                    if (label != null) reasons[label] = reasons.GetValueOrDefault(label) + 1;
                }
            } else if (type == "equipment" && item.TryGetProperty("result", out var result) && result.ValueKind == JsonValueKind.String) {
                switch (result.GetString()) {
                    case "confirmed": confirmed++; break;
                    case "unchanged": unchanged++; break;
                    case "skipped": skipped++; break;
                    case "reused": reused++; break;
                }
            } else if (type == "battle_income" && item.TryGetProperty("income", out var income)
                       && income.ValueKind == JsonValueKind.Number && income.TryGetInt32(out var gain)
                       && gain is > 0 and <= 5000) {
                payments++;
                earned += gain;
                if (item.TryGetProperty("inferred_team", out var killer) && killer.ValueKind == JsonValueKind.Number
                    && killer.TryGetInt32(out var team) && team is >= 1 and <= 3) bossTeam = team;
                if (item.TryGetProperty("gold_error", out var error) && error.ValueKind == JsonValueKind.Number
                    && error.TryGetInt32(out var diff) && diff is >= -5000 and <= 5000) errors.Add(Math.Abs(diff));
            } else if (type is "purchase" or "refresh") {
                if (type == "purchase") bought++;
                else refreshed++;
                if (item.TryGetProperty("price", out var price) && price.ValueKind == JsonValueKind.Number
                    && price.TryGetInt32(out var value) && value is >= 0 and <= 999999) {
                    priced++;
                    spent += value;
                }
            }
        }
        var details = new List<string>();
        if (model > 0) details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_20", model) + (timed == model ? PcrText.T("pcr.labyrinth.statistics.activity_summary_21", selectionMs.ToString("N0")) : ""));
        if (simulated > 0) {
            details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_22", ready, simulated, trials, adopted, simulated));
            if (fallbackReasons.Count > 0)
                details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_24", string.Join("、", fallbackReasons.Select(p => PcrText.T("pcr.labyrinth.statistics.activity_summary_23", p.Key, p.Value)))));
        }
        if (payments > 0) details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_25", payments, earned.ToString("N0")));
        if (bossTeam > 0) details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_26", bossTeam));
        if (errors.Count > 0) details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_27", errors.Count, errors.Average().ToString("N0")));
        if (rules > 0) {
            var why = string.Join("、", reasons.Select(pair => pair.Value == rules ? pair.Key : PcrText.T("pcr.labyrinth.statistics.activity_summary_23", pair.Key, pair.Value)));
            details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_28", rules) + (why.Length > 0 ? "（" + why + "）" : ""));
        }
        if (confirmed > 0) details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_29", confirmed));
        if (unchanged > 0) details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_30", unchanged));
        if (skipped > 0) details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_31", skipped));
        if (reused > 0) details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_32", reused));
        if (bought > 0) details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_33", bought));
        if (refreshed > 0) details.Add(PcrText.T("pcr.labyrinth.statistics.activity_summary_34", refreshed));
        if (priced > 0) details.Add(priced == bought + refreshed
            ? PcrText.T("pcr.labyrinth.statistics.activity_summary_36", spent.ToString("N0")) : PcrText.T("pcr.labyrinth.statistics.activity_summary_35", priced, spent.ToString("N0")));
        if (data.TryGetProperty("events_truncated", out var truncated) && truncated.ValueKind == JsonValueKind.True)
            details.Insert(0, PcrText.T("pcr.labyrinth.statistics.activity_summary_37"));
        return string.Join(" · ", details);
    }

    private static (string Forecast, int? Theoretical) SmartForecast(JsonElement data, int target, int? settled, bool ended)
    {
        static int? Count(JsonElement record, string key, int max = 999999) =>
            record.ValueKind == JsonValueKind.Object && record.TryGetProperty(key, out var token)
            && token.ValueKind == JsonValueKind.Number && token.TryGetInt32(out var value) && value >= 0 && value <= max
                ? value : null;
        static double? Percent(JsonElement record, string key) =>
            record.TryGetProperty(key, out var token) && token.ValueKind == JsonValueKind.Number
            && token.TryGetDouble(out var value) && value is >= 0 and <= 100 ? value : null;
        static string Rate(double value) => value switch {
            > 0 and < 0.01 => "<0.01%", < 100 and > 99.99 => ">99.99%", _ => $"{value:0.##}%"
        };
        JsonElement Report(string key) => data.TryGetProperty(key, out var report) && Count(report, "forecast_version") == 1
            && Count(report, "target_score") == target ? report : default;
        var opening = Report("smart_score");
        var latest = Report("last_smart_score");
        if (latest.ValueKind != JsonValueKind.Object) latest = opening;
        if (latest.ValueKind != JsonValueKind.Object) return ("", null);
        var initial = Count(opening, "expected_score");
        var expected = Count(latest, "expected_score");
        var low = Count(latest, "conservative_score");
        var high = Count(latest, "upper_score");
        var certified = high.HasValue && latest.TryGetProperty("upper_certified", out var verified)
            && verified.ValueKind == JsonValueKind.True;
        var scores = new List<string>();
        if (target > 0) scores.Add(PcrText.T("pcr.labyrinth.statistics.static", target.ToString("N0")));
        if (target > 0 && settled is { } finalScore) {
            var gap = finalScore - target;
            scores.Add(gap == 0 ? PcrText.T("pcr.labyrinth.statistics.static_2") : gap > 0 ? PcrText.T("pcr.labyrinth.statistics.static_4", gap.ToString("N0")) : PcrText.T("pcr.labyrinth.statistics.static_3", (-gap).ToString("N0")));
        }
        if (initial.HasValue) scores.Add(PcrText.T("pcr.labyrinth.statistics.static_5", initial.Value.ToString("N0")));
        if (expected.HasValue && (expected != initial || Count(latest, "offset", 1000) > 0))
            scores.Add(PcrText.T("pcr.labyrinth.statistics.static_6", expected.Value.ToString("N0")));
        var reference = Count(latest, "calibrated_score");
        var exact = Count(latest, "calibration_samples", 512) ?? 0;
        var adjacent = Count(latest, "calibration_nearby", 512) ?? 0;
        if (!certified && reference.HasValue && expected.HasValue && reference != expected
            && exact + adjacent is > 0 and <= 512 && low <= reference && reference <= high)
            scores.Add(PcrText.T("pcr.labyrinth.statistics.static_7", reference.Value.ToString("N0"), exact, adjacent));
        if (low.HasValue && high >= low) scores.Add(certified
            ? PcrText.T("pcr.labyrinth.statistics.static_8", low.Value.ToString("N0"), high.Value.ToString("N0")) : PcrText.T("pcr.labyrinth.statistics.static_9", low.Value.ToString("N0"), high.Value.ToString("N0")));
        if (Count(latest, "route_changes", 1000) is > 0 and var changes) scores.Add(PcrText.T("pcr.labyrinth.statistics.static_10", changes));
        var decision = new List<string>();
        var samples = Count(latest, "samples");
        var odds = Percent(latest, "probability_percent");
        var upper = Percent(latest, "probability_upper_percent");
        // The v1 writer only publishes supported odds for 30 or more comparable samples.
        var supported = target > 0 && samples >= 30 && expected.HasValue && odds.HasValue && upper >= odds;
        if (target > 0) decision.Add((ended ? PcrText.T("pcr.labyrinth.statistics.static_11") : "") + (supported
            ? PcrText.T("pcr.labyrinth.statistics.static_12", Rate(odds!.Value), samples, Rate(upper!.Value))
            : samples is < 30 ? PcrText.T("pcr.labyrinth.statistics.static_14", samples) : PcrText.T("pcr.labyrinth.statistics.static_13")));
        var reason = latest.TryGetProperty("reason", out var why) && why.ValueKind == JsonValueKind.String ? why.GetString() : null;
        var margin = Count(opening, "map_opening_margin", 6000);
        // Earlier runs used a 2,000-point floor margin. Keep their original decision.
        var floor = Count(data, "opening_min_score") is > 0 and var minimum
            ? minimum : Count(opening, "opening_threshold", target) ?? Math.Max(0, target - margin.GetValueOrDefault());
        var usesRouteFloor = margin is PcrLabyrinthSettings.OpeningScoreMargin or 2000 && target > 0 && initial > 0;
        var explanation = reason switch {
            "maximize" => PcrText.T("pcr.labyrinth.statistics.static_15"), "target_met" when !ended => PcrText.T("pcr.labyrinth.statistics.static_16"),
            "possible" when !ended => PcrText.T("pcr.labyrinth.statistics.static_17"),
            "upper_unknown" => PcrText.T("pcr.labyrinth.statistics.static_19"), "upper_below" when certified && high < target => PcrText.T("pcr.labyrinth.statistics.static_18"),
            "probability_low" when supported => PcrText.T("pcr.labyrinth.statistics.static_20"),
            "estimate_low" => PcrText.T("pcr.labyrinth.statistics.static_21"),
            "smart_low" when margin >= 4200 => PcrText.T("pcr.labyrinth.statistics.static_22", margin.Value.ToString("N0")),
            "smart_low" when usesRouteFloor && initial < floor => PcrText.T("pcr.labyrinth.statistics.static_23", floor.ToString("N0")),
            "within_margin" when usesRouteFloor && initial >= floor && initial < target => PcrText.T("pcr.labyrinth.statistics.static_24", floor.ToString("N0")),
            "within_margin" when margin is null or >= 4200 => PcrText.T("pcr.labyrinth.statistics.static_25"),
            "goals_reserved" => PcrText.T("pcr.labyrinth.statistics.static_26"),
            "history_support" => PcrText.T("pcr.labyrinth.statistics.static_27"),
            "settlement_low" => PcrText.T("pcr.labyrinth.statistics.static_28"),
            "incomplete" or "projection_unavailable" => PcrText.T("pcr.labyrinth.statistics.static_29"),
            "retained" or "unchanged" or "same_next" => PcrText.T("pcr.labyrinth.statistics.static_30"),
            "reroll_limit" => PcrText.T("pcr.labyrinth.statistics.static_32"), "ticket_limit" => PcrText.T("pcr.labyrinth.statistics.static_33"), "time_limit" => PcrText.T("pcr.labyrinth.statistics.static_31"),
            "budget_exhausted" => PcrText.T("pcr.labyrinth.statistics.static_36"), "kept_old" => PcrText.T("pcr.labyrinth.statistics.static_34"), "hard_filter" => PcrText.T("pcr.labyrinth.statistics.static_35"),
            "already_playing" => PcrText.T("pcr.labyrinth.statistics.static_37"), "insufficient_gain" => PcrText.T("pcr.labyrinth.statistics.static_38"),
            "target_recovered" => PcrText.T("pcr.labyrinth.statistics.static_39"), _ => ""
        };
        if (explanation.Length > 0) decision.Add(explanation);
        if (Count(latest, "rerolls", 9999) is { } rerolls) decision.Add(PcrText.T("pcr.labyrinth.statistics.static_40", rerolls));
        if (Count(latest, "tickets", 29_988) is { } tickets) decision.Add(PcrText.T("pcr.labyrinth.statistics.static_41", tickets));
        var text = string.Join("\n", new[] { string.Join(" · ", scores), string.Join(" · ", decision) }
            .Where(line => line.Length > 0));
        return (text, Count(latest, "theoretical_score"));
    }

    private static Entry Parse(JsonElement data, string filename)
    {
        int Number(string key, int min = 0, int max = int.MaxValue) =>
            data.GetProperty(key).TryGetInt32(out var n) && n >= min && n <= max ? n : throw new InvalidDataException();
        int? Score(string key, int minimum = 1) => data.GetProperty(key).ValueKind == JsonValueKind.Null ? null : Number(key, minimum, 999999);
        var outcome = data.GetProperty("outcome").GetString();
        var score = Score("settled_score");
        var keyMode = data.GetProperty("mode").GetString() ?? "";
        if (Number("version") != 1 || outcome is not ("cleared" or "failed" or "unknown" or "score_retired")
            || (outcome == "score_retired" && keyMode != "smart_score")
            || (score.HasValue && outcome != "cleared")
            || !PcrLabyrinthSettings.RouteLabels.TryGetValue(keyMode, out var mode)
            || !DateTimeOffset.TryParseExact(data.GetProperty("ended_at").GetString(), TimeFormat, CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var ended)
            || !filename.StartsWith(ended.ToString(FileTimeFormat, CultureInfo.InvariantCulture), StringComparison.Ordinal))
            throw new InvalidDataException();
        var estimates = new List<string>();
        if (data.TryGetProperty("route_estimates", out var variants) && variants.ValueKind == JsonValueKind.Object) {
            foreach (var key in new[] { "stable", "fast", "score" })
                if (variants.TryGetProperty(key, out var item) && item.ValueKind == JsonValueKind.Number
                    && item.TryGetInt32(out var value) && value is > 0 and <= 999999)
                    estimates.Add($"{PcrLabyrinthSettings.RouteLabels[key]} {value.ToString("N0")}");
        }
        var target = Number("target_score", 0, 999999);
        var (forecast, theoretical) = keyMode == "smart_score" ? SmartForecast(data, target, score, outcome is "cleared" or "failed") : ("", (int?)null);
        return new(ended, Number("guild_id", 1, 10), Number("difficulty", 1, 5), mode, outcome, score,
            Score("estimated_score", keyMode == "smart_score" ? 0 : 1), target, Number("duration_ms", 0, 604800000),
            Number("battles"), Number("ex_wins"), Number("retries"),
            estimates.Count >= 2 ? PcrText.T("pcr.labyrinth.statistics.parse", string.Join(" / ", estimates)) : "", ActivitySummary(data), forecast, theoretical);
    }
}
