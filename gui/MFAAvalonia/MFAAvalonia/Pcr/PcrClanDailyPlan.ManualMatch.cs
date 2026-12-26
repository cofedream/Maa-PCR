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
    internal static string PeriodAt(DateTimeOffset now) => now.ToOffset(TimeSpan.FromHours(8))
        .AddHours(-5).ToString("yyyy-MM", CultureInfo.InvariantCulture);

    internal bool Includes(string? phase, int boss, int first, int last) =>
        (phase == Phase || phase == "BC" && Phase is "B" or "C")
        && (BossMask & (1 << (boss - 1))) != 0 && (Round is not int round || first <= round && round <= last);
}

internal sealed record PcrClanManualMember(int UnitId, string Name, int Stars, bool AccountStars, string Set)
{
    internal string Settings => $"{Stars}★{(AccountStars ? "本号" : "")} · SET {Set}";
}

// A manual suggestion cannot be serialized as an executable plan. It carries no start consent.
internal sealed record PcrClanManualTeam(PcrClanDailyPlanSlot Source, int[] Units, int First, int Last,
    string Target, string Label, PcrClanManualMember[] Roster, string Operations, string Origin, string ImagePath, string ImageSha256,
    string[] Review, long? Damage, string? NoteStamp)
{
    internal string Key => Source.BundleSha256 + ":" + Source.JobId;
    internal bool NeedsReview => Review.Length > 0;
}

internal sealed record PcrClanManualMatch(string Account, DateTimeOffset ExpiresAt, string Period, string Rounds,
    PcrClanManualTeam[] Teams, string Summary, string Exclusions, string Fingerprint)
{
    // Copy only information needed in battle. Library labels, accounts, paths and links are private.
    internal string TeamText(bool confirmed)
    {
        var lines = new List<string> { $"{Period} · {Rounds} · 不借人" };
        for (var i = 0; i < Teams.Length; i++)
        {
            var team = Teams[i];
            lines.Add($"第 {i + 1} 刀 · {team.Target}" + (team.NeedsReview && !confirmed ? "（待核对原图）" : ""));
            lines.Add(string.Join(" / ", team.Roster.Select(member => $"{member.Name} {member.Settings}")));
            lines.Add(team.Operations);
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
                catch (Exception ex) when (IsManualInputError(ex)) { Reject("保存的作业包路径无效，请重新导入。"); }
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
                        saved.SavedJobs.TryGetValue(hash + ":" + id, out var entry);
                        var useSaved = entry?.ConfirmedFor != null
                            && string.Equals(entry.SnapshotPath, selected.SnapshotPath, StringComparison.OrdinalIgnoreCase);
                        if (useSaved && (!Digest(entry!.ConfirmedFor) || !Digest(entry.SnapshotSha256)
                            || !JToken.DeepEquals(entry.Job["source"], original["source"])))
                            throw new InvalidDataException("已保存的作业与原件或账号不符，请重新核对。");
                        var job = useSaved ? entry!.Job : original;
                        var reference = new PcrClanDailyPlanSlot
                        {
                            BundlePath = path, BundleSha256 = hash, JobId = id,
                            MaterialSha256 = Material(PcrClanGuide.Material(job)),
                            ConfirmedFor = useSaved ? entry!.ConfirmedFor! : ""
                        };
                        accepted.Add(ManualCandidate(original, job, useSaved ? entry : null, reference, query, period, snapshot, owned, names,
                            stars, configDirectory, imageHashes));
                    }
                    catch (Exception ex) when (IsManualInputError(ex))
                    {
                        Reject(ex is InvalidDataException ? ex.Message : "作业字段或原图不可读，请在作业库核对。");
                    }
                }
                package.Verify();
                bundles.Add(hash);
                foreach (var row in accepted)
                {
                    var key = UnitGroup(row);
                    if (!candidates.TryGetValue(key, out var previous) || ManualOrder(row, previous) < 0)
                        candidates[key] = row;
                }
            }
            catch (Exception ex) when (IsManualInputError(ex))
            {
                Reject(ex is InvalidDataException ? ex.Message : "作业包已移动或无法读取，请重新导入。");
            }
            if (candidates.Count > ManualSearchLimit) throw TooManyManualTeams();
        }

        var teams = ChooseManual(candidates.Values, cancellationToken);
        var provisional = teams.Count(t => t.NeedsReview);
        var rounds = "";
        var summary = $"已检索 {scanned} 队，匹配 {teams.Length - provisional}/3 队";
        if (provisional > 0) summary += $"，另有 {provisional} 队须对图核对";
        if (teams.Length < 3)
        {
            summary += $"。还差 {3 - teams.Length} 队，可添加本期作业包或调整筛选。";
            var conflict = candidates.Values.Where(t => !teams.Contains(t)).SelectMany(t => t.Units)
                .Intersect(teams.SelectMany(t => t.Units)).Distinct().Take(6).Select(id => names[id]).ToArray();
            if (conflict.Length > 0) Reject("其他作业与所选队伍重复使用 " + string.Join("、", conflict) + "。");
            if (candidates.Values.Any(t => teams.Any(other => other.Last < t.First || t.Last < other.First)))
                Reject("有些队伍的适用周目不重合。");
        }
        else
        {
            var min = teams.Max(t => t.First); var max = teams.Min(t => t.Last);
            rounds = query.Round is int round ? $"第 {round} 周目" : max == int.MaxValue ? $"第 {min} 周目起"
                : min == max ? $"第 {min} 周目" : $"第 {min}～{max} 周目";
            summary += $"。{rounds}，15 名角色均为本号持有。";
        }
        var fingerprints = new JArray(account, selected.SnapshotPath, selected.SnapshotSha256, catalog.Sha256,
            inputs.Stamp(Path.Combine(configDirectory, "guide-review.json")), savedHash, period, query.Phase, query.Round, query.BossMask);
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
            .Select(p => p.Value > 1 ? $"{p.Value} 项 · {p.Key}" : p.Key));
        return new(account, expires, period, rounds, teams, summary, details,
            PcrClanGuide.Hash(System.Text.Encoding.UTF8.GetBytes(fingerprints.ToString(Formatting.None))));
    }

    private static InvalidDataException TooManyManualTeams() =>
        new($"符合条件的阵容超过 {ManualSearchLimit} 队，本次未生成方案。请限定周目、BOSS 或减少作业包。");

    private static (string Units, int First, int Last) UnitGroup(PcrClanManualTeam team) =>
        (string.Join(",", team.Units.Order()), team.First, team.Last);

    private static int ManualOrder(PcrClanManualTeam a, PcrClanManualTeam b)
    {
        var c = a.NeedsReview.CompareTo(b.NeedsReview);
        if (c == 0) c = (b.Damage ?? 0).CompareTo(a.Damage ?? 0);
        return c != 0 ? c : StringComparer.Ordinal.Compare(a.Key, b.Key);
    }

    private static bool IsManualInputError(Exception ex) => ex is IOException or InvalidDataException or UnauthorizedAccessException
        or ArgumentException or InvalidOperationException or JsonException or FormatException or OverflowException or InvalidCastException;

    private static PcrClanManualTeam ManualCandidate(JObject original, JObject job, PcrClanGuideSavedJob? saved, PcrClanDailyPlanSlot reference,
        PcrClanManualQuery query, string period, JObject snapshot, IReadOnlyDictionary<int, JObject> owned,
        Dictionary<int, string> names, PcrClanGuide.AccountStars stars, string configDirectory, Dictionary<string, string> images)
    {
        if ((string?)job["period"] != period) throw new InvalidDataException($"期次不符，仅检索国服 {period} 作业。");
        if (job["boss"]?.Type != JTokenType.Integer || (int)job["boss"]! is < 1 or > 5)
            throw new InvalidDataException("通用作业尚未指定 BOSS，请先在作业库核对。");
        var boss = (int)job["boss"]!;
        var phase = (string?)job["phase"];
        if (job["round_min"]?.Type != JTokenType.Integer || job["round_max"]?.Type is not (JTokenType.Null or JTokenType.Integer))
            throw new InvalidDataException("作业周目范围不完整。");
        var first = (int)job["round_min"]!; var last = (int?)job["round_max"] ?? int.MaxValue;
        if (first is < 1 or > 100000 || last < first || last != int.MaxValue && last > 100000)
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
        if (saved == null && original["warnings"] is JArray { Count: > 0 })
            review.Add("导入作业有识别提示，须核对原图");
        if ((string?)job["support_mode"] is not ("none" or "qsjs")) review.Add("原图支援方式待核对，本方案只用自有角色");
        var ids = new int[5];
        for (var i = 0; i < ids.Length; i++)
        {
            var token = members[i];
            if (token.Type == JTokenType.Null && job["members"] is JArray { Count: 5 } candidates
                && candidates[i]?["proposal_unit_id"] is JToken { Type: JTokenType.Integer } proposal)
            {
                token = proposal;
                review.Add($"第 {i + 1} 人是头像识别候选");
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
        var inspected = new JObject { ["unit_ids"] = new JArray(ids), ["support_mode"] = "none", ["stars"] = job["stars"]?.DeepClone() };
        if (stars.Difference(inspected, useAccountForUnspecified: true) is { } difference)
            throw new InvalidDataException(difference.Split("[clan_battle_", StringSplitOptions.None)[0]);
        if (saved != null && !PcrClanGuide.MatchesSavedReview(saved, snapshot,
            new JArray(ids.Select(id => owned[id]["battle_rarity"]!.DeepClone()))))
            throw new InvalidDataException("已保存的作业或出战星级与原核对记录不符，请重新核对。");
        var note = PcrClanRecommendationRequirements.Read(configDirectory, snapshot, reference, PcrClanGuide.Material(job), out var noteStamp);
        var gear = PcrClanRecommendationRequirements.Check(snapshot, inspected, note, names);
        if (gear.Missing.Length > 0 || gear.Unknown.Length > 0)
            throw new InvalidDataException(string.Join("。", gear.Missing.Concat(gear.Unknown)));

        var damage = original["reference_damage"]?.Type == JTokenType.Integer ? (long?)original["reference_damage"] : null;
        if (original["reference_damage"]?.Type is not (null or JTokenType.Null or JTokenType.Integer) ||
            damage <= 0 || !JToken.DeepEquals(original["reference_damage"], job["reference_damage"]))
            throw new InvalidDataException("作者参考伤害无效或与原件不同，请重新核对。");
        if ((string?)source["settings_origin"] == "player_trial") review.Add("开场设置由玩家拟定");
        var sets = job["set_by_unit"] as JObject;
        var roster = ids.Select((id, index) => new PcrClanManualMember(id, names[id], (int)owned[id]["battle_rarity"]!,
            inspected["stars"]![index]!.Type == JTokenType.Null, State(sets?[id.ToString(CultureInfo.InvariantCulture)]))).ToArray();
        if (roster.Any(member => member.Set == "待核") || State(job["auto"]) == "待核" ||
            sets?.Count != 5) review.Add("开场 AUTO 或 SET 未识别完整");
        var controls = DescribeManualOperations(job, ids, names, review);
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
            "game_capture" => "国服游戏内推荐",
            "web_capture" => "国服网页 · " + (string?)source["url"],
            _ => $"{source["bvid"]} · P{source["page"]} · {source["at_seconds"]} 秒"
        };
        var target = $"{query.Phase}{boss}";
        var label = $"{target} · {job["package"]} / {job["team_label"]}";
        return new(reference, ids, first, last, target, label, roster, controls, origin, path, hash, review.ToArray(), damage, noteStamp);
    }

    private static string State(JToken? token) => token?.Type == JTokenType.Boolean ? (bool)token ? "开" : "关" : "待核";

    private static string DescribeManualOperations(JObject job, int[] ids, IReadOnlyDictionary<int, string> names, List<string> review)
    {
        var keys = ids.Select(i => i.ToString(CultureInfo.InvariantCulture)).ToArray();
        var initial = $"开场 AUTO {State(job["auto"])}";
        if (job["switches"] is not JArray steps || steps.Count > 90)
        {
            review.Add("战中操作轴未识别");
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
                review.Add("战中操作轴不完整，请以原图为准");
                return initial;
            }
            previous = (int)row["remaining_seconds"]!;
            var actions = changes.Properties().Select(p => $"{names[int.Parse(p.Name, CultureInfo.InvariantCulture)]} SET {State(p.Value)}").ToList();
            if (row["auto"]!.Type == JTokenType.Boolean) actions.Insert(0, "AUTO " + State(row["auto"]));
            lines.Add($"剩余 {previous} 秒 · {string.Join("，", actions)}");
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
        var best = (Count: 0, Known: 0, Damage: 0m);
        var indexes = new int[3];
        for (var i = 0; i < n; i++)
        {
            token.ThrowIfCancellationRequested();
            var a = teams[i];
            Consider(i, -1, -1);
            for (var j = i + 1; j < n; j++)
            {
                if ((later[i][j / 64] & (1UL << (j % 64))) == 0) continue;
                if (((j - i) & 255) == 0) token.ThrowIfCancellationRequested();
                var b = teams[j];
                if (best.Count == 3 && (3, Known(a) + 2 * Known(b), (decimal)(a.Damage ?? 0) + 2m * (b.Damage ?? 0)).CompareTo(best) <= 0) break;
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

        static int Known(PcrClanManualTeam t) => t.NeedsReview ? 0 : 1;
        void Consider(int i, int j, int k)
        {
            var count = k >= 0 ? 3 : j >= 0 ? 2 : 1;
            if (count < best.Count) return;
            var known = Known(teams[i]) + (j < 0 ? 0 : Known(teams[j])) + (k < 0 ? 0 : Known(teams[k]));
            var damage = (decimal)(teams[i].Damage ?? 0) + (j < 0 ? 0 : teams[j].Damage ?? 0) + (k < 0 ? 0 : teams[k].Damage ?? 0);
            if ((count, known, damage).CompareTo(best) <= 0) return;
            best = (count, known, damage);
            indexes[0] = i; indexes[1] = j; indexes[2] = k;
        }
    }
}
