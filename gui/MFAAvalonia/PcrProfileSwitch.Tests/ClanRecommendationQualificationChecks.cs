using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using Avalonia.Controls;
using Avalonia.LogicalTree;
using MFAAvalonia.Pcr;
using Newtonsoft.Json.Linq;

internal static class ClanRecommendationQualificationChecks
{
    internal static void Run(string repository, PcrGuideCatalog catalog, string originalBundle, JObject snapshot, DateTimeOffset now)
    {
        var config = Directory.CreateDirectory(Path.Combine(repository, "qualification")).FullName;
        var catalogStore = new PcrGuideStore(Path.Combine(config, "guide-review.json"));
        catalogStore.Load();
        catalogStore.Save(new() { Input = new() { Catalog = catalog } });
        var accounts = new PcrGuideAccountStore(config);
        var accountId = snapshot["account_id"]!.ToString();
        accounts.Save(Encoding.UTF8.GetBytes(snapshot.ToString()), catalog, accountId, now, null);
        var snapshotPath = PcrClanGuide.SnapshotPaths(config).Single();
        var guide = new PcrClanGuideDocument { SnapshotPath = snapshotPath, SnapshotSha256 = PcrClanGuide.Stamp(snapshotPath)! };
        var guidePath = Path.Combine(config, "agent-guide-review.json");
        var planPath = PcrClanDailyPlan.PathFor(config);
        var path = Path.Combine(config, "qualification-bundle.json");
        var bundle = JObject.Parse(File.ReadAllText(originalBundle));
        var damage = new Dictionary<string, long?>
        {
            ["one"] = 1_000, ["two"] = 1_001, ["three"] = 1_000, ["other-account"] = null
        };
        foreach (var job in bundle["jobs"]!.OfType<JObject>())
            job["reference_damage"] = damage[job["source"]!["job_id"]!.ToString()];
        File.WriteAllText(path, bundle.ToString(), new UTF8Encoding(false));
        var plans = new Dictionary<string, JObject>();
        foreach (var id in damage.Keys)
        {
            PcrClanGuide.Select(guide, path, id);
            PcrClanGuide.Save(guide, guidePath, PcrClanGuide.Stamp(guidePath), config, repository, now, true);
            plans[id] = PcrClanGuide.BuildPlan(guide, config, repository, now);
        }
        PcrClanGuide.Select(guide, path, "other-account");
        var reference = new PcrClanDailyPlanDocument();
        PcrClanDailyPlan.Assign(reference, 1, guide, guidePath, config, repository, now);
        var slot = reference.Slots.Single();
        var trials = new ClanTrialReceiptFixture();
        var view = new PcrClanDailyPlanView(repository, planPath, config, guidePath, () => guide, () => true)
            { ProofReader = trials.Read };
        view.Reload();
        var buttons = view.GetLogicalDescendants().OfType<Button>().ToArray();
        var preview = buttons.Single(button => Equals(button.Content, "仅看实测达标方案"));
        var save = buttons.Single(button => Equals(button.Content, "保存推荐草案"));
        void Click(Button button) => ClanRecommendationViewChecks.Click(view, button);
        string Shown() => ClanRecommendationViewChecks.Text(view);
        void Check(bool expected, string reason)
        {
            if (!expected) throw new InvalidOperationException(reason + Environment.NewLine + Shown());
        }
        void SetMinimum(long value)
        {
            var note = PcrClanRecommendationRequirements.Read(config, snapshot, slot, guide.Job, out var stamp);
            PcrClanRecommendationRequirements.Save(config, snapshot, slot, guide.Job,
                new PcrClanRecommendationNote(value, note.Equipment), stamp);
        }

        Click(preview);
        Check(!save.IsEnabled && Shown().Contains("0/3") && !File.Exists(planPath),
            "即使有四份角色无冲突的已核对作业，没有游戏内实测时也不能保存正式推荐。");
        trials.Record(plans["one"], 700);
        trials.Record(plans["two"], 700);
        trials.Record(plans["three"], 550, defeated: true);
        trials.Record(plans["other-account"], 500);
        Click(preview);
        Check(!save.IsEnabled && Shown().Contains("1/3") && Shown().Contains("足血") && Shown().Contains("最低"),
            "700/1000 达标，700/1001 未达标；残血击杀和缺参考最低线须分别说明。");
        trials.Record(plans["two"], 701);
        SetMinimum(501);
        Click(preview);
        Check(!save.IsEnabled && Shown().Contains("2/3") && Shown().Contains("one") && Shown().Contains("two")
            && !File.Exists(planPath), "只有两队合格时应显示两队；玩家设定的最低伤害按原值比较。");

        SetMinimum(500);
        Click(preview);
        Check(save.IsEnabled, "玩家填写的最低伤害恰好等于实测值时，第三队应允许入选。");
        trials.Forget(plans["one"]);
        trials.Record(plans["three"], 800);
        Click(save);
        Check(!File.Exists(planPath), "原推荐之一在保存前失去证据，即使另一支队伍刚刚达标，也不能替换后直接保存。");
        trials.Record(plans["one"], 700);
        trials.Forget(plans["three"]);
        Click(preview);
        Click(save);
        var saved = PcrClanDailyPlan.Read(planPath, out var savedStamp);
        Check(saved.Slots.Select(s => s.JobId).ToHashSet().SetEquals(new[] { "one", "two", "other-account" }),
            "保存后的三队都须能按原门槛复验。");
        Click(preview);
        SetMinimum(501);
        Click(save);
        Check(PcrClanGuide.Stamp(planPath) == savedStamp && !view.StatusText.Contains("已保存三刀推荐草案"),
            "玩家在另一窗口提高最低伤害后，旧预览不得覆盖原预设。");

        SetMinimum(500);
        PcrClanGuide.Select(guide, path, "one");
        var entry = PcrClanDailyPlan.LoadRecommendationEntry(guide, guidePath, config, repository, now);
        var firstRole = (int)entry.Job["unit_ids"]![0]!;
        var explicitGear = new PcrClanRecommendationNote(null, new[] { new PcrClanGearRequirement(firstRole, 2, 1) });
        PcrClanRecommendationRequirements.Save(config, entry.Snapshot, entry.Reference, entry.Job, explicitGear, null);
        var gear = PcrClanRecommendationRequirements.Check(entry.Snapshot, entry.Job, explicitGear,
            catalog.Units.ToDictionary(unit => unit.UnitId, unit => unit.Name));
        Click(preview);
        Check(!save.IsEnabled && Shown().Contains("2/3") && gear.Unknown.Any(reason => Shown().Contains(reason))
            && PcrClanGuide.Stamp(planPath) == savedStamp, "作业明确要求专武2时，装备未知的队伍即使伤害过线也不能进入正式推荐。");

        CheckTrialMode(repository, guidePath, config, PcrClanDailyExecution.Simulation, externalChange: false);
        CheckTrialMode(repository, guidePath, config, PcrClanDailyExecution.FormalDaily, externalChange: false);
        CheckTrialMode(repository, guidePath, config, PcrClanDailyExecution.FormalDaily, externalChange: true);
    }

    private static void CheckTrialMode(string repository, string guidePath, string config, string initialMode, bool externalChange)
    {
        var caseGuide = Path.Combine(config, $"trial-load-{initialMode}-{externalChange}.json");
        File.Copy(guidePath, caseGuide);
        var originalGuideHash = PcrClanGuide.Stamp(caseGuide);
        var dailyPath = PcrClanDailyPlan.PathFor(config);
        var originalPlanHash = PcrClanGuide.Stamp(dailyPath);
        var modePath = PcrClanDailyExecution.PathFor(config);
        var formal = initialMode == PcrClanDailyExecution.FormalDaily;
        var initial = new PcrClanDailyExecutionDocument
        {
            Mode = initialMode,
            BattleSpeed = formal ? 2 : 4,
            ConfirmedFor = formal ? (string?)PcrClanDailyExecution.BuildPlan(dailyPath, caseGuide, config, repository, DateTimeOffset.Now)["confirmed_for"] : null
        };
        var initialStamp = PcrClanDailyExecution.Save(initial, modePath, PcrClanGuide.Stamp(modePath));
        var owner = new PcrClanGuideView(repository, caseGuide, config);
        var view = new PcrClanDailyPlanView(repository, dailyPath, config, caseGuide, owner.Capture, () => owner.HasCurrentConfirmation)
        {
            ProofReader = new ClanTrialReceiptFixture().Read,
            LoadTrial = owner.LoadTrialReviewedAsync
        };
        view.Reload();
        void Click(string label) => ClanRecommendationViewChecks.Click(view,
            view.GetLogicalDescendants().OfType<Button>().Single(button => Equals(button.Content, label)));
        Click("仅看实测达标方案");
        var choices = view.GetLogicalDescendants().OfType<ComboBox>().Single(box =>
            Avalonia.Automation.AutomationProperties.GetName(box) == "待试作业");
        choices.SelectedItem = choices.Items.Cast<object>().Single(item => item.ToString()?.Contains("离线队伍 three") == true);
        string? externalStamp = null;
        if (externalChange)
            externalStamp = PcrClanDailyExecution.Save(new() { Mode = PcrClanDailyExecution.Simulation, BattleSpeed = 4 }, modePath, initialStamp);
        Click("载入待试队伍");
        var actual = PcrClanDailyExecution.Read(modePath, out var actualStamp);
        if (originalPlanHash == null || PcrClanGuide.Stamp(dailyPath) != originalPlanHash)
            throw new InvalidOperationException("载入待试队伍改变了已保存的三刀预设。");
        if (externalChange)
        {
            if (actualStamp != externalStamp || actual.BattleSpeed != 4 || actual.Mode != PcrClanDailyExecution.Simulation
                || PcrClanGuide.Stamp(caseGuide) != originalGuideHash || view.StatusText.Contains("已载入"))
                throw new InvalidOperationException("其他窗口更改模式后，载入待试队伍未保留该窗口的新设置和原队伍。");
            return;
        }
        var selected = PcrClanGuide.Read(caseGuide);
        if (selected.SelectedJobId != "three" || selected.ConfirmedFor == null || actual.Mode != PcrClanDailyExecution.Simulation
            || actual.BattleSpeed != 2 || actual.ConfirmedFor != null || owner.ExecutionMode != PcrClanDailyExecution.Simulation)
            throw new InvalidOperationException($"从 {initialMode} 载入待试队伍后，界面、已保存队伍或二倍模拟设置不符。{view.StatusText}");
    }
}
