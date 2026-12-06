using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Globalization;
using System.Linq;
using System.Text;
using System.Threading;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

/// <summary>
/// Resolves the emulator-native capture extras (MuMu 12, LDPlayer 9 or Androws)
/// for the selected ADB endpoint. It only reads the vendor installation files and
/// manager output; it never connects or sends input. The Labyrinth child receives
/// this config without a game package and binds the selected server's package
/// itself, so a stale or wrong package can never be smuggled in by the UI.
/// Every failure throws before Start; there is no silent fallback to another
/// capture scheme.
/// </summary>
internal static class PcrCaptureExtras
{
    internal static JObject Resolve(JObject binding)
    {
        var connection = binding["connection"];
        var adb = (string?)connection?["adb_path"]
            ?? throw new InvalidOperationException("模拟器原生截图：所选设备缺少 ADB 路径。");
        var serial = (string?)connection?["serial"]
            ?? throw new InvalidOperationException("模拟器原生截图：所选设备缺少串号。");
        if (!Path.IsPathFullyQualified(adb) || !File.Exists(adb))
            throw new InvalidOperationException("模拟器原生截图：所选 ADB 不是本机已有的模拟器安装内 adb.exe。");
        var full = Path.GetFullPath(adb);
        var directory = Path.GetDirectoryName(full)!;
        var candidates = new List<string>();
        if (IsMuMuAdb(full)) candidates.Add("mumu");
        if (IsLDPlayerDirectory(directory)) candidates.Add("ldplayer");
        if (full.Replace('\\', '/').IndexOf("/Androws/", StringComparison.OrdinalIgnoreCase) >= 0)
            candidates.Add("androws");
        return candidates.Count switch
        {
            0 => throw new InvalidOperationException(
                "模拟器原生截图：无法从所选设备识别模拟器（仅支持 MuMu 12／LDPlayer 9／Androws；LDPlayer/Androws 为预配置未测试路径）。"),
            1 => candidates[0] switch
            {
                "mumu" => MuMuExtras(full, serial),
                "ldplayer" => LDPlayerExtras(full, serial),
                _ => AndrowsExtras(full, serial)
            },
            _ => throw new InvalidOperationException(
                "模拟器原生截图：设备同时匹配多个模拟器特征，无法唯一识别，已在输入前停止。")
        };
    }

    // MuMu 12 installs its adb under shell/ (new layout) or nx_device/12.0/shell/
    // (legacy); bilibili variants keep the same shape.
    private static bool IsMuMuAdb(string adb)
    {
        var normalized = adb.Replace('\\', '/');
        return normalized.EndsWith("/shell/adb.exe", StringComparison.OrdinalIgnoreCase)
            || normalized.IndexOf("/nx_device/12.0/shell/adb.exe", StringComparison.OrdinalIgnoreCase) >= 0;
    }

    private static bool IsLDPlayerDirectory(string directory)
        => (File.Exists(Path.Combine(directory, "ldconsole.exe"))
            || File.Exists(Path.Combine(directory, "dnconsole.exe")))
           && File.Exists(Path.Combine(directory, "ldopengl64.dll"));

    // Pre-configured, untested: LDPlayer 9 exposes its renderer through
    // ldopengl64.dll; the instance index/PID come from ldconsole list2, matched
    // by the ADB serial (emulator-5554 or 127.0.0.1:5555 for index 0).
    private static JObject LDPlayerExtras(string adb, string serial)
    {
        var root = Path.GetDirectoryName(adb)!;
        var console = new[] { Path.Combine(root, "ldconsole.exe"), Path.Combine(root, "dnconsole.exe") }
            .FirstOrDefault(File.Exists)
            ?? throw new InvalidOperationException("LDPlayer 预配置方案：未找到 ldconsole.exe（该方案未测试）。");
        var library = Path.Combine(root, "ldopengl64.dll");
        if (!File.Exists(library))
            throw new InvalidOperationException("LDPlayer 预配置方案：未找到 ldopengl64.dll（该方案未测试）。");
        var index = LDPlayerIndex(serial)
            ?? throw new InvalidOperationException("LDPlayer 预配置方案：无法从 ADB 地址推导实例索引（该方案未测试）。");
        var pid = LDPlayerVBoxPid(console, index)
            ?? throw new InvalidOperationException("LDPlayer 预配置方案：未在实例列表中找到运行中的目标实例（该方案未测试）。");
        return new JObject { ["ld"] = new JObject {
            ["enable"] = true, ["path"] = root, ["lib"] = library,
            ["index"] = index, ["pid"] = pid } };
    }

    private static int? LDPlayerIndex(string serial)
    {
        const string emulator = "emulator-";
        if (serial.StartsWith(emulator, StringComparison.Ordinal)
            && int.TryParse(serial[emulator.Length..], NumberStyles.None, CultureInfo.InvariantCulture, out var device)
            && device >= 5554 && (device - 5554) % 2 == 0)
            return (device - 5554) / 2;
        var colon = serial.LastIndexOf(':');
        if (colon > 0 && int.TryParse(serial[(colon + 1)..], NumberStyles.None, CultureInfo.InvariantCulture, out var port)
            && port >= 5555 && (port - 5555) % 2 == 0)
            return (port - 5555) / 2;
        return null;
    }

    private static int? LDPlayerVBoxPid(string console, int index)
    {
        var output = ReadManagerOutput(console, new[] { "list2" }, Encoding.Latin1,
            "LDPlayer 预配置方案：无法运行 ldconsole.exe（该方案未测试）。",
            "LDPlayer 预配置方案：读取实例列表超时（该方案未测试）。",
            "LDPlayer 预配置方案：读取实例列表失败（该方案未测试）。");
        // list2: index,title,topHandle,bindHandle,androidStarted,pid,vboxPid
        foreach (var raw in output.Split('\n'))
        {
            var line = raw.Trim().TrimEnd('\r');
            if (line.Length == 0) continue;
            var fields = line.Split(',');
            if (fields.Length < 7
                || !int.TryParse(fields[0].Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var row)
                || row != index) continue;
            if (fields[4].Trim() != "1")
                throw new InvalidOperationException("LDPlayer 预配置方案：目标实例未进入 Android（该方案未测试）。");
            if (!int.TryParse(fields[5].Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var pid) || pid <= 0)
                continue;
            if (int.TryParse(fields[6].Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var vbox) && vbox > 0)
                return vbox;
        }
        return null;
    }

    // Pre-configured, untested: Androws identifies itself by its install path.
    private static JObject AndrowsExtras(string adb, string serial)
    {
        if (!serial.StartsWith("127.0.0.1:", StringComparison.Ordinal)
            && !serial.StartsWith("emulator-", StringComparison.Ordinal))
            throw new InvalidOperationException("Androws 预配置方案只支持本机 ADB 地址（该方案未测试）。");
        var normalized = adb.Replace('\\', '/');
        if (normalized.IndexOf("/Androws/", StringComparison.OrdinalIgnoreCase) < 0
            && normalized.IndexOf("/Tencent/Androws", StringComparison.OrdinalIgnoreCase) < 0)
            throw new InvalidOperationException("Androws 预配置方案：所选 ADB 不是 Androws 安装内的 adb.exe（该方案未测试）。");
        return new JObject { ["androws"] = new JObject { ["enable"] = true } };
    }

    // Resolve the local MuMu installation and instance that own this adb endpoint.
    // Every failure throws before controller creation, so a wrong/missing SDK or
    // instance never silently falls back to another capture backend.
    private static JObject MuMuExtras(string adb, string serial)
    {
        const string prefix = "127.0.0.1:";
        if (!serial.StartsWith(prefix, StringComparison.Ordinal)
            || !int.TryParse(serial[prefix.Length..], NumberStyles.None, CultureInfo.InvariantCulture, out var port))
            throw new InvalidOperationException("emulator-extras 截图方案只支持本机 MuMu（127.0.0.1:端口）。");
        var root = MuMuRoot(adb);
        var manager = new[] { Path.Combine(root, "nx_main", "MuMuManager.exe"),
                              Path.Combine(root, "shell", "MuMuManager.exe") }.FirstOrDefault(File.Exists)
            ?? throw new InvalidOperationException("emulator-extras 截图方案：未找到 MuMuManager.exe。");
        var sdk = new[] { Path.Combine(root, "nx_main", "sdk", "external_renderer_ipc.dll"),
                          Path.Combine(root, "shell", "sdk", "external_renderer_ipc.dll") }.FirstOrDefault(File.Exists)
            ?? throw new InvalidOperationException("emulator-extras 截图方案：未找到 external_renderer_ipc.dll。");
        var inventory = MuMuInventory(manager);
        var row = MuMuInstance(inventory, port);
        if (row["index"]?.Type != JTokenType.String
            || !int.TryParse((string?)row["index"], NumberStyles.None, CultureInfo.InvariantCulture, out var index)
            || index < 0)
            throw new InvalidOperationException("emulator-extras 截图方案：MuMu 实例编号无效。");
        // MuMu 12 v4 can report is_android_started=false while the instance is
        // actually usable (observed live: is_process_started=true,
        // player_state=start_finished, game in foreground). Accept the explicit
        // process + start_finished pair as equivalent readiness; a really
        // unavailable instance still fails closed in the capture path.
        if (!MuMuInstanceReady(row))
            throw new InvalidOperationException("emulator-extras 截图方案：MuMu 实例未就绪。");
        return new JObject { ["mumu"] = new JObject {
            ["enable"] = true, ["path"] = root, ["lib"] = sdk, ["index"] = index,
            ["app_cloned_index"] = 0 } };
    }

    // Match the MuMuManager inventory row for one ADB port. Several instances are
    // normal; the ADB serial selected in the device dropdown must map to exactly
    // one MuMu instance, and that row carries the index the extras config needs.
    // A missing or ambiguous match fails closed before Start.
    internal static JObject MuMuInstance(JObject inventory, int port)
    {
        var rows = inventory["index"] != null ? new[] { inventory }
            : inventory.Properties().Select(property => property.Value).OfType<JObject>().ToArray();
        var matches = rows.Where(row => (string?)row["adb_host_ip"] == "127.0.0.1"
            && row["adb_port"]?.Type == JTokenType.Integer
            && int.TryParse(row["adb_port"]!.ToString(), NumberStyles.None, CultureInfo.InvariantCulture, out var rowPort)
            && rowPort == port).ToArray();
        if (matches.Length != 1)
            throw new InvalidOperationException("emulator-extras 截图方案：所选 ADB 地址未匹配到唯一 MuMu 实例。");
        return matches[0];
    }

    // Readiness of one MuMuManager instance row: the process must be running and
    // error-free, and either Android is reported started or the manager already
    // finished the start sequence (MuMu 12 v4 can leave is_android_started=false
    // on a usable instance).
    internal static bool MuMuInstanceReady(JObject row)
        => row["error_code"]?.Type == JTokenType.Integer && (long)row["error_code"]! == 0
           && row["is_process_started"]?.Type == JTokenType.Boolean
           && (bool?)row["is_process_started"] == true
           && ((row["is_android_started"]?.Type == JTokenType.Boolean
                    && (bool?)row["is_android_started"] == true)
               || (string?)row["player_state"] == "start_finished");

    // <root>/nx_device/12.0/shell/adb.exe (old) and <root>/shell/adb.exe (new).
    internal static string MuMuRoot(string adbPath)
    {
        var normalized = Path.GetFullPath(adbPath).Replace('\\', '/');
        const string shell = "/shell/adb.exe";
        if (!normalized.EndsWith(shell, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("emulator-extras 截图方案需要 MuMu 安装内的 adb.exe。");
        var root = normalized[..^shell.Length];
        const string legacy = "/nx_device/12.0";
        if (root.EndsWith(legacy, StringComparison.OrdinalIgnoreCase))
            root = root[..^legacy.Length];
        if (!Directory.Exists(root))
            throw new InvalidOperationException("emulator-extras 截图方案：MuMu 安装目录不存在。");
        return root;
    }

    private static JObject MuMuInventory(string manager)
    {
        var output = ReadManagerOutput(manager, new[] { "info", "--vmindex", "all" }, Encoding.UTF8,
            "emulator-extras 截图方案：无法启动 MuMuManager。",
            "emulator-extras 截图方案：读取 MuMu 实例信息超时。",
            "emulator-extras 截图方案：MuMu 实例信息读取失败。");
        try
        {
            return JObject.Parse(output, new JsonLoadSettings
                { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
        }
        catch (Exception ex)
        {
            throw new InvalidOperationException("emulator-extras 截图方案：MuMu 实例信息无法解析。", ex);
        }
    }

    // Runs one short-lived vendor manager command (MuMuManager / ldconsole) with a
    // hard 5 second bound. Both pipes are read concurrently while the exit is
    // awaited, so a child that keeps its pipes open (or hangs) is killed when the
    // bound expires. This runs synchronously from Start, so it must never wait on
    // a hung child.
    private static string ReadManagerOutput(string executable, IReadOnlyList<string> arguments,
        Encoding? stdoutEncoding, string startFailureMessage, string timeoutMessage, string resultFailureMessage)
    {
        var info = new ProcessStartInfo(executable)
        {
            UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true,
            CreateNoWindow = true, StandardOutputEncoding = stdoutEncoding ?? Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };
        foreach (var argument in arguments) info.ArgumentList.Add(argument);
        using var process = Process.Start(info)
            ?? throw new InvalidOperationException(startFailureMessage);
        var output = process.StandardOutput.ReadToEndAsync();
        var error = process.StandardError.ReadToEndAsync();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        try
        {
            process.WaitForExitAsync(timeout.Token).GetAwaiter().GetResult();
            var stdout = output.WaitAsync(timeout.Token).GetAwaiter().GetResult();
            _ = error.WaitAsync(timeout.Token).GetAwaiter().GetResult();
            if (process.ExitCode != 0 || stdout.Length is 0 or > 1_000_000)
                throw new InvalidOperationException(resultFailureMessage);
            return stdout;
        }
        catch (OperationCanceledException ex) when (timeout.IsCancellationRequested)
        {
            KillBounded(process);
            throw new InvalidOperationException(timeoutMessage, ex);
        }
        catch
        {
            KillBounded(process);
            throw;
        }
    }

    private static void KillBounded(Process process)
    {
        try { if (!process.HasExited) process.Kill(true); }
        catch { }
        try { process.WaitForExit(5000); }
        catch { }
    }
}
