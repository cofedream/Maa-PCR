using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Platform.Storage;
using Avalonia.Threading;

namespace MFAAvalonia.Pcr;

// 打轴器分享码与只读轴卡的导出/导入。两者都是页面内弹窗（遮罩＋居中卡片），
// 不另开系统窗口：导出可选“复制分享码 / 保存轴卡（.md）”，导入粘贴分享码后选择
// 覆盖当前配置或新建配置。导入只提供“角色 + 轴”：页面级开始/结束设置、运行日志
// 与核对摘要都不参与往返；导入后一律是草稿，必须重新核对保存才能开始。
public sealed partial class PcrAxisView
{
    private Button importButton = null!;
    private Button exportButton = null!;
    private bool exchangeDialogOpen;

    // ---- 导出弹窗 -------------------------------------------------------------

    private void OpenExportDialog()
    {
        if (exchangeDialogOpen) return;
        if (catalog == null) { status.Text = "角色目录不可用，不能导出轴。"; return; }
        PcrAxisPackage file;
        try { file = CaptureExportFile(); }
        catch (Exception ex) { status.Text = "不能导出：" + ex.Message; return; }
        ShowExchangeDialog(CreateExportDialogContent(file));
    }

    // 导出当前编辑内容（含未保存修改）：分享码可以再导入，轴卡仅供查看。
    internal PcrAxisPackage CaptureExportFile()
    {
        if (catalog == null) throw new InvalidOperationException("角色目录不可用，不能导出轴。");
        var value = Capture();
        if (value.Units.Count != 5) throw new InvalidOperationException("请先选满五人再导出。");
        return PcrAxisFile.Create(value, library?.ActiveName, DateTimeOffset.Now);
    }

    internal StackPanel CreateExportDialogContent(PcrAxisPackage file)
    {
        var panel = new StackPanel { Spacing = 10, MaxWidth = 600 };
        panel.Children.Add(Heading("导出打轴器轴"));
        panel.Children.Add(Note("导出当前编辑内容（含未保存修改）。分享码可以发给别人导入；轴卡（.md）仅供查看，不参与导入。"));
        panel.Children.Add(Note("配置：" + file.Name + " · 轴 "
            + (file.Document.Axis?.Count ?? 0).ToString(CultureInfo.InvariantCulture) + " 步"));
        var dialogStatus = Note("");
        var actions = new WrapPanel { Orientation = Orientation.Horizontal };
        actions.Children.Add(Button("复制分享码", () => CopyShareCode(file, dialogStatus)));
        actions.Children.Add(Button("保存轴卡（.md）", () => { _ = SaveAxisCardAsync(file, dialogStatus); }));
        actions.Children.Add(Button("取消", CloseExchangeDialogs));
        panel.Children.Add(actions);
        panel.Children.Add(dialogStatus);
        return panel;
    }

    private async void CopyShareCode(PcrAxisPackage file, TextBlock dialogStatus)
    {
        try
        {
            var code = PcrAxisFile.ToCode(file);
            var clipboard = TopLevel.GetTopLevel(this)?.Clipboard
                ?? throw new InvalidOperationException("剪贴板不可用。");
            await clipboard.SetTextAsync(code);
            dialogStatus.Text = "分享码已复制（" + code.Length.ToString(CultureInfo.InvariantCulture)
                + " 字符）；对方在打轴器页点“导入”粘贴即可。";
        }
        catch (Exception ex) { dialogStatus.Text = "分享码未复制：" + ex.Message; }
    }

    private async Task SaveAxisCardAsync(PcrAxisPackage file, TextBlock dialogStatus)
    {
        try
        {
            if (catalog == null) throw new InvalidOperationException("角色目录不可用，不能导出轴卡。");
            var card = PcrAxisCard.Markdown(file.Document, catalog, file.Name,
                HasConfirmedPlan && !dirty, DateTimeOffset.Now);
            var path = await PickSaveAsync("导出轴卡（请选择新文件名）",
                SuggestedFileName("轴卡", file.Name, "md"), "md", "打轴器轴卡 Markdown");
            if (path == null) return;
            PcrAxisFile.WriteNew(path, card);
            dialogStatus.Text = "轴卡已保存：" + path + "（仅供查看）。";
            status.Text = "轴卡已导出：" + path + "。轴卡仅供查看，导入请使用分享码。";
        }
        catch (IOException)
        { dialogStatus.Text = "轴卡未保存：请使用新的文件名，并确认目录可写；已有文件没有覆盖。"; }
        catch (Exception ex) { dialogStatus.Text = "轴卡未保存：" + ex.Message; }
    }

    // ---- 导入弹窗 -------------------------------------------------------------

    private void OpenImportDialog()
    {
        if (exchangeDialogOpen) return;
        if (catalog == null) { status.Text = "角色目录不可用，不能导入轴。"; return; }
        if (library == null) { status.Text = "配置列表尚未载入，不能导入轴。"; return; }
        ShowExchangeDialog(CreateImportDialogContent());
    }

    internal StackPanel CreateImportDialogContent()
    {
        var panel = new StackPanel { Spacing = 10, MaxWidth = 620 };
        panel.Children.Add(Heading("导入打轴器轴"));
        panel.Children.Add(Note("把队友发来的分享码粘贴到下面。导入只包含角色和轴；导入后是草稿，需要重新核对保存，不改变开始/结束设置。覆盖当前配置会替换它的角色和轴，当前未保存的修改会丢失。"));
        var codeBox = new TextBox
        {
            AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, MinHeight = 96, MaxHeight = 160,
            Watermark = "MaaPCR-AXIS-1.…"
        };
        AutomationProperties.SetName(codeBox, "打轴器分享码");
        codeBox.AttachedToVisualTree += (_, _) => codeBox.Focus();
        panel.Children.Add(codeBox);
        var dialogStatus = Note("");
        var actions = new WrapPanel { Orientation = Orientation.Horizontal };
        var overwrite = Button("覆盖当前配置", () =>
        {
            var error = TryImportShareCode(codeBox.Text, overwrite: true);
            if (error == null) CloseExchangeDialogs();
            else dialogStatus.Text = "导入失败：" + error;
        });
        var create = Button("新建配置", () =>
        {
            var error = TryImportShareCode(codeBox.Text, overwrite: false);
            if (error == null) CloseExchangeDialogs();
            else dialogStatus.Text = "导入失败：" + error;
        });
        overwrite.IsEnabled = library?.ActiveId != null;
        create.IsEnabled = library != null && library.Configs.Count < PcrAxisLibrarySession.MaxConfigs;
        actions.Children.Add(overwrite);
        actions.Children.Add(create);
        actions.Children.Add(Button("取消", CloseExchangeDialogs));
        panel.Children.Add(actions);
        panel.Children.Add(dialogStatus);
        return panel;
    }

    // Applies a pasted share code immediately: overwrite the active config or create a
    // new one. Returns null on success, otherwise the player-facing reason. Imported
    // axes are always drafts, so Start still requires 核对保存.
    internal string? TryImportShareCode(string? code, bool overwrite)
    {
        if (catalog == null || library == null) return "角色目录或配置列表不可用，不能导入轴。";
        PcrAxisPackage file;
        try { file = PcrAxisFile.ParseCode(code ?? "", catalog); }
        catch (Exception ex) { return ex.Message; }
        try
        {
            if (overwrite) OverwriteWithImport(file);
            else CreateFromImport(file);
            return null;
        }
        catch (Exception ex) { return ex.Message; }
    }

    private void CreateFromImport(PcrAxisPackage file)
    {
        if (library!.Configs.Count >= PcrAxisLibrarySession.MaxConfigs)
            throw new InvalidOperationException("打轴器最多只能保存 "
                + PcrAxisLibrarySession.MaxConfigs.ToString(CultureInfo.InvariantCulture) + " 个配置。");
        if (!SaveDraftBeforeSwitch())
            throw new InvalidOperationException("当前配置的修改暂存失败，未导入。");
        var (config, stamp) = library.Create(UniqueImportName(file.Name), file.Document, catalog!);
        ApplyImported(file.Document, stamp,
            "已导入为新配置“" + config.Name + "”，尚未核对；请确认五人和轴后点“核对并保存轴”。");
    }

    private void OverwriteWithImport(PcrAxisPackage file)
    {
        if (library?.ActiveId == null) throw new InvalidOperationException("当前没有可覆盖的配置。");
        var (_, stamp) = library.ReadActive();
        var newStamp = library.SaveActive(file.Document, stamp, false, catalog!);
        ApplyImported(file.Document, newStamp,
            "已覆盖当前配置“" + (library.ActiveName ?? "")
            + "”，尚未核对；请确认五人和轴后点“核对并保存轴”。");
    }

    private void ApplyImported(PcrAxisDocument document, string stamp, string message)
    {
        Display(document);
        loadedHash = stamp;
        loaded = true;
        dirty = false;
        UpdateEditorEnablement();
        RefreshConfigBar();
        status.Text = message;
    }

    // A new config name stays close to the shared name, but must fit the library rules
    // (1–40 chars, unique) so a shared axis never blocks on a duplicate name.
    private string UniqueImportName(string? raw)
    {
        var fallback = library!.DefaultNewName();
        var cleaned = new string((raw ?? "").Where(character => !char.IsControl(character)).ToArray()).Trim();
        if (cleaned.Length > PcrAxisLibrarySession.MaxNameLength)
            cleaned = cleaned[..PcrAxisLibrarySession.MaxNameLength].TrimEnd();
        if (cleaned.Length == 0) return fallback;
        var existing = library.Configs.Select(config => config.Name)
            .ToHashSet(StringComparer.OrdinalIgnoreCase);
        if (!existing.Contains(cleaned)) return cleaned;
        for (var number = 2; number <= PcrAxisLibrarySession.MaxConfigs; number++)
        {
            var suffix = "（" + number.ToString(CultureInfo.InvariantCulture) + "）";
            var allowed = PcrAxisLibrarySession.MaxNameLength - suffix.Length;
            var candidate = (cleaned.Length <= allowed ? cleaned : cleaned[..allowed].TrimEnd()) + suffix;
            if (!existing.Contains(candidate)) return candidate;
        }
        return fallback;
    }

    // ---- 共用 -----------------------------------------------------------------

    private void ShowExchangeDialog(Control content)
    {
        exchangeDialogOpen = true;
        dialogCard.Child = content;
        dialogOverlay.IsVisible = true;
    }

    // Switching/creating/deleting a config (or reloading) closes the in-page dialog:
    // a pending import must never land on a config the dialog no longer names.
    private void CloseExchangeDialogs()
    {
        exchangeDialogOpen = false;
        dialogOverlay.IsVisible = false;
        dialogCard.Child = null;
    }

    private async Task<string?> PickSaveAsync(string title, string suggested, string extension, string label)
    {
        var storage = TopLevel.GetTopLevel(this)?.StorageProvider
            ?? throw new InvalidOperationException("本机文件选择器不可用。");
        var file = await storage.SaveFilePickerAsync(new FilePickerSaveOptions
        {
            Title = title, SuggestedFileName = suggested, DefaultExtension = extension,
            FileTypeChoices = new[] { new FilePickerFileType(label) { Patterns = new[] { "*." + extension } } }
        });
        if (file == null) return null;
        var path = file.TryGetLocalPath() ?? throw new InvalidDataException("请选择本机文件。");
        if (!Path.IsPathFullyQualified(path) || path.StartsWith(@"\\") || path.StartsWith("//"))
            throw new InvalidDataException("请选择本机文件。");
        return path;
    }

    private static string SuggestedFileName(string prefix, string name, string extension)
        => prefix + "-" + SafeFileName(name) + "-"
            + DateTime.Now.ToString("yyyyMMdd-HHmm", CultureInfo.InvariantCulture) + "." + extension;

    private static string SafeFileName(string name)
    {
        var invalid = Path.GetInvalidFileNameChars();
        var cleaned = new string(name.Select(character =>
            invalid.Contains(character) || char.IsControl(character) ? '_' : character).ToArray()).Trim();
        if (cleaned.Length == 0) return "打轴器配置";
        return cleaned.Length > 40 ? cleaned[..40] : cleaned;
    }
}
