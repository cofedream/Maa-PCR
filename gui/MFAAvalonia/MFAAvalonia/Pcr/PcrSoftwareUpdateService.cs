using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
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
    // Keep the download command line far below the Windows CreateProcess limit of 32767
    // characters: 16 prefixes of 512 characters cost at most 8528 characters.
    public const int MaxAcceleratePrefixLength = 512;
    public const int MaxAcceleratePrefixes = 16;
    private static int operation;
    // Share one reservation with software checks, downloads and local update installation.
    internal static bool TryReserveModelSetup() => Interlocked.CompareExchange(ref operation, 2, 0) == 0;
    internal static void ReleaseModelSetup() => Interlocked.CompareExchange(ref operation, 0, 2);
    private static CancellationTokenSource? downloadCancellation;
    private static readonly CancellationTokenSource shutdown = new();
    private static readonly Regex AcceleratePathSegment = new(@"\A[A-Za-z0-9._~-]+\z", RegexOptions.CultureInvariant);
    private static readonly Regex HostLabel = new(@"\A[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\z", RegexOptions.CultureInvariant);
    private static readonly Regex NumericLabel = new(@"\A(?:0x[0-9a-f]+|[0-9]+)\z", RegexOptions.CultureInvariant | RegexOptions.IgnoreCase);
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
                return "Maa-PCR（版本清单无效）";
            var version = (string)update!["version"]!;
            var trial = ShopTrialNumber(update["revision"], update["version"], manifest["preview_channel"]);
            if (trial != 0
                && (string?)manifest["status"] == "release_staging"
                && manifest["distribution_ready"]?.Type == JTokenType.Boolean
                && !(bool)manifest["distribution_ready"]!) return $"{version} 群测{trial}";
            return (string?)manifest["status"] == "local_ui_preview" ? version + "-ui-preview" : version;
        }
        catch { return "Maa-PCR（开发模式）"; }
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
            ViewModel.PcrUpdateStatus = "上次更新尚未完成，请恢复程序后再开始任务。";
        ViewModel.RefreshPcrUpdateAvailability();
    }

    public static async Task CheckAsync(bool manual = true)
    {
        if (Interlocked.CompareExchange(ref operation, 1, 0) != 0) return;
        try
        {
            ViewModel.PcrUpdateChecking = true;
            ViewModel.PcrUpdateStatus = "正在检查稳定版…";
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
                ? $"发现稳定版 {ViewModel.PcrLatestVersion}"
                : IsShopTrialResponse(result) ? "当前为群测版，暂未发现可更新的正式版。" : "已是最新稳定版。";
            Instances.RootViewModel.WindowUpdateInfo = ViewModel.PcrUpdateAvailable ? ViewModel.PcrUpdateStatus : "";
            Instances.RootViewModel.TempResourceUpdateAction = ViewModel.PcrUpdateAvailable
                ? () => _ = InstallOnlineAsync() : null;
            if (manual || ViewModel.PcrUpdateAvailable)
                ToastHelper.Info("Maa-PCR 更新", ViewModel.PcrUpdateStatus);
        }
        catch (Exception ex)
        {
            ViewModel.PcrUpdateStatus = $"暂时无法检查更新，当前版本可继续使用。[{ex.Message}]";
            if (manual && !shutdown.IsCancellationRequested) ToastHelper.Warn("Maa-PCR 更新", ViewModel.PcrUpdateStatus);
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
            ViewModel.PcrUpdateStatus = "正在连接 GitHub，准备下载更新…";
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
        catch (OperationCanceledException) { ViewModel.PcrUpdateStatus = "下载已取消，当前版本未改变。"; }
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
            ToastHelper.Warn("Maa-PCR 更新", "请选择 Maa-PCR 完整运行包或补丁 ZIP。");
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
            ViewModel.PcrUpdateStatus = "正在校验本地更新包…";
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
        var kind = (string?)result["archive_kind"] == "delta" ? "增量补丁" : "完整运行包";
        return $"本地{kind}已通过校验：{result["current_version"]} → {result["version"]}。";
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
            ToastHelper.Warn("Maa-PCR 更新", "请等待所有任务和 Agent 完全退出后再安装更新。");
            return false;
        }
        var result = await SukiMessageBox.ShowDialog(new SukiMessageBoxHost
        {
            Content = recovery
                ? "软件将关闭，由维护器恢复上次更新并核验程序文件。设置和执行账本保留，成功后只重启软件。"
                : (packageSummary == null ? "" : packageSummary + "\n\n")
                  + "更新将保留设置、账号数据和执行账本，安装时关闭软件，成功后只重启软件，不自动开始游戏任务。",
            ActionButtonsPreset = SukiMessageBoxButtons.YesNo,
            IconPreset = SukiMessageBoxIcons.Information
        }, new SukiMessageBoxOptions { Title = recovery ? "恢复 Maa-PCR 更新" : "安装 Maa-PCR 更新" });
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
            ViewModel.PcrUpdateStatus = "正在准备外置维护器，完成后软件将关闭…";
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
        var message = FailureMessage(ex.Message, ex.Data["update_error_code"] as string);
        if (ex.Data["update_stage"] is string stage)
        {
            var step = stage switch
            {
                "download" => "下载或校验更新包",
                "inspect" => "校验本地更新包",
                "launch" or "recover" => "准备外置维护器",
                _ => "安装更新"
            };
            message += $"\n失败步骤：{step}";
            if (ex.Data["update_log"] is string log)
                message += $"\n更新记录：{log}";
        }
        ViewModel.PcrUpdateStatus = message;
        ToastHelper.Warn("Maa-PCR 更新", ViewModel.PcrUpdateStatus);
        RefreshRecoveryState();
    }

    // The updater already writes a complete Chinese message for site-level download failures.
    public static string FailureMessage(string error, string? errorCode = null)
    {
        if (errorCode is "accelerate_sites_failed" or "direct_download_failed"
            or "invalid_accelerate_prefix" or "too_many_accelerate_prefixes") return error;
        return error switch
        {
        "archive_manifest_missing" => "这不是可直接导入的更新包。请从交付 ZIP 中取出完整运行包或补丁 ZIP，再导入。",
        "BadZipFile" => "更新包不是有效的 ZIP 文件，请重新下载后导入。",
        "update_not_newer" => "更新包版本未高于当前版本，未安装。相同版本的测试包请使用对应的专用替换工具。",
        "patch_base_or_target_mismatch" => "补丁与当前安装不匹配，请选择对应补丁或完整运行包。",
        "payload_hash_mismatch" => "当前程序文件与安装清单不符，已停止更新。请保留原目录和更新记录。",
        "archive_hash_mismatch" or "download_hash_mismatch" or "download_size_mismatch" => "更新包不完整或校验失败，请重新下载。当前版本未改变。",
        "update_archive_changed" => "更新包在校验后发生了变化，已停止安装。请重新选择并校验更新包。",
        "task_owner_busy_update_not_started" => "请等待所有任务和 Agent 完全退出后再安装更新。",
        "previous_update_incomplete" => "上次更新尚未完成，请先恢复中断的更新。",
        _ => $"更新未启动或未完成，请查看更新记录。[{error}]"
        };
    }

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
        ConfigureAccelerate(start, command, ViewModel.AccelerateMode, ViewModel.AcceleratePrefixesInput);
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
                if (result["error_code"]?.Type == JTokenType.String)
                    failure.Data["update_error_code"] = (string)result["error_code"]!;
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

    // Only the patch download accepts acceleration arguments; other subcommands
    // reject them in argparse. The mode is always explicit, never the legacy default.
    internal static void ConfigureAccelerate(ProcessStartInfo start, string command,
        VersionUpdateSettingsUserControlModel.UpdateAccelerateMode mode, string? prefixText)
    {
        if (command != "download") return;
        var modeArgument = mode switch
        {
            VersionUpdateSettingsUserControlModel.UpdateAccelerateMode.Auto => "auto",
            VersionUpdateSettingsUserControlModel.UpdateAccelerateMode.Always => "always",
            VersionUpdateSettingsUserControlModel.UpdateAccelerateMode.Never => "never",
            _ => throw new InvalidOperationException("invalid_accelerate_mode")
        };
        IReadOnlyList<string> prefixes;
        try
        {
            // The editor text is validated here as well, so an invalid draft can never be
            // silently replaced by the built-in mirrors.
            prefixes = ParseAcceleratePrefixes(prefixText);
        }
        catch (InvalidOperationException error)
        {
            var failure = new InvalidOperationException("自定义加速前缀不合法，未开始下载。\n" + error.Message);
            failure.Data["update_error_code"] = "invalid_accelerate_prefix";
            throw failure;
        }
        start.ArgumentList.Add("--accelerate");
        start.ArgumentList.Add(modeArgument);
        // Duplicated lines must not multiply the command line length; the updater
        // deduplicates them anyway.
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var prefix in prefixes)
        {
            if (!seen.Add(prefix)) continue;
            start.ArgumentList.Add("--accelerate-prefix");
            start.ArgumentList.Add(prefix);
        }
    }

    /// <summary>Validates one custom acceleration prefix. Returns a Chinese reason, or null when valid.</summary>
    public static string? ValidateAcceleratePrefix(string? prefix)
    {
        if (prefix is null || prefix.Length == 0) return "前缀不能为空";
        if (prefix.Length > MaxAcceleratePrefixLength) return $"前缀长度不能超过 {MaxAcceleratePrefixLength} 个字符";
        if (prefix != prefix.Trim()) return "前缀首尾不能有空白";
        foreach (var c in prefix)
            if (char.IsWhiteSpace(c) || c < 32) return "前缀不能包含空白或控制字符";
        if (prefix.Contains('?') || prefix.Contains('#') || prefix.Contains('\\'))
            return "前缀不能包含 ?、# 或 \\";
        if (!prefix.StartsWith("https://", StringComparison.Ordinal))
            return "前缀必须以 https:// 开头";
        var rest = prefix["https://".Length..];
        var slash = rest.IndexOf('/');
        if (slash < 0) return "主机后必须以 / 结尾";
        var netloc = rest[..slash];
        var path = rest[slash..];
        if (netloc.Length == 0) return "主机不能为空";
        if (netloc.Contains('@')) return "前缀不能包含账号或密码";
        string host;
        string? port = null;
        if (netloc.StartsWith('['))
        {
            var close = netloc.IndexOf(']');
            if (close < 0) return "主机格式不合法";
            host = netloc[1..close];
            if (host.Length == 0) return "主机不能为空";
            if (!host.Contains(':')) return "主机格式不合法";
            var after = netloc[(close + 1)..];
            if (after.Length > 0)
            {
                if (!after.StartsWith(':')) return "主机格式不合法";
                port = after[1..];
            }
        }
        else
        {
            var colon = netloc.LastIndexOf(':');
            if (colon >= 0)
            {
                host = netloc[..colon];
                port = netloc[(colon + 1)..];
            }
            else host = netloc;
            if (host.Contains(':')) return "主机格式不合法";
        }
        if (host.Length == 0) return "主机不能为空";
        if (port is not null)
        {
            if (port.Length == 0) return "端口不合法";
            foreach (var c in port)
                if (!char.IsAsciiDigit(c)) return "端口不合法";
            if (!int.TryParse(port, out var number) || number != 443) return "端口只能是 443 或省略";
        }
        var hostLower = host.ToLowerInvariant();
        var bracketed = hostLower.Contains(':') ? "[" + hostLower + "]" : hostLower;
        var netlocLower = netloc.ToLowerInvariant();
        if (netlocLower != bracketed && netlocLower != bracketed + ":443")
            return "主机或端口格式不合法";
        if (ValidateAccelerateHost(hostLower) is { } hostError) return hostError;
        if (path != "/")
        {
            if (!path.EndsWith('/')) return "路径必须以 / 结尾";
            var segment = path[1..^1];
            if (segment.Length == 0 || segment.Contains('/') || segment is "." or ".."
                || !AcceleratePathSegment.IsMatch(segment))
                return "路径只能是 / 或单段路径/，不能是多段、空段、. 或 ..";
        }
        return null;
    }

    private static string? ValidateAccelerateHost(string host)
    {
        if (host.Length > 253) return "主机名过长";
        if (host.EndsWith('.')) return "主机不能以点结尾";
        if (host == "localhost" || host.EndsWith(".localhost", StringComparison.Ordinal))
            return "主机不能是 localhost 或 *.localhost";
        if (host.Contains(':'))
        {
            if (!IPAddress.TryParse(host, out var v6) || v6.AddressFamily != AddressFamily.InterNetworkV6)
                return "IPv6 主机格式不合法";
            return IsPublicAddress(v6) ? null : "主机不能是内网、回环、链路本地、未指定、多播或保留地址";
        }
        if (TryParseCanonicalIPv4(host, out var v4))
            return IsPublicAddress(v4) ? null : "主机不能是内网、回环、链路本地、未指定、多播或保留地址";
        var labels = host.Split('.');
        var numeric = true;
        foreach (var label in labels)
        {
            if (!NumericLabel.IsMatch(label)) numeric = false;
            if (!HostLabel.IsMatch(label))
                return numeric ? "不支持旧式数字 IPv4 写法" : "主机名格式不合法";
        }
        return numeric ? "不支持旧式数字 IPv4 写法" : null;
    }

    private static bool TryParseCanonicalIPv4(string host, out IPAddress address)
    {
        address = IPAddress.None;
        var parts = host.Split('.');
        if (parts.Length != 4) return false;
        var bytes = new byte[4];
        for (var i = 0; i < 4; i++)
        {
            var part = parts[i];
            if (part.Length is 0 or > 3 || (part.Length > 1 && part[0] == '0')) return false;
            var value = 0;
            foreach (var c in part)
            {
                if (!char.IsAsciiDigit(c)) return false;
                value = value * 10 + (c - '0');
            }
            if (value > 255) return false;
            bytes[i] = (byte)value;
        }
        address = new IPAddress(bytes);
        return true;
    }

    // Mirrors Python ipaddress flags used by validate_accelerate_prefix: reject
    // private, loopback, link-local, unspecified, multicast and reserved literals.
    private static bool IsPublicAddress(IPAddress address)
    {
        if (address.AddressFamily == AddressFamily.InterNetworkV6 && address.IsIPv4MappedToIPv6)
            return IsPublicIPv4(address.MapToIPv4());
        return address.AddressFamily == AddressFamily.InterNetwork
            ? IsPublicIPv4(address)
            : IsPublicIPv6(address);
    }

    private static bool IsPublicIPv4(IPAddress address)
    {
        var b = address.GetAddressBytes();
        if (b[0] == 0 || b[0] == 10 || b[0] == 127 || b[0] >= 224) return false;
        if (b[0] == 169 && b[1] == 254) return false;
        if (b[0] == 172 && b[1] is >= 16 and <= 31) return false;
        if (b[0] == 192 && b[1] == 0 && b[2] == 0) return b[3] is 9 or 10;
        if (b[0] == 192 && b[1] == 0 && b[2] == 2) return false;
        if (b[0] == 192 && b[1] == 168) return false;
        if (b[0] == 198 && b[1] is 18 or 19) return false;
        if (b[0] == 198 && b[1] == 51 && b[2] == 100) return false;
        if (b[0] == 203 && b[1] == 0 && b[2] == 113) return false;
        return true;
    }

    private static bool IsPublicIPv6(IPAddress address)
    {
        if (IPAddress.IsLoopback(address) || address.Equals(IPAddress.IPv6Any)
            || address.IsIPv6Multicast || address.IsIPv6LinkLocal) return false;
        var b = address.GetAddressBytes();
        if (InPrefix(b, 8, 0x00) || InPrefix(b, 8, 0x01)) return false;
        if (InPrefix(b, 7, 0x02) || InPrefix(b, 6, 0x04) || InPrefix(b, 5, 0x08) || InPrefix(b, 4, 0x10)) return false;
        if (InPrefix(b, 3, 0x40) || InPrefix(b, 3, 0x60) || InPrefix(b, 3, 0x80)
            || InPrefix(b, 3, 0xA0) || InPrefix(b, 3, 0xC0)) return false;
        if (InPrefix(b, 4, 0xE0) || InPrefix(b, 5, 0xF0) || InPrefix(b, 6, 0xF8) || InPrefix(b, 9, 0xFE, 0x00))
            return false;
        if (InPrefix(b, 48, 0x00, 0x64, 0xFF, 0x9B, 0x00, 0x01)) return false;
        if (InPrefix(b, 23, 0x20, 0x01, 0x00) && !IsPublicIPv6PrivateException(b)) return false;
        if (InPrefix(b, 32, 0x20, 0x01, 0x0D, 0xB8)) return false;
        if (InPrefix(b, 16, 0x20, 0x02)) return false;
        if (InPrefix(b, 20, 0x3F, 0xFF, 0x00)) return false;
        if (InPrefix(b, 7, 0xFC) || InPrefix(b, 10, 0xFE, 0x80)) return false;
        return true;
    }

    private static bool IsPublicIPv6PrivateException(byte[] b)
    {
        static bool All(byte[] actual, params byte[] expected)
        {
            for (var i = 0; i < expected.Length; i++)
                if (actual[i] != expected[i]) return false;
            return true;
        }
        if (All(b, 0x20, 0x01, 0x00, 0x01, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x01)) return true;
        if (All(b, 0x20, 0x01, 0x00, 0x01, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x02)) return true;
        if (InPrefix(b, 32, 0x20, 0x01, 0x00, 0x03)) return true;
        if (InPrefix(b, 48, 0x20, 0x01, 0x00, 0x04, 0x01, 0x12)) return true;
        if (InPrefix(b, 28, 0x20, 0x01, 0x00, 0x20)) return true;
        return InPrefix(b, 28, 0x20, 0x01, 0x00, 0x30);
    }

    private static bool InPrefix(byte[] address, int bits, params byte[] prefix)
    {
        var full = bits / 8;
        for (var i = 0; i < full; i++)
            if (address[i] != prefix[i]) return false;
        var rest = bits % 8;
        if (rest == 0) return true;
        var mask = (byte)(0xFF << (8 - rest));
        return (address[full] & mask) == (prefix[full] & mask);
    }

    /// <summary>Validates every non-empty line. Returns line-numbered reasons, or null when all are valid.</summary>
    public static string? ValidateAcceleratePrefixes(string? text)
    {
        if (string.IsNullOrWhiteSpace(text)) return null;
        var lines = text.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');
        var errors = new List<string>();
        var distinct = new HashSet<string>(StringComparer.Ordinal);
        for (var i = 0; i < lines.Length; i++)
        {
            var line = lines[i].Trim();
            if (line.Length == 0) continue;
            if (ValidateAcceleratePrefix(line) is { } reason)
                errors.Add($"第 {i + 1} 行：{reason}");
            else
                distinct.Add(line);
        }
        if (distinct.Count > MaxAcceleratePrefixes)
            errors.Add($"自定义加速前缀最多 {MaxAcceleratePrefixes} 个，当前 {distinct.Count} 个");
        return errors.Count == 0 ? null : string.Join("\n", errors);
    }

    /// <summary>Splits by line, trims, drops blanks and rejects the whole list on any invalid entry.</summary>
    public static IReadOnlyList<string> ParseAcceleratePrefixes(string? text)
    {
        if (ValidateAcceleratePrefixes(text) is { } error) throw new InvalidOperationException(error);
        var prefixes = new List<string>();
        if (string.IsNullOrWhiteSpace(text)) return prefixes;
        foreach (var raw in text.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n'))
        {
            var line = raw.Trim();
            if (line.Length > 0) prefixes.Add(line);
        }
        return prefixes;
    }

    /// <summary>Reads the preferred site recorded by the updater for the settings display.</summary>
    public static string PreferredAccelerateLabel() => PreferredAccelerateLabel(Player);

    public static string PreferredAccelerateLabel(string player)
    {
        const string none = "无";
        try
        {
            var path = Path.Combine(Path.GetFullPath(player), ".runtime", "player-maintenance", "accelerate-preferred.json");
            if (!File.Exists(path)) return none;
            if (new FileInfo(path).Length > 64 * 1024) return none;
            var root = JObject.Parse(File.ReadAllText(path),
                new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
            if (root["schema_version"]?.Type != JTokenType.Integer || (long)root["schema_version"]! != 1
                || root["prefix"]?.Type != JTokenType.String) return none;
            var prefix = (string)root["prefix"]!;
            if (prefix == "direct") return "GitHub 直连";
            return string.IsNullOrWhiteSpace(prefix) ? none : prefix;
        }
        catch { return none; }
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
                {
                    var mirror = DownloadMirror(progress);
                    DispatcherHelper.PostOnMainThread(() =>
                    {
                        if (!ViewModel.PcrUpdateDownloading) return;
                        ViewModel.PcrUpdateProgress = value;
                        ViewModel.PcrUpdateIndeterminate = value >= 100;
                        ViewModel.PcrUpdateStatus = value >= 100
                            ? "下载完成，正在校验更新文件…"
                            : DownloadStatusText(mirror, value, (long)progress["bytes"]!, (long)progress["total"]!);
                    });
                }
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

    /// <summary>Current download site host from the progress line, or null when absent/invalid.</summary>
    public static string? DownloadMirror(JObject progress)
    {
        if (progress["mirror"]?.Type != JTokenType.String) return null;
        var mirror = (string)progress["mirror"]!;
        if (mirror.Length is 0 or > 253 || Uri.CheckHostName(mirror) == UriHostNameType.Unknown) return null;
        return mirror;
    }

    public static string DownloadStatusText(string? mirror, double progress, long bytes, long total)
    {
        var detail = $"{progress:F0}%（{bytes / 1048576.0:F1} / {total / 1048576.0:F1} MiB）";
        return mirror is null or "github.com"
            ? $"正在从 GitHub 下载：{detail}"
            : $"正在通过 {mirror} 下载：{detail}";
    }
}
