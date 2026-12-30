using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

public static partial class PcrClanDailyPlan
{
    // These labels explain an already chosen lineup. None of the plans assembled for
    // the read-only receipt reader escape this method or confer permission to fight.
    internal static IReadOnlyDictionary<string, string> ManualProofStatus(
        IReadOnlyList<PcrClanDailyPlanSlot> selected, string selectedPhase, PcrClanGuideDocument currentGuide,
        string guideStatePath, string configDirectory, string repository, DateTimeOffset now,
        PcrClanProofReader? readProof = null, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var unverified = PcrText.T("pcr.clan.daily.plan.manual.proof.pcr_clan_daily_plan");
        var statuses = new Dictionary<string, string>(StringComparer.Ordinal);
        if (selected.Count == 0) return statuses;
        var references = selected.GroupBy(s => s.BundleSha256 + ":" + s.JobId, StringComparer.Ordinal).ToArray();
        foreach (var group in references) statuses[group.Key] = unverified;
        if (selected.Count > 3 || selectedPhase is not ("B" or "C" or "D" or "E")
            || currentGuide.Job["period"]?.Type != JTokenType.String) return statuses;

        try
        {
            var inputs = new PcrClanGuide.PlanInputs();
            var snapshot = PcrClanGuide.Snapshot(currentGuide, configDirectory, repository, now, inputs, out var catalog);
            var saved = PcrClanGuide.Read(Local(guideStatePath), out var stamp);
            var names = catalog.Units.ToDictionary(u => u.UnitId, u => u.Name);
            var stars = new PcrClanGuide.AccountStars(snapshot, names);
            var rows = new List<Candidate>();
            foreach (var group in references)
            {
                cancellationToken.ThrowIfCancellationRequested();
                if (group.Count() != 1) continue;
                var reference = group.Single();
                try
                {
                    if (!Digest(reference.ConfirmedFor) || !saved.SavedJobs.TryGetValue(group.Key, out var entry)
                        || entry.ConfirmedFor != reference.ConfirmedFor || !Digest(entry.SnapshotSha256)
                        || !string.Equals(entry.SnapshotPath, currentGuide.SnapshotPath, StringComparison.OrdinalIgnoreCase)
                        || !JToken.DeepEquals(entry.Job["period"], currentGuide.Job["period"])
                        || Material(entry.Job) != reference.MaterialSha256) continue;
                    var job = entry.Job;
                    if (job["auto"]?.Type != JTokenType.Boolean || !(bool)job["auto"]!
                        || job["switches"] is not JArray { Count: 0 }
                        || PcrClanGuide.SupportRequirement(job, snapshot) != null)
                    {
                        statuses[group.Key] = PcrText.T("pcr.clan.daily.plan.manual.proof.pcr_clan_daily_plan_2");
                        continue;
                    }
                    var document = new PcrClanGuideDocument
                    {
                        BundlePath = reference.BundlePath, BundleSha256 = reference.BundleSha256,
                        SelectedJobId = reference.JobId, Job = job, SnapshotPath = currentGuide.SnapshotPath,
                        SnapshotSha256 = currentGuide.SnapshotSha256
                    };
                    var plan = PcrClanGuide.BuildPlan(document, configDirectory, repository, now, inputs);
                    if (stars.Difference(plan) != null) continue;
                    // A refresh changes the snapshot hash. Verify the original reviewed job
                    // separately, then let read_trials compare both teams' actual growth data
                    // against the current snapshot. Never pass a historical hash as current.
                    var original = (JObject)plan.DeepClone();
                    original["snapshot"]!["sha256"] = entry.SnapshotSha256;
                    original["snapshot"]!["path"] = Local(entry.SnapshotPath);
                    if (PcrClanGuide.Fingerprint(original) != entry.ConfirmedFor) continue;
                    var note = PcrClanRecommendationRequirements.Read(configDirectory, snapshot, reference, job, out var noteStamp);
                    var gear = PcrClanRecommendationRequirements.Check(snapshot, job, note, names);
                    if (gear.Unknown.Length != 0 || gear.Missing.Length != 0)
                    {
                        statuses[group.Key] = PcrText.T("pcr.clan.daily.plan.manual.proof.pcr_clan_daily_plan_3");
                        continue;
                    }
                    // A shared BC job is reviewed as BC. Only the private receipt query is
                    // narrowed to the phase displayed on this row. The ordinary BC reader
                    // requires BOTH difficulties and reports the lower result.
                    if ((string?)plan["phase"] != selectedPhase)
                    {
                        if ((string?)plan["phase"] != "BC" || selectedPhase is not ("B" or "C")) continue;
                        plan["phase"] = selectedPhase;
                        plan["confirmed_for"] = PcrClanGuide.Fingerprint(plan);
                    }
                    rows.Add(new(group.Key, reference, ((JArray)plan["unit_ids"]!).Values<int>().ToArray(),
                        plan, job, reference.JobId, AuthorDamage(inputs, reference, job), note, noteStamp, gear));
                }
                catch (Exception error) when (error is not OperationCanceledException)
                {
                    // A broken optional reference must not hide receipts for the other teams.
                    statuses[group.Key] = unverified;
                }
            }
            if (rows.Count == 0) return statuses;
            cancellationToken.ThrowIfCancellationRequested();
            var records = (readProof ?? PcrClanTrialProof.Read)(repository, rows.ToDictionary(r => r.Key, r => r.Plan), TrialBattleSpeed);
            cancellationToken.ThrowIfCancellationRequested();
            inputs.Verify();
            if (PcrClanGuide.Stamp(guideStatePath) != stamp) return statuses;
            foreach (var row in rows)
            {
                try
                {
                    VerifyNotes(new List<Candidate> { row }, configDirectory, snapshot);
                    var proof = records.GetValueOrDefault(row.Key);
                    statuses[row.Key] = ManualResult(row, proof);
                }
                catch (Exception error) when (error is not OperationCanceledException)
                {
                    statuses[row.Key] = unverified;
                }
            }
        }
        catch (Exception) when (!cancellationToken.IsCancellationRequested)
        {
            // A player may use a build without the reader or with a missing private ledger.
            foreach (var key in statuses.Keys) statuses[key] = PcrText.T("pcr.clan.daily.plan.manual.proof.pcr_clan_daily_plan_4");
        }
        return statuses;
    }

    private static string ManualResult(Candidate row, PcrClanTrialResult? proof)
    {
        if (proof == null || proof.Kind is not ("formal" or "simulation") || proof.Damage < 0
            || proof.FullHpLimit <= 0 || string.IsNullOrWhiteSpace(proof.IntentId))
            return PcrText.T("pcr.clan.daily.plan.manual.proof.manual_result");
        var kind = proof.Kind == "formal" ? PcrText.T("pcr.clan.calibration.target_title_2") : PcrText.T("pcr.clan.calibration.target_title");
        // A same-condition result is still useful without a benchmark. Only the
        // formal recommendation needs a qualifying minimum before it can be saved.
        if (row.AuthorDamage == null && row.Note.MinimumDamage == null)
            return PcrText.T("pcr.clan.daily.plan.manual.proof.manual_result_2", kind, proof.Damage.ToString("N0"));
        var result = Assess(row, proof);
        var status = result.Qualified ? PcrText.T("pcr.clan.daily.plan.manual.proof.manual_result_3") : result.Status;
        return PcrText.T("pcr.clan.daily.plan.manual.proof.manual_result_4", status, kind, proof.Damage.ToString("N0")) + (result.Qualified ? "" : PcrText.T("pcr.clan.daily.plan.manual.proof.manual_result_5"));
    }
}
