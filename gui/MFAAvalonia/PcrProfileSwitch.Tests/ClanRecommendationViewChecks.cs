using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.LogicalTree;
using Avalonia.Threading;
using MFAAvalonia.Pcr;
using Newtonsoft.Json.Linq;

internal static class ClanRecommendationViewChecks
{
    internal static void Click(PcrClanDailyPlanView view, Button button)
    {
        if (!button.IsEnabled) throw new InvalidOperationException("按钮不可用：" + button.Content);
        button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Wait(view);
    }

    private static void Wait(PcrClanDailyPlanView view, Task? pending = null)
    {
        pending ??= view.PendingLoad;
        var clock = Stopwatch.StartNew();
        while (!pending.IsCompleted && clock.Elapsed < TimeSpan.FromSeconds(20))
        {
            Dispatcher.UIThread.RunJobs();
            Thread.Sleep(1);
        }
        if (!pending.IsCompleted) throw new TimeoutException("配队界面未完成：" + view.StatusText);
        pending.GetAwaiter().GetResult();
    }

    internal static string Text(PcrClanDailyPlanView view) => string.Join(Environment.NewLine,
        view.GetLogicalDescendants().OfType<TextBlock>().Where(b => b.IsVisible).Select(b => b.Text));

    public static void Run(string repository, string guidePath, string config, string planPath, PcrClanGuideDocument current,
        ClanTrialReceiptFixture trials)
    {
        var candidatePath = Path.Combine(config, "recommendation-draft-test.json");
        var plan = PcrClanDailyPlan.Read(planPath, out _);
        plan.Slots.RemoveAll(slot => slot.Slot != 2);
        var locked = plan.Slots.Single().JobId;
        var initialHash = PcrClanDailyPlan.Save(plan, candidatePath, null);
        var guideHash = PcrClanGuide.Stamp(guidePath);
        var modePath = PcrClanDailyExecution.PathFor(config);
        var modeHash = PcrClanGuide.Stamp(modePath);
        var view = new PcrClanDailyPlanView(repository, candidatePath, config, guidePath, () => current, () => true)
            { ProofReader = trials.Read };
        view.Reload();
        var controls = view.GetLogicalDescendants().OfType<Button>().ToArray();
        var recommend = controls.Single(button => Equals(button.Content, "仅看实测达标方案"));
        var save = controls.Single(button => Equals(button.Content, "保存推荐草案"));
        var lockSlot = view.GetLogicalDescendants().OfType<ComboBox>().Single(box =>
            Avalonia.Automation.AutomationProperties.GetName(box) == "配队时保留已有刀位");
        void Require(bool condition, string message)
        {
            if (!condition) throw new InvalidOperationException(message + " " + view.StatusText);
        }
        lockSlot.SelectedIndex = 2;
        recommend.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        var inProgress = view.PendingLoad;
        Require(!recommend.IsEnabled && view.StatusText.Contains("配队"), "点击后应当立即显示配队进度并暂停重复点击");
        recommend.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Require(ReferenceEquals(inProgress, view.PendingLoad), "连续点击只能运行一次推荐");
        Wait(view);
        Require(recommend.IsEnabled && view.StatusText.Contains("3/3") && Text(view).Contains("本号模拟")
            && Text(view).Contains("70%") && Text(view).Contains("BOSS"),
            "完整推荐应显示伤害实测依据和待出刀目标");
        Require(save.IsEnabled && PcrClanGuide.Stamp(candidatePath) == initialHash, "预览不应改写预设");
        lockSlot.SelectedIndex = 0;
        Require(!save.IsEnabled && view.StatusText.Contains("重新点击"), "修改锁定位置后须重选候选");
        lockSlot.SelectedIndex = 3;
        Click(view, recommend);
        var panel = (StackPanel)view.Content!;
        var buttonsRow = (WrapPanel)recommend.Parent!;
        var feedback = panel.Children[panel.Children.IndexOf(buttonsRow) + 1] as TextBlock;
        Require(feedback?.Text?.Contains("第 3 刀尚未设置") == true && !save.IsEnabled && recommend.IsEnabled
            && PcrClanGuide.Stamp(candidatePath) == initialHash, "失败原因应直接显示在按钮下方，允许重试并保留原预设");
        lockSlot.SelectedIndex = 2;
        Click(view, recommend);
        Click(view, save);
        var result = PcrClanDailyPlan.Read(candidatePath, out var stamp);
        Require(result.Slots.Count == 3 && result.Slots.Single(s => s.Slot == 2).JobId == locked, "保存的三刀应保留锁定队伍");
        Require(view.SlotTexts.All(s => s.Contains("BOSS")) && !save.IsEnabled, "已保存的队伍应显示在三个刀位中");
        Click(view, recommend);
        PcrClanDailyPlan.Clear(result, 3);
        var external = PcrClanDailyPlan.Save(result, candidatePath, stamp);
        Click(view, save);
        Require(PcrClanGuide.Stamp(candidatePath) == external && view.StatusText.Contains("其他窗口"), "过期预览不能覆盖其他窗口的新预设");
        Require(PcrClanGuide.Stamp(guidePath) == guideHash && PcrClanGuide.Stamp(modePath) == modeHash, "配队不得修改原作业或正式目标确认");

        var guideView = new PcrClanGuideView(repository, guidePath, config);
        var daily = guideView.GetLogicalDescendants().OfType<PcrClanDailyPlanView>().Single();
        guideView.GetLogicalDescendants().OfType<TextBox>()
            .Single(box => Avalonia.Automation.AutomationProperties.GetName(box) == "剩余秒数 SET AUTO 切换轴").Text = "未写完";
        Click(daily, daily.GetLogicalDescendants().OfType<Button>().Single(b => Equals(b.Content, "仅看实测达标方案")));
        Require(!daily.GetLogicalDescendants().OfType<Button>().Single(b => Equals(b.Content, "保存推荐草案")).IsEnabled
            && daily.StatusText.Contains("缺少公会战实测回执读取程序") && !daily.StatusText.Contains("三列")
            && PcrClanGuide.Stamp(guidePath) == guideHash, "未写完的作业不应妨碍推荐查询；隔离目录缺少读取器时，正常入口应说明原因");

        var now = DateTimeOffset.Now;
        var snapshot = PcrClanGuide.Snapshot(current, config, repository, now, out var catalog);
        ClanRecommendationRosterChecks.Run(repository, catalog, current.BundlePath, snapshot, now);
        ClanRecommendationQualificationChecks.Run(repository, catalog, current.BundlePath, snapshot, now);
        ClanManualProofChecks.Run(repository, catalog, current.BundlePath, snapshot, now);
        ClanRecommendationRequirementsChecks.Run(config);
        ClanRecommendationRequirementsEditorChecks.Run(repository, guidePath, config, current);
        CheckSaveRace(repository, guidePath, config, current, trials, changeGuide: false);
        CheckSaveRace(repository, guidePath, config, current, trials, changeGuide: true);
    }

    private static void CheckSaveRace(string repository, string guidePath, string config, PcrClanGuideDocument guide,
        ClanTrialReceiptFixture trials, bool changeGuide)
    {
        var label = changeGuide ? "guide" : "lock";
        var copyPath = Path.Combine(config, $"recommendation-{label}-guide.json");
        var draftPath = Path.Combine(config, $"recommendation-{label}-plan.json");
        File.Copy(guidePath, copyPath);
        var untouched = PcrClanDailyPlan.Save(new PcrClanDailyPlanDocument(), draftPath, null);
        using var verifying = new ManualResetEventSlim();
        using var resume = new ManualResetEventSlim();
        var block = 0;
        var view = new PcrClanDailyPlanView(repository, draftPath, config, copyPath, () => guide, () => true)
        {
            ProofReader = (root, plans, speed) =>
            {
                if (Volatile.Read(ref block) != 0)
                {
                    verifying.Set();
                    if (!resume.Wait(TimeSpan.FromSeconds(20))) throw new TimeoutException("保存复核未恢复");
                }
                return trials.Read(root, plans, speed);
            }
        };
        view.Reload();
        var buttons = view.GetLogicalDescendants().OfType<Button>().ToArray();
        Click(view, buttons.Single(button => Equals(button.Content, "仅看实测达标方案")));
        var save = buttons.Single(button => Equals(button.Content, "保存推荐草案"));
        if (!save.IsEnabled) throw new InvalidOperationException("保存并发用例缺少三支合格队伍：" + Text(view));
        Volatile.Write(ref block, 1);
        save.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Task pending = view.PendingLoad;
        try
        {
            var clock = Stopwatch.StartNew();
            while (!verifying.IsSet && !pending.IsCompleted && clock.Elapsed < TimeSpan.FromSeconds(20))
            {
                Dispatcher.UIThread.RunJobs();
                Thread.Sleep(1);
            }
            if (!verifying.IsSet) throw new TimeoutException("保存未进入实测回执复核：" + Text(view));
            if (changeGuide)
            {
                var changed = JObject.Parse(File.ReadAllText(copyPath));
                changed["SavedJobs"] = new JObject();
                File.WriteAllText(copyPath, changed.ToString());
            }
            else
                view.GetLogicalDescendants().OfType<ComboBox>().Single(box =>
                    Avalonia.Automation.AutomationProperties.GetName(box) == "配队时保留已有刀位").SelectedIndex = 1;
        }
        finally
        {
            resume.Set();
            Wait(view, pending);
        }
        if (PcrClanGuide.Stamp(draftPath) != untouched)
            throw new InvalidOperationException(changeGuide ? "保存复核期间原作业已更换，仍写入了旧的三队。" : "保存复核期间锁定位已更换，仍写入了旧的三队。");
    }
}
