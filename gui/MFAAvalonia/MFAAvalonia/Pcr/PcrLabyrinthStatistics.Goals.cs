using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;

namespace MFAAvalonia.Pcr;

public sealed partial class PcrLabyrinthStatistics
{
    private sealed record Goal(
        int Version, string GoalId, int GuildId, int Difficulty, int GoalCount, int Target,
        int MaxRerolls, int MaxRestarts, bool? FourUpgrades, int Played, int Defeats, int Withdrawals,
        int Refunds, int? NetTickets, int Rerolls, int Restarts, int? SettledScore,
        string Outcome, int Unstarted, long DurationMs, long ScreeningMs, long HandoffMs, long RestartMs)
    {
        public bool Cleared => Outcome == "cleared";
        public bool Reached => Cleared && SettledScore >= 50000;
        public bool DefaultGroup => FourUpgrades == true && GoalCount == 1 && Target == 50000
            && MaxRerolls == 100 && MaxRestarts == 2;
    }

    private static readonly JsonSerializerOptions GoalFormat = new() {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, MaxDepth = 4, AllowDuplicateProperties = false
    };

    private static (string Title, string Details) Goals(string path, CancellationToken token, ref int skipped)
    {
        var folder = new DirectoryInfo(Path.Combine(path, "goals"));
        if (!folder.Exists || (folder.Attributes & FileAttributes.ReparsePoint) != 0) return ("", "");
        var rows = new List<Goal>();
        foreach (var file in folder.EnumerateFiles("*.json").OrderByDescending(f => f.LastWriteTimeUtc).Take(100))
        {
            token.ThrowIfCancellationRequested();
            try
            {
                if ((file.Attributes & FileAttributes.ReparsePoint) != 0 || file.Length is <= 0 or > 8192)
                    throw new InvalidDataException();
                using var stream = file.Open(FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
                var g = JsonSerializer.Deserialize<Goal>(stream, GoalFormat);
                if (g is not { Version: 1, GoalId.Length: 32, GuildId: >= 1 and <= 10, Difficulty: >= 1 and <= 5 }
                    || file.Name != g.GoalId + ".json" || g.Played < 0 || g.DurationMs < 0
                    || g.SettledScore is < 1000 or > 999999 || g.SettledScore.HasValue && !g.Cleared
                    || g.Rerolls < 0 || g.Restarts < 0 || g.Rerolls > g.MaxRerolls || g.Restarts > g.MaxRestarts)
                    throw new InvalidDataException();
                if (g.Difficulty == 5) rows.Add(g);
            }
            catch (Exception ex) when (ex is JsonException or InvalidDataException or IOException or UnauthorizedAccessException)
            {
                skipped++;
            }
        }
        if (rows.Count == 0) return ("", "");
        static string Rate(int n, int d) => d == 0 ? PcrText.T("暂无数据") : $"{n}/{d}（{(100d*n/d).ToString("0.#")}%）";
        var scored = rows.Where(g => g.Cleared && g.SettledScore.HasValue).ToList();
        int reached = scored.Count(g => g.Reached), cleared = rows.Count(g => g.Cleared);
        var title = PcrText.T("难度 5 · 五万结算达标 {0} · 预算内完成 {1}", Rate(reached, scored.Count), Rate(reached, rows.Count));
        var standard = rows.Where(g => g.DefaultGroup).ToList();
        var thresholds = scored.Where(g => g.Target > 0).ToList();
        var hours = rows.Sum(g => (double)g.DurationMs) / 3600000;
        var cost = rows.Where(g => g.NetTickets.HasValue).ToList();
        var lines = new List<string> {
            PcrText.T("最近 100 个智能冲分目标中，难度 5 已启动 {0} 个。按目标计数，换图和重打不重复计算。", rows.Count),
            PcrText.T("首打五万 {0} · 含缺分结算 {1} · 按玩家门槛 {2}", Rate(scored.Count(g => g.Reached && g.Played == 1), rows.Count), Rate(reached, cleared), Rate(thresholds.Count(g => g.SettledScore >= g.Target), thresholds.Count)),
            PcrText.T("四项强化齐全的默认单目标组（换图 100、重打 2） · 预算内五万 {0}", Rate(standard.Count(g => g.Reached), standard.Count)),
            PcrText.T("多目标批次 {0} 个 · 结算缺分 {1} · 战败 {2} 次 · 手动停止 {3} 个", rows.Count(g => g.GoalCount > 1), cleared - scored.Count, rows.Sum(g => (long)g.Defeats), rows.Count(g => g.Outcome == "stopped")),
            PcrText.T("预算耗尽 {0} 个 · 等待接管 {1} 个 · 未确认 {2} 个 · 未启动 {3} 个", rows.Count(g => g.Outcome is "score_restart_limit" or "score_reroll_limit" or "score_filter_reroll_limit" or "score_opening_below_floor"), rows.Count(g => g.Outcome is "score_final_refund_unverified" or "score_final_unverified" or "kept_existing_run"), rows.Count(g => g.Outcome is "unknown" or "pending" or "passport_unverified"), rows.Sum(g => (long)g.Unstarted)),
            PcrText.T("换图 {0} 次 · 整局重打 {1} 次 · 已撤退 {2} 次 · 已核返票 {3} 次", rows.Sum(g => (long)g.Rerolls), rows.Sum(g => (long)g.Restarts), rows.Sum(g => (long)g.Withdrawals), rows.Sum(g => (long)g.Refunds)),
            PcrText.T("已核净耗 {0} 张 · 票数待核 {1} 个 · 总耗时 {2} 分钟", cost.Sum(g => (long)g.NetTickets!.Value), rows.Count - cost.Count, (hours*60).ToString("0.#"))
                + (hours > 0 ? PcrText.T(" · 每小时 {0} 局五万", (reached/hours).ToString("0.##")) : ""),
            PcrText.T("其中筛图 {0} 秒 · 接手 {1} 秒 · 撤退重开 {2} 秒", (rows.Sum(g => (double)g.ScreeningMs)/1000).ToString("0.#"), (rows.Sum(g => (double)g.HandoffMs)/1000).ToString("0.#"), (rows.Sum(g => (double)g.RestartMs)/1000).ToString("0.#"))
        };
        return (title, string.Join("\n", lines));
    }
}
