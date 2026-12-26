using System;
using System.Collections.Concurrent;
using System.Collections.ObjectModel;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using Avalonia;
using Avalonia.Controls;
using Avalonia.LogicalTree;
using Avalonia.Threading;
using MFAAvalonia.Extensions.MaaFW;
using MFAAvalonia.Helper;
using MFAAvalonia.Helper.ValueType;
using MFAAvalonia.Pcr;
using MFAAvalonia.ViewModels.Pages;
using MFAAvalonia.Views.Pages;

internal static class RunBarStateChecks
{
    private const BindingFlags Hidden = BindingFlags.Static | BindingFlags.Instance | BindingFlags.NonPublic;

    internal static TaskQueueView CreateView()
    {
        // The view is created without the product App; supply only the services the
        // XAML asks for, exactly like the other page checks.
        var cache = (ConcurrentDictionary<Type, Lazy<object>>)typeof(Instances).GetField("ServiceCache", Hidden)!.GetValue(null)!;
        var rootType = typeof(PcrAlphaOwner).Assembly.GetType("MFAAvalonia.ViewModels.Windows.RootViewModel", true)!;
        var hadRoot = cache.TryGetValue(rootType, out var previousRoot);
        cache[rootType] = new Lazy<object>(() => RuntimeHelpers.GetUninitializedObject(rootType));
        var resources = Application.Current!.Resources;
        var hadPlugins = resources.TryGetValue("MdXamlPlugin", out var previousPlugins);
        resources["MdXamlPlugin"] = new Markdown.Avalonia.MdAvPlugins();
        try { return new TaskQueueView(); }
        finally
        {
            if (hadRoot) cache[rootType] = previousRoot!; else cache.TryRemove(rootType, out _);
            if (hadPlugins) resources["MdXamlPlugin"] = previousPlugins!; else resources.Remove("MdXamlPlugin");
        }
    }

    internal static (Grid Row, TextBlock Connected, TextBlock Disconnected, TextBlock Hint)
        TakeDeviceStatus(TaskQueueView view)
    {
        var connected = view.FindControl<Grid>("PcrWorkspace")!.GetLogicalDescendants().OfType<TextBlock>()
            .Single(text => text.Text == "● 已连接");
        var deviceStatus = (Grid)connected.Parent!;
        var disconnected = deviceStatus.Children.OfType<TextBlock>().Single(text => text.Text == "○ 未连接");
        var deviceHint = deviceStatus.Children.OfType<TextBlock>().Single(text => Grid.GetColumn(text) == 1);
        ((Panel)deviceStatus.Parent!).Children.Remove(deviceStatus);
        return (deviceStatus, connected, disconnected, deviceHint);
    }

    internal static void Run()
    {
        var count = 0;
        void Check(bool value, string name)
        {
            if (!value) throw new InvalidOperationException("run_bar:" + name);
            count++;
        }

        var view = CreateView();
        var button = view.FindControl<Button>("PcrStartStopButton")!;
        var bar = view.FindControl<Control>("PcrRunBar")!;
        var status = view.FindControl<TextBlock>("PcrRunStatusText")!;
        var details = view.FindControl<Button>("PcrResultButton")!;
        var locate = view.FindControl<Button>("PcrLocateSettingsButton")!;
        ((Panel)bar.Parent!).Children.Remove(bar);
        var (deviceStatus, connected, disconnected, deviceHint) = TakeDeviceStatus(view);
        static TaskQueueViewModel Model(string profile)
        {
            var model = (TaskQueueViewModel)RuntimeHelpers.GetUninitializedObject(typeof(TaskQueueViewModel));
            var processor = (MaaProcessor)RuntimeHelpers.GetUninitializedObject(typeof(MaaProcessor));
            typeof(MaaProcessor).GetField("<InstanceId>k__BackingField", Hidden)!.SetValue(processor, profile);
            typeof(TaskQueueViewModel).GetField("_processorField", Hidden)!.SetValue(model, processor);
            typeof(TaskQueueViewModel).GetField("_taskItemViewModels", Hidden)!
                .SetValue(model, new ObservableCollection<DragItemViewModel>());
            var discovery = typeof(TaskQueueViewModel).Assembly.GetType("MFAAvalonia.Pcr.PcrAdbDiscovery", true)!;
            typeof(TaskQueueViewModel).GetField("_pcrDiscovery", Hidden)!.SetValue(model, Activator.CreateInstance(discovery, true));
            model.ToggleEnable = true;
            model.PcrDiscoveryStatus = "已恢复保存的设备。";
            return model;
        }

        var vm = Model(PcrClanGuide.ProfileId);
        // A star row without a minimum reproduces the task editor losing all its
        // space when the auto-sized run bar renders a multiline diagnostic.
        var editor = new Border();
        Grid.SetRow(deviceStatus, 0);
        Grid.SetRow(editor, 1);
        Grid.SetRow(bar, 2);
        var window = new Window
        {
            Width = 600, Height = 320, ShowActivated = false, ShowInTaskbar = false,
            RequestedThemeVariant = Avalonia.Styling.ThemeVariant.Light,
            WindowStartupLocation = WindowStartupLocation.Manual,
            Position = new PixelPoint(-32000, -32000), DataContext = vm,
            Content = new Grid { RowDefinitions = new RowDefinitions("Auto,*,Auto"), Children = { deviceStatus, editor, bar } }
        };
        try
        {
            window.Show();
            Dispatcher.UIThread.RunJobs();
            window.UpdateLayout();
            string[] VisibleLabels() => button.GetLogicalDescendants().OfType<TextBlock>()
                .Where(text => text.IsVisible).Select(text => text.Text ?? "").ToArray();

            Check(!vm.IsRunning && !vm.PcrCleanupPending, "starts_idle");
            Check(VisibleLabels().SequenceEqual(new[] { "开始任务" }) && button.IsEnabled, "idle_shows_start");
            Check(disconnected.IsVisible && !connected.IsVisible && deviceHint.IsVisible && deviceHint.Text == vm.PcrDiscoveryStatus,
                "clan_starts_disconnected_with_device_hint");

            vm.PcrClanManualMatch = () => true;
            vm.NotifyPcrSelectionChanged();
            Dispatcher.UIThread.RunJobs();
            Check(!button.IsVisible && status.Text?.Contains("手动配刀") == true, "manual_match_hides_idle_start");
            vm.ToggleCommand.Execute(null);
            Check(!vm.IsRunning && string.IsNullOrEmpty(vm.PcrStartError), "manual_match_ignores_start_command");
            vm.IsRunning = true;
            Dispatcher.UIThread.RunJobs();
            Check(button.IsVisible && VisibleLabels().SequenceEqual(new[] { "停止任务" }) && button.IsEnabled,
                "running_shows_stop_during_manual_match");
            vm.SetConnected(true);
            Dispatcher.UIThread.RunJobs();
            Check(vm.LiveViewImage == null && connected.IsVisible && !disconnected.IsVisible && !deviceHint.IsVisible,
                "clan_task_connection_shows_connected_without_preview");

            // A stop request is accepted at once, but the owner keeps the run busy
            // until the owned process is released.
            vm.PcrCleanupPending = true;
            Dispatcher.UIThread.RunJobs();
            Check(VisibleLabels().SequenceEqual(new[] { "处理中…" }), "cleanup_shows_processing_without_stop");
            Check(!button.IsEnabled, "cleanup_disables_the_button");

            vm.SetConnected(false);
            vm.IsRunning = false;
            vm.PcrCleanupPending = false;
            Dispatcher.UIThread.RunJobs();
            Check(!button.IsVisible, "manual_match_hides_start_after_release");
            vm.PcrClanManualMatch = null;
            vm.NotifyPcrSelectionChanged();
            Dispatcher.UIThread.RunJobs();
            Check(button.IsVisible && VisibleLabels().SequenceEqual(new[] { "开始任务" }) && button.IsEnabled, "released_shows_start_again");
            Check(disconnected.IsVisible && !connected.IsVisible && deviceHint.IsVisible,
                "clan_task_release_restores_disconnected");

            var daily = Model("pcr-alpha-v1");
            window.DataContext = daily;
            void Layout()
            {
                Dispatcher.UIThread.RunJobs();
                window.UpdateLayout();
            }
            void CheckLayout(string name)
            {
                Layout();
                Check(bar.Bounds.Height is > 0 and <= 110 && editor.Bounds.Height >= 120, name + "_leaves_editor_space");
                Check(status.Bounds.Height is > 0 and <= 32 && status.Bounds.Width > 0
                    && button.IsEffectivelyVisible && button.Bounds.Height > 0,
                    name + "_status_and_start_visible");
                Check(details.IsEffectivelyVisible && details.IsEnabled && details.Bounds.Width > 0, name + "_details_available");
            }
            Layout();
            Check(!details.IsEffectivelyVisible && !locate.IsEffectivelyVisible, "idle_hides_feedback_actions");
            var lines = string.Join("\n", Enumerable.Range(1, 45).Select(i => $"第 {i} 条日常诊断内容，保留完整信息以核对执行结果。"));
            var error = "高难预设槽位未填写。\n" + lines;
            daily.PcrStartError = error;
            CheckLayout("daily_start_error");
            Check(locate.IsEffectivelyVisible && daily.PcrRunStatus == error && status.Text == error,
                "daily_preserves_full_start_error");
            daily.PcrRunSummary = error;
            CheckLayout("daily_failure_with_same_summary");
            Check(daily.PcrRunStatus == error && daily.PcrRunSummary == error, "daily_preserves_full_failed_summary");
            daily.PcrStartError = "";
            daily.PcrRunSummary = "已完成日常任务。\n" + lines;
            CheckLayout("daily_success");
            Check(!locate.IsEffectivelyVisible && daily.PcrRunSummary == "已完成日常任务。\n" + lines,
                "daily_preserves_full_success_summary");
            daily.PcrRunSummary = "";
            Layout();
            Check(!details.IsEffectivelyVisible, "daily_cleared_feedback_hides_details");
        }
        finally
        {
            window.Close();
            Dispatcher.UIThread.RunJobs();
        }

        Console.WriteLine($"PCR run bar state checks passed: {count}");
    }
}
