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
                return PcrText.T("pcr.software.update.service.installed_version");
            var version = (string)update!["version"]!;
            var trial = ShopTrialNumber(update["revision"], update["version"], manifest["preview_channel"]);
            if (trial != 0
                && (string?)manifest["status"] == "release_staging"
                && manifest["distribution_ready"]?.Type == JTokenType.Boolean
                && !(bool)manifest["distribution_ready"]!) return PcrText.T("pcr.software.update.service.installed_version_2", version, trial);
            return (string?)manifest["status"] == "local_ui_preview" ? version + "-ui-preview" : version;
        }
        catch { return PcrText.T("pcr.software.update.service.installed_version_3"); }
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
            ViewModel.PcrUpdateStatus = PcrText.T("pcr.software.update.service.refresh_recovery_state");
        ViewModel.RefreshPcrUpdateAvailability();
    }

    public static async Task CheckAsync(bool manual = true)
    {
        if (Interlocked.CompareExchange(ref operation, 1, 0) != 0) return;
        try
        {
            ViewModel.PcrUpdateChecking = true;
            ViewModel.PcrUpdateStatus = PcrText.T("pcr.software.update.service.check_async");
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
                ? PcrText.T("pcr.software.update.service.check_async_2", ViewModel.PcrLatestVersion)
                : IsShopTrialResponse(result) ? PcrText.T("pcr.software.update.service.check_async_4") : PcrText.T("pcr.software.update.service.check_async_3");
            Instances.RootViewModel.WindowUpdateInfo = ViewModel.PcrUpdateAvailable ? ViewModel.PcrUpdateStatus : "";
            Instances.RootViewModel.TempResourceUpdateAction = ViewModel.PcrUpdateAvailable
                ? () => _ = InstallOnlineAsync() : null;
            if (manual || ViewModel.PcrUpdateAvailable)
                ToastHelper.Info(PcrText.T("pcr.software.update.service.check_async_5"), ViewModel.PcrUpdateStatus);
        }
        catch (Exception ex)
        {
            ViewModel.PcrUpdateStatus = PcrText.T("pcr.software.update.service.check_async_6", ex.Message);
            if (manual && !shutdown.IsCancellationRequested) ToastHelper.Warn(PcrText.T("pcr.software.update.service.check_async_5"), ViewModel.PcrUpdateStatus);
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
            ViewModel.PcrUpdateStatus = PcrText.T("pcr.software.update.service.install_online_async");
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
        catch (OperationCanceledException) { ViewModel.PcrUpdateStatus = PcrText.T("pcr.software.update.service.install_online_async_2"); }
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
            ToastHelper.Warn(PcrText.T("pcr.software.update.service.check_async_5"), PcrText.T("pcr.software.update.service.install_local_async"));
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
            ViewModel.PcrUpdateStatus = PcrText.T("pcr.software.update.service.install_local_async_2");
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
        var kind = (string?)result["archive_kind"] == "delta" ? PcrText.T("pcr.software.update.service.local_package_summary") : PcrText.T("pcr.software.update.service.local_package_summary_2");
        return PcrText.T("pcr.software.update.service.local_package_summary_3", kind, result["current_version"], result["version"]);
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
            ToastHelper.Warn(PcrText.T("pcr.software.update.service.check_async_5"), PcrText.T("pcr.software.update.service.confirm_install_async"));
            return false;
        }
        var result = await SukiMessageBox.ShowDialog(new SukiMessageBoxHost
        {
            Content = recovery
                ? PcrText.T("pcr.software.update.service.confirm_install_async_2")
                : (packageSummary == null ? "" : packageSummary + "\n\n")
                  + PcrText.T("pcr.software.update.service.confirm_install_async_3"),
            ActionButtonsPreset = SukiMessageBoxButtons.YesNo,
            IconPreset = SukiMessageBoxIcons.Information
        }, new SukiMessageBoxOptions { Title = recovery ? PcrText.T("pcr.software.update.service.confirm_install_async_5") : PcrText.T("pcr.software.update.service.confirm_install_async_4") });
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
            ViewModel.PcrUpdateStatus = PcrText.T("pcr.software.update.service.launch_installer_async");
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
                "download" => PcrText.T("pcr.software.update.service.report_failure"),
                "inspect" => PcrText.T("pcr.software.update.service.report_failure_2"),
                "launch" or "recover" => PcrText.T("pcr.software.update.service.report_failure_3"),
                _ => PcrText.T("pcr.software.update.service.report_failure_4")
            };
            message += "\n" + PcrText.T("pcr.software.update.service.report_failure_5", step);
            if (ex.Data["update_log"] is string log)
                message += "\n" + PcrText.T("pcr.software.update.service.report_failure_6", log);
        }
        ViewModel.PcrUpdateStatus = message;
        ToastHelper.Warn(PcrText.T("pcr.software.update.service.check_async_5"), ViewModel.PcrUpdateStatus);
        RefreshRecoveryState();
    }

    public static string FailureMessage(string error) => error switch
    {
        "archive_manifest_missing" => PcrText.T("pcr.software.update.service.failure_message"),
        "BadZipFile" => PcrText.T("pcr.software.update.service.failure_message_2"),
        "update_not_newer" => PcrText.T("pcr.software.update.service.failure_message_3"),
        "patch_base_or_target_mismatch" => PcrText.T("pcr.software.update.service.failure_message_4"),
        "payload_hash_mismatch" => PcrText.T("pcr.software.update.service.failure_message_5"),
        "archive_hash_mismatch" or "download_hash_mismatch" or "download_size_mismatch" => PcrText.T("pcr.software.update.service.failure_message_6"),
        "update_archive_changed" => PcrText.T("pcr.software.update.service.failure_message_7"),
        "task_owner_busy_update_not_started" => PcrText.T("pcr.software.update.service.confirm_install_async"),
        "previous_update_incomplete" => PcrText.T("pcr.software.update.service.failure_message_8"),
        _ => PcrText.T("pcr.software.update.service.failure_message_9", error)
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
                            ? PcrText.T("pcr.software.update.service.read_progress_async")
                            : PcrText.T("pcr.software.update.service.read_progress_async_2", value.ToString("F0", CultureInfo.CurrentCulture),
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
