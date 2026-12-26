using System;
using System.Collections.Generic;
using System.Linq;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;

namespace MFAAvalonia.Pcr;

public sealed partial class PcrClanDailyPlanView
{
    private Control CarryPanel(PcrClanManualMatch result, PcrClanManualTeam team, int index, int boss, int? round)
    {
        var context = new PcrClanCarry((string?)manualPhase.SelectedItem ?? "", boss, team,
            result.Period, DateTimeOffset.Now, result.ExpiresAt);
        var source = round.HasValue ? $"第 {round} 周目 · " : "";
        var panel = new Expander { Header = $"第 {index + 1} 刀 · 原队补偿建议" };
        panel.PropertyChanged += (_, e) =>
        {
            if (e.Property == Expander.IsExpandedProperty && panel.IsExpanded)
                panel.Content ??= CarryEditor(context, source);
        };
        return panel;
    }

    internal static Control CarryEditor(PcrClanCarry context, string source)
    {
        var editor = new StackPanel { Spacing = 6 };
        var line = new WrapPanel { VerticalAlignment = VerticalAlignment.Center };
        line.Children.Add(new TextBlock { Text = $"{source}主刀 {context.Phase}{context.SourceBoss}",
            VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 12, 0) });
        var clock = new StackPanel { Orientation = Orientation.Horizontal };
        clock.Children.Add(new TextBlock { Text = "返时", VerticalAlignment = VerticalAlignment.Center });
        var returned = new TextBox { Width = 116, Watermark = "67 或 1:07", Margin = new Thickness(6, 0) };
        AutomationProperties.SetName(returned, "游戏实际返还时间");
        clock.Children.Add(returned);
        line.Children.Add(clock);
        var clear = new Button { Content = "清空" };
        AutomationProperties.SetName(clear, "清空补偿读数");
        line.Children.Add(clear);
        editor.Children.Add(line);
        var stock = new CheckBox { Content = Note("我已核对“使用延长时间”中的返时和原队五人") };
        AutomationProperties.SetName(stock, "核对延长时间和原队五人");
        editor.Children.Add(stock);
        editor.Children.Add(Note($"只勾当前 {context.Phase} 面可挑战的目标，跳过锁定、已击败或有人出刀的目标。"));
        var choices = new WrapPanel();
        editor.Children.Add(choices);
        var details = new StackPanel { Spacing = 4 };
        details.Children.Add(Note("下表可留空。填整数或整万，如 80000000、8,000万。"));
        var table = new Grid { ColumnDefinitions = new ColumnDefinitions("40,*,*"),
            RowDefinitions = new RowDefinitions("Auto,Auto,Auto,Auto,Auto,Auto"),
            MaxWidth = 430, HorizontalAlignment = HorizontalAlignment.Left, ColumnSpacing = 6 };
        void AddRow(int row, Control left, Control middle, Control right)
        {
            foreach (var (child, column) in new[] { (left, 0), (middle, 1), (right, 2) })
            {
                Grid.SetRow(child, row);
                Grid.SetColumn(child, column);
                table.Children.Add(child);
            }
        }
        AddRow(0, Note("目标"), Note("剩余血量"), Note("同秒数补偿实测伤害"));
        details.Children.Add(table);
        var same = new CheckBox { Content = Note("实测来自本号本期，目标、阶段、五人练度、操作和补偿时长均与当前一致") };
        AutomationProperties.SetName(same, "核对同条件补偿实测");
        var inputs = new List<(int Boss, CheckBox Available, TextBox Hp, TextBox Damage)>();
        var advice = Note("");
        advice.FontWeight = FontWeight.SemiBold;
        AutomationProperties.SetName(advice, "原队补偿推荐结果");

        void Refresh()
        {
            var seconds = PcrClanCarry.ReadSeconds(returned.Text);
            stock.IsEnabled = seconds > 0;
            same.IsVisible = inputs.Any(t => t.Available.IsChecked == true && !string.IsNullOrWhiteSpace(t.Damage.Text));
            same.IsEnabled = seconds > 0;
            details.IsVisible = inputs.Any(t => t.Available.IsChecked == true);
            var targets = inputs.Select(t => new PcrClanCarryTarget(t.Boss, t.Available.IsChecked == true,
                t.Hp.Text, t.Damage.Text, t.Boss == context.SourceBoss && t.Available.IsChecked == true)).ToArray();
            advice.Text = context.Suggest(DateTimeOffset.Now, stock.IsChecked == true, returned.Text,
                targets, same.IsChecked == true ? seconds : null).Message;
        }

        foreach (var offset in Enumerable.Range(1, 5))
        {
            var boss = (context.SourceBoss + offset - 1) % 5 + 1;
            var name = context.Phase + boss;
            var label = boss == context.SourceBoss ? $"{name} 已刷新" : name;
            var available = new CheckBox { Content = label, Margin = new Thickness(0, 0, 14, 0) };
            AutomationProperties.SetName(available, $"{label} 可挑战");
            choices.Children.Add(available);
            var target = new TextBlock { Text = name, VerticalAlignment = VerticalAlignment.Center, IsVisible = false };
            var hp = new TextBox { MinWidth = 124, Watermark = "可留空", IsVisible = false };
            var damage = new TextBox { MinWidth = 124, Watermark = "可留空", IsVisible = false };
            AutomationProperties.SetName(hp, $"{name} 剩余血量");
            AutomationProperties.SetName(damage, $"{name} 补偿实测伤害");
            AddRow(offset, target, hp, damage);
            inputs.Add((boss, available, hp, damage));
            available.IsCheckedChanged += (_, _) =>
            {
                target.IsVisible = hp.IsVisible = damage.IsVisible = available.IsChecked == true;
                if (!target.IsVisible) hp.Text = damage.Text = "";
                Refresh();
            };
            hp.PropertyChanged += (_, e) => { if (e.Property == TextBox.TextProperty) Refresh(); };
            damage.PropertyChanged += (_, e) =>
            {
                if (e.Property != TextBox.TextProperty) return;
                same.IsChecked = false;
                Refresh();
            };
        }
        details.Children.Add(same);
        editor.Children.Add(details);
        editor.Children.Add(advice);
        if (context.Team.Operations.Contains('\n'))
            editor.Children.Add(Note("原作业含战中操作，短补偿请单独核对时间轴。"));
        editor.Children.Add(Note("仅供手动出刀。请在游戏中选择对应的“使用延长时间”，不要点普通挑战。"));
        returned.PropertyChanged += (_, e) =>
        {
            if (e.Property != TextBox.TextProperty) return;
            stock.IsChecked = same.IsChecked = false;
            Refresh();
        };
        stock.IsCheckedChanged += (_, _) => Refresh();
        same.IsCheckedChanged += (_, _) => Refresh();
        clear.Click += (_, _) =>
        {
            returned.Text = "";
            foreach (var input in inputs) input.Available.IsChecked = false;
            Refresh();
        };
        Refresh();
        return editor;
    }
}
