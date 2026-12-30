using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace MFAAvalonia.Pcr;

// Arithmetic targets for one confirmed team; no inventory, costs or game actions are inferred.
public static class PcrGuideMinimum
{
    private static readonly HashSet<string> ScopeItems = new()
    {
        "来源核实", "来源时效", "区服", "关卡", "版本", "账号区服", "账号资料版本", "账号资料日期",
        "导入账号确认", "快照时效", "快照观察日期", "快照内容版本", "快照区服", "快照角色映射",
        "静态表内容版本", "静态表区服", "原图角色核对"
    };
    private static bool Number(string text, out int value) => int.TryParse(text, NumberStyles.None,
        CultureInfo.InvariantCulture, out value) && value >= 0 && value <= 100_000;
    private static bool Trainable(string field) => field is "等级" or "Rank" or "专武1等级" or "专武2等级"
        or "UB等级" or "技能1等级" or "技能2等级" or "EX技能等级";

    public static PcrGuideReport Check(PcrGuideInput input, PcrGuideReport review, DateTimeOffset now, string? expectedAccountId = null) =>
        Build(input, review, now, expectedAccountId, false);

    /// <summary>仅用于界面显示：与 <see cref="Check"/> 同源，但把文案译为当前语言；结果不写入磁盘。</summary>
    public static PcrGuideReport CheckDisplay(PcrGuideInput input, PcrGuideReport review, DateTimeOffset now, string? expectedAccountId = null) =>
        Build(input, review, now, expectedAccountId, true);

    private static PcrGuideReport Build(PcrGuideInput input, PcrGuideReport review, DateTimeOffset now, string? expectedAccountId, bool translate)
    {
        string Tr(string key, params object?[] args) => translate
            ? PcrText.T(key, args)
            : args.Length == 0 ? PcrText.BaseText(key) : string.Format(CultureInfo.CurrentCulture, PcrText.BaseText(key), args);
        PcrGuideReview.Validate(input);
        var material = input.Material ?? "";
        var findings = new List<PcrGuideFinding>();
        void Add(string status, string item, string detail, string? source = null) =>
            findings.Add(new(status, item, detail, source ?? input.SourceUrl));
        PcrGuideReport Result(string summary) => new(PcrGuideReview.Fingerprint(input), now, summary, findings);
        var fingerprint = PcrGuideReview.Fingerprint(input);
        if (review.InputHash != fingerprint) return Result(Tr("pcr.guide.minimum.build"));
        if (review.CheckedAt.LocalDateTime.Date != now.LocalDateTime.Date || review.CheckedAt > now)
            review = translate ? PcrGuideReview.CheckDisplay(input, now) : PcrGuideReview.Check(input, now);
        var scope = translate
            ? new HashSet<string>(StringComparer.Ordinal)
            {
                Tr("pcr.guide.minimum.build_5"), Tr("pcr.guide.minimum.build_4"), Tr("pcr.guide.minimum.build_3"), Tr("pcr.guide.minimum.build_2"), Tr("pcr.guide.minimum.build_6"),
                Tr("pcr.guide.minimum.build_8"), Tr("pcr.guide.minimum.build_10"), Tr("pcr.guide.minimum.build_9"), Tr("pcr.guide.minimum.build_7"),
                Tr("pcr.guide.minimum.build_13"), Tr("pcr.guide.minimum.build_14"), Tr("pcr.guide.minimum.build_11"), Tr("pcr.guide.minimum.build_12"),
                Tr("pcr.guide.minimum.build_16"), Tr("pcr.guide.minimum.build_17"), Tr("pcr.guide.minimum.build_18"), Tr("pcr.guide.minimum.build_15")
            }
            : ScopeItems;
        var blocked = review.Findings.Where(f => scope.Contains(f.Item) &&
            (f.Status == Tr("pcr.guide.minimum.build_19") || f.Status == Tr("pcr.character.data.owner.run_async_9") && f.Item != Tr("pcr.guide.minimum.build_6"))).ToList();
        findings.AddRange(blocked);
        if (input.Snapshot == null || !input.SnapshotConfirmed)
            Add(Tr("pcr.guide.minimum.build_20"), Tr("pcr.guide.minimum.build_22"), Tr("pcr.guide.minimum.build_21"));
        else
        {
            if (!string.IsNullOrEmpty(expectedAccountId) && input.Snapshot.AccountId != expectedAccountId)
                Add(Tr("pcr.guide.minimum.build_20"), Tr("pcr.guide.minimum.build_24"), Tr("pcr.guide.minimum.build_23"));
            var age = now - PcrGuideData.Observation(input.Snapshot.ObservedAt);
            if (age < TimeSpan.Zero || age > TimeSpan.FromHours(24))
                Add(Tr("pcr.guide.minimum.build_20"), Tr("pcr.guide.minimum.build_25"), Tr("pcr.guide.minimum.build_26"));
        }
        var team = input.Conditions.Where(c => c.Character != "账号").ToList();
        if (team.Any(c => !c.UnitId.HasValue || input.Catalog?.Units.Any(u => u.UnitId == c.UnitId && u.Name == c.Character) != true)
            || team.Select(c => c.UnitId).Distinct().Count() != 5)
            Add(Tr("pcr.guide.minimum.build_20"), Tr("pcr.guide.minimum.build_27"), Tr("pcr.guide.minimum.build_28"));
        foreach (var role in team.GroupBy(c => c.UnitId))
        {
            var owned = role.Where(c => c.Field == "持有" && c.Comparison == "=" && c.Expected == "是").ToList();
            var facts = input.Facts.Where(f => f.UnitId == role.Key && f.Character == role.First().Character && f.Field == "持有").ToList();
            if (owned.Count != 1 || string.IsNullOrWhiteSpace(owned[0].Evidence) || !material.Contains(owned[0].Evidence, StringComparison.Ordinal)
                || facts.Count != 1 || !facts[0].Confirmed || facts[0].Value != "是" || string.IsNullOrWhiteSpace(facts[0].Source))
                Add(Tr("pcr.guide.minimum.build_20"), Tr("pcr.guide.minimum.build_29", role.First().Character), Tr("pcr.guide.minimum.build_30"));
        }
        if (findings.Count != 0) return Result(Tr("pcr.guide.minimum.build_31"));

        var unknown = new Dictionary<string, HashSet<string>>();
        void Unknown(PcrGuideCondition c, string reason)
        {
            var actor = c.Character + (c.UnitId.HasValue ? $"（{c.UnitId}）" : "");
            if (!unknown.TryGetValue(actor, out var fields)) unknown[actor] = fields = new();
            fields.Add(Tr("pcr.guide.minimum.unknown", c.Field, reason));
        }
        PcrGuideFact? Fact(PcrGuideCondition c)
        {
            var matches = input.Facts.Where(f => f.UnitId == c.UnitId && f.Character == c.Character && f.Field == c.Field
                && (c.UnitId.HasValue || f.Form == c.Form)).ToList();
            return matches.Count == 1 && matches[0].Confirmed && !string.IsNullOrWhiteSpace(matches[0].Source)
                && !string.IsNullOrWhiteSpace(matches[0].Value) ? matches[0] : null;
        }
        bool Evidence(PcrGuideCondition c) => !string.IsNullOrWhiteSpace(c.Evidence) && material.Contains(c.Evidence, StringComparison.Ordinal);
        var conditions = input.Conditions.Where(c => c.Field is not ("持有" or "SET" or "SET标记")).ToList();
        foreach (var c in conditions.Where(c => c.Comparison == "参考"))
        {
            var fact = Fact(c);
            if (string.IsNullOrWhiteSpace(c.Field) || !Evidence(c) || string.IsNullOrWhiteSpace(c.Expected)) { Unknown(c, Tr("pcr.guide.minimum.build_32")); continue; }
            if (fact == null) { Unknown(c, Tr("pcr.guide.minimum.build_33")); continue; }
            if (Trainable(c.Field) && (!Number(c.Expected.Trim(), out _) || !Number(fact.Value.Trim(), out _)))
            { Unknown(c, Tr("pcr.guide.minimum.build_34")); continue; }
            if (c.Expected.Trim() != fact.Value.Trim()) Add(Tr("pcr.guide.minimum.build_36"), Tr("pcr.guide.minimum.build_35", c.Character, c.Field),
                Tr("pcr.guide.minimum.build_37", c.Expected, fact.Value), input.SourceUrl + " · " + c.Evidence);
        }
        foreach (var group in conditions.Where(c => c.Comparison != "参考").GroupBy(c => (c.UnitId, c.Character, Form: c.UnitId.HasValue ? "" : c.Form, c.Field)))
        {
            var c = group.First(); var rows = group.ToList(); var fact = Fact(c);
            if (rows.Any(x => string.IsNullOrWhiteSpace(x.Field) || !Evidence(x) || string.IsNullOrWhiteSpace(x.Expected) || x.Comparison is not ("=" or ">=" or "<=")))
            { Unknown(c, Tr("pcr.guide.minimum.build_38")); continue; }
            if (fact == null) { Unknown(c, Tr("pcr.guide.minimum.build_33")); continue; }
            var item = Tr("pcr.guide.minimum.build_35", c.Character, c.Field);
            var evidence = input.SourceUrl + " · " + string.Join("；", rows.Select(x => x.Evidence).Distinct());
            if (rows.All(x => Number(x.Expected.Trim(), out _)) && Number(fact.Value.Trim(), out var actual))
            {
                var lower = rows.Where(x => x.Comparison is "=" or ">=").Select(x => int.Parse(x.Expected, CultureInfo.InvariantCulture)).DefaultIfEmpty(0).Max();
                var upper = rows.Where(x => x.Comparison is "=" or "<=").Select(x => int.Parse(x.Expected, CultureInfo.InvariantCulture)).DefaultIfEmpty(100_000).Min();
                if (lower > upper) Add(Tr("pcr.guide.minimum.build_40"), item, Tr("pcr.guide.minimum.build_39"), evidence);
                else if (c.Field == "星级" && (actual < lower || actual > upper))
                    Add(Tr("pcr.guide.minimum.build_42"), item, Tr("pcr.guide.minimum.build_41", actual, string.Join("、", rows.Select(x => x.Comparison + " " + x.Expected))), evidence);
                else if (actual > upper) Add(Tr("pcr.guide.minimum.build_40"), item, Tr("pcr.guide.minimum.build_43", actual, upper), evidence);
                else if (actual < lower)
                {
                    if (Trainable(c.Field)) Add(Tr("pcr.guide.minimum.build_45"), item, Tr("pcr.guide.minimum.build_44", actual, lower, lower - actual), evidence);
                    else Add(Tr("pcr.guide.minimum.build_42"), item, Tr("pcr.guide.minimum.build_46", lower, actual), evidence);
                }
            }
            else if (Trainable(c.Field)) Unknown(c, Tr("pcr.guide.minimum.build_34"));
            else if (rows.Any(x => x.Comparison != "=") || rows.Select(x => x.Expected.Trim()).Distinct().Count() != 1)
                Add(Tr("pcr.guide.minimum.build_40"), item, Tr("pcr.guide.minimum.build_47"), evidence);
            else if (c.Expected.Trim() != fact.Value.Trim()) Add(Tr("pcr.guide.minimum.build_42"), item,
                Tr("pcr.guide.minimum.build_48", c.Expected, fact.Value) + (c.Field.StartsWith("EX装备", StringComparison.Ordinal)
                    ? Tr("pcr.guide.minimum.build_49")
                    : Tr("pcr.guide.minimum.build_50")), evidence);
        }
        foreach (var (actor, fields) in unknown) Add(Tr("pcr.character.data.owner.run_async_9"), actor, Tr("pcr.guide.minimum.build_51", string.Join("、", fields)));
        Add(Tr("pcr.guide.minimum.build_53"), Tr("pcr.guide.minimum.build_54"), Tr("pcr.guide.minimum.build_52", input.Snapshot!.ObservedAt));
        var gaps = findings.Count(f => f.Status == Tr("pcr.guide.minimum.build_45"));
        if (findings.Any(f => f.Status == Tr("pcr.guide.minimum.build_40")))
            return Result(Tr("pcr.guide.minimum.build_55", gaps));
        return Result(gaps == 0 ? Tr("pcr.guide.minimum.build_56")
            : Tr("pcr.guide.minimum.build_57", gaps));
    }
}
