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
        var source = round.HasValue ? PcrText.T("pcr.clan.daily.plan.view.carry.carry_panel", round) : "";
        var panel = new Expander { Header = PcrText.T("pcr.clan.daily.plan.view.carry.carry_panel_2", index + 1) };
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
        line.Children.Add(new TextBlock { Text = PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor", source, context.Phase, context.SourceBoss),
            VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 12, 0) });
        var clock = new StackPanel { Orientation = Orientation.Horizontal };
        clock.Children.Add(new TextBlock { Text = PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_2"), VerticalAlignment = VerticalAlignment.Center });
        var returned = new TextBox { Width = 116, Watermark = PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_3"), Margin = new Thickness(6, 0) };
        AutomationProperties.SetName(returned, PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_4"));
        clock.Children.Add(returned);
        line.Children.Add(clock);
        var clear = new Button { Content = PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_5") };
        AutomationProperties.SetName(clear, PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_6"));
        line.Children.Add(clear);
        editor.Children.Add(line);
        var stock = new CheckBox { Content = Note(PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_7")) };
        AutomationProperties.SetName(stock, PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_8"));
        editor.Children.Add(stock);
        editor.Children.Add(Note(PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_9", context.Phase)));
        var choices = new WrapPanel();
        editor.Children.Add(choices);
        var details = new StackPanel { Spacing = 4 };
        details.Children.Add(Note(PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_10")));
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
        AddRow(0, Note(PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_13")), Note(PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_11")), Note(PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_12")));
        details.Children.Add(table);
        var same = new CheckBox { Content = Note(PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_14")) };
        AutomationProperties.SetName(same, PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_15"));
        var inputs = new List<(int Boss, CheckBox Available, TextBox Hp, TextBox Damage)>();
        var advice = Note("");
        advice.FontWeight = FontWeight.SemiBold;
        AutomationProperties.SetName(advice, PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_16"));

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
            var label = boss == context.SourceBoss ? PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_17", name) : name;
            var available = new CheckBox { Content = label, Margin = new Thickness(0, 0, 14, 0) };
            AutomationProperties.SetName(available, PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_18", label));
            choices.Children.Add(available);
            var target = new TextBlock { Text = name, VerticalAlignment = VerticalAlignment.Center, IsVisible = false };
            var hp = new TextBox { MinWidth = 124, Watermark = PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_19"), IsVisible = false };
            var damage = new TextBox { MinWidth = 124, Watermark = PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_19"), IsVisible = false };
            AutomationProperties.SetName(hp, PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_20", name));
            AutomationProperties.SetName(damage, PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_21", name));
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
            editor.Children.Add(Note(PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_22")));
        editor.Children.Add(Note(PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_23")));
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
