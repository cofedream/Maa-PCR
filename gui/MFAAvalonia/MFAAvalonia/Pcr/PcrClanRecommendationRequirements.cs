using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using MFAAvalonia.Helper;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

public sealed record PcrClanGearRequirement(int UnitId, int Slot, int? MinimumLevel);
public sealed record PcrClanRecommendationNote(long? MinimumDamage, IReadOnlyList<PcrClanGearRequirement> Equipment);
public sealed record PcrClanGearCheck(string[] Missing, string[] Unknown, string[] Matched);

// Player-reviewed requirements are separate from battle receipts. A note contains no result or eligibility flag.
public static class PcrClanRecommendationRequirements
{
    private static JObject Binding(JObject snapshot, PcrClanDailyPlanSlot jobRef, JObject job)
    {
        var server = (string?)snapshot["server"];
        var account = (string?)snapshot["account_id"];
        var material = PcrClanGuide.Hash(Encoding.UTF8.GetBytes(PcrClanGuide.Canonical(job).ToString(Formatting.None)));
        if (server != "cn-bilibili" || string.IsNullOrEmpty(account) || account.Length > 30
            || !account.All(char.IsAsciiDigit) || account.All(c => c == '0')
            || jobRef.BundleSha256.Length != 64 || !jobRef.BundleSha256.All(char.IsAsciiHexDigit)
            || string.IsNullOrWhiteSpace(jobRef.JobId) || jobRef.JobId != (string?)job["source"]?["job_id"]
            || !string.Equals(material, jobRef.MaterialSha256, StringComparison.Ordinal))
            throw new InvalidDataException("账号或作业原件与当前核对记录不符。");
        return new JObject
        {
            ["server"] = server, ["account_id"] = account, ["bundle_sha256"] = jobRef.BundleSha256,
            ["job_id"] = jobRef.JobId, ["material_sha256"] = material
        };
    }

    private static string PathFor(string configDirectory, JObject binding) =>
        Path.GetFullPath(Path.Combine(configDirectory, "clan-battle-recommendation-notes",
            PcrClanGuide.Hash(Encoding.UTF8.GetBytes(binding.ToString(Formatting.None))) + ".json"));

    private static void Validate(JObject job, PcrClanRecommendationNote note)
    {
        if (job["unit_ids"] is not JArray { Count: 5 } ids || ids.Any(id => id.Type != JTokenType.Integer)
            || ids.Values<int>().Distinct().Count() != 5)
            throw new InvalidDataException("请先核对五名角色及形态。");
        if (note.MinimumDamage is <= 0 || note.MinimumDamage.HasValue && job["reference_damage"]?.Type is not (null or JTokenType.Null))
            throw new InvalidDataException("仅作业缺少参考伤害时可填写个人最低伤害，数值须为正整数。");
        if (note.Equipment == null || note.Equipment.Count > 10
            || note.Equipment.Any(r => r == null || !ids.Values<int>().Contains(r.UnitId) || r.Slot is not (1 or 2)
                || r.MinimumLevel is < 0 or > 100_000)
            || note.Equipment.Select(r => (r.UnitId, r.Slot)).Distinct().Count() != note.Equipment.Count)
            throw new InvalidDataException("专武要求须对应本队角色、专武1或2；每个槽位只填一次，等级可留空。");
    }

    public static PcrClanRecommendationNote Read(string configDirectory, JObject snapshot, PcrClanDailyPlanSlot jobRef,
        JObject job, out string? stamp)
    {
        var binding = Binding(snapshot, jobRef, job);
        var path = PathFor(configDirectory, binding);
        stamp = null;
        if (!File.Exists(path)) return new(null, Array.Empty<PcrClanGearRequirement>());
        var inputs = new PcrClanGuide.PlanInputs();
        var root = inputs.Json(path);
        if (root.Count != 4 || root["version"]?.Type != JTokenType.Integer || (int?)root["version"] != 1
            || !JToken.DeepEquals(binding, root["binding"])
            || root["minimum_damage"]?.Type is not (JTokenType.Null or JTokenType.Integer)
            || root["equipment"] is not JArray equipment || equipment.Count > 10)
            throw new InvalidDataException("专武与最低伤害核对记录的版本、作业引用或字段无效。");
        var requirements = new List<PcrClanGearRequirement>();
        foreach (var item in equipment)
        {
            if (item is not JObject row || row.Count != 3 || row["unit_id"]?.Type != JTokenType.Integer
                || row["slot"]?.Type != JTokenType.Integer || row["minimum_level"]?.Type is not (JTokenType.Null or JTokenType.Integer))
                throw new InvalidDataException("专武要求格式无效。");
            requirements.Add(new((int)row["unit_id"]!, (int)row["slot"]!, (int?)row["minimum_level"]));
        }
        var note = new PcrClanRecommendationNote((long?)root["minimum_damage"], requirements);
        Validate(job, note);
        stamp = inputs.Stamp(path);
        return note;
    }

    public static string Save(string configDirectory, JObject snapshot, PcrClanDailyPlanSlot jobRef,
        JObject job, PcrClanRecommendationNote note, string? expectedStamp)
    {
        var binding = Binding(snapshot, jobRef, job);
        Validate(job, note);
        var path = PathFor(configDirectory, binding);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        using var gate = new FileStream(path + ".lock", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
        if (PcrClanGuide.Stamp(path) != expectedStamp) throw new IOException("其他窗口已更新这份作业的核对记录，请重读后再保存。");
        var data = new JObject
        {
            ["version"] = 1, ["binding"] = binding, ["minimum_damage"] = note.MinimumDamage,
            ["equipment"] = new JArray(note.Equipment.OrderBy(r => r.UnitId).ThenBy(r => r.Slot).Select(r => new JObject
                { ["unit_id"] = r.UnitId, ["slot"] = r.Slot, ["minimum_level"] = r.MinimumLevel }))
        }.ToString(Formatting.Indented);
        JsonHelper.SaveJsonTextAtomicallyOrThrow(path, data);
        var hash = PcrClanGuide.Hash(Encoding.UTF8.GetBytes(data));
        if (PcrClanGuide.Stamp(path) != hash) throw new IOException("专武与最低伤害记录保存后核对失败，请重新读取。");
        return hash;
    }

    private sealed record ObservedSlot(string Label, bool? Equipped, int? Level)
    {
        public string Description => Equipped switch
        {
            false => Label + PcrText.T("pcr.clan.recommendation.requirements.description"),
            true when Level.HasValue => PcrText.T("pcr.clan.recommendation.requirements.description_2", Label, Level),
            true => Label + PcrText.T("pcr.clan.recommendation.requirements.description_3"),
            null => Label + PcrText.T("pcr.clan.recommendation.requirements.description_4")
        };
    }

    private static ObservedSlot Observe(JObject snapshot, int unitId, int slot, IReadOnlyDictionary<int, string>? names)
    {
        if (slot is not (1 or 2)) throw new ArgumentOutOfRangeException(nameof(slot));
        var unit = (snapshot["units"] as JArray)?.OfType<JObject>().SingleOrDefault(u => (int?)u["unit_id"] == unitId);
        var name = names?.GetValueOrDefault(unitId) ?? (string?)unit?["name"] ?? unitId.ToString(CultureInfo.InvariantCulture);
        var label = PcrText.T("pcr.clan.recommendation.requirements.observe", name, slot);
        var path = $"units.{unitId}.unique_equipment.{slot}";
        var unknown = (snapshot["unknown_fields"] as JArray)?.Values<string>() ?? Enumerable.Empty<string>();
        bool Known(string field) => !unknown.Any(u => u != null && (field == u || field.StartsWith(u + ".", StringComparison.Ordinal)));
        var row = (unit?["unique_equipment"] as JArray)?.OfType<JObject>().SingleOrDefault(r => (int?)r["slot"] == slot);
        if (!Known(path + ".is_equipped") || row?["is_equipped"]?.Type != JTokenType.Boolean) return new(label, null, null);
        if (!(bool)row["is_equipped"]!) return new(label, false, 0);
        if (!Known(path + ".equipment_id") || row["equipment_id"]?.Type != JTokenType.Integer || (int?)row["equipment_id"] <= 0)
            return new(label, null, null);
        var level = Known(path + ".level") && row["level"]?.Type == JTokenType.Integer ? (int?)row["level"] : null;
        return new(label, true, level);
    }

    public static string DescribeEquipment(JObject snapshot, int unitId, int slot, IReadOnlyDictionary<int, string>? names = null) =>
        Observe(snapshot, unitId, slot, names).Description;

    public static PcrClanGearCheck Check(JObject snapshot, JObject job, PcrClanRecommendationNote note,
        IReadOnlyDictionary<int, string>? names = null)
    {
        Validate(job, note);
        var missing = new List<string>();
        var unknown = new List<string>();
        var matched = new List<string>();
        foreach (var requirement in note.Equipment)
        {
            var actual = Observe(snapshot, requirement.UnitId, requirement.Slot, names);
            var text = actual.Description + (requirement.MinimumLevel is int min ? PcrText.T("pcr.clan.recommendation.requirements.check", min) : PcrText.T("pcr.clan.recommendation.requirements.check_2"));
            if (actual.Equipped == false) missing.Add(text);
            else if (!actual.Equipped.HasValue || requirement.MinimumLevel.HasValue && !actual.Level.HasValue) unknown.Add(text);
            else if (actual.Level < requirement.MinimumLevel) missing.Add(text);
            else matched.Add(text);
        }
        return new(missing.ToArray(), unknown.ToArray(), matched.ToArray());
    }
}
