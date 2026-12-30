using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace MFAAvalonia.Pcr;

// These readings exist only in the manual preview. They must never create a stock,
// change a plan slot or become a regular/carryover execution request.
internal sealed record PcrClanCarryTarget(int Boss, bool Available, string? Remaining = null,
    string? ObservedDamage = null, bool Respawned = false);

internal sealed record PcrClanCarryAdvice(int? Boss, string Message);

internal sealed record PcrClanCarry(string Phase, int SourceBoss, PcrClanManualTeam Team,
    string Period, DateTimeOffset ReviewedAt, DateTimeOffset ExpiresAt)
{
    internal static int ReadSeconds(string? value)
    {
        var text = value?.Trim().Replace('：', ':');
        if (text is [ '0' or '1', ':', >= '0' and <= '5', >= '0' and <= '9' ])
        {
            var duration = (text[0] - '0') * 60 + (text[2] - '0') * 10 + text[3] - '0';
            return duration is >= 1 and <= 90 ? duration : 0;
        }
        return text is { Length: 1 or 2 } && int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture,
            out var seconds) && seconds is >= 1 and <= 90 ? seconds : 0;
    }

    // Accept integers as printed by the game, or whole ten-thousands (e.g. 7,000万).
    // TryParse with AllowThousands alone would also accept misplaced separators.
    private static bool ReadAmount(string? text, out long? amount)
    {
        amount = null;
        if (string.IsNullOrWhiteSpace(text)) return true;
        var value = text.Trim().Replace('，', ',');
        var scaled = value.EndsWith('万') || value.EndsWith('萬');
        if (scaled) value = value[..^1].TrimEnd();
        if (value.Length is 0 or > 25) return false;
        var groups = value.Split(',');
        if (groups.Length > 1 && (groups[0].Length is < 1 or > 3 || groups.Skip(1).Any(g => g.Length != 3))) return false;
        if (!long.TryParse(string.Concat(groups), NumberStyles.None, CultureInfo.InvariantCulture, out var number) ||
            scaled && number > long.MaxValue / 10_000) return false;
        amount = scaled ? number * 10_000 : number;
        return true;
    }

    private static DateTime GameDay(DateTimeOffset time) => time.ToOffset(TimeSpan.FromHours(8)).AddHours(-5).Date;

    internal PcrClanCarryAdvice Suggest(DateTimeOffset now, bool verifiedStock, string? returned,
        IReadOnlyList<PcrClanCarryTarget> targets, int? sameConditionsSeconds = null)
    {
        if (now < ReviewedAt || now >= ExpiresAt || GameDay(now) != GameDay(ReviewedAt)
            || Period != PcrClanManualQuery.PeriodAt(now))
            return new(null, PcrText.T("已跨游戏日或账号资料已过期，请重新配队并核对库存。"));
        if (SourceBoss is < 1 or > 5 || Phase is not ("B" or "C" or "D" or "E") ||
            Team.Boss != SourceBoss || Team.Phase != Phase ||
            Team.Units.Length != 5 || Team.Units.Distinct().Count() != 5 ||
            Team.Roster.Any(m => m.UnitId <= 0 || m.Stars is < 1 or > 6 || string.IsNullOrWhiteSpace(m.Name)) ||
            !Team.Units.SequenceEqual(Team.Roster.Select(m => m.UnitId)))
            return new(null, PcrText.T("原队五人或主刀目标不明，请先核对三刀方案。"));
        var seconds = ReadSeconds(returned);
        if (seconds == 0) return new(null, PcrText.T("请填写游戏实际返还的时间，如 67 或 1:07。"));
        if (!verifiedStock) return new(null, PcrText.T("请先在游戏中核对延长时间和原队五人。"));
        if (targets.Any(t => t.Boss is < 1 or > 5) || targets.Select(t => t.Boss).Distinct().Count() != targets.Count)
            return new(null, PcrText.T("目标编号无效或重复，请重新核对。"));

        // Prefer the next available boss (5 wraps to 1). Only an explicitly observed
        // respawn may reuse the source number. Never scale a 90-second regular result.
        var choices = new List<(int Boss, long? Hp, long? Damage)>();
        var ignoredReference = false;
        foreach (var target in targets.Where(t => t.Available && (t.Boss != SourceBoss || t.Respawned))
                     .OrderBy(t => (t.Boss - SourceBoss + 4) % 5))
        {
            var name = Phase + target.Boss;
            if (!ReadAmount(target.Remaining, out var hp))
                return new(null, PcrText.T("{0} 剩余血量格式不正确，请填整数或留空。", name));
            if (hp == 0) continue;
            long? damage = null;
            if (!string.IsNullOrWhiteSpace(target.ObservedDamage))
            {
                if (sameConditionsSeconds != seconds) ignoredReference = true;
                else if (!ReadAmount(target.ObservedDamage, out damage))
                    return new(null, PcrText.T("{0} 补偿实测伤害格式不正确，请填整数或留空。", name));
            }
            choices.Add((target.Boss, hp, damage));
        }
        if (choices.Count == 0) return new(null, PcrText.T("请勾选当前可挑战的目标。没有合适目标时，先保留补偿。"));

        // A past result is a comparison, not a damage forecast or a kill guarantee.
        var pick = choices.OrderByDescending(t => t.Damage >= t.Hp).First();
        var reason = pick.Hp is not long hpLeft ? PcrText.T("未填当前血量，暂不判断能否收尾")
            : pick.Damage is not long observed ? PcrText.T("剩余 {0}，缺少同条件补偿实测", hpLeft.ToString("N0"))
            : observed >= hpLeft ? PcrText.T("同条件实测 {0}，达到当前血量 {1}，仍可能有波动", observed.ToString("N0"), hpLeft.ToString("N0"))
            : PcrText.T("同条件实测 {0}，比当前血量少 {1}，建议先模拟", observed.ToString("N0"), (hpLeft - observed).ToString("N0"));
        var order = pick.Boss == choices[0].Boss ? PcrText.T("按可挑战顺序") : PcrText.T("优先考虑实测伤害达到当前血量的目标");
        var skipped = ignoredReference ? PcrText.T("未核对的实测值没有参与比较。") : "";
        var changed = !Team.Generic && pick.Boss != SourceBoss
            ? PcrText.T("原作业针对 {0}{1}，换目标可能影响输出。", Phase, SourceBoss) : "";
        return new(pick.Boss, PcrText.T("{0}，建议原队用 {1} 秒补偿打 {2}{3}。{4}。{5}{6}",
            order, seconds, Phase, pick.Boss, reason, changed, skipped));
    }
}
