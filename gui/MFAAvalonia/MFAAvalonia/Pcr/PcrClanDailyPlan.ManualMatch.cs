using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Threading;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

internal sealed record PcrClanManualQuery(string Phase, int? Round, int BossMask)
{
    internal IReadOnlyList<int[]> ExcludedTeams { get; init; } = Array.Empty<int[]>();
    internal IReadOnlySet<string> OriginalTeamKeys { get; init; } = new HashSet<string>(StringComparer.Ordinal);

    internal static string PeriodAt(DateTimeOffset now) => now.ToOffset(TimeSpan.FromHours(8))
        .AddHours(-5).ToString("yyyy-MM", CultureInfo.InvariantCulture);

    internal bool Includes(string? phase, int? boss, int first, int last) =>
        (phase == Phase || phase == "BC" && Phase is "B" or "C")
        && (boss is null || boss is >= 1 and <= 5 && (BossMask & (1 << (boss.Value - 1))) != 0)
        && (Round is not int round || first <= round && round <= last);
}

internal sealed record PcrClanManualMember(int UnitId, string Name, int Stars, bool AccountStars, string Set)
{
    internal int? GuideStars { get; init; }
    internal bool StarMismatch => GuideStars is int value && Stars != value;
    internal bool SetProposal { get; init; }
    internal string Settings => (StarMismatch ? PcrText.T("pcr.clan.daily.plan.manual.match.settings_2", Stars, GuideStars) : $"{Stars}★{(AccountStars ? PcrText.T("pcr.clan.daily.plan.manual.match.settings") : "")}")
        + PcrText.T("pcr.clan.daily.plan.manual.match.settings_3", StateLabel(Set), SetProposal ? PcrText.T("pcr.clan.daily.plan.manual.match.settings_4") : "");
    internal static string StateLabel(string state) => state switch
    {
        "开" => PcrText.T("pcr.axis.view.apply_auto_button_2"),
        "关" => PcrText.T("pcr.axis.view.apply_auto_button"),
        _ => PcrText.T("pcr.clan.daily.plan.manual.match.state_label"),
    };
}

// A manual suggestion cannot be serialized as an executable plan. It carries no start consent.
internal sealed record PcrClanManualTeam(PcrClanDailyPlanSlot Source, int[] Units, int First, int Last,
    string Target, string Label, PcrClanManualMember[] Roster, string Operations, string Origin, string ImagePath, string ImageSha256,
    string[] Review, long? Damage, string? NoteStamp)
{
    internal string Key => Source.BundleSha256 + ":" + Source.JobId;
    internal bool NeedsReview => Review.Length > 0;
    internal string Phase { get; init; } = "";
    internal string SourcePhase { get; init; } = "";
    internal bool FromSavedJob { get; init; }
    internal bool CanRestoreGeneric { get; init; }
    internal bool Generic { get; init; }
    internal int? Boss { get; init; }
    internal int AllowedBossMask { get; init; }
    internal bool HasStarMismatch => Roster.Any(member => member.StarMismatch);
    internal string[] GrowthWarnings { get; init; } = Array.Empty<string>();

    // Only the display copy gets a target. Nothing is saved to the job or to a battle plan.
    internal PcrClanManualTeam BoundTo(int boss)
    {
        if (boss is < 1 or > 5 || (AllowedBossMask & (1 << (boss - 1))) == 0 || !Generic && Boss != boss)
            throw new InvalidDataException("所选 BOSS 不在本队的适用范围内，请重新选择。");
        if (Boss == boss) return this;
        var target = $"{Phase}{boss}";
        return this with { Boss = boss, Target = target, Label = target + Label[Target.Length..] };
    }
}

internal sealed record PcrClanManualMatch(string Account, DateTimeOffset ExpiresAt, string Period, string Rounds,
    PcrClanManualTeam[] Teams, string Summary, string Exclusions, string Fingerprint)
{
    // Copy only information needed in battle. Library labels, accounts, paths and links are private.
    internal string TeamText(bool confirmed)
    {
        var lines = new List<string> { PcrText.T("pcr.clan.daily.plan.manual.match.team_text", Period, Rounds) };
        for (var i = 0; i < Teams.Length; i++)
        {
            var team = Teams[i];
            lines.Add(PcrText.T("pcr.clan.daily.plan.manual.match.team_text_2", i + 1, team.Target) + (team.NeedsReview && !confirmed ? PcrText.T("pcr.clan.daily.plan.manual.match.team_text_3") : ""));
            lines.Add(string.Join(" / ", team.Roster.Select(member => $"{member.Name} {member.Settings}")));
            lines.Add(team.Operations);
            if (team.HasStarMismatch) lines.Add(PcrText.T("pcr.clan.daily.plan.manual.match.team_text_4"));
            lines.AddRange(team.GrowthWarnings);
        }
        return string.Join(Environment.NewLine, lines);
    }
}

public static partial class PcrClanDailyPlan
{
    // The compatibility table is quadratic. Keep at most 2 MiB of bitsets (4096 x 4096 bits).
    // Reject an oversized query explicitly instead of displaying an incomplete best match.
    private const int ManualSearchLimit = 4096;
    // Match the signed-in user's local roster against the library, without requiring prior runs.
    // Only the selected rows are sent to the optional local evidence reader, after matching.
    internal static PcrClanManualMatch MatchManual(PcrClanGuideDocument selected, IReadOnlyList<string> extraBundles,
        PcrClanManualQuery query, string guideStatePath, string configDirectory, string repository, DateTimeOffset now,
        CancellationToken cancellationToken = default)
    {
        if (query.Phase is not ("B" or "C" or "D" or "E") || query.Round is < 1 or > 100000 || query.BossMask is < 1 or > 31)
            throw new InvalidDataException("请选择阶段和至少一个 BOSS。周目可留空，填写时须为 1～100000 的整数。");
        if (query.ExcludedTeams is null || query.ExcludedTeams.Count > ManualSearchLimit || query.ExcludedTeams.Any(t =>
            t is not { Length: 5 } || t.Any(id => id <= 0) || t.Distinct().Count() != 5))
            throw new InvalidDataException("换队记录不完整或数量过多，请恢复已排除的阵容后重试。");
        var excluded = query.ExcludedTeams.Select(LineupKey).ToHashSet(StringComparer.Ordinal);
        if (query.OriginalTeamKeys is null || query.OriginalTeamKeys.Count > ManualSearchLimit ||
            query.OriginalTeamKeys.Any(key => key is not { Length: > 65 } || key[64] != ':' || !Digest(key[..64])))
            throw new InvalidDataException("改选 BOSS 的作业记录无效，请重新检索。");
        var originalKeys = query.OriginalTeamKeys.ToHashSet(StringComparer.Ordinal);
        if (string.IsNullOrWhiteSpace(selected.SnapshotPath))
            throw new InvalidDataException("请先选用有效的账号资料。若选用失败，请重新选择，或到“账号资料与刷新”刷新角色并点“使用资料并返回”。");
        cancellationToken.ThrowIfCancellationRequested();
        var inputs = new PcrClanGuide.PlanInputs();
        var snapshot = PcrClanGuide.Snapshot(selected, configDirectory, repository, now, inputs, out var catalog);
        var account = (string)snapshot["account_id"]!;
        var expires = PcrGuideData.Observation((string)snapshot["observed_at"]!).AddHours(24);
        var period = PcrClanManualQuery.PeriodAt(now);
        var saved = PcrClanGuide.Read(Local(guideStatePath), out var savedHash);
        var names = catalog.Units.ToDictionary(unit => unit.UnitId, unit => unit.Name);
        var owned = ((JArray)snapshot["units"]!).OfType<JObject>().ToDictionary(unit => (int)unit["unit_id"]!);
        var stars = new PcrClanGuide.AccountStars(snapshot, names);
        var unknown = ((JArray)snapshot["unknown_fields"]!).Values<string>().OfType<string>().ToHashSet(StringComparer.Ordinal);
        var reasons = new Dictionary<string, int>(StringComparer.Ordinal);
        void Reject(string reason) => reasons[reason] = reasons.GetValueOrDefault(reason) + 1;
        // A bundle can be used immediately, even if no job has been saved for this snapshot.
        var sources = new Dictionary<string, string?>(StringComparer.OrdinalIgnoreCase);
        if (!string.IsNullOrEmpty(selected.BundlePath)) sources.Add(Local(selected.BundlePath), selected.BundleSha256);
        foreach (var path in extraBundles) sources.TryAdd(Local(path), null);
        foreach (var (key, entry) in saved.SavedJobs)
            if (key.Length > 65 && key[64] == ':' && Digest(key[..64]) && !string.IsNullOrWhiteSpace(entry.BundlePath))
            {
                try { sources.TryAdd(Local(entry.BundlePath), key[..64]); }
                catch (Exception ex) when (IsManualInputError(ex)) { Reject(PcrText.T("pcr.clan.daily.plan.manual.match.match_manual")); }
            }
        if (sources.Count == 0) throw new InvalidDataException("还没有可检索的作业。请在作业库获取本期视频作业，或点“添加作业包”选择本机 JSON。");

        var imageHashes = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        var scanned = 0;
        var bundles = new HashSet<string>(StringComparer.Ordinal);
        var candidates = new Dictionary<(string Units, int First, int Last), PcrClanManualTeam>();
        foreach (var (path, expected) in sources)
        {
            cancellationToken.ThrowIfCancellationRequested();
            try
            {
                // Release each package's embedded pictures before reading another.
                var package = new PcrClanGuide.PlanInputs();
                var hash = package.Stamp(path);
                if (expected != null && hash != expected) throw new InvalidDataException("作业包已改变，请重新导入。");
                if (bundles.Contains(hash)) continue;
                var material = PcrClanGuide.ValidateBundle(package.Json(path));
                var originalRows = ((JArray)material["jobs"]!).OfType<JObject>();
                var accepted = new List<PcrClanManualTeam>();
                foreach (var original in originalRows)
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    scanned++;
                    try
                    {
                        var id = (string)original["source"]!["job_id"]!;
                        var key = hash + ":" + id;
                        saved.SavedJobs.TryGetValue(key, out var entry);
                        var useSaved = entry?.ConfirmedFor != null
                            && string.Equals(entry.SnapshotPath, selected.SnapshotPath, StringComparison.OrdinalIgnoreCase);
                        if (useSaved && (!Digest(entry!.ConfirmedFor) || !Digest(entry.SnapshotSha256)
                            || !JToken.DeepEquals(entry.Job["source"], original["source"])))
                            throw new InvalidDataException("已保存的作业与原件或账号不符，请重新核对。");
                        // Only the author's original package can grant a change of target.
                        // Rebuild the entire candidate from it, including the roster and SET.
                        if (useSaved && DeclaresGeneric(original) && entry!.Job["boss"]?.Type == JTokenType.Integer
                            && (int)entry.Job["boss"]! is >= 1 and <= 5 && (originalKeys.Contains(key)
                                || !query.Includes((string?)entry.Job["phase"], (int)entry.Job["boss"]!,
                                    (int)entry.Job["round_min"]!, (int?)entry.Job["round_max"] ?? int.MaxValue)))
                            useSaved = false;
                        var job = useSaved ? entry!.Job : original;
                        var reference = new PcrClanDailyPlanSlot
                        {
                            BundlePath = path, BundleSha256 = hash, JobId = id,
                            MaterialSha256 = Material(PcrClanGuide.Material(job)),
                            ConfirmedFor = useSaved ? entry!.ConfirmedFor! : ""
                        };
                        accepted.Add(ManualCandidate(original, job, useSaved ? entry : null, reference, query, period, snapshot, owned, names,
                            stars, unknown, configDirectory, imageHashes));
                    }
                    catch (Exception ex) when (IsManualInputError(ex))
                    {
                        Reject(ex is InvalidDataException ? ex.Message : PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_2"));
                    }
                }
                package.Verify();
                bundles.Add(hash);
                foreach (var row in accepted)
                {
                    var key = UnitGroup(row);
                    if (excluded.Contains(key.Units))
                    {
                        Reject(PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_3"));
                        continue;
                    }
                    if (!candidates.TryGetValue(key, out var previous) || ManualOrder(row, previous) < 0)
                        candidates[key] = row;
                }
            }
            catch (Exception ex) when (IsManualInputError(ex))
            {
                Reject(ex is InvalidDataException ? ex.Message : PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_4"));
            }
            if (candidates.Count > ManualSearchLimit) throw TooManyManualTeams();
        }

        var teams = ChooseManual(candidates.Values, cancellationToken);
        var provisional = teams.Count(t => t.NeedsReview);
        var rounds = "";
        var summary = PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_5", scanned);
        if (teams.Length == 3 && provisional > 0)
            summary += provisional == 3 ? PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_7") : PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_6", provisional);
        else if (provisional > 0 && provisional == teams.Length)
            summary += PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_8", provisional);
        else
        {
            summary += PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_9", teams.Length - provisional);
            if (provisional > 0) summary += PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_10", provisional);
        }
        if (teams.Length < 3)
        {
            summary += PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_11", 3 - teams.Length);
            var conflict = candidates.Values.Where(t => !teams.Contains(t)).SelectMany(t => t.Units)
                .Intersect(teams.SelectMany(t => t.Units)).Distinct().Take(6).Select(id => names[id]).ToArray();
            if (conflict.Length > 0) Reject(PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_12", string.Join("、", conflict)));
            if (candidates.Values.Any(t => teams.Any(other => other.Last < t.First || t.Last < other.First)))
                Reject(PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_13"));
        }
        else
        {
            var min = teams.Max(t => t.First); var max = teams.Min(t => t.Last);
            rounds = query.Round is int round ? PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_14", round) : max == int.MaxValue ? PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_15", min)
                : min == max ? PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_14", min) : PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_16", min, max);
            summary += PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_17", rounds);
        }
        var fingerprints = new JArray(account, selected.SnapshotPath, selected.SnapshotSha256, catalog.Sha256,
            inputs.Stamp(Path.Combine(configDirectory, "guide-review.json")), savedHash, period, query.Phase, query.Round, query.BossMask);
        fingerprints.Add(new JArray(excluded.Order(StringComparer.Ordinal)));
        fingerprints.Add(new JArray(originalKeys.Order(StringComparer.Ordinal)));
        foreach (var team in teams)
        {
            cancellationToken.ThrowIfCancellationRequested();
            if (PcrClanGuide.Stamp(team.Source.BundlePath) != team.Source.BundleSha256 ||
                PcrClanGuide.Stamp(team.ImagePath) != team.ImageSha256)
                throw new IOException("作业或原图已改变，请重新检索。");
            fingerprints.Add(new JArray(team.Key, team.Source.MaterialSha256, team.NoteStamp, team.ImageSha256));
        }
        inputs.Verify();
        if (PcrClanGuide.Stamp(guideStatePath) != savedHash) throw new IOException("作业库在匹配时发生变化，请重新检索。");
        var details = string.Join(Environment.NewLine, reasons.OrderByDescending(p => p.Value).Take(16)
            .Select(p => p.Value > 1 ? PcrText.T("pcr.clan.daily.plan.manual.match.match_manual_18", p.Value, p.Key) : p.Key));
        return new(account, expires, period, rounds, teams, summary, details,
            PcrClanGuide.Hash(System.Text.Encoding.UTF8.GetBytes(fingerprints.ToString(Formatting.None))));
    }

    private static InvalidDataException TooManyManualTeams() =>
        new($"符合条件的阵容超过 {ManualSearchLimit} 队，本次未生成方案。请限定周目、BOSS 或减少作业包。");

    private static string LineupKey(int[] members) =>
        string.Join(",", members.Order().Select(id => id.ToString(CultureInfo.InvariantCulture)));

    private static (string Units, int First, int Last) UnitGroup(PcrClanManualTeam team) =>
        (LineupKey(team.Units), team.First, team.Last);

    private static int ManualOrder(PcrClanManualTeam a, PcrClanManualTeam b)
    {
        var c = ManualScore(b).CompareTo(ManualScore(a));
        return c != 0 ? c : StringComparer.Ordinal.Compare(a.Key, b.Key);
    }

    // Prefer fully specified, previously reviewed teams. For tentative teams, count
    // unresolved checks before using estimated damage (which may not apply to this account).
    private static (int Known, int Reviewed, int Growth, int Clarity, decimal Damage) ManualScore(PcrClanManualTeam team) =>
        (team.NeedsReview ? 0 : 1, !team.NeedsReview && Digest(team.Source.ConfirmedFor) ? 1 : 0,
            -team.GrowthWarnings.Length, team.NeedsReview ? -team.Review.Length - team.Roster.Count(m => m.AccountStars) : 0,
            team.Damage ?? 0);

    private static bool IsManualInputError(Exception ex) => ex is IOException or InvalidDataException or UnauthorizedAccessException
        or ArgumentException or InvalidOperationException or JsonException or FormatException or OverflowException or InvalidCastException;

    // The video importer writes these two independent markers for the generic grid.
    // An empty selection, an OCR miss or the word "通用" in a title alone is not sufficient.
    private static bool DeclaresGeneric(JObject original) =>
        original["source"] is JObject source && source.Property("kind") == null
        && original["boss"]?.Type == JTokenType.Null
        && string.IsNullOrWhiteSpace((string?)original["boss_name"])
        && original["team_label"]?.Type == JTokenType.String
        && (string)original["team_label"]! is { Length: > 3 } label && label.StartsWith("通用队", StringComparison.Ordinal)
        && label[3] != '0' && label[3..].All(char.IsAsciiDigit)
        && original["warnings"] is JArray warnings
        && warnings.Any(item => item.Type == JTokenType.String && (string?)item == "原图声明通用队伍，BOSS须明确选择。");

    private static PcrClanManualTeam ManualCandidate(JObject original, JObject job, PcrClanGuideSavedJob? saved, PcrClanDailyPlanSlot reference,
        PcrClanManualQuery query, string period, JObject snapshot, IReadOnlyDictionary<int, JObject> owned,
        Dictionary<int, string> names, PcrClanGuide.AccountStars stars, ISet<string> unknown,
        string configDirectory, Dictionary<string, string> images)
    {
        if ((string?)job["period"] != period) throw new InvalidDataException($"期次不符，仅检索国服 {period} 作业。");
        var genericSource = DeclaresGeneric(original);
        var generic = saved == null && genericSource;
        if (!generic && (job["boss"]?.Type != JTokenType.Integer || (int)job["boss"]! is < 1 or > 5))
            throw new InvalidDataException("未识别 BOSS，也未标明通用队伍，请在作业库核对。");
        var boss = (int?)job["boss"];
        var phase = (string?)job["phase"];
        if (job["round_min"]?.Type != JTokenType.Integer || job["round_max"]?.Type is not (JTokenType.Null or JTokenType.Integer))
            throw new InvalidDataException("作业周目范围不完整。");
        var first = (int)job["round_min"]!; var last = (int?)job["round_max"] ?? int.MaxValue;
        if (first is < 1 or > 100000 || last < first || job["round_max"]?.Type == JTokenType.Integer && last > 100000)
            throw new InvalidDataException("作业周目范围无效。");
        if (!query.Includes(phase, boss, first, last)) throw new InvalidDataException("阶段、周目或 BOSS 不符合筛选。");
        var source = (JObject)original["source"]!;
        if (source.Property("kind") == null) PcrClanGuide.ValidateVideoSource(source);
        else
        {
            if ((string?)source["region"] != "CN") throw new InvalidDataException("其他服务器的截图作业未计入国服配队。");
            PcrClanGuide.RequireCaptureMatch(original, job, source);
        }
        if ((string?)job["support_mode"] == "specified" || (string?)original["support_mode"] == "specified"
            || job["support_unit_id"]?.Type is not (null or JTokenType.Null)
            || original["support_unit_id"]?.Type is not (null or JTokenType.Null))
            throw new InvalidDataException("作业指定了支援，本次不借人。");
        if (job["unit_ids"] is not JArray { Count: 5 } members)
            throw new InvalidDataException("作业未列出五名角色。");

        var review = new List<string>();
        if (generic) review.Add(PcrText.T("pcr.clan.daily.plan.manual.match.manual_candidate"));
        if (saved == null && original["warnings"] is JArray { Count: > 0 })
            review.Add(PcrText.T("pcr.clan.daily.plan.manual.match.manual_candidate_2"));
        if ((string?)job["support_mode"] is not ("none" or "qsjs")) review.Add(PcrText.T("pcr.clan.daily.plan.manual.match.manual_candidate_3"));
        var ids = new int[5];
        for (var i = 0; i < ids.Length; i++)
        {
            var token = members[i];
            if (token.Type == JTokenType.Null && job["members"] is JArray { Count: 5 } candidates
                && candidates[i] is JObject candidate && candidate["proposal_unit_id"] is JToken { Type: JTokenType.Integer } proposal)
            {
                if (candidate["unit_id"]?.Type is not (null or JTokenType.Null) && !JToken.DeepEquals(candidate["unit_id"], proposal))
                    throw new InvalidDataException("头像候选与已识别角色冲突，请对照原图核对。");
                token = proposal;
                review.Add(PcrText.T("pcr.clan.daily.plan.manual.match.manual_candidate_4", i + 1));
            }
            if (token.Type != JTokenType.Integer || !names.ContainsKey((int)token))
                throw new InvalidDataException("角色形态或编号不明，请在作业库核对五人。");
            ids[i] = (int)token;
        }
        if (ids.Distinct().Count() != 5) throw new InvalidDataException("单队角色重复，请对照原图核对形态。");
        if (ids.Any(stars.OwnershipUnknown))
            throw new InvalidDataException("本队角色的持有资料标为未知，请重新刷新账号。");
        var absent = ids.Where(id => !owned.ContainsKey(id)).Select(id => names[id]).ToArray();
        if (absent.Length > 0) throw new InvalidDataException((snapshot["ownership_complete"]?.Value<bool>() == true
            ? "本号缺少 " : "持有资料中未核实 ") + string.Join("、", absent) + "。");
        if (job["stars"] is not JArray { Count: 5 } requested ||
            requested.Any(value => value.Type != JTokenType.Null && (value.Type != JTokenType.Integer || (int)value is < 1 or > 6)))
            throw new InvalidDataException("作业星级须为 1～6 星，未标注的角色可留空。");
        // Check all five account readings first, so an earlier adjustable mismatch cannot
        // conceal an unknown or invalid star value later in the team.
        var inspected = new JObject { ["unit_ids"] = new JArray(ids), ["support_mode"] = "none",
            ["stars"] = new JArray(ids.Select(_ => JValue.CreateNull())) };
        if (stars.Difference(inspected, useAccountForUnspecified: true) is { } difference)
            throw new InvalidDataException(difference.Split("[clan_battle_", StringSplitOptions.None)[0]);
        if (saved != null && !PcrClanGuide.MatchesSavedReview(saved, snapshot,
            new JArray(ids.Select((id, index) => requested[index].Type == JTokenType.Null
                ? owned[id]["battle_rarity"]!.DeepClone() : requested[index].DeepClone()))))
            throw new InvalidDataException("已保存的作业或出战星级与原核对记录不符，请重新核对。");
        var note = PcrClanRecommendationRequirements.Read(configDirectory, snapshot, reference, PcrClanGuide.Material(job), out var noteStamp);
        var gear = PcrClanRecommendationRequirements.Check(snapshot, inspected, note, names);
        if (gear.Missing.Length > 0 || gear.Unknown.Length > 0)
            throw new InvalidDataException(string.Join("。", gear.Missing.Concat(gear.Unknown)));

        var damage = original["reference_damage"]?.Type == JTokenType.Integer ? (long?)original["reference_damage"] : null;
        if (original["reference_damage"]?.Type is not (null or JTokenType.Null or JTokenType.Integer) ||
            damage <= 0 || !JToken.DeepEquals(original["reference_damage"], job["reference_damage"]))
            throw new InvalidDataException("作者参考伤害无效或与原件不同，请重新核对。");
        if ((string?)source["settings_origin"] == "player_trial") review.Add(PcrText.T("pcr.clan.daily.plan.manual.match.manual_candidate_5"));
        var roster = ManualRoster(job, saved == null, ids, names, owned, requested, review);
        var controls = DescribeManualOperations(job, ids, names, review);
        var growth = review.Count == 0 ? Array.Empty<string>() : GrowthWarnings(roster, owned, unknown).ToArray();
        review.AddRange(growth);
        var path = Local((string?)source["image_path"] ?? "");
        var imageHash = (string?)source["image_sha256"];
        if (!Digest(imageHash) || !string.Equals(Path.GetExtension(path), ".png", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("缺少可核对的 PNG 原图或摘要。");
        if (!images.TryGetValue(path, out var hash))
        {
            var bytes = PcrGuideData.ReadLocal(path);
            if (!bytes.AsSpan().StartsWith(new byte[] { 137, 80, 78, 71, 13, 10, 26, 10 }))
                throw new InvalidDataException("作业原图不是有效的 PNG。");
            images[path] = hash = PcrClanGuide.Hash(bytes);
        }
        if (hash != imageHash) throw new InvalidDataException("作业原图已经改变，请重新导入。");
        var origin = (string?)source["kind"] switch
        {
            "game_capture" => PcrText.T("pcr.clan.daily.plan.manual.match.manual_candidate_6"),
            "web_capture" => PcrText.T("pcr.clan.daily.plan.manual.match.manual_candidate_7", (string?)source["url"]),
            _ => PcrText.T("pcr.clan.daily.plan.manual.match.manual_candidate_8", source["bvid"], source["page"], source["at_seconds"])
        };
        var mask = boss is int fixedBoss ? 1 << (fixedBoss - 1) : query.BossMask;
        var target = generic
            ? PcrText.T("pcr.clan.daily.plan.manual.match.manual_candidate_9", query.Phase, string.Join("、", Enumerable.Range(1, 5).Where(n => (mask & (1 << (n - 1))) != 0)))
            : $"{query.Phase}{boss}";
        var label = $"{target} · {job["package"]} / {job["team_label"]}";
        if (review.Count > 0) reference.ConfirmedFor = "";
        return new(reference, ids, first, last, target, label, roster, controls, origin, path, hash, review.ToArray(), damage, noteStamp)
        {
            Phase = query.Phase, SourcePhase = phase!, Generic = generic, Boss = boss, AllowedBossMask = mask,
            FromSavedJob = saved != null, CanRestoreGeneric = saved != null && genericSource, GrowthWarnings = growth
        };
    }

    private static PcrClanManualMember[] ManualRoster(JObject job, bool raw, int[] ids,
        IReadOnlyDictionary<int, string> names, IReadOnlyDictionary<int, JObject> owned, JArray requested, List<string> review)
    {
        static bool ForMember(JObject cell, int id)
        {
            var actual = cell["unit_id"];
            var proposal = cell["proposal_unit_id"];
            if (actual?.Type is not (null or JTokenType.Null) && (actual.Type != JTokenType.Integer || (int)actual != id)) return false;
            if (proposal?.Type is not (null or JTokenType.Null) && (proposal.Type != JTokenType.Integer || (int)proposal != id)) return false;
            return actual?.Type == JTokenType.Integer || proposal?.Type == JTokenType.Integer;
        }

        var sets = job["set_by_unit"] as JObject;
        var roster = new PcrClanManualMember[ids.Length];
        for (var index = 0; index < ids.Length; index++)
        {
            var id = ids[index];
            var set = sets?[id.ToString(CultureInfo.InvariantCulture)];
            var proposal = false;
            if (raw && job["members"] is JArray { Count: 5 } cells && cells[index] is JObject cell
                && cell["set"]?.Type == JTokenType.Boolean && ForMember(cell, id))
            {
                // A detected mark is still a proposal and must be checked against the image.
                if (set?.Type is null or JTokenType.Null) { set = cell["set"]; proposal = true; }
                else if (!JToken.DeepEquals(set, cell["set"])) set = null;
            }
            var member = new PcrClanManualMember(id, names[id], (int)owned[id]["battle_rarity"]!,
                requested[index].Type == JTokenType.Null, State(set)) { GuideStars = (int?)requested[index], SetProposal = proposal };
            roster[index] = member;
            if (member.StarMismatch)
                review.Add(PcrText.T("pcr.clan.daily.plan.manual.match.manual_roster", member.Name, member.Stars, member.GuideStars));
        }
        if (roster.Any(member => member.SetProposal)) review.Add(PcrText.T("pcr.clan.daily.plan.manual.match.manual_roster_2"));
        if (roster.Any(member => member.Set == "待核") || State(job["auto"]) == "待核" ||
            sets?.Properties().Any(pair => !ids.Any(id => id.ToString(CultureInfo.InvariantCulture) == pair.Name)) == true)
            review.Add(PcrText.T("pcr.clan.daily.plan.manual.match.manual_roster_3"));
        return roster;
    }

    // Only compare pending suggestions. A missing slot or an unknown value says nothing
    // about gear. Use unlocked rarity, not a player's deliberate 5-to-3 star adjustment.
    private static IEnumerable<string> GrowthWarnings(IEnumerable<PcrClanManualMember> roster,
        IReadOnlyDictionary<int, JObject> owned, ISet<string> unknown)
    {
        foreach (var member in roster)
        {
            var unit = owned[member.UnitId];
            var path = $"units.{member.UnitId}";
            if (unit["rarity"]?.Type != JTokenType.Integer || (int)unit["rarity"]! is not (>= 1 and < 5)
                || unknown.Contains(path + ".rarity") || unknown.Contains(path + ".unique_equipment")
                || unit["unique_equipment"] is not JArray equipment
                || equipment.Any(item => item["is_equipped"]?.Type == JTokenType.Boolean && (bool)item["is_equipped"]!)) continue;
            var empty = equipment.OfType<JObject>().Where(item => item["slot"]?.Type == JTokenType.Integer
                && (int)item["slot"]! is 1 or 2 && item["is_equipped"]?.Type == JTokenType.Boolean && !(bool)item["is_equipped"]!
                && !unknown.Contains($"{path}.unique_equipment.{item["slot"]}")
                && !unknown.Contains($"{path}.unique_equipment.{item["slot"]}.is_equipped"))
                .Select(item => (int)item["slot"]!).ToArray();
            if (empty.Length > 0)
                yield return PcrText.T("pcr.clan.daily.plan.manual.match.growth_warnings",
                    member.Name, unit["rarity"], string.Join("、", empty));
        }
    }

    private static string State(JToken? token) => token?.Type == JTokenType.Boolean ? (bool)token ? "开" : "关" : "待核";

    private static string DescribeManualOperations(JObject job, int[] ids, IReadOnlyDictionary<int, string> names, List<string> review)
    {
        var keys = ids.Select(i => i.ToString(CultureInfo.InvariantCulture)).ToArray();
        var initial = PcrText.T("pcr.clan.daily.plan.manual.match.describe_manual_operations", PcrClanManualMember.StateLabel(State(job["auto"])));
        if (job["switches"] is not JArray steps || steps.Count > 90)
        {
            review.Add(PcrText.T("pcr.clan.daily.plan.manual.match.describe_manual_operations_2"));
            return initial;
        }
        var previous = 90;
        var lines = new List<string> { initial };
        foreach (var step in steps)
        {
            if (step is not JObject row || row.Properties().Any(p => p.Name is not ("remaining_seconds" or "auto" or "set_by_unit")) ||
                row["remaining_seconds"]?.Type != JTokenType.Integer ||
                (int)row["remaining_seconds"]! is not (>= 0 and < 90) || (int)row["remaining_seconds"]! >= previous ||
                row["auto"]?.Type is not (JTokenType.Boolean or JTokenType.Null) || row["set_by_unit"] is not JObject changes ||
                changes.Properties().Any(p => !keys.Contains(p.Name) || p.Value.Type != JTokenType.Boolean) ||
                row["auto"]!.Type == JTokenType.Null && !changes.HasValues)
            {
                review.Add(PcrText.T("pcr.clan.daily.plan.manual.match.describe_manual_operations_3"));
                return initial;
            }
            previous = (int)row["remaining_seconds"]!;
            var actions = changes.Properties().Select(p => $"{names[int.Parse(p.Name, CultureInfo.InvariantCulture)]} SET {PcrClanManualMember.StateLabel(State(p.Value))}").ToList();
            if (row["auto"]!.Type == JTokenType.Boolean) actions.Insert(0, "AUTO " + PcrClanManualMember.StateLabel(State(row["auto"])));
            lines.Add(PcrText.T("pcr.clan.daily.plan.manual.match.describe_manual_operations_4", previous, string.Join("，", actions)));
        }
        return string.Join(Environment.NewLine, lines);
    }

    // Sort by individual value; the first compatible third row is optimal for each pair.
    // Pairwise intersection is sufficient for closed round ranges to share one round.
    internal static PcrClanManualTeam[] ChooseManual(IEnumerable<PcrClanManualTeam> candidates, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        var teams = candidates.Order(Comparer<PcrClanManualTeam>.Create(ManualOrder))
            .DistinctBy(UnitGroup).Take(ManualSearchLimit + 1).ToArray();
        var n = teams.Length;
        if (n > ManualSearchLimit) throw TooManyManualTeams();
        if (n == 0) return Array.Empty<PcrClanManualTeam>();
        var words = (n + 63) / 64;
        var later = new ulong[n][];
        for (var i = 0; i < n; i++)
        {
            token.ThrowIfCancellationRequested();
            var a = teams[i];
            var row = later[i] = new ulong[words];
            for (var j = i + 1; j < n; j++)
            {
                var b = teams[j];
                if (a.Last < b.First || b.Last < a.First) continue;
                var shared = false;
                foreach (var id in a.Units) if (Array.IndexOf(b.Units, id) >= 0) { shared = true; break; }
                if (!shared) row[j / 64] |= 1UL << (j % 64);
            }
        }
        var scores = teams.Select(ManualScore).ToArray();
        var best = (Count: 0, Known: 0, Reviewed: 0, Growth: 0, Clarity: 0, Damage: 0m);
        var indexes = new int[3];
        for (var i = 0; i < n; i++)
        {
            token.ThrowIfCancellationRequested();
            Consider(i, -1, -1);
            for (var j = i + 1; j < n; j++)
            {
                if ((later[i][j / 64] & (1UL << (j % 64))) == 0) continue;
                if (((j - i) & 255) == 0) token.ThrowIfCancellationRequested();
                if (best.Count == 3 && Score(i, j, j).CompareTo(best) <= 0) break;
                Consider(i, j, -1);
                for (var w = j / 64; w < words; w++)
                {
                    var mask = later[i][w] & later[j][w];
                    if (mask == 0) continue;
                    Consider(i, j, 64 * w + BitOperations.TrailingZeroCount(mask));
                    break;
                }
            }
        }
        return indexes.Take(best.Count).Select(index => teams[index]).ToArray();

        (int Count, int Known, int Reviewed, int Growth, int Clarity, decimal Damage) Score(int i, int j, int k)
        {
            var a = scores[i];
            var b = j < 0 ? default : scores[j];
            var c = k < 0 ? default : scores[k];
            return (k >= 0 ? 3 : j >= 0 ? 2 : 1, a.Known + b.Known + c.Known,
                a.Reviewed + b.Reviewed + c.Reviewed, a.Growth + b.Growth + c.Growth,
                a.Clarity + b.Clarity + c.Clarity, a.Damage + b.Damage + c.Damage);
        }
        void Consider(int i, int j, int k)
        {
            var score = Score(i, j, k);
            if (score.CompareTo(best) <= 0) return;
            best = score;
            indexes[0] = i; indexes[1] = j; indexes[2] = k;
        }
    }
}
