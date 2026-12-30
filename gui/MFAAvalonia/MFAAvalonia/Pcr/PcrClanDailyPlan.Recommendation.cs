using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Runtime.CompilerServices;
using System.Threading;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

[assembly: InternalsVisibleTo("PcrProfileSwitch.Tests")]

namespace MFAAvalonia.Pcr;

internal delegate IReadOnlyDictionary<string, PcrClanTrialResult> PcrClanProofReader(string repository, IReadOnlyDictionary<string, JObject> plans, int battleSpeed);
internal sealed record PcrClanTrialChoice(string Label, PcrClanDailyPlanSlot Reference)
{
    public override string ToString() => Label;
}
internal sealed record PcrClanRecommendationPreview(PcrClanDailyPlanDocument Plan, string Summary, string Details, IReadOnlyList<PcrClanTrialChoice> Trials);

public static partial class PcrClanDailyPlan
{
    internal const int TrialBattleSpeed = 2;
    private sealed record Candidate(string Key, PcrClanDailyPlanSlot Reference, int[] Units, JObject Plan,
        JObject Job, string Label, long? AuthorDamage, PcrClanRecommendationNote Note, string? NoteStamp, PcrClanGearCheck Gear);

    public static PcrClanDailyPlanDocument Recommend(PcrClanDailyPlanDocument document, PcrClanGuideDocument currentGuide,
        int? lockedSlot, string guideStatePath, string configDirectory, string repository, DateTimeOffset now)
        => RequireThree(EvaluateRecommendation(document, currentGuide, lockedSlot, guideStatePath, configDirectory, repository, now, estimate: false));

    internal static PcrClanDailyPlanDocument RequireThree(PcrClanRecommendationPreview preview)
    {
        if (preview.Plan.Slots.Count < 3) throw new InvalidDataException(preview.Summary + Environment.NewLine + preview.Details);
        return preview.Plan;
    }

    internal static (PcrClanDailyPlanSlot Reference, JObject Job, JObject Snapshot, PcrGuideCatalog Catalog) LoadRecommendationEntry(
        PcrClanGuideDocument current, string guideStatePath, string configDirectory, string repository, DateTimeOffset now)
    {
        var saved = PcrClanGuide.Read(Local(guideStatePath), out var stamp);
        var key = current.BundleSha256 + ":" + current.SelectedJobId;
        if (!saved.SavedJobs.TryGetValue(key, out var entry) || !Digest(entry.ConfirmedFor)
            || !string.Equals(entry.SnapshotPath, current.SnapshotPath, StringComparison.OrdinalIgnoreCase)
            || entry.SnapshotSha256 != current.SnapshotSha256)
            throw new InvalidDataException("请先为本号核对当前作业的五人和操作并保存。");
        var reference = new PcrClanDailyPlanSlot { BundlePath = current.BundlePath, BundleSha256 = current.BundleSha256,
            JobId = current.SelectedJobId, MaterialSha256 = Material(entry.Job), ConfirmedFor = entry.ConfirmedFor! };
        var inputs = new PcrClanGuide.PlanInputs();
        var resolved = Resolve(reference, saved, configDirectory, repository, now, inputs);
        _ = AuthorDamage(inputs, reference, entry.Job);
        var snapshot = PcrClanGuide.Snapshot(resolved.Document, configDirectory, repository, now, inputs, out var catalog);
        inputs.Verify();
        if (PcrClanGuide.Stamp(guideStatePath) != stamp) throw new IOException("原作业已改变，请重读。");
        return (reference, entry.Job, snapshot, catalog);
    }

    private static long? AuthorDamage(PcrClanGuide.PlanInputs inputs, PcrClanDailyPlanSlot reference, JObject savedJob)
    {
        var original = ((JArray)inputs.Json(reference.BundlePath)["jobs"]!).OfType<JObject>()
            .Single(job => (string?)job["source"]?["job_id"] == reference.JobId);
        var author = original["reference_damage"];
        if (author?.Type is null or JTokenType.Null)
        {
            if (savedJob["reference_damage"]?.Type == JTokenType.Integer)
                throw new InvalidDataException("原作业没有参考伤害。请清空作业中的参考伤害并重新核对，再填写本号最低伤害。");
            return null;
        }
        if (author.Type != JTokenType.Integer || (long)author <= 0 || !JToken.DeepEquals(author, savedJob["reference_damage"]))
            throw new InvalidDataException("原作业参考伤害与已核对内容不一致，请对照原件重新保存。");
        return (long)author;
    }

    internal static PcrClanRecommendationPreview EvaluateRecommendation(PcrClanDailyPlanDocument document, PcrClanGuideDocument currentGuide,
        int? lockedSlot, string guideStatePath, string configDirectory, string repository, DateTimeOffset now,
        PcrClanProofReader? readProof = null, bool estimate = true, CancellationToken cancellationToken = default)
    {
        Validate(document);
        if (lockedSlot is < 1 or > 3) throw new ArgumentOutOfRangeException(nameof(lockedSlot));
        var locked = document.Slots.SingleOrDefault(s => s.Slot == lockedSlot);
        if (lockedSlot.HasValue && locked == null) throw new InvalidDataException($"第 {lockedSlot} 刀尚未设置，无法锁定。");
        if (string.IsNullOrWhiteSpace(currentGuide.SnapshotPath)) throw new InvalidDataException("请先在“账号资料与刷新”选用本号的账号资料。");
        var inputs = new PcrClanGuide.PlanInputs();
        var snapshot = PcrClanGuide.Snapshot(currentGuide, configDirectory, repository, now, inputs, out var catalog);
        var period = (string?)currentGuide.Job["period"];
        if (string.IsNullOrWhiteSpace(period)) throw new InvalidDataException("请先选择本期作业和账号资料。");
        var saved = PcrClanGuide.Read(Local(guideStatePath), out var stamp);
        var knownPaths = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var slot in document.Slots) knownPaths[slot.BundleSha256] = slot.BundlePath;
        knownPaths[saved.BundleSha256] = saved.BundlePath;
        knownPaths[currentGuide.BundleSha256] = currentGuide.BundlePath;
        foreach (var (key, entry) in saved.SavedJobs)
            if (key.Length > 65 && key[64] == ':' && !string.IsNullOrEmpty(entry.BundlePath)) knownPaths.TryAdd(key[..64], entry.BundlePath);
        var owned = ((JArray)snapshot["units"]!).Select(u => (int)u["unit_id"]!).ToHashSet();
        var names = catalog.Units.ToDictionary(u => u.UnitId, u => u.Name);
        var stars = new PcrClanGuide.AccountStars(snapshot, names);
        var candidates = new List<Candidate>();
        var reasons = new List<string>();
        var lockedKey = locked == null ? null : locked.BundleSha256 + ":" + locked.JobId;
        foreach (var (key, entry) in saved.SavedJobs.OrderBy(p => p.Key, StringComparer.Ordinal))
        {
            cancellationToken.ThrowIfCancellationRequested();
            var job = entry.Job;
            if (!Digest(entry.ConfirmedFor) || key.Length <= 65 || key[64] != ':'
                || !string.Equals(entry.SnapshotPath, currentGuide.SnapshotPath, StringComparison.OrdinalIgnoreCase)
                || entry.SnapshotSha256 != currentGuide.SnapshotSha256 || (string?)job["period"] != period
                || job["switches"] is not JArray { Count: 0 } || (string?)job["support_mode"] is not ("none" or "qsjs")
                || job["unit_ids"] is not JArray { Count: 5 } members) continue;
            var label = $"{job["package"]} / {job["team_label"]}（BOSS {job["boss"]}）";
            try
            {
                if (members.Any(value => value.Type != JTokenType.Integer)) throw new InvalidDataException("五人角色编号不完整。");
                var units = members.Values<int>().ToArray();
                var missing = units.Where(id => !owned.Contains(id)).Select(id => names.GetValueOrDefault(id, id.ToString())).ToArray();
                if (missing.Length > 0) throw new InvalidDataException("持有名单中没有 " + string.Join("、", missing) + "。");
                if (stars.Difference(job, useAccountForUnspecified: true) is { } difference) throw new InvalidDataException(difference);
                if (!knownPaths.TryGetValue(key[..64], out var path) || string.IsNullOrEmpty(path)) throw new InvalidDataException("请重新载入原作业包并保存。");
                var reference = new PcrClanDailyPlanSlot { BundlePath = path, BundleSha256 = key[..64], JobId = key[65..],
                    MaterialSha256 = Material(job), ConfirmedFor = entry.ConfirmedFor! };
                if (key == lockedKey && (reference.MaterialSha256 != locked!.MaterialSha256 || reference.ConfirmedFor != locked.ConfirmedFor))
                    throw new InvalidDataException("原预设材料或核对记录已改变。");
                var plan = Resolve(reference, saved, configDirectory, repository, now, inputs).Plan;
                var author = AuthorDamage(inputs, reference, job);
                var note = PcrClanRecommendationRequirements.Read(configDirectory, snapshot, reference, job, out var noteStamp);
                candidates.Add(new(key, reference, units, plan, job, label, author, note, noteStamp, PcrClanRecommendationRequirements.Check(snapshot, job, note, names)));
            }
            catch (Exception ex) when (ex is IOException or InvalidDataException or ArgumentException or InvalidOperationException or JsonException)
            {
                var detail = $"{label}：{ex.Message}";
                if (key == lockedKey) throw new InvalidDataException($"第 {lockedSlot} 刀不能锁定。{detail}", ex);
                reasons.Add(detail);
            }
        }

        var proofs = (readProof ?? PcrClanTrialProof.Read)(repository, candidates.ToDictionary(c => c.Key, c => c.Plan), TrialBattleSpeed);
        var passed = new List<Candidate>();
        var trial = new List<Candidate>();
        var trialStatus = new Dictionary<string, string>();
        var observations = new Dictionary<string, string>();
        foreach (var candidate in candidates)
        {
            proofs.TryGetValue(candidate.Key, out var proof);
            var result = Assess(candidate, proof);
            observations[candidate.Key] = result.Detail;
            if (result.Qualified) passed.Add(candidate);
            else if (candidate.Gear.Missing.Length == 0 && candidate.Gear.Unknown.Length == 0)
            {
                trial.Add(candidate);
                trialStatus[candidate.Key] = result.Status;
            }
            else reasons.Add(candidate.Label + "：" + result.Detail);
        }
        if (lockedKey != null)
        {
            var index = passed.FindIndex(c => c.Key == lockedKey);
            if (index < 0) throw new InvalidDataException($"第 {lockedSlot} 刀不能锁定。{observations.GetValueOrDefault(lockedKey, "该队的作业、持有资料或核对状态已变化。")}");
            var first = passed[index];
            passed.RemoveAt(index);
            passed.Insert(0, first);
        }
        var chosen = ChooseUpToThree(passed, lockedKey != null, names, out var conflict);
        var proposed = new PcrClanDailyPlanDocument();
        var available = new Queue<Candidate>(lockedKey == null ? chosen : chosen.Skip(1));
        var details = new List<string>();
        var trialChoices = new List<PcrClanTrialChoice>();
        for (var number = 1; number <= 3; number++)
        {
            var row = number == lockedSlot ? chosen[0] : available.Count > 0 ? available.Dequeue() : null;
            if (row == null) continue;
            var reference = row.Reference;
            reference.Slot = number;
            proposed.Slots.Add(reference);
            details.Add(PcrText.T("pcr.clan.daily.plan.recommendation.evaluate_recommendation", number, row.Label, observations[row.Key]));
        }
        var summary = PcrText.T("pcr.clan.daily.plan.recommendation.evaluate_recommendation_2", chosen.Length, candidates.Count);
        if (chosen.Length < 3)
        {
            summary += PcrText.T("pcr.clan.daily.plan.recommendation.evaluate_recommendation_3", 3 - chosen.Length);
            if (conflict != null) reasons.Add(conflict);
            if (candidates.Count == 0) reasons.Add(PcrText.T("pcr.clan.daily.plan.recommendation.evaluate_recommendation_4"));
        }
        if (trial.Count > 0)
        {
            cancellationToken.ThrowIfCancellationRequested();
            var estimates = estimate ? PcrClanTrialCalculator.Estimate(repository, configDirectory, snapshot,
                trial.ToDictionary(c => c.Key, c => c.Job), cancellationToken) : new Dictionary<string, (long? Damage, string Reason)>();
            details.Add(PcrText.T("pcr.clan.daily.plan.recommendation.evaluate_recommendation_5"));
            foreach (var row in trial.OrderByDescending(c => estimates.GetValueOrDefault(c.Key).Damage))
            {
                var score = estimates.GetValueOrDefault(row.Key);
                var hint = score.Damage.HasValue ? PcrText.T("pcr.clan.daily.plan.recommendation.evaluate_recommendation_6", score.Damage.Value.ToString("N0")) : "";
                if (!string.IsNullOrWhiteSpace(score.Reason)) hint += " " + score.Reason;
                var label = $"【{trialStatus[row.Key]}】{row.Label}";
                details.Add(label + "：" + observations[row.Key] + hint);
                trialChoices.Add(new(label, row.Reference));
            }
        }
        details.AddRange(reasons);
        VerifyNotes(candidates, configDirectory, snapshot);
        inputs.Verify();
        if (PcrClanGuide.Stamp(guideStatePath) != stamp) throw new IOException("原作业在推荐过程中发生变化，请重新读取。");
        Validate(proposed);
        return new(proposed, summary, string.Join(Environment.NewLine, details), trialChoices);
    }

    private static (bool Qualified, string Status, string Detail) Assess(Candidate row, PcrClanTrialResult? proof)
    {
        long? threshold = row.AuthorDamage is long author ? (long)decimal.Ceiling(author * 0.70m) : row.Note.MinimumDamage;
        var details = new List<string>();
        if (threshold is null) details.Add(PcrText.T("pcr.clan.daily.plan.recommendation.static"));
        else details.Add(row.AuthorDamage.HasValue
            ? PcrText.T("pcr.clan.daily.plan.recommendation.static_2", row.AuthorDamage.Value.ToString("N0"), threshold.Value.ToString("N0"))
            : PcrText.T("pcr.clan.daily.plan.recommendation.static_3", threshold.Value.ToString("N0")));
        var status = PcrText.T("pcr.clan.daily.plan.recommendation.static_4");
        if (proof == null) details.Add(PcrText.T("pcr.clan.daily.plan.recommendation.static_5"));
        else
        {
            status = threshold.HasValue ? PcrText.T("pcr.clan.daily.plan.recommendation.static_6") : PcrText.T("pcr.clan.daily.plan.recommendation.static_7");
            var kind = proof.Kind == "formal" ? PcrText.T("pcr.clan.calibration.target_title_2") : PcrText.T("pcr.clan.calibration.target_title");
            var ratio = row.AuthorDamage is long reference ? $"（{proof.Damage * 100m / reference:F1}%）" : "";
            details.Add(PcrText.T("pcr.clan.daily.plan.recommendation.static_8", kind, proof.Damage.ToString("N0"), ratio));
            if (threshold.HasValue && proof.Damage < threshold)
            {
                var capped = proof.FullHpLimit is long cap && proof.Damage >= cap && cap < threshold;
                status = capped ? PcrText.T("pcr.clan.daily.plan.recommendation.static_10") : PcrText.T("pcr.clan.daily.plan.recommendation.static_9");
                details.Add(capped ? PcrText.T("pcr.clan.daily.plan.recommendation.static_12") : PcrText.T("pcr.clan.daily.plan.recommendation.static_11"));
            }
        }
        if (row.Note.Equipment.Count == 0) details.Add(PcrText.T("pcr.clan.daily.plan.recommendation.static_13"));
        details.AddRange(row.Gear.Matched);
        details.AddRange(row.Gear.Missing);
        details.AddRange(row.Gear.Unknown);
        return (threshold.HasValue && proof != null && proof.Damage >= threshold && row.Gear.Missing.Length == 0 && row.Gear.Unknown.Length == 0, status,
            string.Join(" ", details));
    }

    internal static void ReviewRecommendation(PcrClanDailyPlanDocument proposed, PcrClanGuideDocument selectedGuide,
        string guideStatePath, string configDirectory, string repository, DateTimeOffset now, PcrClanProofReader? readProof = null)
    {
        _ = Review(proposed, guideStatePath, configDirectory, repository, now, true, out var plans);
        var inputs = new PcrClanGuide.PlanInputs();
        var snapshot = PcrClanGuide.Snapshot(selectedGuide, configDirectory, repository, now, inputs, out var catalog);
        var names = catalog.Units.ToDictionary(u => u.UnitId, u => u.Name);
        var stars = new PcrClanGuide.AccountStars(snapshot, names);
        var roster = ((JArray)snapshot["units"]!).Select(u => (int)u["unit_id"]!).ToHashSet();
        var candidates = new List<Candidate>();
        foreach (var (slot, document, plan) in plans)
        {
            if (document.SnapshotSha256 != selectedGuide.SnapshotSha256
                || !string.Equals(document.SnapshotPath, selectedGuide.SnapshotPath, StringComparison.OrdinalIgnoreCase)
                || !JToken.DeepEquals(plan["period"], selectedGuide.Job["period"]))
                throw new InvalidDataException("当前账号资料或期次与预览时不同，请重新配三刀。");
            if (stars.Difference(plan) is { } reason) throw new InvalidDataException($"第 {slot} 刀未入选。{reason}");
            var reference = proposed.Slots.Single(s => s.Slot == slot);
            var actor = document.Job;
            var units = ((JArray)actor["unit_ids"]!).Values<int>().ToArray();
            if (units.Any(id => !roster.Contains(id))) throw new InvalidDataException($"第 {slot} 刀不满足五人全自有。");
            var note = PcrClanRecommendationRequirements.Read(configDirectory, snapshot, reference, actor, out var noteStamp);
            candidates.Add(new(reference.BundleSha256 + ":" + reference.JobId, reference, units, plan, actor, $"第 {slot} 刀",
                AuthorDamage(inputs, reference, actor), note, noteStamp, PcrClanRecommendationRequirements.Check(snapshot, actor, note, names)));
        }
        var proofs = (readProof ?? PcrClanTrialProof.Read)(repository, candidates.ToDictionary(c => c.Key, c => c.Plan), TrialBattleSpeed);
        foreach (var row in candidates)
        {
            var result = Assess(row, proofs.GetValueOrDefault(row.Key));
            if (!result.Qualified) throw new InvalidDataException($"{row.Label}目前不能保存为达标推荐。{result.Detail}");
        }
        VerifyNotes(candidates, configDirectory, snapshot);
        inputs.Verify();
    }

    private static void VerifyNotes(List<Candidate> candidates, string configDirectory, JObject snapshot)
    {
        foreach (var row in candidates)
        {
            _ = PcrClanRecommendationRequirements.Read(configDirectory, snapshot, row.Reference, row.Job, out var stamp);
            if (stamp != row.NoteStamp) throw new IOException($"{row.Label}的达标线或装备条件已改变，请重新配队。");
        }
    }

    private static Candidate[] ChooseUpToThree(List<Candidate> teams, bool lockFirst, Dictionary<int, string> names, out string? conflict)
    {
        conflict = null;
        if (teams.Count == 0) return Array.Empty<Candidate>();
        var best = new[] { teams[0] };
        var blocks = (teams.Count + 63) / 64;
        var later = new ulong[teams.Count][];
        for (var i = 0; i < teams.Count; i++)
        {
            later[i] = new ulong[blocks];
            for (var j = i + 1; j < teams.Count; j++)
            {
                int shared = 0;
                foreach (var unit in teams[i].Units)
                    if (Array.IndexOf(teams[j].Units, unit) >= 0) { shared = unit; break; }
                if (shared == 0) later[i][j / 64] |= 1UL << (j % 64);
                else conflict ??= PcrText.T("pcr.clan.daily.plan.recommendation.choose_up_to_three", teams[i].Label, teams[j].Label, names.GetValueOrDefault(shared), shared);
            }
        }
        for (var i = 0; i < teams.Count && (!lockFirst || i == 0); i++)
            for (var j = i + 1; j < teams.Count; j++)
            {
                if ((later[i][j / 64] & (1UL << (j % 64))) == 0) continue;
                if (best.Length < 2) best = new[] { teams[i], teams[j] };
                for (var block = j / 64; block < blocks; block++)
                {
                    var shared = later[i][block] & later[j][block];
                    if (shared != 0) return new[] { teams[i], teams[j], teams[block * 64 + BitOperations.TrailingZeroCount(shared)] };
                }
            }
        return best;
    }
}
