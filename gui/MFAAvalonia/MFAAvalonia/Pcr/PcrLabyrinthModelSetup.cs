using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using MFAAvalonia.ViewModels.Pages;

namespace MFAAvalonia.Pcr;

// The installation belongs to this copy of Maa-PCR, never to an account.
// Its progress must not enter PcrLabyrinthSettings's automatic save handler.
public sealed partial class PcrLabyrinthModelSetup : ObservableObject
{
    internal const string Release = "r3_v3_a128_b128_dist4_s45";
    internal const string Revision = "2fd05e149e3619721eaf29cc2920f5f55e08cb13";
    private const string Script = "scripts/prepare_labyrinth_model.py";
    private static string InvalidResult => PcrText.T("未能确认模型更新结果，请重新检查。");
    private readonly Func<bool> canStart;
    internal enum ModelLocation { Missing, Private, Bundled, UpdateRecord }
    private readonly Func<ModelLocation> locate;
    private readonly Func<CancellationToken, Task<string>> run;
    private ModelLocation location;
    private sealed class Operation
    {
        internal readonly CancellationTokenSource Cancel = new();
        internal readonly TaskCompletionSource Finished = new(TaskCreationOptions.RunContinuationsAsynchronously);
    }

    private static volatile Operation? current;
    internal static bool IsActive => current != null;

    [ObservableProperty, NotifyPropertyChangedFor(nameof(ActionText))]
    private bool busy;
    [ObservableProperty] private string status = "";
    [ObservableProperty] private string calculatorStatus = PcrText.T("尚未检查精算组件，未就绪时使用 R3。");
    [ObservableProperty, NotifyPropertyChangedFor(nameof(ActionText))]
    private bool calculatorBusy;
    public string ActionText => Busy && !CalculatorBusy ? PcrText.T("正在检查更新…") : PcrText.T("检查模型更新");
    public string SourceText => location switch
    {
        ModelLocation.Bundled => PcrText.T("内置模型 R3 · Flysky701/LimingjieNN"),
        ModelLocation.Private => PcrText.T("本地模型 R3 · Flysky701/LimingjieNN"),
        _ => PcrText.T("模型来源 · Flysky701/LimingjieNN")
    };

    internal PcrLabyrinthModelSetup(TaskQueueViewModel owner)
        : this(() => owner.IsLabyrinthProfile && owner.CanEditPcrTarget
                && owner.LabyrinthSettings.UseBattleModel && !PcrFormalPreflight.SettingsOnly,
            () => Locate(Repository()), RunAsync)
    {
        if (File.Exists(Path.Combine(Repository(), ".runtime", "labyrinth-calculator", "2.11.0", "PCRCalculatorServer.exe")))
            CalculatorStatus = PcrText.T("已找到本机程序，可用借用角色试算，核对国服资料和素材。");
    }

    internal PcrLabyrinthModelSetup(Func<bool> canStart, Func<ModelLocation> locate, Func<CancellationToken, Task<string>> run)
    {
        this.canStart = canStart;
        this.locate = locate;
        this.run = run;
        location = locate();
        Status = location switch
        {
            ModelLocation.Missing => PcrText.T("未找到模型。点击后将联网下载并校验。"),
            ModelLocation.UpdateRecord => PcrText.T("已有模型更新记录。点击后联网检查并自动应用兼容版本。"),
            _ => PcrText.T("本机选队无需检查更新。点击后联网检查并自动应用兼容版本。")
        };
    }

    private static string Repository() => string.IsNullOrEmpty(PcrAlphaOwner.Repository)
        ? PcrRuntimePaths.ResolveDataRepository(AppContext.BaseDirectory) : PcrAlphaOwner.Repository;

    internal static ModelLocation Locate(string root)
    {
        // Only the updater can verify which version a protected update record selects.
        if (Present(Path.Combine(root, "models", "limingjie", "updates", "active.bin"))) return ModelLocation.UpdateRecord;
        if (Present(Path.Combine(root, "assets", "labyrinth", "model", Release))) return ModelLocation.Bundled;
        return Present(Path.Combine(root, "models", "limingjie", Release)) ? ModelLocation.Private : ModelLocation.Missing;
    }

    private static bool Present(string path)
    {
        // An access error is not evidence that a bundle is missing.
        try { _ = File.GetAttributes(path); return true; }
        catch (FileNotFoundException) { return false; }
        catch (DirectoryNotFoundException) { return false; }
        catch (Exception) { return true; }
    }

    internal static Task StopForExitAsync()
    {
        lock (PcrProfileRunGate.StartGate)
        {
            if (current is not { } pending) return Task.CompletedTask;
            pending.Cancel.Cancel();
            return pending.Finished.Task;
        }
    }

    [RelayCommand]
    internal Task PrepareAsync() => RunSetupAsync(
        PcrText.T("正在从 GitHub 检查更新。新模型通过推理和角色资料校验后才会启用。"), run, false);

    internal async Task RunSetupAsync(string progress, Func<CancellationToken, Task<string>> execute, bool calculator, int? timeoutSeconds = null)
    {
        void Report(string text)
        {
            if (calculator) CalculatorStatus = text;
            else Status = text;
        }
        Operation operation;
        lock (PcrProfileRunGate.StartGate)
        {
            if (Busy) return;
            if (PcrProfileRunGate.Busy || !canStart() || !PcrSoftwareUpdateService.TryReserveModelSetup())
            {
                Report(PcrText.T("请等任务、连接或程序更新结束后再试。"));
                return;
            }
            current = operation = new Operation();
        }
        try
        {
            CalculatorBusy = calculator;
            Busy = true;
            PcrProfileRunGate.Notify();
            Report(progress);
            operation.Cancel.CancelAfter(TimeSpan.FromSeconds(timeoutSeconds ?? (calculator ? 640 : 270)));
            Report(await Task.Run(() => execute(operation.Cancel.Token)));
        }
        catch (OperationCanceledException)
        {
            Report(PcrProfileRunGate.ShutdownPending ? PcrText.T("已取消组件操作。") : PcrText.T("操作超时或已取消，可稍后重试。"));
        }
        catch (Exception) { Report(PcrText.T("组件操作未完成，请检查程序文件和目录权限后重试。")); }
        finally
        {
            lock (PcrProfileRunGate.StartGate)
            {
                current = null;
                PcrSoftwareUpdateService.ReleaseModelSetup();
                operation.Cancel.Dispose();
                operation.Finished.TrySetResult();
            }
            location = locate();
            OnPropertyChanged(nameof(SourceText));
            Busy = false;
            CalculatorBusy = false;
            PcrProfileRunGate.Notify();
        }
    }

    private static async Task<string> RunAsync(CancellationToken cancellation)
    {
        var root = Repository();
        try { PcrRuntimePaths.RequireUpdateComplete(AppContext.BaseDirectory, root); }
        catch (InvalidOperationException) { return PcrText.T("程序更新尚未完成，请先恢复更新。"); }
        if (!File.Exists(Path.Combine(root, Script))) return PcrText.T("缺少模型更新脚本，请重新解压完整程序包。");
        return await ExecuteAsync(root, PcrRuntimePaths.ResolvePython(root), cancellation);
    }

    internal static Task<string> ExecuteAsync(string root, string python, CancellationToken cancellation) =>
        ExecuteChildAsync(root, python, [Path.Combine(root, Script), "--update", "--check-database"],
            (code, output, failure) => Describe(code, output, failure, Locate(root)), InvalidResult, cancellation);

    private static async Task<string> ExecuteChildAsync(string root, string python, string[] arguments,
        Func<uint?, string?, string?, string> describe, string invalid, CancellationToken cancellation,
        IProgress<string>? assets = null)
    {
        cancellation.ThrowIfCancellationRequested();
        var child = new PcrWindowsChild();
        try
        {
            var environment = new Dictionary<string, string?>(StringComparer.OrdinalIgnoreCase);
            foreach (string name in Environment.GetEnvironmentVariables().Keys)
            {
                // Use the same database as character setup and the next labyrinth run.
                if (name.Equals("PCR_DATA_DIR", StringComparison.OrdinalIgnoreCase)) continue;
                if (name.StartsWith("PCR_", StringComparison.OrdinalIgnoreCase) || name.StartsWith("MAA_", StringComparison.OrdinalIgnoreCase))
                    environment[name] = null;
            }
            child.StartWithEnvironment(python, root, environment, ["-I", "-X", "utf8", "-B", "-u", .. arguments]);
            child.CloseInput();
            string? output = null, failure = null;
            var lines = 0;
            await foreach (var line in child.Lines.Reader.ReadAllAsync(cancellation))
            {
                if (++lines > 32 || line.Text.Length > 4096) return invalid;
                if (line.Error && assets != null && line.Text.StartsWith("assets ", StringComparison.Ordinal))
                {
                    var parts = line.Text[7..].Split('/');
                    if (parts.Length == 2 && int.TryParse(parts[0], out var done) && int.TryParse(parts[1], out var total)
                        && done > 0 && total >= done && total < 1000)
                        assets.Report(PcrText.T("正在准备难度 5 素材，已试算 {0}/{1} 组。", done, total));
                    continue;
                }
                if (line.Error) { failure = line.Text; continue; }
                if (output != null) return invalid;
                output = line.Text;
            }
            await Task.WhenAll(child.StdoutCompletion, child.StderrCompletion).WaitAsync(cancellation);
            while (!child.Exited) await Task.Delay(25, cancellation);
            return describe(child.ExitCode, output, failure);
        }
        finally { child.Dispose(); }
    }

    internal static string Describe(uint? exitCode, string? output, string? error, ModelLocation location)
    {
        var text = exitCode == 0 ? output : error;
        if (text == null || text.Length > 4096) return InvalidResult;
        try
        {
            using var json = JsonDocument.Parse(text, new JsonDocumentOptions { MaxDepth = 4 });
            var row = json.RootElement;
            if (row.ValueKind != JsonValueKind.Object || !row.EnumerateObject().Select(p => p.Name).All(new HashSet<string>().Add))
                return InvalidResult;
            string? Field(string key) => row.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.String
                ? value.GetString() : null;
            int Count(string key) => row.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.Number
                && value.TryGetInt32(out var n) ? n : -1;
            var status = Field("status");
            if (exitCode != 0) return status == "failed" ? Explain(Field("reason")) : InvalidResult;
            var release = Field("release");
            var revision = Field("revision");
            if (release is not { Length: <= 64 } || revision is not { Length: 40 }
                || !revision.All(char.IsAsciiHexDigitLower)) return InvalidResult;
            var matchesLocation = location switch
            {
                ModelLocation.Bundled => Field("model_source") == "bundled" && Count("files") == 5
                    && status is "current" or "restored",
                ModelLocation.Private => Field("model_source") == "private" && Count("files") is 5 or 6
                    && status is "current" or "installed" or "restored",
                ModelLocation.UpdateRecord => Field("model_source") == "updated" && Count("files") == 5
                    && status is "current" or "updated" or "restored",
                _ => false
            };
            var validVersion = location == ModelLocation.UpdateRecord
                ? Regex.IsMatch(release, @"\Ar(?:[3-9]|[1-9][0-9]{1,3})_v3_[a-z0-9_]+\z")
                : release == Release && revision == Revision;
            if (!matchesLocation || !validVersion || Count("golden_cases") != 7
                || !row.TryGetProperty("database_verified", out var verified) || verified.ValueKind != JsonValueKind.True
                || Field("db_version") is not { Length: 12 } version || !version.All(char.IsAsciiDigit)
                || Count("units") is < 1 or > 10000 || Count("static_only_units") < 0
                || Count("static_only_units") > Count("units")) return InvalidResult;
            var outcome = status switch
            {
                "updated" => PcrText.T("已更新，下次任务生效"),
                "restored" => PcrText.T("已自动回退到可用版本"),
                "installed" => PcrText.T("已恢复安装"),
                _ => PcrText.T("没有可用更新")
            };
            return PcrText.T("{0}。当前模型 {1}（{2}），已匹配 {3} 名角色。", outcome, release.Split('_')[0].ToUpperInvariant(), revision[..8], Count("units"));
        }
        catch (JsonException) { return InvalidResult; }
    }

    private static string Explain(string? reason) => reason?.Split(':')[0] switch
    {
        "bundled_model_invalid" => PcrText.T("内置战斗模型不完整或无法读取，请重新完整解压 Maa-PCR 程序包。"),
        "local_database_unavailable" => PcrText.T("未找到可用的角色数据库，请先完成角色资料初始化再试。"),
        "model_not_installed" => PcrText.T("未找到模型，请重新检查更新。"),
        "model_update_incompatible" => PcrText.T("新模型与当前程序或角色资料不兼容，未启用。请更新程序和角色资料后再试。"),
        "model_update_index_invalid" => PcrText.T("无法读取更新记录。请使用原 Windows 用户，或将完整程序包解压到新目录。"),
        "model_update_conflict" => PcrText.T("模型正在更新或文件已变化，请稍后重新检查。"),
        "model_update_failed" => PcrText.T("新模型未能通过检查或完成安装，请重新检查更新。"),
        "model_update_rollback" => PcrText.T("未能确认模型已回退，请重新检查更新或完整解压程序包。"),
        "model_update_catalog_invalid" => PcrText.T("无法核实上游模型版本，未启用新模型。请稍后再试。"),
        "PermissionError" or "model_file_unreadable" => PcrText.T("当前 Windows 用户无法读写模型文件，请检查目录权限后重试。"),
        "model_digest_mismatch" => PcrText.T("模型文件校验不通过。请检查文件来源和完整性，已有文件不会被覆盖。"),
        "model_runtime_check_failed" => PcrText.T("模型推理或角色资料校验未通过，请更新角色资料后再试。"),
        "model_update_unavailable" or "URLError" or "HTTPError" or "TimeoutError" or "unexpected_download_response" or "model_download_redirect_refused"
            => PcrText.T("无法从 GitHub 检查或下载模型，请检查网络后重试。"),
        _ => PcrText.T("模型操作未完成，请检查网络、目录权限和角色资料后重试。")
    };
}
