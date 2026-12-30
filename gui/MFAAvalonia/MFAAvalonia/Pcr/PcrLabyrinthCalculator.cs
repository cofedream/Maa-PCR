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
    private static string Unknown => PcrText.T("未能确认精算组件状态，仍可使用 R3。");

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
            CalculatorStatus = PcrText.T("没有找到公会战配置中的本机程序。可导入官方压缩包或下载。");
            return Task.CompletedTask;
        }
    }

    internal Task PrepareCalculatorAsync(string action, string? path = null)
    {
        var progress = action switch
        {
            "download" => PcrText.T("正在检查本机程序。需要时将从 GitHub 下载并校验。"),
            "reuse" => PcrText.T("正在校验公会战使用的程序，原文件和设置保持不变。"),
            "import" => PcrText.T("正在校验本地压缩包，导入程序无需联网。"),
            "trial" => PcrText.T("使用借用角色试算 3 次。首次准备国服素材可能需要几分钟。"),
            "assets" => PcrText.T("正在启动计算器，准备难度 5 的角色和关卡素材。"),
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
                "installed" => PcrText.T("程序已校验。先试算，首次冲分建议提前准备难度 5 素材。"),
                "prepared" => PcrText.T("难度 5 常用角色和关卡素材已准备，试算通过。其他关卡仍可能需要联网。"),
                "ready" => PcrText.T("试算通过，3 次借用角色模拟均返回有效结果。实战会另行核对练度。"),
                _ => Unknown
            };
            return status switch
            {
                "missing" => PcrText.T("尚未安装。可下载安装、离线导入或复用公会战程序。"),
                "database" => PcrText.T("请先在 Maa-PCR 初始化本机角色资料。"),
                "model" => PcrText.T("R3 模型与角色资料不匹配，请先检查模型更新。"),
                "busy" => PcrText.T("计算器正在使用，请等当前模拟结束后重试。"),
                "network" => PcrText.T("联网失败，可稍后重试或导入官方压缩包。"),
                "invalid" => PcrText.T("未通过校验，请使用官方 v2.11.0 Windows x64 完整包，检查目录权限和剩余空间。"),
                "resources" => PcrText.T("试算未通过。请核对程序、国服资料和网络，素材未补齐时使用 R3。"),
                _ => Unknown
            };
        }
        catch (Exception) { return Unknown; }
    }
}
