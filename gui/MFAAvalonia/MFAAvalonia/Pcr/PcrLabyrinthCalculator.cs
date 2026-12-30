using System;
using System.IO;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using CommunityToolkit.Mvvm.Input;
using MFAAvalonia.Helper;

namespace MFAAvalonia.Pcr;

public sealed partial class PcrLabyrinthModelSetup
{
    private const string Bootstrap = "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('pcr_maa.labyrinth.calculator_setup',run_name='__main__')";
    private static string Unknown => PcrText.T("pcr.labyrinth.calculator.unknown");

    [RelayCommand]
    private void CancelCalculator()
    {
        if (CalculatorBusy) current?.Cancel.Cancel();
    }

    [RelayCommand]
    internal Task CalculatorAsync(string action)
    {
        if (action != "reuse") return PrepareCalculatorAsync(action);
        try { return PrepareCalculatorAsync(action, PcrClanTrialCalculator.ExecutableForReuse(AppPaths.ConfigDirectory)); }
        catch (Exception)
        {
            CalculatorStatus = PcrText.T("pcr.labyrinth.calculator.calculator_async");
            return Task.CompletedTask;
        }
    }

    internal Task PrepareCalculatorAsync(string action, string? path = null)
    {
        var progress = action switch
        {
            "download" => PcrText.T("pcr.labyrinth.calculator.prepare_calculator_async"),
            "reuse" => PcrText.T("pcr.labyrinth.calculator.prepare_calculator_async_2"),
            "import" => PcrText.T("pcr.labyrinth.calculator.prepare_calculator_async_3"),
            "trial" => PcrText.T("pcr.labyrinth.calculator.prepare_calculator_async_4"),
            "assets" => PcrText.T("pcr.labyrinth.calculator.prepare_calculator_async_5"),
            _ => throw new ArgumentException(nameof(action))
        };
        var assets = action == "assets"
            ? new Progress<string>(message => { if (CalculatorBusy) CalculatorStatus = message; }) : null;
        return RunSetupAsync(progress, token =>
        {
            var root = Repository();
            PcrRuntimePaths.RequireUpdateComplete(AppContext.BaseDirectory, root);
            return ExecuteCalculatorAsync(root, PcrRuntimePaths.ResolvePython(root), action, path, token, assets);
        }, true, assets == null ? null : 2700);
    }

    internal static Task<string> ExecuteCalculatorAsync(string root, string python, string action, string? path, CancellationToken token,
        IProgress<string>? assets = null)
    {
        string[] args = ["-c", Bootstrap, Path.Combine(root, "src"), action];
        if (path != null) args = [.. args, path];
        return ExecuteChildAsync(root, python, args, DescribeCalculator, Unknown, token, assets);
    }

    internal static string DescribeCalculator(uint? code, string? output, string? error)
    {
        if (code is not (0 or 1) || output == null) return Unknown;
        try
        {
            using var json = JsonDocument.Parse(output);
            var data = json.RootElement;
            if (data.GetProperty("version").GetString() != "2.11.0") return Unknown;
            var status = data.GetProperty("status").GetString();
            if (code == 0) return status switch
            {
                "installed" => PcrText.T("pcr.labyrinth.calculator.describe_calculator"),
                "prepared" => PcrText.T("pcr.labyrinth.calculator.describe_calculator_2"),
                "ready" => PcrText.T("pcr.labyrinth.calculator.describe_calculator_3"),
                _ => Unknown
            };
            return status switch
            {
                "missing" => PcrText.T("pcr.labyrinth.calculator.describe_calculator_4"),
                "database" => PcrText.T("pcr.labyrinth.calculator.describe_calculator_5"),
                "model" => PcrText.T("pcr.labyrinth.calculator.describe_calculator_6"),
                "busy" => PcrText.T("pcr.labyrinth.calculator.describe_calculator_7"),
                "network" => PcrText.T("pcr.labyrinth.calculator.describe_calculator_8"),
                "invalid" => PcrText.T("pcr.labyrinth.calculator.describe_calculator_9"),
                "resources" => PcrText.T("pcr.labyrinth.calculator.describe_calculator_10"),
                _ => Unknown
            };
        }
        catch (Exception) { return Unknown; }
    }
}
