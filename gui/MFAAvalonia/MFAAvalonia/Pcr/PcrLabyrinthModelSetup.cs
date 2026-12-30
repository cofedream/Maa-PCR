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
    private static string InvalidResult => PcrText.T("pcr.labyrinth.model.setup.invalid_result");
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
    [ObservableProperty] private string calculatorStatus = PcrText.T("pcr.labyrinth.model.setup.pcr_labyrinth_model_setup");
    [ObservableProperty, NotifyPropertyChangedFor(nameof(ActionText))]
    private bool calculatorBusy;
    public string ActionText => Busy && !CalculatorBusy ? PcrText.T("pcr.labyrinth.model.setup.action_text_2") : PcrText.T("pcr.labyrinth.model.setup.action_text");
    public string SourceText => location switch
    {
        ModelLocation.Bundled => PcrText.T("pcr.labyrinth.model.setup.source_text"),
        ModelLocation.Private => PcrText.T("pcr.labyrinth.model.setup.source_text_2"),
        _ => PcrText.T("pcr.labyrinth.model.setup.source_text_3")
    };

    internal PcrLabyrinthModelSetup(TaskQueueViewModel owner)
        : this(() => owner.IsLabyrinthProfile && owner.CanEditPcrTarget
                && owner.LabyrinthSettings.UseBattleModel && !PcrFormalPreflight.SettingsOnly,
            () => Locate(Repository()), RunAsync)
    {
        if (File.Exists(Path.Combine(Repository(), ".runtime", "labyrinth-calculator", "2.11.0", "PCRCalculatorServer.exe")))
            CalculatorStatus = PcrText.T("pcr.labyrinth.model.setup.pcr_labyrinth_model_setup_2");
    }

    internal PcrLabyrinthModelSetup(Func<bool> canStart, Func<ModelLocation> locate, Func<CancellationToken, Task<string>> run)
    {
        this.canStart = canStart;
        this.locate = locate;
        this.run = run;
        location = locate();
        Status = location switch
        {
            ModelLocation.Missing => PcrText.T("pcr.labyrinth.model.setup.pcr_labyrinth_model_setup_3"),
            ModelLocation.UpdateRecord => PcrText.T("pcr.labyrinth.model.setup.pcr_labyrinth_model_setup_4"),
            _ => PcrText.T("pcr.labyrinth.model.setup.pcr_labyrinth_model_setup_5")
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
        PcrText.T("pcr.labyrinth.model.setup.prepare_async"), run, false);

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
                Report(PcrText.T("pcr.labyrinth.model.setup.run_setup_async"));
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
            Report(PcrProfileRunGate.ShutdownPending ? PcrText.T("pcr.labyrinth.model.setup.run_setup_async_2") : PcrText.T("pcr.labyrinth.model.setup.run_setup_async_3"));
        }
        catch (Exception) { Report(PcrText.T("pcr.labyrinth.model.setup.run_setup_async_4")); }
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
        catch (InvalidOperationException) { return PcrText.T("pcr.labyrinth.model.setup.run_async"); }
        if (!File.Exists(Path.Combine(root, Script))) return PcrText.T("pcr.labyrinth.model.setup.run_async_2");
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
                        assets.Report(PcrText.T("pcr.labyrinth.model.setup.execute_child_async", done, total));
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
                "updated" => PcrText.T("pcr.labyrinth.model.setup.describe"),
                "restored" => PcrText.T("pcr.labyrinth.model.setup.describe_2"),
                "installed" => PcrText.T("pcr.labyrinth.model.setup.describe_3"),
                _ => PcrText.T("pcr.labyrinth.model.setup.describe_4")
            };
            return PcrText.T("pcr.labyrinth.model.setup.describe_5", outcome, release.Split('_')[0].ToUpperInvariant(), revision[..8], Count("units"));
        }
        catch (JsonException) { return InvalidResult; }
    }

    private static string Explain(string? reason) => reason?.Split(':')[0] switch
    {
        "bundled_model_invalid" => PcrText.T("pcr.labyrinth.model.setup.explain"),
        "local_database_unavailable" => PcrText.T("pcr.labyrinth.model.setup.explain_2"),
        "model_not_installed" => PcrText.T("pcr.labyrinth.model.setup.explain_3"),
        "model_update_incompatible" => PcrText.T("pcr.labyrinth.model.setup.explain_4"),
        "model_update_index_invalid" => PcrText.T("pcr.labyrinth.model.setup.explain_5"),
        "model_update_conflict" => PcrText.T("pcr.labyrinth.model.setup.explain_6"),
        "model_update_failed" => PcrText.T("pcr.labyrinth.model.setup.explain_7"),
        "model_update_rollback" => PcrText.T("pcr.labyrinth.model.setup.explain_8"),
        "model_update_catalog_invalid" => PcrText.T("pcr.labyrinth.model.setup.explain_9"),
        "PermissionError" or "model_file_unreadable" => PcrText.T("pcr.labyrinth.model.setup.explain_10"),
        "model_digest_mismatch" => PcrText.T("pcr.labyrinth.model.setup.explain_11"),
        "model_runtime_check_failed" => PcrText.T("pcr.labyrinth.model.setup.explain_12"),
        "model_update_unavailable" or "URLError" or "HTTPError" or "TimeoutError" or "unexpected_download_response" or "model_download_redirect_refused"
            => PcrText.T("pcr.labyrinth.model.setup.explain_13"),
        _ => PcrText.T("pcr.labyrinth.model.setup.explain_14")
    };
}
