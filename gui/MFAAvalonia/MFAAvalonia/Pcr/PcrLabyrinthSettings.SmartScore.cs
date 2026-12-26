using System;
using System.Globalization;
using System.Linq;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

public partial class PcrLabyrinthSettings
{
    private const int MaxScoreRerolls = 9999, MaxScoreMaps = MaxScoreRerolls + 1;
    private const string Daily = "日常 40,000 分", Advanced = "进阶 45,000 分", Extreme = "极限 50,000 分";
    private const string FollowDifficulty = "跟随难度", Custom = "自定义", Unlimited = "不限目标";
    private const string Hint = "仅提示", Opening = "开局自动筛图", Continuous = "开局与局内自动重刷";
    private const string Smart = "智能", Normal = "普通", Strict = "严格";
    public string[] ScorePresets { get; } = [FollowDifficulty, Daily, Advanced, Extreme, Custom, Unlimited];
    public string[] ScoreActions { get; } = [Hint, Opening, Continuous];

    // Both modes use the same protocol fields but changing mode must not turn an old
    // score target or EX requirement into a new automatic screening condition.
    private (string Target, string Minimum) otherScoreDraft = ("40000", "0");
    private string customScoreDraft = "40000";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(IsCustomScoreTarget), nameof(RouteHint))]
    private string scorePreset = Daily;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(AutoScreening), nameof(CanScreenScore), nameof(ScoreActionHint), nameof(ScoreScreeningHint), nameof(SmartLimitsSummary), nameof(ScoreBudgetHint))]
    private string scoreAction = Hint;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(StrictScreening), nameof(ScoreScreeningHint), nameof(ScoreBudgetHint), nameof(SmartLimitsSummary),
        nameof(LegacyScreening), nameof(ShowLegacyRouteNotice), nameof(LegacyRouteSummary))]
    private string scoreScreening = Smart;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(ScoreScreeningHint), nameof(LegacyRouteSummary))]
    private bool scoreEstimateFilter;
    [ObservableProperty, NotifyPropertyChangedFor(nameof(LegacyRouteSummary))] private string scoreMinProbability = "5";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(ScoreActionHint), nameof(SmartLimitsSummary), nameof(ScoreBudgetHint))] private string scoreMaxRerolls = "2";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(ScoreBudgetHint), nameof(SmartLimitsSummary))] private string scoreTimeLimit = "5400";
    [ObservableProperty, NotifyPropertyChangedFor(nameof(ScoreActionHint), nameof(SmartLimitsSummary), nameof(ScoreBudgetHint))] private string scoreTicketLimit = "3";

    // A legacy route is a valid saved state, never a selectable item in a new plan.
    // Avalonia clears SelectedItem while rebinding accounts. Ignore that transient value.
    public string? SelectedRoute {
        get => RouteModes.Contains(RouteMode) ? RouteMode : null;
        set {
            if (value != null && RouteModes.Contains(value)) SelectRoute(value);
        }
    }
    public bool IsLegacyRoute => RouteKey is "value" or "template" or "score";
    public bool LegacyScreening => IsSmartScoreRoute && ScoreScreening != Smart;
    public bool ShowLegacyRouteNotice => !UseScreenRoute && (IsLegacyRoute || LegacyScreening);
    public bool HasLegacyMinimum => HasScoreOptions && MinExBattles != "0";
    public string LegacyMinimumHint => $"旧配置要求至少 {MinExBattles} 场 EX。取消后不再限制场次。";
    public string LegacyRouteSummary => RouteKey switch {
        "value" => $"沿用旧版价值路线，容差 {Allowance}。",
        "template" => PerfectStart ? "沿用旧版固定模板，要求完美开局。" : "沿用旧版固定模板，允许非完美开局。",
        "score" => HasScoreTarget ? $"沿用旧版冲分，目标 {TargetScore} 分。" : "沿用旧版冲分，未设目标分数。",
        "smart_score" when StrictScreening => $"沿用旧版概率筛图，最低达标概率 {ScoreMinProbability}%。",
        "smart_score" when ScoreEstimateFilter => "沿用旧版普通筛图。开启自动重刷并设置目标后，开局估分也会影响筛图。",
        _ => "沿用旧版普通筛图。"
    };
    public bool CanSwitchToScreen => screenCandidate && bossCatalog != null && !UseScreenRoute
        && !Area3Bosses.Any(choice => choice.Selected) && !Area5Bosses.Any(choice => choice.Selected);

    private void SelectRoute(string next)
    {
        if (!ready || !vm.CanEditPcrTarget || next == RouteMode) return;
        ready = false;
        try {
            Reroll = false;
            if (next == RouteLabels["smart_score"]) {
                if (IsScoreRoute) otherScoreDraft = (TargetScore, MinExBattles);
                ResetScreening();
                ScorePreset = PresetFor(otherScoreDraft.Target);
                customScoreDraft = IsCustomScoreTarget ? otherScoreDraft.Target : "40000";
            }
        } finally { ready = true; }
        RouteMode = next;
    }

    private void ResetScreening()
    {
        ScoreAction = Hint;
        ScoreScreening = Smart;
        ScoreEstimateFilter = false;
        ScoreMinProbability = "5";
    }

    [RelayCommand] private void SwitchToSmart() => SelectRoute(RouteLabels["smart_score"]);
    [RelayCommand] private void SwitchToScreen() {
        if (!ready || !vm.CanEditPcrTarget || !CanSwitchToScreen) return;
        // Old profiles may still require protocol access solely because of
        // shop_planning. Clear it only on an explicit switch to screen mode.
        ready = false;
        try {
            Reroll = false;
            AdaptiveShop = false;
        } finally { ready = true; }
        if (!IsValueRoute) RouteMode = RouteLabels["value"];
        else {
            NotifyAccessRoute();
            vm.NotifyPcrSelectionChanged();
            SaveCore(automatic:true);
        }
    }
    [RelayCommand] private void UpgradeScreening() {
        if (!ready || !vm.CanEditPcrTarget || !LegacyScreening) return;
        ready = false;
        try {
            ResetScreening();
            Reroll = false;
        } finally { ready = true; }
        SaveCore(automatic:true);
    }
    [RelayCommand] private void ClearLegacyMinimum() {
        if (ready && vm.CanEditPcrTarget && HasLegacyMinimum) MinExBattles = "0";
    }

    public bool IsSmartScoreRoute => RouteKey == "smart_score";
    public bool HasScoreOptions => IsScoreRoute || IsSmartScoreRoute;
    public bool HasScoreTarget => TargetScore != "0";
    public bool IsCustomScoreTarget => ScorePreset == Custom;
    public bool AutoScreening => IsSmartScoreRoute && ScoreAction is Opening or Continuous;
    public bool CanScreenScore => AutoScreening && HasScoreTarget;
    public bool StrictScreening => ScoreScreening == Strict;
    public string ScoreActionHint => ScoreAction switch {
        Opening or Continuous when ScoreMaxRerolls == "0" || ScoreTicketLimit == "1"
            => "开首张图后将无法重刷。要自动重刷，开图上限至少设为 2 张，重刷上限至少设为 1 次。",
        Opening => "仅在开局筛图。进图后不因分数退局，仍会动态改线争取高分。",
        Continuous when HasScoreTarget => "允许开局和局内重刷。即使已到最终 Boss 前，也可能放弃已打进度。",
        Continuous => "开局仍会检查指定的硬性条件。战败后再开也占重刷次数。",
        _ => "不自动重刷。若开局不满足硬性条件，或战败后仍需通关，任务会停止。"
    };
    public string ScoreScreeningHint => ScoreScreening == Smart
        ? "全图乐观估分低于目标，且最高预计加至少 4,200 分仍不够时，才考虑按估分重刷。"
            + (ScoreAction == Continuous ? "局内只有确认所有路线都无法达标时，才会因分数重刷。" : "")
        : StrictScreening
        ? "所有路线都确认无法达标，或达标概率的 95% 置信上界都低于原设定值时，才会因分数重刷。当前账号样本不足时不按概率重刷。"
        : ScoreEstimateFilter
        ? "开局时，所有路线的乐观估分都低于目标，且最高预计通关分加 4,200 分仍未达标，才考虑按估分重刷。4,200 分取自历史低估幅度，无法保证覆盖所有情况。局内不按估分退局。"
        : "所有可行路线的得分上限都已确认且低于目标时，才会因分数重刷。";
    // This describes a new task, not live ticket inventory. Mirror the smart
    // planner's reservation for every remaining clear or legacy attempt.
    private (int Targets, int Tickets, int Requested, int Available)? OpeningBudget {
        get {
            static bool Valid(string text, int min, int max, out int number) =>
                int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out number)
                && number >= min && number <= max;
            if (ScoreScreening != Smart || !CanScreenScore || ScoreTimeHint == null
                || !Valid(TargetScore, 1, 999999, out _) || !Valid(ScoreTicketLimit, 1, MaxScoreMaps, out var tickets)
                || !Valid(ScoreMaxRerolls, 0, MaxScoreRerolls, out var requested)) return null;
            var targets = 0;
            foreach (var goal in Goals.Where(goal => goal.Enabled)) {
                if (!Valid(goal.Clears, 1, 999, out var count)) return null;
                targets += count;
            }
            return targets == 0 ? null : (targets, tickets, requested, Math.Min(requested, Math.Max(0, tickets - targets)));
        }
    }
    public string ScoreBudgetHint {
        get {
            if (ScoreTimeHint is not { } time) return "总时长请输入 60–86400 秒的整数。";
            var explanation = "所有公会共用上限，首图也计入。每开一张图预留 1 张券，不假定退局返券。";
            if (OpeningBudget is { } budget) {
                explanation += $"新任务需为目标预留 {budget.Targets} 张图，本次最多可筛掉 {budget.Available} 张图。";
                var needed = budget.Targets + budget.Requested;
                if (budget.Targets > budget.Tickets)
                    explanation += "开图上限不足以完成全部目标。";
                if (needed > MaxScoreMaps)
                    explanation += $"按当前目标和重刷次数，需要的开图额度超过 {MaxScoreMaps} 张。";
                else if (budget.Requested > budget.Available)
                    explanation += $"若要重刷 {budget.Requested} 次，开图上限至少设为 {needed} 张。";
            } else if (CanScreenScore && ScoreScreening == Smart) {
                explanation += "请选择目标公会，并核对次数、分数和上限。";
            }
            if (AutoScreening) explanation += "战败后重开也会占用额度。";
            if (int.TryParse(ScoreTicketLimit, out var maps) && maps > 100)
                explanation += "开图上限较高，请先核对游戏内通行证余额。指定 Boss 可能需要筛选更多地图。";
            return explanation + $"有效运行满 {time} 后在安全位置停止。";
        }
    }
    private string? ScoreTimeHint {
        get {
            if (!int.TryParse(ScoreTimeLimit, NumberStyles.None, CultureInfo.InvariantCulture, out var seconds)
                    || seconds is < 60 or > 86400) return null;
            return seconds % 60 == 0 ? $"{seconds / 60} 分钟" : $"{seconds / 60} 分 {seconds % 60} 秒";
        }
    }
    public string SmartLimitsSummary {
        get {
            var summary = $"最多开 {ScoreTicketLimit} 张图 · {ScoreTimeHint ?? "请核对总时长"} · ";
            if (!AutoScreening) return summary + "不重刷";
            if (!HasScoreTarget) return summary + "不按分数重刷";
            if (LegacyScreening) return summary + $"最多重刷 {ScoreMaxRerolls} 次";
            return OpeningBudget is { } budget ? summary + $"本次最多可筛掉 {budget.Available} 张图" : "请核对目标和任务上限";
        }
    }

    private string? DifficultyTarget =>
        int.TryParse(Difficulty, NumberStyles.None, CultureInfo.InvariantCulture, out var difficulty)
            ? difficulty switch { >= 1 and <= 3 => "0", 4 or 5 => "40000", _ => null } : null;
    private string DifficultyScoreHint => DifficultyTarget switch {
        "0" => $"难度 {Difficulty} 不限目标，切到难度 4 或 5 时目标为 40,000 分。",
        "40000" => $"难度 {Difficulty} 目标为 40,000 分，切到难度 1–3 时不限目标。",
        _ => "请先填写 1–5 的难度。"
    };

    partial void OnDifficultyChanged(string value)
    {
        if (!ready || !IsSmartScoreRoute || ScorePreset != FollowDifficulty || DifficultyTarget is not { } target) return;
        // The outer difficulty edit persists the numeric target and the GUI draft together.
        ready = false;
        try { TargetScore = target; }
        finally { ready = true; }
    }

    private static string PresetFor(string score) => score switch {
        "40000" => Daily, "45000" => Advanced, "50000" => Extreme, "0" => Unlimited, _ => Custom
    };

    partial void OnRouteModeChanged(string oldValue, string newValue)
    {
        if (ready && (oldValue == RouteLabels["smart_score"]) != IsSmartScoreRoute) {
            ready = false;
            try {
                var previous = (TargetScore, MinExBattles);
                (TargetScore, MinExBattles) = otherScoreDraft;
                otherScoreDraft = previous;
            } finally { ready = true; }
        }
        ProtocolStrategyChanged();
    }

    partial void OnScorePresetChanged(string oldValue, string newValue)
    {
        if (!ready || !IsSmartScoreRoute) return;
        if (oldValue == Custom) customScoreDraft = TargetScore;
        ready = false;
        try {
            TargetScore = newValue switch {
                FollowDifficulty => DifficultyTarget ?? TargetScore,
                Daily => "40000", Advanced => "45000", Extreme => "50000", Unlimited => "0", _ => customScoreDraft
            };
        } finally { ready = true; }
    }

    partial void OnTargetScoreChanged(string value)
    {
        if (!ready || !IsSmartScoreRoute || IsCustomScoreTarget) return;
        ready = false;
        try { ScorePreset = PresetFor(value); }
        finally { ready = true; }
    }

    private void LoadScoreSettings(JObject settings)
    {
        var route = settings["route"] as JObject;
        var smart = IsSmartScoreRoute ? route : null;
        var legacy = IsSmartScoreRoute ? settings["draft_legacy_route"] as JObject : null;
        if (IsSmartScoreRoute) Reroll = (bool?)legacy?["reroll"] ?? false;
        // Imported smart profiles without a target use the protocol default (unlimited).
        TargetScore = route?["target_score"]?.ToString() ?? "0";
        MinExBattles = route?["min_ex_battles"]?.ToString() ?? "0";
        otherScoreDraft = IsSmartScoreRoute
            ? (legacy?["target_score"]?.ToString() ?? "0", legacy?["min_ex_battles"]?.ToString() ?? "0")
            : ("40000", "0");
        // A matching number alone is not consent to follow future difficulty changes.
        var follow = settings["draft_score_follow_difficulty"] is JValue { Value: true }
            && smart?["target_score"]?.Type == JTokenType.Integer && TargetScore == DifficultyTarget;
        ScorePreset = follow ? FollowDifficulty : IsSmartScoreRoute ? PresetFor(TargetScore) : Daily;
        customScoreDraft = IsCustomScoreTarget ? TargetScore : "40000";
        // A top-level veto also applies to imported settings. The legacy draft is independent.
        ScoreAction = settings["reroll"] is JValue { Value: false } ? Hint : (string?)smart?["score_action"] switch {
            "opening" => Opening, "continuous" => Continuous, _ => Hint
        };
        ScoreScreening = (string?)smart?["score_screening"] switch {
            "smart" => Smart, "strict" => Strict, _ => smart == null ? Smart : Normal
        };
        // GUI draft metadata must never override the active protocol permission.
        ScoreEstimateFilter = LegacyScreening && (smart?["score_estimate_filter"] is JValue { Value: true }
            || (!CanScreenScore || StrictScreening) && settings["draft_score_estimate_filter"] is JValue { Value: true });
        ScoreMinProbability = LegacyScreening ? smart?["score_min_probability"]?.ToString() ?? "5" : "5";
        ScoreMaxRerolls = smart?["score_max_rerolls"]?.ToString() ?? "2";
        ScoreTimeLimit = smart?["score_time_limit"]?.ToString() ?? "5400";
        ScoreTicketLimit = smart?["score_ticket_limit"]?.ToString() ?? "3";
    }

    private void WriteScoreSettings(JObject route)
    {
        if (!HasScoreOptions) return;
        var target = Number(TargetScore, IsSmartScoreRoute && IsCustomScoreTarget ? 1 : 0, 999999, "目标分数");
        var minimum = Number(MinExBattles, 0, ExLimit, "最低 EX 场次");
        if (target > 0 || IsSmartScoreRoute) route["target_score"] = target;
        if (minimum > 0) route["min_ex_battles"] = minimum;
        if (!IsSmartScoreRoute) return;
        route["score_action"] = ScoreAction switch {
            Hint => "hint", Opening => "opening", Continuous => "continuous",
            _ => throw new InvalidOperationException("请选择重刷方式。")
        };
        route["score_screening"] = ScoreScreening switch {
            Smart => "smart", Normal => "normal", Strict => "strict", _ => throw new InvalidOperationException("请选择筛图标准。")
        };
        route["score_estimate_filter"] = CanScreenScore && ScoreScreening == Normal && ScoreEstimateFilter;
        route["score_min_probability"] = ScoreScreening == Smart ? 5 : ActiveNumber(ScoreMinProbability, 1, 100, "最低达标概率", CanScreenScore && StrictScreening, 5);
        route["score_max_rerolls"] = ActiveNumber(ScoreMaxRerolls, 0, MaxScoreRerolls, "重刷上限", AutoScreening, 2);
        route["score_time_limit"] = Number(ScoreTimeLimit, 60, 86400, "总时长");
        route["score_ticket_limit"] = Number(ScoreTicketLimit, 1, MaxScoreMaps, "开图上限");
    }

    private static int ActiveNumber(string text, int min, int max, string label, bool active, int fallback)
    {
        // An invalid draft in a hidden control cannot block a different strategy.
        if (!active && (!int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var number)
            || number < min || number > max)) return fallback;
        return Number(text, min, max, label);
    }

    private void SaveLegacyRouteDraft(JObject settings)
    {
        if (!IsSmartScoreRoute) return;
        // GUI-only metadata never enters BuildStartRequest or the checkpoint signature.
        if (ScorePreset == FollowDifficulty) settings["draft_score_follow_difficulty"] = true;
        if (LegacyScreening && ScoreEstimateFilter && (!CanScreenScore || StrictScreening))
            settings["draft_score_estimate_filter"] = true;
        settings["draft_legacy_route"] = new JObject {
            ["reroll"] = Reroll, ["target_score"] = otherScoreDraft.Target, ["min_ex_battles"] = otherScoreDraft.Minimum
        };
    }
}
