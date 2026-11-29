using System;
using System.IO;
using System.Linq;
using System.Text;
using MFAAvalonia.Pcr;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

internal static class ClanRecommendationRequirementsChecks
{
    private const int First = 100101, Second = 100201;

    private static void Require(bool result, string message)
    {
        if (!result) throw new InvalidOperationException("配队练度核对失败：" + message);
    }

    private static void Reject(Action operation, string message)
    {
        try { operation(); }
        catch (Exception ex) when (ex is IOException or InvalidDataException or ArgumentException or JsonException) { return; }
        throw new InvalidOperationException("应拒绝：" + message);
    }

    private static JObject Slot(int number, bool equipped, int level) => new()
    {
        ["slot"] = number, ["is_equipped"] = equipped, ["equipment_id"] = equipped ? 13001 : 0, ["level"] = level
    };

    private static PcrClanDailyPlanSlot Reference(JObject job, char bundle = 'a') => new()
    {
        Slot = 1, JobId = (string)job["source"]!["job_id"]!, BundleSha256 = new string(bundle, 64),
        ConfirmedFor = new string('b', 64),
        MaterialSha256 = PcrClanGuide.Hash(Encoding.UTF8.GetBytes(PcrClanGuide.Canonical(job).ToString(Formatting.None)))
    };

    public static void Run(string fixture)
    {
        var config = Path.GetFullPath(Path.Combine(fixture, "recommendation-requirements"));
        var members = new[] { First, Second, 100301, 100401, 100501 };
        var snapshot = new JObject
        {
            ["server"] = "cn-bilibili", ["account_id"] = "123456", ["unknown_fields"] = new JArray(),
            ["units"] = new JArray(members.Select(id => new JObject
            {
                ["unit_id"] = id, ["name"] = "合成角色" + id,
                ["unique_equipment"] = new JArray(Slot(1, true, 90), Slot(2, false, 0))
            }))
        };
        var job = new JObject
        {
            ["source"] = new JObject { ["job_id"] = "synthetic-team" },
            ["unit_ids"] = new JArray(members), ["reference_damage"] = JValue.CreateNull()
        };
        var reference = Reference(job);
        var initial = PcrClanRecommendationRequirements.Read(config, snapshot, reference, job, out var original);
        Require(initial.MinimumDamage == null && initial.Equipment.Count == 0 && original == null, "空作业没有默认成绩或装备条件");

        var required = new[] { new PcrClanGearRequirement(First, 1, 90), new PcrClanGearRequirement(Second, 2, null) };
        var note = new PcrClanRecommendationNote(180_000_000, required);
        var stamp = PcrClanRecommendationRequirements.Save(config, snapshot, reference, job, note, original);
        var reopened = PcrClanRecommendationRequirements.Read(config, snapshot, reference, job, out var seen);
        Require(seen == stamp && reopened.MinimumDamage == note.MinimumDamage && reopened.Equipment.SequenceEqual(required), "同号同作业恢复个人最低线与专武要求");

        var current = PcrClanRecommendationRequirements.Check(snapshot, job, reopened);
        Require(current.Matched.Length == 1 && current.Missing.Length == 1 && current.Unknown.Length == 0,
            "已装备且恰达作者等级；另一个槽明确未装备，不可用另一个专武替代");
        var underLevel = new PcrClanRecommendationNote(null, new[] { new PcrClanGearRequirement(First, 1, 91) });
        Require(PcrClanRecommendationRequirements.Check(snapshot, job, underLevel).Missing.Length == 1, "装备等级不足");
        var old = (JObject)snapshot.DeepClone();
        old["unknown_fields"] = new JArray($"units.{First}.unique_equipment.1.level", $"units.{Second}.unique_equipment.2");
        var unknown = PcrClanRecommendationRequirements.Check(old, job, reopened);
        Require(unknown.Unknown.Length == 2 && unknown.Missing.Length == 0 && unknown.Matched.Length == 0, "字段未知时不得采信表观等级或空槽");
        var equippedOnly = new PcrClanRecommendationNote(null, new[] { new PcrClanGearRequirement(First, 1, null) });
        Require(PcrClanRecommendationRequirements.Check(old, job, equippedOnly).Matched.Length == 1, "作者只要求实装时，不依赖未知的强化等级");
        ((JObject)old["units"]![0]!).Remove("unique_equipment");
        old["unknown_fields"] = new JArray();
        Require(PcrClanRecommendationRequirements.Check(old, job, equippedOnly).Unknown.Length == 1, "旧快照没有槽位信息时待核");

        var other = (JObject)snapshot.DeepClone(); other["account_id"] = "654321";
        var changed = (JObject)job.DeepClone(); changed["reference_damage"] = 250_000_000;
        var renamed = (JObject)job.DeepClone(); renamed["source"]!["job_id"] = "other-team";
        foreach (var (account, material, slot) in new[]
        {
            (other, job, reference), (snapshot, job, Reference(job, 'c')),
            (snapshot, renamed, Reference(renamed)), (snapshot, changed, Reference(changed))
        })
        {
            var absent = PcrClanRecommendationRequirements.Read(config, account, slot, material, out _);
            Require(absent.MinimumDamage == null && absent.Equipment.Count == 0, "不能跨号、原包、作业或材料引用使用笔记");
        }
        Reject(() => PcrClanRecommendationRequirements.Read(config, snapshot, reference, changed, out _), "作业更改后不能沿用原材料摘要");
        Reject(() => PcrClanRecommendationRequirements.Save(config, snapshot, Reference(changed), changed, note, null), "不得覆盖作者的参考值");
        Reject(() => PcrClanRecommendationRequirements.Save(config, snapshot, reference, job, note with { MinimumDamage = 0 }, stamp), "最低伤害必须为正");
        foreach (var invalid in new[]
        {
            new[] { new PcrClanGearRequirement(First, 3, null) },
            new[] { new PcrClanGearRequirement(999999, 1, null) },
            new[] { required[0], required[0] }
        })
            Reject(() => PcrClanRecommendationRequirements.Save(config, snapshot, reference, job, note with { Equipment = invalid }, stamp), "作业外角色、错误或重复槽位");

        var newer = PcrClanRecommendationRequirements.Save(config, snapshot, reference, job, note with { MinimumDamage = 200_000_000 }, stamp);
        Reject(() => PcrClanRecommendationRequirements.Save(config, snapshot, reference, job, note, stamp), "旧窗口覆盖新门槛");
        var preserved = PcrClanRecommendationRequirements.Read(config, snapshot, reference, job, out var latest);
        Require(latest == newer && preserved.MinimumDamage == 200_000_000, "旧窗口失败后新门槛保留");

        var file = Directory.EnumerateFiles(config, "*.json", SearchOption.AllDirectories)
            .Single(path => PcrClanGuide.Stamp(path) == newer);
        var forged = JObject.Parse(File.ReadAllText(file, Encoding.UTF8));
        forged["observed_damage"] = 999_999_999;
        File.WriteAllText(file, forged.ToString(), new UTF8Encoding(false));
        Reject(() => PcrClanRecommendationRequirements.Read(config, snapshot, reference, job, out _), "评估笔记不能携带实战伤害");
    }
}
