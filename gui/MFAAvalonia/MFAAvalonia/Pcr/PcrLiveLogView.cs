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
        var toggle = new ToggleButton { Name = "PlayerLogToggle", Content = PcrText.T("pcr.live.log.view.pcr_live_log_view"), Padding = new Thickness(10,4) };
        tools.Children.Add(toggle);
        var clear = Tool(PcrText.T("pcr.clan.daily.plan.view.carry.carry_editor_5"), () => { if (DataContext is TaskQueueViewModel vm) vm.LabyrinthLogRows.Clear(); });
        tools.Children.Add(clear);
        var toBottom = Tool(PcrText.T("pcr.live.log.view.pcr_live_log_view_2"), () => ScrollViewerExtensions.ScrollToEndAndResumeAutoScroll(scroll!));
        toBottom.IsVisible = false;
        tools.Children.Add(toBottom);
        var export = Tool(PcrText.T("pcr.live.log.view.pcr_live_log_view_3"), () => ShowExport(false));
        export.Bind(IsEnabledProperty, new Binding(nameof(TaskQueueViewModel.CanExportPlayerLog)));
        tools.Children.Add(export);
        var feedback = Tool(PcrText.T("pcr.live.log.view.pcr_live_log_view_4"), () => ShowExport(true));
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
            return (Path: path, Box: new CheckBox { Content = review ? PcrText.T("pcr.live.log.view.pcr_live_log_view_5", label) : label, IsChecked = !review });
        }).ToArray();

    internal void ShowExport(bool feedback)
    {
        if (DataContext is not TaskQueueViewModel vm || !vm.CanExportPlayerLog) return;
        PcrPlayerRunLog? log;
        try { log = vm.PlayerLog; } catch { log = null; }
        if (log == null) { vm.AddPcrLiveLog(PcrText.T("pcr.live.log.view.show_export")); return; }
        var status = new TextBlock { TextWrapping = Avalonia.Media.TextWrapping.Wrap };
        var panel = new StackPanel { Spacing = 10, Margin = new Thickness(18) };
        panel.Children.Add(new SelectableTextBlock { Text = log.RunDetails(), TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        panel.Children.Add(new TextBlock { Text = PcrText.T("pcr.live.log.view.show_export_2"), TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        if (log.Function == "labyrinth" && log.Source == "task")
            panel.Children.Add(new TextBlock { Text = PcrText.T("pcr.live.log.view.show_export_3"),
                TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        var choices = ScreenshotChoices(log);
        if (choices.Any(choice => choice.Box.IsChecked == false))
            panel.Children.Add(new TextBlock { Text = PcrText.T("pcr.live.log.view.show_export_4"),
                TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        foreach (var choice in choices)
        {
            var line = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
            line.Children.Add(choice.Box);
            line.Children.Add(Tool(PcrText.T("pcr.live.log.view.show_export_6"), () => { try { PcrFeedbackActions.Open(choice.Path); } catch { status.Text = PcrText.T("pcr.live.log.view.show_export_5"); } }));
            panel.Children.Add(line);
        }
        if (choices.Length == 0)
            panel.Children.Add(new TextBlock { Text = log.Source == "connection"
                ? PcrText.T("pcr.live.log.view.show_export_8") : PcrText.T("pcr.live.log.view.show_export_7") });
        panel.Children.Add(new TextBlock { Text = PcrText.T("pcr.live.log.view.show_export_9") });
        var prompt = log.Source == "connection" ? PcrText.T("pcr.live.log.view.show_export_10")
            : log.Function == "labyrinth" ? PcrText.T("pcr.live.log.view.show_export_11")
            : PcrText.T("pcr.live.log.view.show_export_12");
        var notes = new TextBox { Name = "PlayerFeedbackNotes", AcceptsReturn = true, TextWrapping = Avalonia.Media.TextWrapping.Wrap,
            MinHeight = 74, MaxHeight = 120, MaxLength = PcrPlayerRunLog.FeedbackNoteLimit,
            Watermark = prompt };
        Avalonia.Automation.AutomationProperties.SetName(notes, PcrText.T("pcr.live.log.view.show_export_9"));
        panel.Children.Add(notes);
        panel.Children.Add(new TextBlock { Text = PcrText.T("pcr.live.log.view.show_export_13"),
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
                var target = await PcrFeedbackActions.PickFile(provider, new FilePickerSaveOptions { Title = PcrText.T("pcr.live.log.view.prepare"),
                    SuggestedFileName = $"Maa-PCR-{log.Function}-{log.RunId[..8]}.zip", DefaultExtension = "zip" });
                if (target == null) return false;
                var (bytes, pictureCount, revision) = await Task.Run(() => log.Export(selected, explanation));
                savedPath = await PcrFeedbackActions.SaveArchiveAsync(target, bytes);
                preparedPictures = selected;
                preparedNotes = explanation;
                preparedRevision = revision;
                var missing = pictureCount < selected.Length ? PcrText.T("pcr.live.log.view.prepare_2") : "";
                savedMessage = PcrText.T("pcr.live.log.view.prepare_3", pictureCount, missing);
                status.Text = savedMessage;
                return true;
            }
            catch (Exception ex) { status.Text = PcrText.T("pcr.live.log.view.prepare_4", ex.Message); return false; }
            finally { busy = false; }
        }
        var actions = new WrapPanel { Orientation = Orientation.Horizontal };
        var save = Tool(PcrText.T("pcr.live.log.view.show_export_14"), () => { _ = Prepare(); }); actions.Children.Add(save);
        actions.Children.Add(Tool(PcrText.T("pcr.live.log.view.show_export_15"), () => { _ = Copy(log.FeedbackText(notes.Text)); }));
        var channels = new WrapPanel();
        channels.Children.Add(Tool(PcrText.T("pcr.live.log.view.show_export_16"), () => { _ = OpenFeedback(log.GitHubLink()); }));
        channels.Children.Add(Tool(PcrText.T("pcr.live.log.view.show_export_17"), () => { _ = OpenFeedback(log.MailLink()); }));
        channels.Children.Add(new SelectableTextBlock { Text = PcrText.T("pcr.live.log.view.show_export_18", PcrPlayerRunLog.FeedbackEmail),
            VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(4,0,8,0) });
        channels.Children.Add(Tool(PcrText.T("pcr.live.log.view.show_export_19"), () => { _ = Copy(PcrPlayerRunLog.FeedbackEmail); }));
        async Task OpenFeedback(string uri)
        {
            if (!await Prepare()) return;
            try { PcrFeedbackActions.Open(uri); }
            catch { status.Text = PcrText.T("pcr.live.log.view.open_feedback"); }
        }
        actions.Children.Add(Tool(PcrText.T("pcr.live.log.view.show_export_20"), () =>
        {
            if (savedPath == null) { status.Text = PcrText.T("pcr.live.log.view.show_export_21"); return; }
            try { PcrFeedbackActions.Open(Path.GetDirectoryName(savedPath)!); } catch { status.Text = PcrText.T("pcr.live.log.view.show_export_22"); }
        }));
        async Task Copy(string text)
        {
            try
            {
                if (PcrFeedbackActions.CopyText != null) { await PcrFeedbackActions.CopyText(text); return; }
                var clipboard = TopLevel.GetTopLevel(this)?.Clipboard ?? Instances.TopLevel?.Clipboard;
                if (clipboard != null) await clipboard.SetTextAsync(text);
                else status.Text = PcrText.T("pcr.live.log.view.copy", PcrPlayerRunLog.FeedbackEmail);
            }
            catch { status.Text = PcrText.T("pcr.live.log.view.copy_2", PcrPlayerRunLog.FeedbackEmail); }
        }
        panel.Children.Add(actions); panel.Children.Add(channels); panel.Children.Add(status);
        var window = new SukiWindow { Title = feedback ? PcrText.T("pcr.live.log.view.show_export_23") : PcrText.T("pcr.live.log.view.show_export_24"), Width = 680, Height = 580,
            MinWidth = 520, MinHeight = 360, WindowStartupLocation = WindowStartupLocation.CenterOwner,
            Content = new ScrollViewer { Content = panel } };
        if ((TopLevel.GetTopLevel(this) ?? Instances.TopLevel) is Window owner) window.Show(owner); else window.Show();
        PcrFeedbackActions.WindowOpened?.Invoke(window);
    }
}
