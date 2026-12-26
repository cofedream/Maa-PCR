using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using MFAAvalonia.Pcr;
using Newtonsoft.Json.Linq;

internal static class ClanManualProofChecks
{
    internal static void Run(string repository, PcrGuideCatalog catalog, string originalBundle, JObject snapshot, DateTimeOffset now)
    {
        var config = Directory.CreateDirectory(Path.Combine(repository, "manual-proof")).FullName;
        var store = new PcrGuideStore(Path.Combine(config, "guide-review.json"));
        store.Load();
        store.Save(new() { Input = new() { Catalog = catalog } });
        var accounts = new PcrGuideAccountStore(config);
        var account = (string)snapshot["account_id"]!;
        accounts.Save(Encoding.UTF8.GetBytes(snapshot.ToString()), catalog, account, now, null);
        var path = PcrClanGuide.SnapshotPaths(config).Single();
        var guide = new PcrClanGuideDocument { SnapshotPath = path, SnapshotSha256 = PcrClanGuide.Stamp(path)! };
        var library = Path.Combine(config, "agent-guide-review.json");
        var bundlePath = Path.Combine(config, "manual-bundle.json");
        var bundle = JObject.Parse(File.ReadAllText(originalBundle));
        var jobs = bundle["jobs"]!.OfType<JObject>().ToDictionary(j => (string)j["source"]!["job_id"]!);
        jobs["one"]["reference_damage"] = 1_000;
        jobs["two"]["reference_damage"] = 1_001;
        jobs["three"]["reference_damage"] = JValue.CreateNull();
        File.WriteAllText(bundlePath, bundle.ToString(), new UTF8Encoding(false));
        var draft = new PcrClanDailyPlanDocument();
        var plans = new List<JObject>();
        foreach (var id in new[] { "one", "two", "three" })
        {
            PcrClanGuide.Select(guide, bundlePath, id);
            PcrClanGuide.Save(guide, library, PcrClanGuide.Stamp(library), config, repository, now, true);
            PcrClanDailyPlan.Assign(draft, plans.Count + 1, guide, library, config, repository, now);
            plans.Add(PcrClanGuide.BuildPlan(guide, config, repository, now));
        }
        var libraryStamp = PcrClanGuide.Stamp(library);
        var trials = new ClanTrialReceiptFixture();
        var ids = draft.Slots.Select(s => s.BundleSha256 + ":" + s.JobId).ToArray();
        var view = JObject.FromObject(guide);
        static void Require(bool valid, string reason)
        {
            if (!valid) throw new InvalidOperationException("clan_manual_proof_" + reason);
        }
        string[] Labels(PcrClanProofReader? reader = null, PcrClanGuideDocument? current = null, DateTimeOffset? at = null)
        {
            var labels = PcrClanDailyPlan.ManualProofStatus(draft.Slots, current ?? guide, library, config, repository,
                at ?? now, reader ?? trials.Read);
            return ids.Select(id => labels[id]).ToArray();
        }
        static bool Passed(string value) => value.Contains("本号实测达标");
        Require(Labels().All(label => label.Contains("建议模拟")), "no_trials");
        trials.Record(plans[0], 700);
        trials.Record(plans[1], 700);
        trials.Record(plans[2], 500);
        var rows = Labels();
        Require(Passed(rows[0]) && rows[0].Contains("模拟") && rows[1].Contains("未达标")
            && rows[2].Contains("最低线"), "rounded_threshold_or_personal_minimum");
        trials.Record(plans[1], 600, defeated: true);
        Require(Labels()[1].Contains("足血"), "partial_hp");
        trials.Record(plans[1], 701);
        var third = draft.Slots[2];
        PcrClanRecommendationRequirements.Save(config, snapshot, third, guide.Job,
            new(500, Array.Empty<PcrClanGearRequirement>()), null);
        var formal = Labels((root, candidates, speed) =>
        {
            var matches = trials.Read(root, candidates, speed).ToDictionary(r => r.Key, r => r.Value);
            matches[ids[0]] = matches[ids[0]] with { Kind = "formal" };
            return matches;
        });
        Require(formal.All(Passed) && formal[0].Contains("正式"), "formal_and_simulation");
        Require(!Labels((_, _, _) => throw new TimeoutException()).Any(Passed), "optional_reader_timeout");
        Require(!Labels(at: now.AddDays(2)).Any(Passed), "expired_snapshot");
        var different = view.ToObject<PcrClanGuideDocument>()!;
        different.Job["period"] = "2026-10";
        Require(!Labels(current: different).Any(Passed), "wrong_period");
        var other = (JObject)snapshot.DeepClone();
        other["account_id"] = "7654321";
        accounts.Save(Encoding.UTF8.GetBytes(other.ToString()), catalog, "7654321", now, null);
        different = view.ToObject<PcrClanGuideDocument>()!;
        different.SnapshotPath = PcrClanGuide.SnapshotPaths(config).Single(p => p != path);
        different.SnapshotSha256 = PcrClanGuide.Stamp(different.SnapshotPath)!;
        Require(!Labels(current: different).Any(Passed), "wrong_account");
        var first = draft.Slots[0];
        first.BundlePath = Path.Combine(config, "missing.json");
        rows = Labels();
        Require(!Passed(rows[0]) && Passed(rows[1]) && Passed(rows[2]), "missing_original_isolated");
        first.BundlePath = bundlePath;
        var changedNote = Labels((root, candidates, speed) =>
        {
            var slot = draft.Slots[1];
            var job = guide.SavedJobs[ids[1]].Job;
            var requirement = new PcrClanGearRequirement((int)job["unit_ids"]![0]!, 2, 1);
            PcrClanRecommendationRequirements.Save(config, snapshot, slot, job, new(null, new[] { requirement }), null);
            return trials.Read(root, candidates, speed);
        });
        Require(Passed(changedNote[0]) && !Passed(changedNote[1]) && !Passed(Labels()[1]), "gear_changed_during_read");
        Require(PcrClanGuide.Stamp(library) == libraryStamp && JToken.DeepEquals(view, JObject.FromObject(guide))
            && !File.Exists(PcrClanDailyPlan.PathFor(config)) && !File.Exists(PcrClanDailyExecution.PathFor(config)),
            "display_is_read_only");
        var refreshed = (JObject)snapshot.DeepClone();
        refreshed["observed_at"] = now.ToString("O");
        accounts.Save(Encoding.UTF8.GetBytes(refreshed.ToString()), catalog, account, now, accounts.Stamp(catalog, account));
        guide.SnapshotSha256 = PcrClanGuide.Stamp(path)!;
        Require(!Passed(Labels()[0]), "no_automatic_carry_over");
        PcrClanGuide.Select(guide, bundlePath, "one");
        trials.Record(PcrClanGuide.BuildPlan(guide, config, repository, now), 800);
        Require(Passed(Labels()[0]) && guide.ConfirmedFor == null && PcrClanGuide.Stamp(library) == libraryStamp,
            "current_snapshot_reverified_without_saving_confirmation");
        try
        {
            PcrClanDailyPlan.ManualProofStatus(draft.Slots, guide, library, config, repository, now, trials.Read,
                new CancellationToken(true));
            throw new InvalidOperationException("clan_manual_proof_cancellation");
        }
        catch (OperationCanceledException) { }
        Console.WriteLine("PCR clan manual proof checks passed.");
    }
}
