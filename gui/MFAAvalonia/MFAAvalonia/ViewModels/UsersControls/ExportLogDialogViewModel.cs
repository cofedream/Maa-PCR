using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using MFAAvalonia.Extensions;
using MFAAvalonia.Helper;
using MFAAvalonia.Pcr;
using MFAAvalonia.ViewModels;
using SukiUI.Dialogs;
using System.Collections.Generic;
using System.Threading.Tasks;

namespace MFAAvalonia.ViewModels.UsersControls;

public sealed partial class ExportLogDialogViewModel : ViewModelBase
{
    private readonly ISukiDialog _dialog;

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(StartExportCommand))]
    private bool _includeMaaLog = true;

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(StartExportCommand))]
    private bool _includeGuiLog = true;

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(StartExportCommand))]
    private bool _includeCustomLog = true;

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(StartExportCommand))]
    private bool _includeLabyrinthLog;

    [ObservableProperty] private ExportLogTimeRangeOption _selectedLabyrinthLogTimeRange;
    [ObservableProperty] private string _storageUsage = PcrText.T("正在统计日志占用…");

    public string LogRetentionDescription => PcrText.T("界面日志按天分文件，单份达到 64 MiB 时轮换，最多保留两份。底层日志沿用 16 MiB 轮换及 7 天过期规则，其诊断截图也保留 7 天。业务账本、检查点和独立运行记录保留。");
    public string LabyrinthLogDescription => PcrText.T("运行记录、账本和检查点完整附带；勾选“失败现场截图”时附带完整失败画面。下方时间范围仅筛选原生日志。图片和记录可能含玩家 ID、设备标识及游戏信息，请按需分享。");

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(StartExportCommand))]
    private bool _includeOnErrorImages = true;

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(StartExportCommand))]
    private bool _includeVisionImages;

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(StartExportCommand))]
    private bool _includeOtherImages = true;

    [ObservableProperty] private ExportLogTimeRangeOption _selectedOnErrorImageTimeRange;
    [ObservableProperty] private ExportLogTimeRangeOption _selectedVisionImageTimeRange;
    [ObservableProperty] private ExportLogTimeRangeOption _selectedOtherImageTimeRange;
    [ObservableProperty] private bool _isExporting;

    public IReadOnlyList<ExportLogTimeRangeOption> ImageTimeRangeOptions { get; }
    public bool IsLabyrinthProfile { get; }

    public string MaaLogLabel => "maa.log";
    public string GuiLogLabel => "gui.log";
    public string CustomLogLabel => "custom.log";
    public string OnErrorFolderLabel => IsLabyrinthProfile ? PcrText.T("失败现场截图") : "on_error";
    public string VisionFolderLabel => "vision";
    public string StartExportLabel => IsExporting
        ? LangKeys.ExportLogInProgress.ToLocalization()
        : LangKeys.ExportLogDialogStart.ToLocalization();

    public bool CanStartExport =>
        !IsExporting && (IncludeMaaLog || IncludeGuiLog || IncludeCustomLog || (IsLabyrinthProfile && IncludeLabyrinthLog) || IncludeOnErrorImages || IncludeVisionImages || IncludeOtherImages);

    public ExportLogDialogViewModel(ISukiDialog dialog, bool isLabyrinthProfile)
    {
        _dialog = dialog;
        IsLabyrinthProfile = isLabyrinthProfile;
        _includeLabyrinthLog = isLabyrinthProfile;

        ImageTimeRangeOptions =
        [
            new ExportLogTimeRangeOption(ExportLogTimeRange.All, LangKeys.AllFilter.ToLocalization()),
            new ExportLogTimeRangeOption(ExportLogTimeRange.Last24Hours, LangKeys.ExportLogTimeRangeLast24Hours.ToLocalization()),
            new ExportLogTimeRangeOption(ExportLogTimeRange.Last3Days, LangKeys.ExportLogTimeRangeLast3Days.ToLocalization()),
            new ExportLogTimeRangeOption(ExportLogTimeRange.Last7Days, LangKeys.ExportLogTimeRangeLast7Days.ToLocalization())
        ];

        _selectedOnErrorImageTimeRange = ImageTimeRangeOptions[0];
        _selectedVisionImageTimeRange = ImageTimeRangeOptions[0];
        _selectedOtherImageTimeRange = ImageTimeRangeOptions[0];
        _selectedLabyrinthLogTimeRange = ImageTimeRangeOptions[0];
        _ = RefreshStorageUsage();
    }

    private async Task RefreshStorageUsage()
    {
        try
        {
            var usage = await Task.Run(() => PcrLogFiles.Usage(AppPaths.DataRoot,
                PcrRuntimePaths.ResolveDataRepository(AppPaths.InstallRoot)));
            var ordinary = (usage.Ordinary / 1048576d).ToString("F1");
            var labyrinth = (usage.Labyrinth / 1048576d).ToString("F1");
            StorageUsage = PcrText.T("普通日志和诊断截图：{0} MiB", ordinary)
                + (IsLabyrinthProfile ? PcrText.T("；黎明界独立记录：{0} MiB", labyrinth) : "")
                + PcrText.T("（压缩前）。");
        }
        catch { StorageUsage = PcrText.T("日志占用统计未完成，部分文件无法访问。"); }
    }

    partial void OnIsExportingChanged(bool value) => OnPropertyChanged(nameof(StartExportLabel));

    [RelayCommand(CanExecute = nameof(CanStartExport))]
    private async Task StartExport()
    {
        if (IsExporting)
            return;

        IsExporting = true;
        StartExportCommand.NotifyCanExecuteChanged();

        try
        {
            var result = await FileLogExporter.CompressRecentLogs(Instances.StorageProvider, BuildOptions());
            if (result == ExportLogResult.Success)
            {
                _dialog.Dismiss();
            }
        }
        finally
        {
            IsExporting = false;
            StartExportCommand.NotifyCanExecuteChanged();
        }
    }

    [RelayCommand]
    private void Close()
    {
        if (!IsExporting)
            _dialog.Dismiss();
    }

    private ExportLogPackageOptions BuildOptions()
    {
        return new ExportLogPackageOptions
        {
            IncludeMaaLog = IncludeMaaLog,
            IncludeGuiLog = IncludeGuiLog,
            IncludeCustomLog = IncludeCustomLog,
            IncludeLabyrinthLog = IsLabyrinthProfile && IncludeLabyrinthLog,
            LabyrinthLogTimeRange = SelectedLabyrinthLogTimeRange.Value,
            IncludeOnErrorImages = IncludeOnErrorImages,
            IncludeVisionImages = IncludeVisionImages,
            IncludeOtherImages = IncludeOtherImages,
            OnErrorImageTimeRange = SelectedOnErrorImageTimeRange.Value,
            VisionImageTimeRange = SelectedVisionImageTimeRange.Value,
            OtherImageTimeRange = SelectedOtherImageTimeRange.Value
        };
    }
}

public sealed class ExportLogTimeRangeOption(ExportLogTimeRange value, string displayName)
{
    public ExportLogTimeRange Value { get; } = value;
    public string DisplayName { get; } = displayName;
}
