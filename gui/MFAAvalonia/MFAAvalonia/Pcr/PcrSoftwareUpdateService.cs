using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using MFAAvalonia.Configuration;
using MFAAvalonia.Helper;
using MFAAvalonia.ViewModels.UsersControls.Settings;
using Newtonsoft.Json.Linq;
using SukiUI.Controls;
using SukiUI.MessageBox;

namespace MFAAvalonia.Pcr;

/// <summary>The GUI delegates every program update to the manifest-aware PCR installer.</summary>
public static class PcrSoftwareUpdateService
{
    public const string CheckSetting = "PcrCheckStableUpdates";
    private static int operation;
    // Share one reservation with software checks, downloads and local update installation.
    internal static bool TryReserveModelSetup() => Interlocked.CompareExchange(ref operation, 2, 0) == 0;
    internal static void ReleaseModelSetup() => Interlocked.CompareExchange(ref operation, 0, 2);
    private static CancellationTokenSource? downloadCancellation;
    private static readonly CancellationTokenSource shutdown = new();
    private static string Player => Path.GetFullPath(AppContext.BaseDirectory);
    private static string Repository => PcrRuntimePaths.ResolveRepository(Player);
    private static VersionUpdateSettingsUserControlModel ViewModel => Instances.VersionUpdateSettingsUserControlModel;

    // Old manifests keep their original integer. From v0.3.0 it must encode the tag.
    private static bool ValidIdentity(JToken? number, JToken? version, bool allowLegacyWithoutName = false)
    {
        if (number?.Type != JTokenType.Integer || !int.TryParse(number.ToString(), out var value) || value < 1)
            return false;
        if (version == null) return allowLegacyWithoutName && value <= 112;
        if (version.Type != JTokenType.String || string.IsNullOrWhiteSpace((string?)version)) return false;
        var tag = (string)version!;
        if (value <= 112)
            return !tag.StartsWith('v') || Regex.IsMatch(tag, @"\Av0\.[0-2]\.(?:0|[1-9][0-9]{0,2})(?:[-+][A-Za-z0-9._+-]+)?\z");
        var parts = Regex.Match(tag, @"\Av(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})\z");
        return value >= 3000 && parts.Success && value ==
            (int.Parse(parts.Groups[1].Value) * 1000 + int.Parse(parts.Groups[2].Value)) * 1000
            + int.Parse(parts.Groups[3].Value);
    }

    // Only the explicitly marked R4000 trials can return to a lower stable release.
    private static int ShopTrialNumber(JToken? revision, JToken? version, JToken? channel)
    {
        if (revision?.Type != JTokenType.Integer || version?.Type != JTokenType.String
            || channel?.Type != JTokenType.String || (string?)channel != "labyrinth-shop-v1") return 0;
        return ((long)revision, (string?)version) switch
        {
            (4901, "v0.4.901") => 1,
            (4902, "v0.4.902") => 2,
            (4903, "v0.4.903") => 3,
            _ => 0
        };
    }

    private static bool IsShopTrialResponse(JObject result) =>
        ShopTrialNumber(result["current_revision"], result["current_version"], result["preview_channel"]) != 0;

    // Both endpoints validate the current and target identities before comparing.
    private static bool AllowedTarget(JObject result, JToken? kind)
    {
        var revision = (long)result["revision"]!;
        return revision > (long)result["current_revision"]!
            || (revision is >= 4001 and <= 4900 && IsShopTrialResponse(result)
                && kind?.Type == JTokenType.String && (string?)kind == "full");
    }

    public static string InstalledVersion(string directory)
    {
        try
        {
            var manifest = JObject.Parse(File.ReadAllText(Path.Combine(directory, "package-manifest.json")),
                new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
            var update = manifest["update"];
            if (!ValidIdentity(update?["revision"], update?["version"]))
                return PcrText.T("Maa-PCR（版本清单无效）");
            var version = (string)update!["version"]!;
            var trial = ShopTrialNumber(update["revision"], update["version"], manifest["preview_channel"]);
            if (trial != 0
                && (string?)manifest["status"] == "release_staging"
                && manifest["distribution_ready"]?.Type == JTokenType.Boolean
                && !(bool)manifest["distribution_ready"]!) return PcrText.T("{0} 群测{1}", version, trial);
            return (string?)manifest["status"] == "local_ui_preview" ? version + "-ui-preview" : version;
        }
        catch { return PcrText.T("Maa-PCR（开发模式）"); }
    }

    public static void CheckOnStartup()
    {
        RefreshRecoveryState();
        if (ViewModel.PcrRecoveryRequired || InstalledVersion(Player).EndsWith("-ui-preview", StringComparison.Ordinal)) return;
        if (ConfigurationManager.Current.GetValue(CheckSetting, true)) _ = CheckAsync(false);
    }

    public static void RefreshRecoveryState()
    {
        var marker = Path.Combine(Player, ".runtime", "player-maintenance", "update-in-progress.json");
        ViewModel.PcrRecoveryRequired = File.Exists(marker) || Directory.Exists(marker);
        if (ViewModel.PcrRecoveryRequired)
            ViewModel.PcrUpdateStatus = PcrText.T("上次更新尚未完成，请恢复程序后再开始任务。");
        ViewModel.RefreshPcrUpdateAvailability();
    }

    public static async Task CheckAsync(bool manual = true)
    {
        if (Interlocked.CompareExchange(ref operation, 1, 0) != 0) return;
        try
        {
            ViewModel.PcrUpdateChecking = true;
            ViewModel.PcrUpdateStatus = PcrText.T("正在检查稳定版…");
            var result = await RunAsync("check", CancellationToken.None);
            var status = (string?)result["status"];
            if (status == "recovery_required")
            {
                RefreshRecoveryState();
                return;
            }
            RequireCheckResponse(result);
            ViewModel.PcrUpdateAvailable = status == "update_available";
            ViewModel.PcrLatestVersion = ViewModel.PcrUpdateAvailable
                ? (string)result["version"]! : "";
            ViewModel.PcrUpdateStatus = ViewModel.PcrUpdateAvailable
                ? PcrText.T("发现稳定版 {0}", ViewModel.PcrLatestVersion)
                : IsShopTrialResponse(result) ? PcrText.T("当前为群测版，暂未发现可更新的正式版。") : PcrText.T("已是最新稳定版。");
            Instances.RootViewModel.WindowUpdateInfo = ViewModel.PcrUpdateAvailable ? ViewModel.PcrUpdateStatus : "";
            Instances.RootViewModel.TempResourceUpdateAction = ViewModel.PcrUpdateAvailable
                ? () => _ = InstallOnlineAsync() : null;
            if (manual || ViewModel.PcrUpdateAvailable)
                ToastHelper.Info(PcrText.T("Maa-PCR 更新"), ViewModel.PcrUpdateStatus);
        }
        catch (Exception ex)
        {
            ViewModel.PcrUpdateStatus = PcrText.T("暂时无法检查更新，当前版本可继续使用。[{0}]", ex.Message);
            if (manual && !shutdown.IsCancellationRequested) ToastHelper.Warn(PcrText.T("Maa-PCR 更新"), ViewModel.PcrUpdateStatus);
        }
        finally
        {
            ViewModel.PcrUpdateChecking = false;
            Interlocked.Exchange(ref operation, 0);
            ViewModel.RefreshPcrUpdateAvailability();
        }
    }

    public static void RequireCheckResponse(JObject result)
    {
        var status = (string?)result["status"];
        if (status is not ("up_to_date" or "update_available")
            || !ValidIdentity(result["current_revision"], result["current_version"], allowLegacyWithoutName: true))
            throw new InvalidOperationException("invalid_update_response");
        if (status == "update_available" && (!ValidIdentity(result["revision"], result["version"])
            || result["asset"] is not JObject asset || !AllowedTarget(result, asset["kind"])))
            throw new InvalidOperationException("invalid_update_response");
    }

    public static async Task InstallOnlineAsync()
    {
        if (Interlocked.CompareExchange(ref operation, 1, 0) != 0) return;
        try
        {
            if (!ViewModel.PcrUpdateAvailable || !await ConfirmInstallAsync(false)) return;
            ViewModel.PcrUpdateVisible = true;
            ViewModel.PcrUpdateDownloading = true;
            ViewModel.PcrUpdateProgress = 0;
            ViewModel.PcrUpdateIndeterminate = true;
            ViewModel.PcrUpdateStatus = PcrText.T("正在连接 GitHub，准备下载更新…");
            using var cancellation = new CancellationTokenSource();
            downloadCancellation = cancellation;
            var result = await RunAsync("download", cancellation.Token);
            if ((string?)result["status"] != "downloaded" || result["archive"]?.Type != JTokenType.String
                || result["sha256"]?.Type != JTokenType.String || !Regex.IsMatch((string)result["sha256"]!, "^[0-9a-f]{64}$"))
                throw new InvalidOperationException("invalid_download_response");
            var downloadedArchive = Path.GetFullPath((string)result["archive"]!);
            ViewModel.PcrUpdateProgress = 100;
            ViewModel.PcrUpdateDownloading = false;
            await LaunchInstallerAsync(downloadedArchive, false, (string)result["sha256"]!);
        }
        catch (OperationCanceledException) { ViewModel.PcrUpdateStatus = PcrText.T("下载已取消，当前版本未改变。"); }
        catch (Exception ex) { ReportFailure(ex); }
        finally
        {
            downloadCancellation = null;
            ViewModel.PcrUpdateDownloading = false;
            ViewModel.PcrUpdateIndeterminate = false;
            Interlocked.Exchange(ref operation, 0);
            ViewModel.RefreshPcrUpdateAvailability();
        }
    }

    public static void CancelDownload() => downloadCancellation?.Cancel();
    internal static void CancelPendingWork() => shutdown.Cancel();

    public static (string Python, string Script, string Directory) RecoveryBootstrap(string player)
    {
        player = Path.GetFullPath(player).TrimEnd(Path.DirectorySeparatorChar);
        var receiptPath = Path.Combine(player, ".runtime", "player-maintenance", "external-updater.json");
        RequirePlainPath(receiptPath);
        if (new FileInfo(receiptPath).Length > 8 * 1024 * 1024)
            throw new InvalidOperationException("invalid_external_updater_receipt");
        var receipt = JObject.Parse(File.ReadAllText(receiptPath),
            new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
        if (receipt.Count != 8 || receipt["schema_version"]?.Type != JTokenType.Integer || (long)receipt["schema_version"]! != 1
            || !string.Equals((string?)receipt["player"], player, StringComparison.OrdinalIgnoreCase)
            || receipt["workspace"]?.Type != JTokenType.String
            || (string?)receipt["python"] != "runtime/python/python.exe"
            || (string?)receipt["script"] != "scripts/player-update.py" || receipt["files"] is not JArray files
            || receipt["base_revision"]?.Type != JTokenType.Integer || (long)receipt["base_revision"]! < 1
            || receipt["base_manifest_sha256"]?.Type != JTokenType.String
            || !Regex.IsMatch((string)receipt["base_manifest_sha256"]!, "^[0-9a-f]{64}$"))
            throw new InvalidOperationException("invalid_external_updater_receipt");
        var markerPath = Path.Combine(player, ".runtime", "player-maintenance", "update-in-progress.json");
        RequirePlainPath(markerPath);
        var marker = JObject.Parse(File.ReadAllText(markerPath),
            new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
        if (marker["workspace"]?.Type != JTokenType.String
            || !Regex.IsMatch((string)marker["workspace"]!, "^update-[0-9a-f]{32}$")
            || (string?)marker["old_manifest_sha256"] != (string)receipt["base_manifest_sha256"]!)
            throw new InvalidOperationException("external_updater_baseline_mismatch");
        var oldManifestPath = Path.Combine(Path.GetDirectoryName(markerPath)!, (string)marker["workspace"]!, "before", "package-manifest.json");
        RequirePlainPath(oldManifestPath);
        var oldBytes = File.ReadAllBytes(oldManifestPath);
        var oldManifest = JObject.Parse(System.Text.Encoding.UTF8.GetString(oldBytes));
        if (!ValidIdentity(oldManifest["update"]?["revision"], oldManifest["update"]?["version"])
            || (long)oldManifest["update"]!["revision"]! != (long)receipt["base_revision"]!
            || Convert.ToHexString(SHA256.HashData(oldBytes)).ToLowerInvariant() != (string)receipt["base_manifest_sha256"]!)
            throw new InvalidOperationException("external_updater_baseline_mismatch");
        var workspaceText = (string)receipt["workspace"]!;
        if (!Path.IsPathFullyQualified(workspaceText) || workspaceText.StartsWith(@"\\", StringComparison.Ordinal))
            throw new InvalidOperationException("invalid_external_updater_workspace");
        var workspace = Path.GetFullPath(workspaceText).TrimEnd(Path.DirectorySeparatorChar);
        if (string.Equals(workspace, player, StringComparison.OrdinalIgnoreCase)
            || workspace.StartsWith(player + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)
            || Path.GetFileName(Path.GetDirectoryName(workspace)) != "Maa-PCR-update"
            || !Regex.IsMatch(Path.GetFileName(workspace), "^update-[0-9a-f]{32}$"))
            throw new InvalidOperationException("invalid_external_updater_workspace");
        RequirePlainPath(workspace);
        var inventory = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var token in files)
        {
            if (token is not JObject row || row["path"]?.Type != JTokenType.String
                || row["size"]?.Type != JTokenType.Integer || (long)row["size"]! < 0
                || row["sha256"]?.Type != JTokenType.String)
                throw new InvalidOperationException("invalid_external_updater_receipt");
            var name = (string)row["path"]!;
            if (name.Contains('\\') || name.Contains(':') || name.StartsWith('/')
                || Array.Exists(name.Split('/'), part => part is "" or "." or "..") || !inventory.Add(name))
                throw new InvalidOperationException("invalid_external_updater_receipt");
            var file = Path.GetFullPath(Path.Combine(workspace, name));
            RequirePlainPath(file);
            if (new FileInfo(file).Length != (long)row["size"]!)
                throw new InvalidOperationException("external_updater_hash_mismatch");
            using var stream = File.OpenRead(file);
            if (!string.Equals(Convert.ToHexString(SHA256.HashData(stream)), (string)row["sha256"]!, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("external_updater_hash_mismatch");
        }
        foreach (var name in new[] { "runtime/python/python.exe", "scripts/player-update.py", "scripts/player-maintenance.py",
                     "src/pcr_maa/__init__.py", "src/pcr_maa/player_update.py", "src/pcr_maa/player_maintenance.py" })
            if (!inventory.Contains(name)) throw new InvalidOperationException("updater_bootstrap_missing");
        return (Path.Combine(workspace, "runtime", "python", "python.exe"),
            Path.Combine(workspace, "scripts", "player-update.py"), workspace);
    }

    private static void RequirePlainPath(string path)
    {
        for (var current = path; current != null; current = Path.GetDirectoryName(current))
            if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
                throw new InvalidOperationException("external_updater_reparse_path");
    }

    public static async Task InstallLocalAsync(string archive)
    {
        if (!archive.EndsWith(".zip", StringComparison.OrdinalIgnoreCase) || !File.Exists(archive))
        {
            ToastHelper.Warn(PcrText.T("Maa-PCR 更新"), PcrText.T("请选择 Maa-PCR 完整运行包或补丁 ZIP。"));
            return;
        }
        if (Interlocked.CompareExchange(ref operation, 1, 0) != 0) return;
        try
        {
            if (PcrProfileRunGate.Busy) throw new InvalidOperationException("task_owner_busy_update_not_started");
            RefreshRecoveryState();
            if (ViewModel.PcrRecoveryRequired) throw new InvalidOperationException("previous_update_incomplete");
            ViewModel.PcrUpdateChecking = true;
            ViewModel.PcrUpdateVisible = true;
            ViewModel.PcrUpdateIndeterminate = true;
            ViewModel.PcrUpdateStatus = PcrText.T("正在校验本地更新包…");
            archive = Path.GetFullPath(archive);
            var result = await RunAsync("inspect", CancellationToken.None, "--archive", archive);
            var summary = LocalPackageSummary(result);
            ViewModel.PcrUpdateStatus = summary;
            ViewModel.PcrUpdateIndeterminate = false;
            if (!await ConfirmInstallAsync(false, summary)) return;
            await LaunchInstallerAsync(archive, false, (string)result["archive_sha256"]!);
        }
        catch (Exception ex) { ReportFailure(ex); }
        finally
        {
            ViewModel.PcrUpdateChecking = false;
            ViewModel.PcrUpdateIndeterminate = false;
            Interlocked.Exchange(ref operation, 0);
            ViewModel.RefreshPcrUpdateAvailability();
        }
    }

    public static string LocalPackageSummary(JObject result)
    {
        if ((string?)result["status"] != "validated"
            || !ValidIdentity(result["current_revision"], result["current_version"])
            || !ValidIdentity(result["revision"], result["version"])
            || !AllowedTarget(result, result["archive_kind"])
            || (string?)result["archive_kind"] is not ("full" or "delta")
            || result["manifest_sha256"]?.Type != JTokenType.String
            || !Regex.IsMatch((string)result["manifest_sha256"]!, "^[0-9a-f]{64}$")
            || result["archive_sha256"]?.Type != JTokenType.String
            || !Regex.IsMatch((string)result["archive_sha256"]!, "^[0-9a-f]{64}$"))
            throw new InvalidOperationException("invalid_update_response");
        var kind = (string?)result["archive_kind"] == "delta" ? PcrText.T("增量补丁") : PcrText.T("完整运行包");
        return PcrText.T("本地{0}已通过校验：{1} → {2}。", kind, result["current_version"], result["version"]);
    }

    public static async Task RecoverAsync()
    {
        if (Interlocked.CompareExchange(ref operation, 1, 0) != 0) return;
        try
        {
            if (!await ConfirmInstallAsync(true)) return;
            await LaunchInstallerAsync(null, true);
        }
        catch (Exception ex) { ReportFailure(ex); }
        finally
        {
            Interlocked.Exchange(ref operation, 0);
            ViewModel.RefreshPcrUpdateAvailability();
        }
    }

    private static async Task<bool> ConfirmInstallAsync(bool recovery, string? packageSummary = null)
    {
        if (PcrProfileRunGate.Busy)
        {
            ToastHelper.Warn(PcrText.T("Maa-PCR 更新"), PcrText.T("请等待所有任务和 Agent 完全退出后再安装更新。"));
            return false;
        }
        var result = await SukiMessageBox.ShowDialog(new SukiMessageBoxHost
        {
            Content = recovery
                ? PcrText.T("软件将关闭，由维护器恢复上次更新并核验程序文件。设置和执行账本保留，成功后只重启软件。")
                : (packageSummary == null ? "" : packageSummary + "\n\n")
                  + PcrText.T("更新将保留设置、账号数据和执行账本，安装时关闭软件，成功后只重启软件，不自动开始游戏任务。"),
            ActionButtonsPreset = SukiMessageBoxButtons.YesNo,
            IconPreset = SukiMessageBoxIcons.Information
        }, new SukiMessageBoxOptions { Title = recovery ? PcrText.T("恢复 Maa-PCR 更新") : PcrText.T("安装 Maa-PCR 更新") });
        return InstallConfirmed(result);
    }

    // Closing a Suki confirmation window returns null, which means cancel.
    public static bool InstallConfirmed(object? result) => result is SukiMessageBoxResult.Yes;

    private static async Task LaunchInstallerAsync(string? archive, bool recovery, string? archiveSha256 = null)
    {
        lock (PcrProfileRunGate.StartGate)
        {
            if (PcrProfileRunGate.Busy)
                throw new InvalidOperationException("task_owner_busy_update_not_started");
            PcrProfileRunGate.UpdatePending = true;
        }
        PcrProfileRunGate.Notify();
        Instances.RootViewModel.SetUpdating(true);
        var launched = false;
        try
        {
            ViewModel.PcrUpdateVisible = true;
            ViewModel.PcrUpdateIndeterminate = true;
            ViewModel.PcrUpdateStatus = PcrText.T("正在准备外置维护器，完成后软件将关闭…");
            var args = recovery ? new[] { "--recover", "--parent-pid", Environment.ProcessId.ToString() }
                : new[] { "--archive", archive!, "--archive-sha256", archiveSha256!, "--parent-pid", Environment.ProcessId.ToString() };
            var result = await RunAsync("launch", CancellationToken.None, args);
            if ((string?)result["status"] != "installer_started"
                || result["worker_pid"]?.Type != JTokenType.Integer || (long)result["worker_pid"]! < 1)
                throw new InvalidOperationException("invalid_installer_response");
            launched = true;
            Instances.ShutdownApplication();
        }
        finally
        {
            if (!launched)
            {
                ViewModel.PcrUpdateIndeterminate = false;
                lock (PcrProfileRunGate.StartGate) PcrProfileRunGate.UpdatePending = false;
                Instances.RootViewModel.SetUpdating(false);
                PcrProfileRunGate.Notify();
            }
        }
    }

    private static void ReportFailure(Exception ex)
    {
        LoggerHelper.Warning($"PCR 更新操作失败：{ex.Message}");
        ViewModel.PcrUpdateVisible = true;
        ViewModel.PcrUpdateIndeterminate = false;
        var message = FailureMessage(ex.Message);
        if (ex.Data["update_stage"] is string stage)
        {
            var step = stage switch
            {
                "download" => PcrText.T("下载或校验更新包"),
                "inspect" => PcrText.T("校验本地更新包"),
                "launch" or "recover" => PcrText.T("准备外置维护器"),
                _ => PcrText.T("安装更新")
            };
            message += "\n" + PcrText.T("失败步骤：{0}", step);
            if (ex.Data["update_log"] is string log)
                message += "\n" + PcrText.T("更新记录：{0}", log);
        }
        ViewModel.PcrUpdateStatus = message;
        ToastHelper.Warn(PcrText.T("Maa-PCR 更新"), ViewModel.PcrUpdateStatus);
        RefreshRecoveryState();
    }

    public static string FailureMessage(string error) => error switch
    {
        "archive_manifest_missing" => PcrText.T("这不是可直接导入的更新包。请从交付 ZIP 中取出完整运行包或补丁 ZIP，再导入。"),
        "BadZipFile" => PcrText.T("更新包不是有效的 ZIP 文件，请重新下载后导入。"),
        "update_not_newer" => PcrText.T("更新包版本未高于当前版本，未安装。相同版本的测试包请使用对应的专用替换工具。"),
        "patch_base_or_target_mismatch" => PcrText.T("补丁与当前安装不匹配，请选择对应补丁或完整运行包。"),
        "payload_hash_mismatch" => PcrText.T("当前程序文件与安装清单不符，已停止更新。请保留原目录和更新记录。"),
        "archive_hash_mismatch" or "download_hash_mismatch" or "download_size_mismatch" => PcrText.T("更新包不完整或校验失败，请重新下载。当前版本未改变。"),
        "update_archive_changed" => PcrText.T("更新包在校验后发生了变化，已停止安装。请重新选择并校验更新包。"),
        "task_owner_busy_update_not_started" => PcrText.T("请等待所有任务和 Agent 完全退出后再安装更新。"),
        "previous_update_incomplete" => PcrText.T("上次更新尚未完成，请先恢复中断的更新。"),
        _ => PcrText.T("更新未启动或未完成，请查看更新记录。[{0}]", error)
    };

    private static async Task<JObject> RunAsync(string command, CancellationToken cancellation, params string[] arguments)
    {
        string repository, script, python;
        if (command == "launch" && Array.IndexOf(arguments, "--recover") >= 0
            && File.Exists(Path.Combine(Player, ".runtime", "player-maintenance", "external-updater.json")))
            (python, script, repository) = await Task.Run(() => RecoveryBootstrap(Player));
        else
        {
            repository = Repository;
            script = Path.Combine(repository, "scripts", "player-update.py");
            python = PcrRuntimePaths.ResolvePython(repository);
            if (!File.Exists(script) || !File.Exists(Path.Combine(Player, "package-manifest.json")))
                throw new InvalidOperationException("installed_update_component_missing");
        }
        var start = new ProcessStartInfo(python)
        {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = repository,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = System.Text.Encoding.UTF8, StandardErrorEncoding = System.Text.Encoding.UTF8
        };
        foreach (var argument in new[] { "-X", "utf8", "-B", "-u", script, command, "--player", Player })
            start.ArgumentList.Add(argument);
        foreach (var argument in arguments) start.ArgumentList.Add(argument);
        ConfigureProxy(start, command, ViewModel.ProxyMode, ViewModel.UpdateProxyAddress);
        if (command != "launch") shutdown.Token.ThrowIfCancellationRequested();
        using var process = Process.Start(start) ?? throw new InvalidOperationException("updater_process_not_started");
        using var timeout = new CancellationTokenSource(command == "download" ? TimeSpan.FromMinutes(30) : TimeSpan.FromMinutes(3));
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(cancellation, timeout.Token,
            command == "launch" ? CancellationToken.None : shutdown.Token);
        using var stopRegistration = stop.Token.Register(() =>
        {
            try { if (!process.HasExited) process.Kill(entireProcessTree: false); }
            catch (Exception error) when (error is InvalidOperationException or System.ComponentModel.Win32Exception)
            {
                LoggerHelper.Warning("PCR 更新检查或下载进程退出时已结束，或退出状态无法确认。");
            }
        });
        var stdout = process.StandardOutput.ReadToEndAsync(stop.Token);
        var progress = ReadProgressAsync(process.StandardError,
            start.RedirectStandardInput ? process.StandardInput : null, stop.Token);
        try
        {
            await process.WaitForExitAsync(stop.Token);
            await progress;
            var output = await stdout;
            if (output.Length > 65536) throw new InvalidOperationException("invalid_update_response");
            var result = JObject.Parse(output, new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
            if (process.ExitCode != 0 || (string?)result["status"] == "failed")
            {
                var failure = new InvalidOperationException((string?)result["error"] ?? "updater_failed");
                if (result["stage"]?.Type == JTokenType.String)
                    failure.Data["update_stage"] = (string)result["stage"]!;
                if (result["log_path"]?.Type == JTokenType.String)
                    failure.Data["update_log"] = (string)result["log_path"]!;
                throw failure;
            }
            return result;
        }
        catch
        {
            if (!process.HasExited) process.Kill(entireProcessTree: false);
            try { await process.WaitForExitAsync(); } catch { }
            try { await Task.WhenAll(stdout, progress); } catch { }
            throw;
        }
    }

    internal static void ConfigureProxy(ProcessStartInfo start, string command,
        VersionUpdateSettingsUserControlModel.UpdateProxyMode mode, string? address)
    {
        // Local inspection, installation and recovery never depend on a network proxy.
        if (command is not ("check" or "download")) return;
        if (mode == VersionUpdateSettingsUserControlModel.UpdateProxyMode.FollowSystem)
        {
            // Python asks Windows for each URL, including redirected asset URLs.
            start.RedirectStandardInput = true;
            start.StandardInputEncoding = new System.Text.UTF8Encoding(false);
            start.ArgumentList.Add("--system-proxy");
            return;
        }
        if (mode == VersionUpdateSettingsUserControlModel.UpdateProxyMode.None)
        {
            // Do not let the updater inherit a desktop proxy either.
            foreach (var key in new[] { "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY" }) start.Environment.Remove(key);
            start.Environment["NO_PROXY"] = "*";
            return;
        }
        if (string.IsNullOrWhiteSpace(address))
            throw new InvalidOperationException("更新代理选择“自定义代理”时需要填写代理地址，格式为 [<用户名>:<密码>@]<主机>:<端口>。");
        var proxy = address.Trim();
        if (!proxy.Contains("://", StringComparison.Ordinal))
            proxy = "http://" + proxy;
        if (!Uri.TryCreate(proxy, UriKind.Absolute, out var uri) || uri.Scheme is not ("http" or "https"))
            throw new InvalidOperationException("unsupported_proxy_use_http_https");
        start.Environment["HTTPS_PROXY"] = proxy;
        start.Environment["HTTP_PROXY"] = proxy;
        start.Environment.Remove("NO_PROXY");
    }

    internal static string ResolveUpdateProxy(string url, IWebProxy settings)
    {
        if (url.Length > 32768 || !Uri.TryCreate(url, UriKind.Absolute, out var target)
            || target.Scheme != "https" || target.Port != 443 || target.UserInfo.Length != 0
            || target.IdnHost is not ("github.com" or "release-assets.githubusercontent.com" or "objects.githubusercontent.com"))
            throw new InvalidDataException("unsafe_update_redirect");
        var proxy = settings.IsBypassed(target) ? null : settings.GetProxy(target);
        if (proxy is null || proxy == target) return "DIRECT";
        if (proxy.Scheme is not ("https" or "http")) throw new InvalidDataException("unsupported_proxy_use_http_https");
        return proxy.GetLeftPart(UriPartial.Authority);
    }

    private static async Task ReadProgressAsync(StreamReader stderr, StreamWriter? proxyInput, CancellationToken cancellation)
    {
        const string prefix = "PCR_UPDATE_PROXY ";
        while (await stderr.ReadLineAsync(cancellation).ConfigureAwait(false) is { } line)
        {
            if (proxyInput != null && line.StartsWith(prefix, StringComparison.Ordinal))
            {
                string reply;
                try
                {
                    reply = await Task.Run(() => ResolveUpdateProxy(line[prefix.Length..], HttpClient.DefaultProxy),
                        cancellation).WaitAsync(cancellation).ConfigureAwait(false);
                }
                catch (Exception error) when (error is not OperationCanceledException) { reply = "ERROR"; }
                await proxyInput.WriteLineAsync(reply.AsMemory(), cancellation).ConfigureAwait(false);
                await proxyInput.FlushAsync(cancellation).ConfigureAwait(false);
                continue;
            }
            if (line.Length > 4096) continue;
            try
            {
                var progress = JObject.Parse(line);
                if (DownloadProgress(progress) is { } value)
                    DispatcherHelper.PostOnMainThread(() =>
                    {
                        if (!ViewModel.PcrUpdateDownloading) return;
                        ViewModel.PcrUpdateProgress = value;
                        ViewModel.PcrUpdateIndeterminate = value >= 100;
                        ViewModel.PcrUpdateStatus = value >= 100
                            ? PcrText.T("下载完成，正在校验更新文件…")
                            : PcrText.T("正在下载更新：{0}%（{1} / {2} MiB）", value.ToString("F0", CultureInfo.CurrentCulture),
                                ((long)progress["bytes"]! / 1048576.0).ToString("F1", CultureInfo.CurrentCulture),
                                ((long)progress["total"]! / 1048576.0).ToString("F1", CultureInfo.CurrentCulture));
                    });
            }
            catch (Newtonsoft.Json.JsonException) { }
        }
    }

    public static double? DownloadProgress(JObject progress)
    {
        if ((string?)progress["phase"] != "download" || progress["bytes"]?.Type != JTokenType.Integer
            || progress["total"]?.Type != JTokenType.Integer || (long)progress["total"]! <= 0
            || (long)progress["bytes"]! < 0 || (long)progress["bytes"]! > (long)progress["total"]!) return null;
        return 100.0 * (long)progress["bytes"]! / (long)progress["total"]!;
    }
}
