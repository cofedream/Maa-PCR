using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Interactivity;
using Avalonia.LogicalTree;
using MFAAvalonia.Pcr;
using Newtonsoft.Json.Linq;

internal static class ClanTrialCalculatorChecks
{
    public static void Run(string repository, string fixtureDirectory)
    {
        var config = Directory.CreateDirectory(Path.Combine(fixtureDirectory, "calculator-" + Guid.NewGuid().ToString("N"))).FullName;
        RunIn(repository, config);
    }

    private static T Find<T>(Control view, string name) where T : Control
        => view.GetLogicalDescendants().OfType<T>().Single(control => AutomationProperties.GetName(control) == name);

    private static void Require(bool condition, string detail)
    {
        if (!condition) throw new InvalidOperationException("本机计算器检查失败，" + detail);
    }

    private static void RunIn(string repository, string config)
    {
        var executable = Path.Combine(config, "PCRCalculatorServer.exe");
        var view = PcrClanTrialCalculator.CreateSettingsView(repository, config);
        var enabled = Find<ToggleButton>(view, "启用本地计算器");
        var path = Find<TextBox>(view, "计算器程序路径");
        var save = Find<Button>(view, "保存计算器设置");
        var status = Find<TextBlock>(view, "计算器设置状态");
        Require(enabled.IsChecked != true, "新配置应默认关闭");

        var snapshot = new JObject
        {
            ["content_version"] = "202611131613", ["account_id"] = "private-marker-id",
            ["username"] = "private-marker-name", ["password"] = "private-marker-password",
            ["account"] = new JObject {
                ["calculator_progress"] = new JObject {
                    ["attribute_nodes"] = new JObject { ["27"] = 3 },
                    ["master_node"] = new JObject { ["id"] = 4, ["level"] = 1, ["session"] = "private-marker-session" }
                }
            },
            ["units"] = new JArray(Enumerable.Range(101, 6).Select(id => new JObject
            {
                ["unit_id"] = id, ["level"] = 371, ["rank"] = 39, ["rarity"] = 5,
                ["skills"] = new JObject { ["ub"] = 371, ["session"] = "private-marker-nested" },
                ["equip_levels"] = new JArray(-1, 4, -1, 5, -1, 3),
                ["ex_equipment"] = new JArray(new JObject { ["slot"] = 1, ["equipment_id"] = 6001 }),
                ["clan_ex_equipment"] = new JArray(new JObject {
                    ["slot"] = 1, ["is_equipped"] = true, ["equipment_id"] = 7002,
                    ["enhancement_pt"] = 149, ["rank"] = 3, ["serial"] = "private-marker-equipment"
                }),
            })),
        };
        var jobs = new Dictionary<string, JObject>
        {
            ["row-1"] = new JObject
            {
                ["unit_ids"] = new JArray(101, 102, 103, 104, 105), ["period"] = "2026-11",
                ["phase"] = "D", ["boss"] = 1, ["stars"] = new JArray(5, 5, 5, 5, 5),
                ["auto"] = true, ["source"] = "private-marker-source",
                ["set_by_unit"] = new JObject { ["101"] = true, ["unique"] = "private-marker-job" },
            },
        };
        var skipped = PcrClanTrialCalculator.Estimate(repository, config, snapshot, jobs)["row-1"];
        Require(skipped.Damage == null && !string.IsNullOrWhiteSpace(skipped.Reason), "停用时应该给待试队保留无分数原因");
        var request = PcrClanTrialCalculator.BuildRequest(repository, config, executable, snapshot, jobs);
        Require(request["snapshot"]?["units"] is JArray roster &&
            roster.Select(unit => (int)unit["unit_id"]!).SequenceEqual(Enumerable.Range(101, 5)),
            "只应提交本次候选角色的养成资料");
        Require(!request.ToString().Contains("private-marker", StringComparison.Ordinal), "提交内容混入账号或私有字段");
        Require((int?)request.SelectToken("snapshot.account.calculator_progress.attribute_nodes['27']") == 3
            && (int?)request.SelectToken("snapshot.account.calculator_progress.master_node.level") == 1
            && JToken.DeepEquals(request.SelectToken("snapshot.units[0].equip_levels"), new JArray(-1, 4, -1, 5, -1, 3)),
            "当前账号的真实强化与各装备槽等级要交给适配器");
        Require(request.SelectToken("snapshot.units[0].ex_equipment") == null &&
            (int?)request.SelectToken("snapshot.units[0].clan_ex_equipment[0].equipment_id") == 7002 &&
            (int?)request.SelectToken("snapshot.units[0].clan_ex_equipment[0].enhancement_pt") == 149,
            "公会战应当使用公会战 EX 装备及强化数据");
        Require(snapshot["units"] is JArray { Count: 6 } && jobs["row-1"].ContainsKey("source"), "生成请求不应改写资料或作业");

        enabled.IsChecked = true;
        path.Text = executable;
        var previous = status.Text;
        save.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Require(!string.IsNullOrWhiteSpace(status.Text) && status.Text != previous, "路径不存在时应在页面显示原因");
        File.WriteAllText(executable, "synthetic path fixture; never execute");
        save.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        var reopened = PcrClanTrialCalculator.CreateSettingsView(repository, config);
        Require(Find<ToggleButton>(reopened, "启用本地计算器").IsChecked == true &&
            Find<TextBox>(reopened, "计算器程序路径").Text == executable, "启用状态与本机路径应可读回");
        Find<ToggleButton>(reopened, "启用本地计算器").IsChecked = false;
        Find<Button>(reopened, "保存计算器设置").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Require(Find<ToggleButton>(PcrClanTrialCalculator.CreateSettingsView(repository, config), "启用本地计算器").IsChecked != true,
            "关闭后重开仍应停用");
    }
}
