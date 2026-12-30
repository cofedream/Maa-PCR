using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Controls.Templates;
using Avalonia.Data;
using Avalonia.Layout;
using Avalonia.Platform.Storage;
using MFAAvalonia.Extensions;
using MFAAvalonia.Helper;
using MFAAvalonia.ViewModels.Pages;
using SukiUI.Controls;

namespace MFAAvalonia.Pcr;

internal static class PcrFeedbackActions
{
    // Test seam: opening a compose window is not a submission.
    internal static Action<string> Open = value => Process.Start(new ProcessStartInfo(value) { UseShellExecute = true });
    internal static Func<IStorageProvider,FilePickerSaveOptions,Task<IStorageFile?>> PickFile = (provider,options) => provider.SaveFilePickerAsync(options);
    internal static Func<string,Task>? CopyText = null;
    internal static Action<Window>? WindowOpened = null;

    internal static async Task<string> SaveArchiveAsync(
        IStorageFile target, byte[] archive, Func<string, Stream>? createTemporaryFile = null)
    {
        var path = target.TryGetLocalPath();
        if (path == null || !Path.IsPathFullyQualified(path))
            throw new IOException("此位置不支持安全保存日志包，请选择本机文件夹。");

        var temporary = Path.Combine(Path.GetDirectoryName(path)!, $".maa-pcr-feedback-{Guid.NewGuid():N}.tmp");
        var output = createTemporaryFile?.Invoke(temporary)
            ?? new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None, 65536, useAsync: true);
        try
        {
            await using (output)
            {
                await output.WriteAsync(archive).ConfigureAwait(false);
                await output.FlushAsync().ConfigureAwait(false);
            }
            File.Move(temporary, path, overwrite: true);
            return path;
        }
        catch
        {
            File.Delete(temporary);
            throw;
        }
    }
}

public sealed class PcrLiveLogView : UserControl
{
    private readonly ScrollViewer scroll;
    private readonly Border body;
    internal void FitWorkspace(double height)
    {
        // Keep the log scrollable, without displacing the module list in small windows.
        var available = Math.Clamp(height - 420, 54, 170);
        scroll.Height = available;
        body.Height = available + 8;
        MaxHeight = available + 48;
    }
    public PcrLiveLogView()
    {
        var root = new StackPanel { Spacing = 6 };
        var tools = new WrapPanel { Orientation = Orientation.Horizontal };
        var toggle = new ToggleButton { Name = "PlayerLogToggle", Content = PcrText.T("实时日志"), Padding = new Thickness(10,4) };
        tools.Children.Add(toggle);
        var clear = Tool(PcrText.T("清空"), () => { if (DataContext is TaskQueueViewModel vm) vm.LabyrinthLogRows.Clear(); });
        tools.Children.Add(clear);
        var toBottom = Tool(PcrText.T("到底部"), () => ScrollViewerExtensions.ScrollToEndAndResumeAutoScroll(scroll!));
        toBottom.IsVisible = false;
        tools.Children.Add(toBottom);
        var export = Tool(PcrText.T("导出本次日志"), () => ShowExport(false));
        export.Bind(IsEnabledProperty, new Binding(nameof(TaskQueueViewModel.CanExportPlayerLog)));
        tools.Children.Add(export);
        var feedback = Tool(PcrText.T("反馈问题"), () => ShowExport(true));
        feedback.Bind(IsEnabledProperty, new Binding(nameof(TaskQueueViewModel.CanExportPlayerLog)));
        tools.Children.Add(feedback);
        root.Children.Add(tools);
        var rows = new ItemsControl();
        rows.Bind(ItemsControl.ItemsSourceProperty, new Binding(nameof(TaskQueueViewModel.LabyrinthLogRows)));
        rows.ItemTemplate = new FuncDataTemplate<TaskQueueViewModel.LabyrinthLogRow>((row, _) =>
        {
            var grid = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*"), ColumnSpacing = 6, Margin = new Thickness(0,2) };
            grid.Children.Add(new SelectableTextBlock { Text = row?.Time, FontSize = 12, MinWidth = 58 });
            var text = new SelectableTextBlock { Text = row?.Content, FontSize = 12, TextWrapping = Avalonia.Media.TextWrapping.Wrap };
            Grid.SetColumn(text, 1); grid.Children.Add(text); return grid;
        });
        scroll = new ScrollViewer { Name = "PlayerLogScroll", Height = 170, Content = rows,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        ScrollViewerExtensions.SetAutoScroll(scroll, true);
        body = new Border { IsVisible = false, Padding = new Thickness(6,4), Child = scroll };
        toggle.IsCheckedChanged += (_, _) =>
        {
            body.IsVisible = toggle.IsChecked == true;
            toBottom.IsVisible = body.IsVisible;
            if (body.IsVisible) Avalonia.Threading.Dispatcher.UIThread.Post(() => ScrollViewerExtensions.ScrollToEndAndResumeAutoScroll(scroll));
        };
        root.Children.Add(body); Content = root;
    }
    private static Button Tool(string text, Action action)
    {
        var button = new Button { Content = text, FontSize = 12, Padding = new Thickness(10,4), Margin = new Thickness(0,0,6,0) };
        Avalonia.Automation.AutomationProperties.SetName(button, text);
        button.Click += (_, _) => action(); return button;
    }
    internal static (string Path, CheckBox Box)[] ScreenshotChoices(PcrPlayerRunLog log) =>
        log.Screenshots().Select(path =>
        {
            var review = log.ScreenshotNeedsReview(path);
            var label = log.ScreenshotLabel(path, localize: true);
            return (Path: path, Box: new CheckBox { Content = review ? PcrText.T("{0}（请先预览）", label) : label, IsChecked = !review });
        }).ToArray();

    internal void ShowExport(bool feedback)
    {
        if (DataContext is not TaskQueueViewModel vm || !vm.CanExportPlayerLog) return;
        PcrPlayerRunLog? log;
        try { log = vm.PlayerLog; } catch { log = null; }
        if (log == null) { vm.AddPcrLiveLog(PcrText.T("没有本功能可导出的记录，请先连接设备或运行任务。")); return; }
        var status = new TextBlock { TextWrapping = Avalonia.Media.TextWrapping.Wrap };
        var panel = new StackPanel { Spacing = 10, Margin = new Thickness(18) };
        panel.Children.Add(new SelectableTextBlock { Text = log.RunDetails(), TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        panel.Children.Add(new TextBlock { Text = PcrText.T("导出本次记录，ZIP 上限 16 MiB。请预览截图，取消勾选含有昵称或玩家 ID 等隐私的图片。"), TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        if (log.Function == "labyrinth" && log.Source == "task")
            panel.Children.Add(new TextBlock { Text = PcrText.T("最多附六张截图。取消勾选后，日志文字仍可能包含本局角色编号和队伍信息。"),
                TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        var choices = ScreenshotChoices(log);
        if (choices.Any(choice => choice.Box.IsChecked == false))
            panel.Children.Add(new TextBlock { Text = PcrText.T("未识别的画面可能含个人信息，默认不勾选。请先预览，确认后再勾选要附上的截图。"),
                TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        foreach (var choice in choices)
        {
            var line = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
            line.Children.Add(choice.Box);
            line.Children.Add(Tool(PcrText.T("预览截图"), () => { try { PcrFeedbackActions.Open(choice.Path); } catch { status.Text = PcrText.T("截图暂时无法打开，可以取消勾选后继续导出。"); } }));
            panel.Children.Add(line);
        }
        if (choices.Length == 0)
            panel.Children.Add(new TextBlock { Text = log.Source == "connection"
                ? PcrText.T("这份设备连接记录没有业务截图。") : PcrText.T("本次没有可分享的截图。") });
        panel.Children.Add(new TextBlock { Text = PcrText.T("复现说明（选填）") });
        var prompt = log.Source == "connection" ? PcrText.T("模拟器及 Android 版本？在哪一步卡住，界面显示了什么？")
            : log.Function == "labyrinth" ? PcrText.T("刚才做了什么？看到什么画面？能否复现？若卡在选角，角色加入动画是否开启？")
            : PcrText.T("刚才做了什么？看到什么画面或提示？原本预期什么？每次都能复现吗？");
        var notes = new TextBox { Name = "PlayerFeedbackNotes", AcceptsReturn = true, TextWrapping = Avalonia.Media.TextWrapping.Wrap,
            MinHeight = 74, MaxHeight = 120, MaxLength = PcrPlayerRunLog.FeedbackNoteLimit,
            Watermark = prompt };
        Avalonia.Automation.AutomationProperties.SetName(notes, PcrText.T("复现说明（选填）"));
        panel.Children.Add(notes);
        panel.Children.Add(new TextBlock { Text = PcrText.T("说明会随 ZIP 导出，请删去账号、密码等隐私信息。"),
            TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        string? savedPath = null;
        string? savedMessage = null;
        string[]? preparedPictures = null;
        string? preparedNotes = null;
        long preparedRevision = -1;
        var busy = false;
        async Task<bool> Prepare()
        {
            if (busy) return false;
            busy = true;
            try
            {
                var selected = choices.Where(c => c.Box.IsChecked == true).Select(c => c.Path).ToArray();
                var explanation = notes.Text;
                if (savedPath != null && File.Exists(savedPath) && preparedPictures != null
                    && selected.SequenceEqual(preparedPictures) && explanation == preparedNotes
                    && log.Revision == preparedRevision)
                {
                    status.Text = savedMessage;
                    return true;
                }
                var provider = TopLevel.GetTopLevel(this)?.StorageProvider ?? Instances.StorageProvider;
                if (provider == null) throw new IOException("文件保存窗口不可用。");
                var target = await PcrFeedbackActions.PickFile(provider, new FilePickerSaveOptions { Title = PcrText.T("保存本次功能日志"),
                    SuggestedFileName = $"Maa-PCR-{log.Function}-{log.RunId[..8]}.zip", DefaultExtension = "zip" });
                if (target == null) return false;
                var (bytes, pictureCount, revision) = await Task.Run(() => log.Export(selected, explanation));
                savedPath = await PcrFeedbackActions.SaveArchiveAsync(target, bytes);
                preparedPictures = selected;
                preparedNotes = explanation;
                preparedRevision = revision;
                var missing = pictureCount < selected.Length ? PcrText.T("部分所选截图已不可用或超过包大小限制。") : "";
                savedMessage = PcrText.T("日志包已保存，包含 {0} 张截图，尚未发送。{1}请在 Issue 或邮件中附上 ZIP。", pictureCount, missing);
                status.Text = savedMessage;
                return true;
            }
            catch (Exception ex) { status.Text = PcrText.T("日志包准备失败：{0}", ex.Message); return false; }
            finally { busy = false; }
        }
        var actions = new WrapPanel { Orientation = Orientation.Horizontal };
        var save = Tool(PcrText.T("保存日志包"), () => { _ = Prepare(); }); actions.Children.Add(save);
        actions.Children.Add(Tool(PcrText.T("复制反馈说明"), () => { _ = Copy(log.FeedbackText(notes.Text)); }));
        var channels = new WrapPanel();
        channels.Children.Add(Tool(PcrText.T("打开 GitHub 反馈页"), () => { _ = OpenFeedback(log.GitHubLink()); }));
        channels.Children.Add(Tool(PcrText.T("写反馈邮件"), () => { _ = OpenFeedback(log.MailLink()); }));
        channels.Children.Add(new SelectableTextBlock { Text = PcrText.T("反馈邮箱：{0}", PcrPlayerRunLog.FeedbackEmail),
            VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(4,0,8,0) });
        channels.Children.Add(Tool(PcrText.T("复制反馈邮箱"), () => { _ = Copy(PcrPlayerRunLog.FeedbackEmail); }));
        async Task OpenFeedback(string uri)
        {
            if (!await Prepare()) return;
            try { PcrFeedbackActions.Open(uri); }
            catch { status.Text = PcrText.T("未能打开浏览器或邮件客户端。请使用下面的复制按钮，并手动附上日志包。"); }
        }
        actions.Children.Add(Tool(PcrText.T("打开日志包位置"), () =>
        {
            if (savedPath == null) { status.Text = PcrText.T("请先保存日志包。"); return; }
            try { PcrFeedbackActions.Open(Path.GetDirectoryName(savedPath)!); } catch { status.Text = PcrText.T("无法打开文件夹，日志包仍保留在所选位置。"); }
        }));
        async Task Copy(string text)
        {
            try
            {
                if (PcrFeedbackActions.CopyText != null) { await PcrFeedbackActions.CopyText(text); return; }
                var clipboard = TopLevel.GetTopLevel(this)?.Clipboard ?? Instances.TopLevel?.Clipboard;
                if (clipboard != null) await clipboard.SetTextAsync(text);
                else status.Text = PcrText.T("剪贴板不可用，请手动复制邮箱：{0}", PcrPlayerRunLog.FeedbackEmail);
            }
            catch { status.Text = PcrText.T("复制未完成，请手动复制邮箱：{0}", PcrPlayerRunLog.FeedbackEmail); }
        }
        panel.Children.Add(actions); panel.Children.Add(channels); panel.Children.Add(status);
        var window = new SukiWindow { Title = feedback ? PcrText.T("准备报错反馈") : PcrText.T("导出本次功能日志"), Width = 680, Height = 580,
            MinWidth = 520, MinHeight = 360, WindowStartupLocation = WindowStartupLocation.CenterOwner,
            Content = new ScrollViewer { Content = panel } };
        if ((TopLevel.GetTopLevel(this) ?? Instances.TopLevel) is Window owner) window.Show(owner); else window.Show();
        PcrFeedbackActions.WindowOpened?.Invoke(window);
    }
}
