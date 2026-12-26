using System;
using System.Linq;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.LogicalTree;
using MFAAvalonia.Pcr;

internal static class ClanCarryChecks
{
    internal static void Run()
    {
        var checks = 0;
        void Check(bool condition, string name)
        {
            if (!condition) throw new InvalidOperationException("clan_carry_" + name);
            checks++;
        }

        var now = new DateTimeOffset(2026, 12, 26, 4, 59, 0, TimeSpan.FromHours(8));
        var ids = new[] { 100101, 100201, 100301, 100401, 100501 };
        var members = ids.Select(id => new PcrClanManualMember(id, $"角色{id}", 5, false, "开")).ToArray();
        var team = new PcrClanManualTeam(new(), ids, 1, 22, "C1", "通用队", members, "开场 AUTO 关", "", "", "",
            Array.Empty<string>(), 999_999_999, null) { Boss = 1, Phase = "C", Generic = true };
        var context = new PcrClanCarry("C", 1, team, "2026-12", now.AddMinutes(-1), now.AddHours(12));
        PcrClanCarry Source(int boss) => context with { SourceBoss = boss, Team = team with { Boss = boss, Target = "C" + boss } };
        var available = new PcrClanCarryTarget(2, true);
        var rows = new[] { available };
        Check(PcrClanCarry.ReadSeconds(" 1:23 ") == 83 && PcrClanCarry.ReadSeconds("1：17") == 77
            && PcrClanCarry.ReadSeconds("67") == 67 && PcrClanCarry.ReadSeconds("0:01") == 1
            && PcrClanCarry.ReadSeconds("1:30") == 90, "return_clock");
        foreach (var invalid in new[] { null, "", "0", "0:00", "1:31", "0:60", "1:7", "90.0", "91", "-3", "未知", "1:23:00" })
            Check(context.Suggest(now, true, invalid, rows).Boss == null, "invalid_time_" + invalid);

        Check(context.Suggest(now, false, "83", rows).Boss == null, "stock_never_assumed");
        Check(context.Suggest(now, true, "83", []).Boss == null, "empty_list");
        Check(context.Suggest(now, true, "83", [new(2, false, "7000万"), new(3, true, "0")]).Boss == null,
            "locked_or_zero_never_suggested");
        Check(context.Suggest(now, true, "83", [new(1, true)]).Boss == null, "defeated_source");
        Check(context.Suggest(now, true, "83", [new(1, true, Respawned: true)]).Boss == 1, "new_instance");
        Check(context.Suggest(now, true, "83", [new(3, true), new(2, true), new(1, true, Respawned: true)]).Boss == 2,
            "first_available_not_input_order");
        Check(Source(3).Suggest(now, true, "1:17", [new(2, true), new(4, true)]).Boss == 4,
            "second_live_pair");
        Check(Source(5).Suggest(now, true, "1:07", [new(4, true), new(1, true)]).Boss == 1,
            "wraps_to_first");
        Check(Source(5).Suggest(now, true, "67", [new(1, false), new(3, true)]).Boss == 3,
            "never_assume_first_available");
        Check(context.Suggest(now, true, "83", [new(2, true, "0"), new(4, true)]).Boss == 4, "skip_zero");
        Check(context.Suggest(now, true, "83", [available, available]).Boss == null, "duplicate_id");
        Check(context.Suggest(now, true, "83", [new(6, true)]).Boss == null, "invalid_id");

        var unknown = context.Suggest(now, true, "83", rows);
        Check(unknown.Boss == 2 && unknown.Message.Contains("未填") && !unknown.Message.Contains("999"),
            "no_regular_or_author_estimate");
        var two = new[] { new PcrClanCarryTarget(2, true, "80,000,000", "7999万"), new(3, true, "9，000万", "9000万") };
        Check(context.Suggest(now, true, "83", two).Boss == 2, "unconfirmed_reference_ignored");
        Check(context.Suggest(now, true, "83", two, 90).Boss == 2, "other_duration_ignored");
        Check(context.Suggest(now, true, "83", two, 83).Boss == 3, "exact_reference_covers_hp");
        Check(context.Suggest(now, true, "83", [two[0]], 83).Message.Contains("建议先模拟"), "shortfall");
        Check(context.Suggest(now, true, "83", [new(2, true, "7000万", "7001万"), two[1]], 83).Boss == 2,
            "equal_evidence_keep_order");
        foreach (var invalid in new[] { "-100", "万", "5,00", "8,0000,000", "10000000000000000万", "3.4" })
            Check(context.Suggest(now, true, "83", [new(2, true, invalid)]).Boss == null, "invalid_hp_" + invalid);
        Check(context.Suggest(now, true, "83", [new(2, true, "7000万", "1?")], 83).Boss == null, "invalid_damage");
        Check(context.Suggest(now.AddMinutes(1), true, "83", rows).Boss == null, "game_day_0500");
        Check((context with { Period = "2026-11" }).Suggest(now, true, "83", rows).Boss == null, "season_change");
        Check((context with { SourceBoss = 3 }).Suggest(now, true, "83", rows).Boss == null, "source_changed");
        Check((context with { Phase = "D" }).Suggest(now, true, "83", rows).Boss == null, "stage_changed");
        Check((context with { Team = team with { Boss = null } }).Suggest(now, true, "83", rows).Boss == null, "unbound_job");
        Check((context with { Team = team with { Generic = false } }).Suggest(now, true, "83", rows)
            .Message.Contains("原作业针对 C1"), "fixed_job_warning");
        Check((context with { ExpiresAt = now }).Suggest(now, true, "83", rows).Boss == null, "expired");
        Check((context with { Team = team with { Units = ids.Reverse().ToArray() } }).Suggest(now, true, "83", rows).Boss == null,
            "team_identity");
        Check((context with { Team = team with { Units = [1, 1, 2, 3, 4] } }).Suggest(now, true, "83", rows).Boss == null,
            "roster_duplicate");
        Check((context with { Team = team with { Roster = members.Take(4).ToArray() } }).Suggest(now, true, "83", rows).Boss == null,
            "incomplete_roster");

        var live = DateTimeOffset.Now;
        var editor = PcrClanDailyPlanView.CarryEditor(context with
        {
            Period = PcrClanManualQuery.PeriodAt(live), ReviewedAt = live, ExpiresAt = live.AddHours(1)
        }, "");
        T Find<T>(string name) where T : Control =>
            editor.GetLogicalDescendants().OfType<T>().Single(c => AutomationProperties.GetName(c) == name);
        var seconds = Find<TextBox>("游戏实际返还时间");
        var stock = Find<CheckBox>("核对延长时间和原队五人");
        var next = Find<CheckBox>("C2 可挑战");
        var output = Find<TextBlock>("原队补偿推荐结果");
        var proof = Find<CheckBox>("核对同条件补偿实测");
        var damage = Find<TextBox>("C2 补偿实测伤害");
        var hp = Find<TextBox>("C2 剩余血量");
        Check(!stock.IsEnabled && !proof.IsVisible, "stock_disabled_until_time");
        seconds.Text = "1:23";
        next.IsChecked = true;
        Check(stock.IsEnabled && !output.Text!.Contains("打 C2"), "no_advice_without_stock");
        stock.IsChecked = true;
        Check(output.Text!.Contains("83 秒补偿打 C2"), "live_feedback");
        hp.Text = "8000万";
        damage.Text = "7900万";
        Check(proof.IsVisible && !output.Text!.Contains("建议先模拟"), "proof_not_implicit");
        proof.IsChecked = true;
        Check(output.Text!.Contains("建议先模拟"), "manual_reference");
        damage.Text = "8000万";
        Check(proof.IsChecked != true, "changed_reference_invalidated");
        proof.IsChecked = true;
        seconds.Text = "1:22";
        Check(proof.IsChecked != true && stock.IsChecked != true && !output.Text!.Contains("打 C2"), "time_edit_resets");
        var onlyButton = editor.GetLogicalDescendants().OfType<Button>().Single(button => button is not CheckBox);
        Check(AutomationProperties.GetName(onlyButton) == "清空补偿读数", "editor_has_no_start");
        onlyButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Check(string.IsNullOrEmpty(seconds.Text) && next.IsChecked != true && string.IsNullOrEmpty(hp.Text)
            && string.IsNullOrEmpty(damage.Text) && !stock.IsEnabled, "reset_readings");
        Console.WriteLine($"PCR clan manual carry checks passed: {checks}, no account, device or battle request.");
    }
}
