using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.LogicalTree;
using Avalonia.Threading;
using MFAAvalonia.Pcr;
using Newtonsoft.Json.Linq;

internal static class ClanRecommendationRequirementsEditorChecks
{
    public static void Run(string repository, string guidePath, string config, PcrClanGuideDocument current)
    {
        var root = Directory.CreateDirectory(Path.Combine(config, "recommendation-editor")).FullName;
        var localBundle = Path.Combine(root, "bundle.json");
        var localGuide = Path.Combine(root, "review.json");
        var sourceHash = PcrClanGuide.Stamp(guidePath);
        var bundle = JObject.Parse(File.ReadAllText(current.BundlePath));
        var jobs = bundle["jobs"]!.OfType<JObject>().ToArray();
        jobs.Single(j => (string?)j["source"]!["job_id"] == "one")["reference_damage"] = JValue.CreateNull();
        File.WriteAllText(localBundle, bundle.ToString());
        var selected = new PcrClanGuideDocument { SnapshotSha256 = current.SnapshotSha256, SnapshotPath = current.SnapshotPath };
        foreach (var id in new[] { "two", "one" })
        {
            PcrClanGuide.Select(selected, localBundle, id);
            PcrClanGuide.Save(selected, localGuide, PcrClanGuide.Stamp(localGuide), config, repository, DateTimeOffset.Now, true);
        }
        var saves = 0;
        var view = new PcrClanRecommendationRequirementsView(repository, config, localGuide, () => selected, () => saves++);
        void Click(string label)
        {
            var button = view.GetLogicalDescendants().OfType<Button>().Single(b => Equals(b.Content, label));
            button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            var timer = Stopwatch.StartNew();
            while (!view.PendingOperation.IsCompleted && timer.Elapsed < TimeSpan.FromSeconds(20))
            { Dispatcher.UIThread.RunJobs(); Thread.Sleep(1); }
            if (!view.PendingOperation.IsCompleted) throw new TimeoutException(label);
            view.PendingOperation.GetAwaiter().GetResult();
        }
        TextBox Minimum() => view.GetLogicalDescendants().OfType<TextBox>().Single(b => AutomationProperties.GetName(b) == "本队最低实测伤害");
        CheckBox Weapon() => view.GetLogicalDescendants().OfType<CheckBox>().First(b => Equals(b.Content, "专武2"));
        TextBox Level() => view.GetLogicalDescendants().OfType<TextBox>().First(b =>
            AutomationProperties.GetName(b)?.EndsWith("专武2最低等级", StringComparison.Ordinal) == true);
        bool Shows(string value) => view.GetLogicalDescendants().OfType<TextBlock>().Any(b => b.Text?.Contains(value) == true);
        void Check(bool passed, string why)
        {
            if (!passed) throw new InvalidOperationException(why + " " + string.Join(" | ",
                view.GetLogicalDescendants().OfType<TextBlock>().Select(b => b.Text).Where(s => !string.IsNullOrEmpty(s))));
        }
        Click("读取当前作业条件");
        Check(Minimum().IsVisible && !string.IsNullOrWhiteSpace(AutomationProperties.GetName(Weapon()))
            && Weapon().IsChecked != true && Shows("待核对原作业"), "无参考作业允许输入最低值，初始无专武要求");
        Minimum().Text = "3.5"; Click("保存本队条件");
        Check(saves == 0 && Shows("正整数"), "非法伤害不能保存");
        Minimum().Text = "187000000"; Weapon().IsChecked = true; Level().Text = "5"; Click("保存本队条件");
        Check(saves == 1 && Shows("已保存并读回") && Shows("作业要求至少 5 级"), "最低伤害和指定槽位等级可保存并核对");
        Minimum().Text = "1";
        PcrClanGuide.Select(selected, localBundle, "two");
        Click("保存本队条件");
        Check(saves == 1 && Shows("已切换作业或账号"), "不能将先前作业的表单写入已切换的队伍");
        Click("读取当前作业条件");
        Check(!Minimum().IsVisible && Weapon().IsChecked != true && Shows("70%"), "有作者参考时不显示个人最低线，两个作业的要求独立");
        PcrClanGuide.Select(selected, localBundle, "one");
        Click("读取当前作业条件");
        Check(Minimum().Text == "187000000" && Weapon().IsChecked == true && Level().Text == "5"
            && PcrClanGuide.Stamp(guidePath) == sourceHash, "重开应恢复最后保存的最低线和专武要求，原作业保持完整");
    }
}
