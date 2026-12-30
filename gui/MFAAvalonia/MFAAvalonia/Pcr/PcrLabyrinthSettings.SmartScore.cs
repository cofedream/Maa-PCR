using System;
using System.Globalization;
using System.Linq;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

public partial class PcrLabyrinthSettings
{
    private const int DefaultScoreTarget = 50000;
    internal const int OpeningScoreMargin = 1000;
    internal static int OpeningScoreFloor(int target) => Math.Max(0, target - OpeningScoreMargin);
    private const int MaxRerolls = 9999;
    private (string Target, string Minimum) otherScoreDraft = ("0", "0");
    private readonly JObject scoreTargets = new();
    private readonly JObject scoreLimits = new();
    [ObservableProperty] private bool checkSettlement;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(OpeningScoreHint))] private string openingMinScore = "";
    [ObservableProperty] private string scoreMaxRestarts = "0";
    private void LoadLimits() {
        var saved = scoreLimits[LevelKey(Level)];
        CheckSettlement = (bool?)saved?["check"] ?? false;
        OpeningMinScore = (string?)saved?["opening"] ?? "";
    }
    private void RememberLimits() {
        if (ready && IsSmartScoreRoute && Level != 0 && ValidDraft(OpeningMinScore))
            scoreLimits[LevelKey(Level)] = new JObject { ["check"]=CheckSettlement, ["opening"]=OpeningMinScore };
    }
    partial void OnCheckSettlementChanged(bool value) => RememberLimits();
    partial void OnOpeningMinScoreChanged(string value) => RememberLimits();
    private int Level => int.TryParse(Difficulty, NumberStyles.None, CultureInfo.InvariantCulture, out var level)
        && level is >= 1 and <= 5 ? level : 0;
    private static int ReferenceScore(int level) => level switch {
        1 => 12000, 2 => 30000, 3 => 35000, 4 => 42500, _ => DefaultScoreTarget
    };
    public string TargetScoreHint => Level == 0 ? PcrText.T("pcr.labyrinth.settings.smart.score.target_score_hint")
        : PcrText.T("pcr.labyrinth.settings.smart.score.target_score_hint_2", Level, ReferenceScore(Level).ToString("N0"));
    private string EffectiveTarget => IsSmartScoreRoute && string.IsNullOrWhiteSpace(TargetScore)
        ? ReferenceScore(Level).ToString(CultureInfo.InvariantCulture) : TargetScore;
    private static string DefaultDraft(int level) => level == 5
        ? DefaultScoreTarget.ToString(CultureInfo.InvariantCulture) : "";
    private static string LevelKey(int level) => level.ToString(CultureInfo.InvariantCulture);
    private string CurrentDraft => (string?)scoreTargets[LevelKey(Level)] ?? DefaultDraft(Level);
    private static bool ValidDraft(string text) => text.Length == 0
        || int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var n) && n is >= 1 and <= 999999;

    public string OpeningScoreHint {
        get {
            if (!IsSmartScoreRoute) return "";
            if (!int.TryParse(ScoreMaxRerolls, NumberStyles.None, CultureInfo.InvariantCulture, out var count)
                || count is < 0 or > MaxRerolls) return PcrText.T("pcr.labyrinth.settings.smart.score.opening_score_hint", MaxRerolls);
            if (!string.IsNullOrWhiteSpace(OpeningMinScore))
                return ValidDraft(OpeningMinScore)
                    ? PcrText.T("pcr.labyrinth.settings.smart.score.opening_score_hint_2", OpeningMinScore)
                    : PcrText.T("pcr.labyrinth.settings.smart.score.opening_score_hint_3");
            if (count == 0) return PcrText.T("pcr.labyrinth.settings.smart.score.opening_score_hint_4");
            if (Level == 0) return "";
            if (!int.TryParse(EffectiveTarget, NumberStyles.None, CultureInfo.InvariantCulture, out var target)
                || target is < 1 or > 999999) return PcrText.T("pcr.labyrinth.settings.smart.score.opening_score_hint_5");
            return PcrText.T("pcr.labyrinth.settings.smart.score.opening_score_hint_6", OpeningScoreFloor(target).ToString("N0"));
        }
    }

    [ObservableProperty, NotifyPropertyChangedFor(nameof(Reroll), nameof(AutoScreening), nameof(OpeningScoreHint))]
    private string scoreMaxRerolls = MaxRerolls.ToString(CultureInfo.InvariantCulture);
    [ObservableProperty, NotifyPropertyChangedFor(nameof(Reroll))]
    private string legacyMaxRerolls = "99";

    public bool Reroll => int.TryParse(IsSmartScoreRoute ? ScoreMaxRerolls : LegacyMaxRerolls,
        NumberStyles.None, CultureInfo.InvariantCulture, out var count) && count > 0;
    public bool AutoScreening => IsSmartScoreRoute && Reroll;

    [ObservableProperty, NotifyPropertyChangedFor(nameof(ShowScoreMigrationNotice))]
    private string scoreMigrationNotice = "";
    public bool ShowScoreMigrationNotice => ScoreMigrationNotice.Length > 0;

    partial void OnDifficultyChanged(string value)
    {
        if (!ready || !IsSmartScoreRoute || Level == 0) return;
        ready = false;
        try {
            TargetScore = CurrentDraft;
            LoadLimits();
            ScoreMigrationNotice = "";
        } finally { ready = true; }
    }

    partial void OnTargetScoreChanged(string value)
    {
        if (!ready || !IsSmartScoreRoute || Level == 0) return;
        var draft = string.IsNullOrWhiteSpace(value) ? "" : value;
        if (ValidDraft(draft)) scoreTargets[LevelKey(Level)] = draft;
        ScoreMigrationNotice = "";
    }

    partial void OnScoreMaxRerollsChanged(string value)
    {
        if (ready) ScoreMigrationNotice = "";
    }

    // Avalonia temporarily clears SelectedItem while rebinding accounts.
    public string? SelectedRoute {
        get => RouteModes.Contains(RouteMode) ? RouteMode : null;
        set {
            if (value != null && RouteModes.Contains(value)) SelectRoute(value);
        }
    }
    public bool IsSmartScoreRoute => RouteKey == "smart_score";
    public bool HasScoreOptions => IsScoreRoute || IsSmartScoreRoute;
    public bool HasScoreTarget => TargetScore != "0";
    public bool IsLegacyRoute => RouteKey is "value" or "template" or "score";
    public bool ShowLegacyRouteNotice => IsLegacyRoute;
    public bool HasLegacyMinimum => HasScoreOptions && MinExBattles != "0";
    public string LegacyMinimumHint => PcrText.T("pcr.labyrinth.settings.smart.score.legacy_minimum_hint", MinExBattles);
    public string LegacyRouteSummary => RouteKey switch {
        "value" => PcrText.T("pcr.labyrinth.settings.smart.score.legacy_route_summary", Allowance),
        "template" => PerfectStart ? PcrText.T("pcr.labyrinth.settings.smart.score.legacy_route_summary_3") : PcrText.T("pcr.labyrinth.settings.smart.score.legacy_route_summary_2"),
        "score" => HasScoreTarget ? PcrText.T("pcr.labyrinth.settings.smart.score.legacy_route_summary_5", TargetScore) : PcrText.T("pcr.labyrinth.settings.smart.score.legacy_route_summary_4"),
        _ => ""
    };
    private void SelectRoute(string next)
    {
        if (!ready || !vm.CanEditPcrTarget || next == RouteMode) return;
        ready = false;
        try {
            // Selecting a strategy must never grant a new automatic retirement.
            if (next == RouteLabels["smart_score"]) {
                if (IsScoreRoute) {
                    if (Level > 0 && HasScoreTarget && ValidDraft(TargetScore))
                        scoreTargets[LevelKey(Level)] = TargetScore;
                    otherScoreDraft = (TargetScore, MinExBattles);
                }
                ScoreMaxRerolls = ScoreMaxRestarts = "0";
                LoadLimits();
            } else LegacyMaxRerolls = "0";
        } finally { ready = true; }
        RouteMode = next;
    }

    [RelayCommand] private void SwitchToSmart() => SelectRoute(RouteLabels["smart_score"]);
    [RelayCommand] private void ClearLegacyMinimum() {
        if (ready && vm.CanEditPcrTarget && HasLegacyMinimum) MinExBattles = "0";
    }

    partial void OnRouteModeChanged(string oldValue, string newValue)
    {
        if (ready && (oldValue == RouteLabels["smart_score"]) != IsSmartScoreRoute) {
            ready = false;
            try {
                var previous = (TargetScore, MinExBattles);
                TargetScore = IsSmartScoreRoute ? CurrentDraft : otherScoreDraft.Target;
                MinExBattles = otherScoreDraft.Minimum;
                ScoreMigrationNotice = "";
                otherScoreDraft = previous;
            } finally { ready = true; }
        }
        ProtocolStrategyChanged();
    }

    private static string LegacyCount(JObject? settings, bool enabled)
    {
        if (!enabled) return "0";
        var attempts = settings?["max_attempts"]?.ToString() ?? "100";
        return int.TryParse(attempts, NumberStyles.None, CultureInfo.InvariantCulture, out var count)
            ? (count - 1).ToString(CultureInfo.InvariantCulture) : attempts;
    }

    private void LoadScoreSettings(JObject settings)
    {
        var route = settings["route"] as JObject;
        var smart = IsSmartScoreRoute ? route : null;
        var legacy = IsSmartScoreRoute ? settings["draft_legacy_route"] as JObject : null;
        var legacyEnabled = IsSmartScoreRoute ? (bool?)legacy?["reroll"] ?? false : (bool?)settings["reroll"] ?? true;
        LegacyMaxRerolls = LegacyCount(legacy?.ContainsKey("max_attempts") == true ? legacy : settings, legacyEnabled);
        MinExBattles = route?["min_ex_battles"]?.ToString() ?? "0";
        otherScoreDraft = IsSmartScoreRoute
            ? (legacy?["target_score"]?.ToString() ?? "0", legacy?["min_ex_battles"]?.ToString() ?? "0")
            : ("0", "0");

        // Only GUI metadata distinguishes a cleared input from a hand-entered reference score.
        scoreTargets.RemoveAll();
        if (settings["draft_score_targets"] is JObject drafts) {
            for (var level = 1; level <= 5; ++level) {
                var key = LevelKey(level);
                if (drafts[key] is JValue { Value: string draft } && ValidDraft(draft))
                    scoreTargets[key] = draft;
            }
        }
        scoreLimits.RemoveAll();
        if (settings["draft_score_limits"] is JObject savedLimits) {
            for (var i = 1; i <= 5; i++) {
                var key = LevelKey(i);
                if (savedLimits[key] is JObject item && item["check"]?.Type == JTokenType.Boolean
                    && item["opening"] is JValue { Value: string text } && ValidDraft(text))
                    scoreLimits[key] = item.DeepClone();
            }
        }
        var floor = smart?["settlement_min_score"]?.ToString() ?? "0";
        CheckSettlement = floor != "0";
        OpeningMinScore = smart?["opening_min_score"]?.ToString() is string min && min != "0" ? min : "";
        ScoreMaxRestarts = smart?["score_max_restarts"]?.ToString() ?? "0";
        if (smart != null && Level != 0)
            scoreLimits[LevelKey(Level)] = new JObject { ["check"]=CheckSettlement, ["opening"]=OpeningMinScore };
        var target = CheckSettlement ? floor : route?["target_score"]?.ToString() ?? "0";
        ScoreMigrationNotice = "";
        if (smart == null) {
            TargetScore = target;
            ScoreMaxRerolls = "0";
            return;
        }
        var followedDifficulty = settings["draft_score_follow_difficulty"] is JValue { Value: true }
            && target == (Level is 4 or 5 ? "40000" : "0");
        // An explicitly enabled compact profile can omit both the default target and action.
        var compact = !settings.ContainsKey("max_seconds") && !smart.ContainsKey("score_time_limit")
            && !smart.ContainsKey("score_ticket_limit") && !smart.ContainsKey("score_estimate_filter")
            && !smart.ContainsKey("score_min_probability");
        var unlimited = target == "0" && (!compact || smart.ContainsKey("target_score"));
        var compactEnabled = compact && settings["reroll"] is JValue { Value: true }
            && smart["score_max_rerolls"]?.Type == JTokenType.Integer && !smart.ContainsKey("score_action");
        var enabled = !unlimited && (settings["reroll"] is null or JValue { Value: true })
            && (compactEnabled || (string?)smart["score_action"] is "opening" or "continuous");
        ScoreMaxRerolls = enabled ? smart["score_max_rerolls"]?.ToString() ?? "2" : "0";

        var existing = (string?)scoreTargets[LevelKey(Level)];
        var oldPreset = !smart.ContainsKey("score_max_restarts") && existing == null && Level is >= 1 and <= 4 && target is "40000" or "45000" or "50000";
        var useReference = target == "0" || followedDifficulty || oldPreset;
        var matches = existing != null && (existing.Length == 0
            ? ReferenceScore(Level).ToString(CultureInfo.InvariantCulture) : existing) == target;
        TargetScore = matches ? existing! : useReference ? DefaultDraft(Level) : target;
        if (Level > 0 && ValidDraft(TargetScore)) scoreTargets[LevelKey(Level)] = TargetScore;
        if (unlimited)
            ScoreMigrationNotice = PcrText.T("pcr.labyrinth.settings.smart.score.load_score_settings");
        else if (oldPreset || followedDifficulty)
            ScoreMigrationNotice = PcrText.T("pcr.labyrinth.settings.smart.score.load_score_settings_2", Level);
    }

    private void WriteScoreSettings(JObject route)
    {
        if (!HasScoreOptions) return;
        var target = Number(EffectiveTarget, IsSmartScoreRoute ? 1 : 0, 999999, "目标分数");
        var minimum = Number(MinExBattles, 0, ExLimit, "最低 EX 场次");
        if (target > 0 || IsSmartScoreRoute) route["target_score"] = target;
        if (minimum > 0) route["min_ex_battles"] = minimum;
        if (!IsSmartScoreRoute) return;
        route["opening_min_score"] = string.IsNullOrWhiteSpace(OpeningMinScore) ? 0
            : Number(OpeningMinScore, 1, 999999, "最低开局分");
        route["settlement_min_score"] = CheckSettlement ? target : 0;
        route["score_max_restarts"] = Number(ScoreMaxRestarts, 0, MaxRerolls, "整局重打次数");
        route["score_action"] = CheckSettlement ? "continuous" : AutoScreening ? "opening" : "hint";
        route["score_screening"] = "smart";
        route["score_max_rerolls"] = Number(ScoreMaxRerolls, 0, MaxRerolls, "重刷上限");
    }

    private void SaveRouteDrafts(JObject settings)
    {
        if (scoreLimits.Count != 0) settings["draft_score_limits"] = scoreLimits.DeepClone();
        var drafts = (JObject)scoreTargets.DeepClone();
        if (IsSmartScoreRoute)
            drafts[LevelKey(Level)] = string.IsNullOrWhiteSpace(TargetScore) ? "" : TargetScore;
        if (drafts.Count != 0) settings["draft_score_targets"] = drafts;
        if (!IsSmartScoreRoute) return;
        // Preserve the inactive route independently without validating an abandoned edit.
        var valid = int.TryParse(LegacyMaxRerolls, NumberStyles.None, CultureInfo.InvariantCulture, out var count)
            && count is >= 0 and <= MaxRerolls;
        settings["draft_legacy_route"] = new JObject {
            ["reroll"] = valid && count > 0, ["max_attempts"] = valid ? count + 1 : 1,
            ["target_score"] = otherScoreDraft.Target, ["min_ex_battles"] = otherScoreDraft.Minimum
        };
    }
}
