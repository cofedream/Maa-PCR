using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

// A single-session read command, never a controller or authority to send input.
internal sealed class PcrMuMuCapture
{
    private readonly PcrMuMuDisplay.Mapping display;
    private readonly string[] command;
    internal const string Variable = "PCR_MUMU_CAPTURE";

    internal static IReadOnlyDictionary<string, string?> EnvironmentFor(bool enabled) =>
        new Dictionary<string, string?>(PcrNetworkProxy.DirectEnvironment(), StringComparer.OrdinalIgnoreCase)
            { [Variable] = enabled ? "1" : null };

    private static string Python(string root) => Path.Combine(root, "runtime", "python", "python.exe");
    private static string Script(string root) => Path.Combine(root, "src", "pcr_maa", "mumu_capture.py");

    private PcrMuMuCapture(string root, PcrMuMuDisplay.Mapping mapping, string pid, string start, bool native)
    {
        display = mapping;
        var logical = mapping.Logical.ToString(CultureInfo.InvariantCulture);
        command = native
            ? [Path.Combine(root, "runtime", "capture", "PcrMuMuFrame.exe"), logical, pid, start]
            : [Python(root), "-I", "-S", "-B", Script(root), logical, pid, start];
    }

    internal string Options(PcrMuMuDisplay.Mapping mapping)
    {
        if (display != mapping) throw new InvalidOperationException("MuMu capture mapping changed");
        var options = JObject.Parse(PcrMuMuDisplay.StandardOptions(mapping));
        options["command"]!["ScreencapRawWithGzip"] = new JArray(command);
        return options.ToString(Formatting.None);
    }

    internal static PcrMuMuCapture? Parse(string root, PcrMuMuDisplay.Mapping mapping, string reply)
    {
        const string prefix = "native ";
        bool native = reply.StartsWith(prefix, StringComparison.Ordinal);
        var fields = (native ? reply[prefix.Length..] : reply).Split(' ');
        if (mapping.Logical is < 1 or > 255 || mapping.Physical == "0" || mapping.Basis != "viewport_verified"
            || fields.Length != 2 || !uint.TryParse(fields[0], NumberStyles.None, CultureInfo.InvariantCulture, out var pid)
            || !ulong.TryParse(fields[1], NumberStyles.None, CultureInfo.InvariantCulture, out var start)
            || pid == 0 || start == 0 || fields[0] != pid.ToString(CultureInfo.InvariantCulture)
            || fields[1] != start.ToString(CultureInfo.InvariantCulture)) return null;
        return new(root, mapping, fields[0], fields[1], native);
    }

    internal static async Task<PcrMuMuCapture?> ProbeAsync(string root, JObject binding,
        PcrMuMuDisplay.Mapping mapping, CancellationToken cancel, Action<Action> launch)
    {
        var package = (string?)(binding["controller"] ?? binding["mumu"])?["app_package"];
        if (package != PcrMuMuDisplay.Package || mapping.Logical is < 1 or > 255 || mapping.Physical == "0"
            || mapping.Basis != "viewport_verified" || !File.Exists(Python(root)) || !File.Exists(Script(root))) return null;
        PcrMuMuDisplay.RequireTransport(binding);
        // Only send the selected transport and verified display. The probe never sees the profile.
        var request = new JObject {
            ["adb_path"] = (string?)binding["connection"]!["adb_path"],
            ["serial"] = (string?)binding["connection"]!["serial"],
            ["app_package"] = package, ["logical"] = mapping.Logical, ["physical"] = mapping.Physical
        };
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancel);
        deadline.CancelAfter(TimeSpan.FromSeconds(12));
        var child = new PcrWindowsChild();
        try
        {
            launch(() => child.StartWithEnvironment(Python(root), root, EnvironmentFor(true),
                "-I", "-S", "-B", Script(root), "--probe"));
            await child.Send(request.ToString(Formatting.None)).WaitAsync(deadline.Token);
            await Task.WhenAll(child.StdoutCompletion, child.StderrCompletion).WaitAsync(deadline.Token);
            while (!child.Exited) await Task.Delay(10, deadline.Token);
            if (child.ExitCode != 0 || !child.Lines.Reader.TryRead(out var line) || line.Error
                || child.Lines.Reader.TryRead(out _)) return null;
            return Parse(root, mapping, line.Text);
        }
        catch (OperationCanceledException) when (!cancel.IsCancellationRequested) { return null; }
        catch (Exception ex) when (ex is IOException or System.ComponentModel.Win32Exception) { return null; }
        finally
        {
            // A timed-out probe must be gone before the owner may open another transport.
            await Task.Run(child.Dispose);
        }
    }
}

