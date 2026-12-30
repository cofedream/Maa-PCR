using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Runtime.CompilerServices;

[assembly: InternalsVisibleTo("PcrLabyrinthCredentials.Tests")]
namespace MFAAvalonia.Pcr;

internal sealed record PcrRootCheckResult(string Code, string Message) {
    internal const string Rooted = "rooted";
    internal const string RootUnavailable = "device_token_root_unavailable";
    internal const string AdbMissing = "device_token_adb_missing";
    internal const string Timeout = "root_check_timeout";
    internal const string Failed = "root_check_failed";
}

// Mirrors the worker's device-token root acquisition (adb shell id -> adb root
// -> wait-for-device -> adb shell id) so selecting the root-backed login mode
// gives immediate feedback. The worker still repeats the same check at start.
internal static class PcrLabyrinthRootCheck {
    private static readonly TimeSpan ShellTimeout = TimeSpan.FromSeconds(10);
    private static readonly TimeSpan RootTimeout = TimeSpan.FromSeconds(20);

    internal static async Task<PcrRootCheckResult> RunAsync(string adbPath, string serial, CancellationToken token) {
        try {
            var first = await RunAdbAsync(adbPath, serial, new[] { "shell", "id" }, ShellTimeout, token);
            if (IsRoot(first.Output))
                return new(PcrRootCheckResult.Rooted, PcrText.T("已检测到模拟器 root 权限；开始任务时仍会再次检查。"));
            if (first.ExitCode != 0 || !Regex.IsMatch(first.Output ?? string.Empty, @"\buid=[0-9]+\b",
                    RegexOptions.CultureInvariant))
                return new(PcrRootCheckResult.Failed,
                    PcrText.T("无法通过 ADB 检查模拟器 root 权限；请确认模拟器已启动并已正确选择 ADB 目标。"));
            var root = await RunAdbAsync(adbPath, serial, new[] { "root" }, RootTimeout, token);
            if (root.ExitCode != 0)
                return new(PcrRootCheckResult.RootUnavailable, RootUnavailableMessage);
            await RunAdbAsync(adbPath, serial, new[] { "wait-for-device" }, RootTimeout, token);
            var check = await RunAdbAsync(adbPath, serial, new[] { "shell", "id" }, ShellTimeout, token);
            return IsRoot(check.Output)
                ? new(PcrRootCheckResult.Rooted, PcrText.T("已检测到模拟器 root 权限；开始任务时仍会再次检查。"))
                : new(PcrRootCheckResult.RootUnavailable, RootUnavailableMessage);
        } catch (OperationCanceledException) when (token.IsCancellationRequested) {
            throw;
        } catch (Win32Exception) {
            return new(PcrRootCheckResult.AdbMissing,
                PcrText.T("未找到可用的 ADB 程序，无法检查模拟器 root 权限；请检查设备绑定。"));
        } catch (FileNotFoundException) {
            return new(PcrRootCheckResult.AdbMissing,
                PcrText.T("未找到可用的 ADB 程序，无法检查模拟器 root 权限；请检查设备绑定。"));
        } catch (TimeoutException) {
            return new(PcrRootCheckResult.Timeout,
                PcrText.T("检查模拟器 root 权限超时；请检查模拟器状态后重试。开始任务时仍会再次检查。"));
        } catch (Exception) {
            return new(PcrRootCheckResult.Failed,
                PcrText.T("检查模拟器 root 权限未完成；请稍后重试。开始任务时仍会再次检查。"));
        }
    }

    private static string RootUnavailableMessage =>
        PcrText.T("无法获得模拟器的 root 权限；请在模拟器设置里开启 root 后重试。");

    private static bool IsRoot(string? output) => !string.IsNullOrEmpty(output)
        && Regex.IsMatch(output, @"\buid=0\b", RegexOptions.CultureInvariant);

    private static async Task<(int ExitCode, string Output)> RunAdbAsync(string adbPath, string serial,
        IReadOnlyList<string> arguments, TimeSpan timeout, CancellationToken token) {
        token.ThrowIfCancellationRequested();
        var start = new ProcessStartInfo {
            FileName = adbPath, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        start.ArgumentList.Add("-s");
        start.ArgumentList.Add(serial);
        foreach (var argument in arguments) start.ArgumentList.Add(argument);
        using var process = new Process { StartInfo = start };
        if (!process.Start()) throw new InvalidOperationException("adb 未能启动。");
        try {
            var stdout = process.StandardOutput.ReadToEndAsync();
            var stderr = process.StandardError.ReadToEndAsync();
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
            deadline.CancelAfter(timeout);
            try {
                await process.WaitForExitAsync(deadline.Token);
            } catch (OperationCanceledException) {
                try { if (!process.HasExited) process.Kill(entireProcessTree: true); } catch { }
                if (token.IsCancellationRequested) throw;
                throw new TimeoutException();
            }
            var output = await stdout;
            _ = await stderr;
            return (process.ExitCode, output);
        } finally {
            try { if (!process.HasExited) process.Kill(entireProcessTree: true); } catch { }
        }
    }
}
