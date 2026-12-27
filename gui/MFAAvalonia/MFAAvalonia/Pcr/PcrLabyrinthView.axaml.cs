using System;
using System.Linq;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using MFAAvalonia.ViewModels.Pages;
using Avalonia.Markup.Xaml;
using Avalonia.Threading;
namespace MFAAvalonia.Pcr;
public partial class PcrLabyrinthView : UserControl {
    public PcrLabyrinthView() { AvaloniaXamlLoader.Load(this); }
    private async void PauseClick(object? sender,RoutedEventArgs e) {
        if (DataContext is not TaskQueueViewModel vm) return;
        try { await PcrLabyrinthOwner.TogglePauseAsync(vm); }
        catch (Exception) { vm.LabyrinthSettings.Progress="暂停状态未确认，请查看实时日志或停止本次任务。"; }
    }
    private async void ImportCalculatorClick(object? sender, RoutedEventArgs e) {
        if (DataContext is not TaskQueueViewModel vm || !vm.CanEditPcrTarget) return;
        var setup = vm.LabyrinthSettings.BattleModelSetup;
        try {
            var storage = TopLevel.GetTopLevel(this)!.StorageProvider;
            var files = await storage.OpenFilePickerAsync(new FilePickerOpenOptions {
                Title = "导入 PCRCalculator-2.11.0-win-x64.zip",
                AllowMultiple = false,
                FileTypeFilter = [new FilePickerFileType("Windows 压缩包") { Patterns = ["*.zip"] }]
            });
            if (files.Count == 0) return;
            if (files[0].TryGetLocalPath() is not { } path) {
                setup.CalculatorStatus = "请选择本机的完整压缩包。";
                return;
            }
            await setup.PrepareCalculatorAsync("import", path);
        }
        catch (Exception) { setup.CalculatorStatus = "无法导入，请检查文件是否可读。"; }
    }

    private async void RatingsClick(object? sender,RoutedEventArgs e) {
        if (DataContext is not TaskQueueViewModel vm || !vm.CanEditPcrTarget || TopLevel.GetTopLevel(this) is not Window window) return;
        try { await new PcrLabyrinthRatingsView(vm.LabyrinthSettings.GetPersonalScores(),vm.LabyrinthSettings.ApplyPersonalScores).ShowDialog(window); }
        catch (Exception ex) { vm.LabyrinthSettings.Status="个人评分编辑器无法打开："+ex.Message; }
    }

    private void GoalGridSizeChanged(object? sender, SizeChangedEventArgs e) {
        if (sender is UniformGrid grid)
            grid.Columns = e.NewSize.Width switch { >= 1040 => 5, >= 720 => 3, >= 460 => 2, _ => 1 };
    }

    private void ScoreChoicesSizeChanged(object? sender, SizeChangedEventArgs e) {
        if (sender is not Grid { Children.Count: 2 } grid) return;
        var narrow = e.NewSize.Width < 390;
        Grid.SetColumnSpan(grid.Children[0], narrow ? 2 : 1);
        Grid.SetColumnSpan(grid.Children[1], narrow ? 2 : 1);
        Grid.SetColumn(grid.Children[1], narrow ? 0 : 1);
        Grid.SetRow(grid.Children[1], narrow ? 1 : 0);
    }

    public void RevealAccountSettings() => Reveal("AccountSettings", "AccountSelector");

    public void RevealValidationField(string? message) {
        message ??= "";
        bool Has(params string[] words) => words.Any(word => message.Contains(word, StringComparison.Ordinal));
        var (section, field) = Has("服务器", "渠道") ? ("AccountSettings", "ServerSelector")
            : Has("玩家 ID", "账号", "凭据", "登录") ? ("AccountSettings", "ExpectedPlayerIdInput")
            : Has("截图方案", "截图方式") ? ("CaptureSettings", "LabyrinthCaptureSchemeSelector")
            : Has("难度") ? ("", "DifficultyInput")
            : Has("刷取次数") ? ("RouteSettings", "MaxAttemptsInput")
            : Has("响应间隔", "数据库") ? ("RerollSettings", "RerollSettings")
            : Has("开局候选") ? ("OpeningSettings", "OpeningSettings")
            : Has("目标分数") ? ("RouteSettings", DataContext is TaskQueueViewModel { LabyrinthSettings.IsSmartScoreRoute: true }
                ? "SmartTargetScoreInput" : "SwitchToSmartButton")
            : Has("最低开局分") ? ("RouteSettings", "OpeningMinScoreInput")
            : Has("整局重打次数") ? ("RouteSettings", "ScoreMaxRestartsInput")
            : Has("重刷上限") ? ("RouteSettings", "ScoreMaxRerollsInput")
            : Has("最低 EX 场次") ? ("RouteSettings", "ClearLegacyMinimumButton")
            : Has("价值容差") ? ("RouteSettings", "SwitchToSmartButton")
            : Has("路线", "Boss ID", "Boss 目录") ? ("RouteSettings", "RouteModeSelector")
            : Has("特别装备") ? ("TeamSettings", "EquipmentModeSelector")
            : Has("商店刷新后最低余额") ? ("RelicSettings", "RefreshMinBalanceInput")
            : Has("层数", "弱体", "遗物印记", "商店") ? ("RelicSettings", "RelicSettings")
            : Has("普通战胜率") ? ("EventSettings", "NormalWinRateInput")
            : Has("EX战胜率") ? ("EventSettings", "ExtremeWinRateInput")
            : Has("连续事件") ? ("EventSettings", "EventChainPolicySelector")
            : Has("胜率") ? ("EventSettings", "EventSettings")
            : Has("权重", "评分", "扣分", "加分", "Boss 编组", "重试次数") ? ("TeamSettings", "TeamSettings")
            : ("", "GoalsInput");
        Reveal(section, field);
    }

    private void Reveal(string section, string field) {
        if (section.Length > 0 && this.FindControl<Expander>(section) is { } expander) expander.IsExpanded = true;
        Dispatcher.UIThread.Post(() => {
            if (this.FindControl<Control>(field) is not { } control) return;
            control.BringIntoView();
            control.Focus();
        }, DispatcherPriority.Loaded);
    }
}
