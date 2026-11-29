using System;
using System.Collections.Generic;
using MFAAvalonia.Pcr;
using Newtonsoft.Json.Linq;

// GUI tests consume the results of verification. Raw battle evidence is tested separately.
internal sealed class ClanTrialReceiptFixture
{
    private readonly Dictionary<(string Fingerprint, int BattleSpeed), PcrClanTrialResult> records = new();

    internal void Record(JObject plan, long damage, bool defeated = false, int battleSpeed = 2)
    {
        records[(PcrClanGuide.Fingerprint(plan), battleSpeed)] =
            new PcrClanTrialResult(damage, "simulation", Guid.NewGuid().ToString("N"), defeated ? damage : null);
    }

    internal void Forget(JObject plan, int battleSpeed = 2) =>
        records.Remove((PcrClanGuide.Fingerprint(plan), battleSpeed));

    internal IReadOnlyDictionary<string, PcrClanTrialResult> Read(
        string repository, IReadOnlyDictionary<string, JObject> plans, int battleSpeed)
    {
        var matches = new Dictionary<string, PcrClanTrialResult>(StringComparer.Ordinal);
        foreach (var (job, plan) in plans)
        {
            if (records.TryGetValue((PcrClanGuide.Fingerprint(plan), battleSpeed), out var result))
                matches.Add(job, result);
        }
        return matches;
    }
}
