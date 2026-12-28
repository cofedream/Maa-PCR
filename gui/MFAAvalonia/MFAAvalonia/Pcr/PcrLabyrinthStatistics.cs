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
            Summary = "请先在“账号与服务器”中保存有效的游戏玩家 ID。";
            return;
        }
        var server = owner.Server;
        var root = PcrAlphaOwner.Repository;
        using var request = new CancellationTokenSource();
        pending = request;
        Reading = true;
        Summary = "正在读取本机记录…";
        try {
            var (entries, skipped, goals) = await Task.Run(() => Read(root, server, player, request.Token), request.Token);
            if (!ReferenceEquals(pending, request)) return;
            (GoalSummary, GoalDetails) = goals;
            var cleared = entries.Count(row => row.Outcome == "cleared");
            var failed = entries.Count(row => row.Outcome == "failed");
            var retired = entries.Count(row => row.Outcome == "score_retired");
            var scores = entries.Where(row => row.Score.HasValue).Select(row => row.Score!.Value).ToArray();
            Summary = entries.Count == 0 ? "当前账号还没有可显示的记录。使用账号协议完成一局后可在这里查看。"
                : $"最近 {entries.Count} 局 · 通关 {cleared} · 战败 {failed}"
                    + (retired > 0 ? $" · 主动重刷 {retired}" : "")
                    + $" · 未确认 {entries.Count - cleared - failed - retired}";
            if (scores.Length > 0)
                Summary += $"　{scores.Length} 局有结算分 · 均分 {scores.Average():N0} · 最高 {scores.Max():N0}";
            if (skipped > 0) Summary += $"　已跳过 {skipped} 条无法读取的记录。";
            Rows = entries.Select(row => row.Display(owner.Goals.Single(g => g.GuildId == row.GuildId).Name)).ToArray();
        } catch (OperationCanceledException) when (request.IsCancellationRequested) {
            // The player changed or the panel closed before the previous read completed.
        } catch (Exception) {
            if (ReferenceEquals(pending, request)) Summary = "无法读取本机运行记录，请检查目录权限后刷新。";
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
                "cleared" => Score.HasValue ? $"通关 · {Score:N0} 分" : "通关 · 未读到分数",
                "failed" => "战败", "score_retired" => "主动重刷", _ => "结果未确认"
            };
            var detail = $"{(int)elapsed.TotalMinutes} 分 {elapsed.Seconds:D2} 秒 · 战斗 {Battles} 场 · EX 胜 {ExWins} 场 · 重试 {Retries} 次";
            if (Estimate.HasValue && Forecast.Length == 0) detail += $" · 估分 {Estimate:N0}";
            if (Target > 0 && Forecast.Length == 0) detail += $" · 目标 {Target:N0}";
            if (Theoretical.HasValue) detail += $" · 模型理论上限 {Theoretical:N0}";
            return new($"{Ended.LocalDateTime:yyyy-MM-dd HH:mm}　{guild} · 难度 {Difficulty} · {Mode}", result, detail, Comparison, Activity, Forecast);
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
                            "adopted" => "", "warming" => "准备素材", "busy" => "计算器忙", "no_win" => "无模拟胜场",
                            "timeout" => "超时", "failed" => "输入或计算异常", "frontline" => "前排不合格",
                            "enhancements" => "强化不全", "unavailable" => "精算未启用或不可用", _ => null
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
                        "disabled" => "模型已关闭", "not_installed" => "未安装完整模型包",
                        "unreadable" => "当前 Windows 用户无法读取模型文件", "database" => "角色库不匹配",
                        "runtime" => "模型不可用", "inventory" => "阵容或资源未核实", "enemy" => "敌人信息未核实",
                        "effective" => "有效角色名单未核全", "unsupported" => "战斗类型不支持",
                        "timeout" => "模型超时", "selection" => "无可用推荐",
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
        if (model > 0) details.Add($"模型选队 {model} 次" + (timed == model ? $"（共 {selectionMs:N0} 毫秒）" : ""));
        if (simulated > 0) {
            details.Add($"后台命中 {ready}/{simulated} · 有效试算 {trials} 场 · 采用精算 {adopted}/{simulated}");
            if (fallbackReasons.Count > 0)
                details.Add("沿用 R3（" + string.Join("、", fallbackReasons.Select(p => $"{p.Key} {p.Value} 次")) + "）");
        }
        if (payments > 0) details.Add($"核实 {payments} 场战斗实收 {earned:N0} 金币");
        if (bossTeam > 0) details.Add($"按实收推算第 3 区首领由第 {bossTeam} 队击杀");
        if (errors.Count > 0) details.Add($"{errors.Count} 场精算与实收平均相差 {errors.Average():N0} 金币");
        if (rules > 0) {
            var why = string.Join("、", reasons.Select(pair => pair.Value == rules ? pair.Key : $"{pair.Key} {pair.Value} 次"));
            details.Add($"规则选队 {rules} 次" + (why.Length > 0 ? $"（{why}）" : ""));
        }
        if (confirmed > 0) details.Add($"穿戴确认返回 {confirmed} 次");
        if (unchanged > 0) details.Add($"装备无变化 {unchanged} 次");
        if (skipped > 0) details.Add($"跳过穿戴 {skipped} 次");
        if (reused > 0) details.Add($"沿用装备 {reused} 次");
        if (bought > 0) details.Add($"购买 {bought} 次");
        if (refreshed > 0) details.Add($"刷新 {refreshed} 次");
        if (priced > 0) details.Add(priced == bought + refreshed
            ? $"已知花费 {spent:N0} 金币" : $"仅 {priced} 次有价格，花费 {spent:N0} 金币");
        if (data.TryGetProperty("events_truncated", out var truncated) && truncated.ValueKind == JsonValueKind.True)
            details.Insert(0, "仅部分记录");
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
        if (target > 0) scores.Add($"目标 {target:N0}");
        if (target > 0 && settled is { } finalScore) {
            var gap = finalScore - target;
            scores.Add(gap == 0 ? "结算刚好达标" : gap > 0 ? $"结算超出 {gap:N0} 分" : $"结算差 {-gap:N0} 分");
        }
        if (initial.HasValue) scores.Add($"开局预计 {initial:N0}");
        if (expected.HasValue && (expected != initial || Count(latest, "offset", 1000) > 0))
            scores.Add($"最近预计 {expected:N0}");
        var reference = Count(latest, "calibrated_score");
        var exact = Count(latest, "calibration_samples", 512) ?? 0;
        var adjacent = Count(latest, "calibration_nearby", 512) ?? 0;
        if (!certified && reference.HasValue && expected.HasValue && reference != expected
            && exact + adjacent is > 0 and <= 512 && low <= reference && reference <= high)
            scores.Add($"个人参考 {reference:N0}（同档 {exact} 局，相邻 EX {adjacent} 局）");
        if (low.HasValue && high >= low) scores.Add(certified
            ? $"保守估分 {low:N0}，已确认上限 {high:N0}" : $"情景范围 {low:N0}–{high:N0}");
        if (Count(latest, "route_changes", 1000) is > 0 and var changes) scores.Add($"改线 {changes} 次");
        var decision = new List<string>();
        var samples = Count(latest, "samples");
        var odds = Percent(latest, "probability_percent");
        var upper = Percent(latest, "probability_upper_percent");
        // The v1 writer only publishes supported odds for 30 or more comparable samples.
        var supported = target > 0 && samples >= 30 && expected.HasValue && odds.HasValue && upper >= odds;
        if (target > 0) decision.Add((ended ? "当时" : "") + (supported
            ? $"达标概率 {Rate(odds!.Value)}（{samples} 局，95% 置信上界 {Rate(upper!.Value)}）"
            : samples is < 30 ? $"达标概率未知（仅 {samples} 局，样本不足）" : "达标概率未知"));
        var reason = latest.TryGetProperty("reason", out var why) && why.ValueKind == JsonValueKind.String ? why.GetString() : null;
        var margin = Count(opening, "map_opening_margin", 6000);
        // Earlier runs used a 2,000-point floor margin. Keep their original decision.
        var floor = Count(data, "opening_min_score") is > 0 and var minimum
            ? minimum : Count(opening, "opening_threshold", target) ?? Math.Max(0, target - margin.GetValueOrDefault());
        var usesRouteFloor = margin is PcrLabyrinthSettings.OpeningScoreMargin or 2000 && target > 0 && initial > 0;
        var explanation = reason switch {
            "maximize" => "不限目标", "target_met" when !ended => "已达目标",
            "possible" when !ended => "当时仍有机会达标",
            "upper_unknown" => "得分上限未确认", "upper_below" when certified && high < target => "得分上限低于目标",
            "probability_low" when supported => "达标概率上界低于设置值",
            "estimate_low" => "开局估分留出 4,200 分余量后仍低于目标",
            "smart_low" when margin >= 4200 => $"全图乐观估分不足，最高预计加 {margin:N0} 分仍低于目标",
            "smart_low" when usesRouteFloor && initial < floor => $"选中路线的开局预计分低于 {floor:N0} 分门槛",
            "within_margin" when usesRouteFloor && initial >= floor && initial < target => $"选中路线的开局预计分达到 {floor:N0} 分门槛",
            "within_margin" when margin is null or >= 4200 => "考虑开局低估，保留本图",
            "goals_reserved" => "为剩余目标保留开图额度",
            "history_support" => "可比通关记录支持保留本图",
            "settlement_low" => "最终 Boss 战前核分低于结算门槛",
            "incomplete" or "projection_unavailable" => "估分依据不足",
            "retained" or "unchanged" or "same_next" => "保留原路线",
            "reroll_limit" => "已达重刷上限", "ticket_limit" => "开图额度已用完", "time_limit" => "已到任务时限",
            "budget_exhausted" => "未算完所有路线", "kept_old" => "保留旧局", "hard_filter" => "开局未满足硬性条件",
            "already_playing" => "已进图，继续本局", "insufficient_gain" => "预期提升不足，保留原路线",
            "target_recovered" => "改线后目标可达", _ => ""
        };
        if (explanation.Length > 0) decision.Add(explanation);
        if (Count(latest, "rerolls", 9999) is { } rerolls) decision.Add($"累计重刷 {rerolls} 次");
        if (Count(latest, "tickets", 29_988) is { } tickets) decision.Add($"累计开图 {tickets} 次");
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
                    estimates.Add($"{PcrLabyrinthSettings.RouteLabels[key]} {value:N0}");
        }
        var target = Number("target_score", 0, 999999);
        var (forecast, theoretical) = keyMode == "smart_score" ? SmartForecast(data, target, score, outcome is "cleared" or "failed") : ("", (int?)null);
        return new(ended, Number("guild_id", 1, 10), Number("difficulty", 1, 5), mode, outcome, score,
            Score("estimated_score", keyMode == "smart_score" ? 0 : 1), target, Number("duration_ms", 0, 604800000),
            Number("battles"), Number("ex_wins"), Number("retries"),
            estimates.Count >= 2 ? "同图估算　" + string.Join(" / ", estimates) : "", ActivitySummary(data), forecast, theoretical);
    }
}
