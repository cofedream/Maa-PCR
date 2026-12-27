using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using MFAAvalonia.Pcr;
using ModelLocation = MFAAvalonia.Pcr.PcrLabyrinthModelSetup.ModelLocation;

internal static class LabyrinthModelSetupChecks
{
    private const string Current = """{"status":"current","model_source":"private","release":"r3_v3_a128_b128_dist4_s45","revision":"2fd05e149e3619721eaf29cc2920f5f55e08cb13","files":5,"golden_cases":7,"database_verified":true,"db_version":"202612111840","legacy_catalog_version":null,"units":310,"static_only_units":2}""";
    private const string Offline = """{"status":"failed","reason":"local_database_unavailable","hint":"private-file-should-not-appear"}""";
    private static int checks;

    private static void Check(bool valid, string message)
    {
        if (!valid) throw new InvalidOperationException("labyrinth_model_setup_" + message);
        checks++;
    }

    internal static void Run(string directory, string python)
    {
        checks = 0;
        string Calc(uint code, string status, string version="2.11.0") =>
            PcrLabyrinthModelSetup.DescribeCalculator(code, System.Text.Json.JsonSerializer.Serialize(new { version, status }), "secret-path");
        Check(Calc(0, "installed").Contains("已校验") && !Calc(0,"installed").Contains("试算通过")
            && Calc(0, "ready").Contains("试算通过") && Calc(0, "prepared").Contains("素材已准备"), "separate_calc_readiness");
        Check(Calc(1,"busy").Contains("正在使用") && Calc(1,"network").Contains("联网失败")
            && Calc(1,"database").Contains("初始化") && Calc(1,"resources").Contains("素材"), "calculator_failure_reasons");
        Check(!Calc(1,"ready").Contains("试算通过") && !Calc(0,"ready","2.10.0").Contains("试算通过")
            && !Calc(1,"secret-path").Contains("secret-path"),"calculator_version_and_privacy");
        var root = Path.Combine(Path.GetFullPath(directory), "model-setup", Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(Path.Combine(root, "scripts"));
        string Result(string? json, uint? exit = 0, ModelLocation location = ModelLocation.Private) =>
            PcrLabyrinthModelSetup.Describe(exit, json, Offline, location);
        var bundled = Current.Replace("\"private\"", "\"bundled\"");
        Check(Result(bundled, location: ModelLocation.Bundled).Contains("已匹配"), "bundled_verified");
        Check(!Result(bundled).Contains("已匹配") && !Result(Current, location: ModelLocation.Bundled).Contains("已匹配")
            && !Result(Current, location: ModelLocation.Missing).Contains("已匹配"), "current_location_must_match_verified_source");
        Check(!Result(bundled.Replace("\"files\":5", "\"files\":6"), location: ModelLocation.Bundled).Contains("已匹配")
            && !Result(bundled.Replace("\"current\"", "\"installed\""), 0, ModelLocation.Bundled).Contains("已匹配"),
            "bundled_files_never_installed_or_extended");
        Check(Result(Current).Contains("没有可用更新") && Result(Current).Contains("R3（2fd05e14）") && Result(Current).Contains("310 名角色"), "current");
        Check(Result(Current.Replace("\"files\":5", "\"files\":6").Replace("null", "\"202612111840\"")).Contains("已匹配"), "legacy_catalog");
        var installed = Current.Replace("\"current\"", "\"installed\"");
        Check(Result(installed).Contains("已恢复安装"), "recovered_private_install");
        Check(Result(bundled.Replace("\"current\"", "\"restored\""), 0, ModelLocation.Bundled).Contains("已自动回退"),
            "restored_bundle");
        var updated = Current.Replace("\"private\"", "\"updated\"").Replace("\"current\"", "\"updated\"")
            .Replace("r3_v3", "r10_v3").Replace("2fd05e14", "abcdef01");
        string Active(string json) => Result(json, location: ModelLocation.UpdateRecord);
        Check(Active(updated).Contains("已更新") && Active(updated).Contains("R10（abcdef01）")
            && Active(updated).Contains("已匹配 310 名角色"), "updated_record");
        Check(Active(updated.Replace("status\":\"updated", "status\":\"current")).Contains("没有可用更新"), "updated_current");
        Check(Active(updated.Replace("status\":\"updated", "status\":\"restored")).Contains("已自动回退"), "restored_previous_update");
        Check(!Result(updated, location: ModelLocation.Bundled).Contains("已匹配")
            && !Active(bundled).Contains("已匹配"), "active_record_source_mismatch");
        foreach (var invalid in new[] {
            updated.Replace("r10_v3", "r2_v3"), updated.Replace("r10_v3", "r03_v3"),
            updated.Replace("r10_v3", "r10000_v3"), updated.Replace("r10_v3", "r3_v4"),
            updated.Replace("r10_v3", "r3_v3/.."), updated.Replace("r10_v3", "r3_v3_" + new string('x', 64)),
            updated.Replace("abcdef01", "ABCDEF01"), updated.Replace("abcdef01", "abcdef0"),
            updated.Replace("\"files\":5", "\"files\":6"), updated.Replace("status\":\"updated", "status\":\"installed")
        }) Check(!Active(invalid).Contains("已匹配"), "malformed_update_identity");
        foreach (var invalid in new string?[] {
            null, "", "{}", "[{}]", Offline, Current + Current, new string('x', 4097),
            Current.Replace("\"model_source\":\"private\",", ""), Current.Replace("\"private\"", "\"untrusted\""),
            Current.Replace("2fd05e", "bad"), Current.Replace("r3_v3", "r2_v2"),
            Current.Replace("\"current\"", "\"ok\""), Current.Replace("\"files\":5", "\"files\":0"),
            Current.Replace("cases\":7", "cases\":6"), Current.Replace("cases\":7", "cases\":\"7\""),
            Current.Replace("true", "false"), Current.Replace("true", "\"true\""),
            Current.Replace("202612111840", "not-verified"), Current.Replace("310", "0"),
            Current.Replace("310", "310.5"), Current.Replace("units\":2", "units\":311"),
            Current.Replace("units\":2", "units\":-1"), Current.Replace("310", "0,\"units\":310")
        }) Check(!Result(invalid).Contains("已匹配"), "malformed_or_incomplete_result");
        Check(Result(Current, 1).Contains("角色数据库") && !Result(Current, 1).Contains("private-file"), "nonzero_exit_wins");
        Check(!Result(Current, null).Contains("已匹配"), "exit_unknown");
        Check(!PcrLabyrinthModelSetup.Describe(1, null, Offline.Replace("local_database_unavailable", "secret-path"), ModelLocation.Private)
            .Contains("secret-path"), "untrusted_error_hidden");

        foreach (var (reason, hint) in new[] {
            ("unavailable", "GitHub"), ("incompatible", "不兼容"), ("conflict", "重新检查"),
            ("failed", "安装"), ("rollback", "回退"), ("catalog_invalid", "上游模型版本"),
            ("index_invalid", "请使用原 Windows 用户，或将完整程序包解压到新目录")
        })
        {
            var message = PcrLabyrinthModelSetup.Describe(1, null,
                Offline.Replace("local_database_unavailable", "model_update_" + reason), ModelLocation.UpdateRecord);
            Check(message.Contains(hint) && !message.Contains("private-file") && !message.Contains("已匹配"), "update_error_" + reason);
        }
        Task.Run(async () =>
        {
            await CheckOwnership();
            await CheckBundled();
            if (OperatingSystem.IsWindows()) await CheckChild(root, python, installed);
        }).WaitAsync(TimeSpan.FromSeconds(40)).GetAwaiter().GetResult();
        Console.WriteLine($"labyrinth_model_setup_checks={checks} isolated=true");
    }

    private static async Task CheckOwnership()
    {
        var allowed = false;
        var exists = false;
        ModelLocation Locate() => exists ? ModelLocation.Private : ModelLocation.Missing;
        var calls = 0;
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var finished = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var setup = new PcrLabyrinthModelSetup(() => allowed, Locate, async token =>
        {
            calls++;
            started.TrySetResult();
            await finished.Task.WaitAsync(token);
            exists = true;
            return "已匹配";
        });
        Check(calls == 0 && setup.ActionText == "检查模型更新" && setup.Status.Contains("联网")
            && setup.Status.Contains("下载并校验") && setup.SourceText == "模型来源 · Flysky701/LimingjieNN", "no_automatic_install");
        await setup.PrepareAsync();
        Check(calls == 0 && !setup.Busy, "screen_or_owner_blocked");
        allowed = true;
        PcrProfileRunGate.UpdatePending = true;
        try { await setup.PrepareAsync(); Check(calls == 0, "active_update"); }
        finally { PcrProfileRunGate.UpdatePending = false; }
        Check(PcrSoftwareUpdateService.TryReserveModelSetup(), "update_reservation");
        try { await setup.PrepareAsync(); Check(calls == 0, "active_download"); }
        finally { PcrSoftwareUpdateService.ReleaseModelSetup(); }
        var first = setup.PrepareAsync();
        await started.Task.WaitAsync(TimeSpan.FromSeconds(5));
        Check(setup.Busy && PcrProfileRunGate.Busy && PcrProfileRunGate.StartBlocked && PcrProfileRunGate.HasRunningWork
            && !PcrSoftwareUpdateService.TryReserveModelSetup(), "blocks_game_and_updates");
        await setup.PrepareAsync();
        Check(calls == 1 && setup.Status.Contains("正在"), "double_click");
        finished.SetResult();
        await first;
        Check(!setup.Busy && !PcrProfileRunGate.Busy && setup.ActionText == "检查模型更新"
            && setup.SourceText == "本地模型 R3 · Flysky701/LimingjieNN", "release_after_success");
        await setup.PrepareAsync();
        Check(calls == 2, "verify_existing");
        var existing = new PcrLabyrinthModelSetup(() => true, Locate, _ =>
        {
            throw new InvalidOperationException("private-file-should-not-appear");
        });
        Check(existing.ActionText == "检查模型更新" && !existing.Status.Contains("已匹配"), "found_not_verified");
        exists = false;
        await existing.PrepareAsync();
        Check(!existing.Busy && !existing.Status.Contains("private-file") && existing.ActionText == "检查模型更新"
            && !PcrProfileRunGate.Busy, "refresh_location_after_failure");
        var waiting = new PcrLabyrinthModelSetup(() => true, () => ModelLocation.Missing, async token =>
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, token);
            return "unexpected";
        });
        var pending = waiting.PrepareAsync();
        await PcrLabyrinthOwner.StopForExitAsync().WaitAsync(TimeSpan.FromSeconds(5));
        await pending;
        Check(!waiting.Busy && !PcrProfileRunGate.Busy && PcrSoftwareUpdateService.TryReserveModelSetup(), "release_after_cancel");
        PcrSoftwareUpdateService.ReleaseModelSetup();
        var pendingCalculator = waiting.RunSetupAsync("准备中", async token =>
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, token);
            return "unexpected";
        }, true);
        Check(waiting.CalculatorBusy && waiting.CalculatorStatus == "准备中" && PcrProfileRunGate.StartBlocked, "calculator_owned");
        await PcrLabyrinthOwner.StopForExitAsync().WaitAsync(TimeSpan.FromSeconds(5));
        await pendingCalculator;
        Check(!waiting.Busy && !waiting.CalculatorBusy && !PcrProfileRunGate.Busy, "calculator_release");
    }

    private static async Task CheckBundled()
    {
        var location = ModelLocation.Bundled;
        var calls = 0;
        Task<string> Update(CancellationToken token)
        {
            calls++;
            return Task.FromResult("已匹配");
        }
        var setup = new PcrLabyrinthModelSetup(() => true, () => location, Update);
        Check(calls == 0 && setup.ActionText == "检查模型更新" && setup.SourceText == "内置模型 R3 · Flysky701/LimingjieNN"
            && setup.Status.Contains("无需检查更新") && setup.Status.Contains("联网检查并自动应用兼容版本") && !setup.Status.Contains("已匹配"), "bundled_available_not_verified");
        await setup.PrepareAsync();
        Check(calls == 1 && setup.Status == "已匹配" && setup.SourceText == "内置模型 R3 · Flysky701/LimingjieNN",
            "bundled_credit_after_verification");
        location = ModelLocation.UpdateRecord;
        var active = new PcrLabyrinthModelSetup(() => true, () => location, Update);
        Check(calls == 1 && active.Status.Contains("更新记录") && !active.Status.Contains("已匹配")
            && active.SourceText.Contains("Flysky701/LimingjieNN"), "record_presence_does_not_confirm_version");
        location = ModelLocation.Missing;
        var stale = new PcrLabyrinthModelSetup(() => true, () => location, Update);
        location = ModelLocation.Bundled;
        await stale.PrepareAsync();
        Check(calls == 2 && stale.SourceText == setup.SourceText && stale.ActionText == "检查模型更新", "appeared_bundle_takes_precedence");
    }

    private static async Task CheckChild(string root, string python, string installed)
    {
        var script = Path.Combine(root, "scripts", "prepare_labyrinth_model.py");
        async Task<string> Run(string body, CancellationToken token = default)
        {
            const string mode = "--update";
            File.WriteAllText(script, "import os,sys,time\nassert sys.argv[1:]==['" + mode
                + "','--check-database']\nassert not any(k.upper().startswith(('PCR_', 'MAA_')) and k.upper()!='PCR_DATA_DIR' for k in os.environ)\n" + body);
            return await PcrLabyrinthModelSetup.ExecuteAsync(root, python, token);
        }
        Check(PcrLabyrinthModelSetup.Locate(root) == ModelLocation.Missing, "absent");
        Directory.CreateDirectory(Path.Combine(root, "models", "limingjie", PcrLabyrinthModelSetup.Release));
        Check(PcrLabyrinthModelSetup.Locate(root) == ModelLocation.Private, "legacy_private_installation");
        Check((await Run("print('" + installed + "')")).Contains("已匹配"), "actual_recovery_argv");
        var success = "print('" + Current + "')\n";
        var variables = new[] { "PCR_DATA_DIR", "PCR_DATA_DIR_EXTRA", "PCR_SETUP_TEST_SECRET", "MAA_SETUP_TEST_SECRET" };
        var previous = Array.ConvertAll(variables, Environment.GetEnvironmentVariable);
        try
        {
            var dataRoot = Path.Combine(root, "隔离 角色库");
            Directory.CreateDirectory(dataRoot);
            File.WriteAllText(Path.Combine(dataRoot, "fixture.txt"), "synthetic");
            foreach (var name in variables) Environment.SetEnvironmentVariable(name, null);
            Environment.SetEnvironmentVariable("PcR_dAtA_DiR", dataRoot);
            for (var i = 1; i < variables.Length; i++) Environment.SetEnvironmentVariable(variables[i], "do-not-forward");
            string custom = "from pathlib import Path\nroot=Path(os.environ['PCR_DATA_DIR'])\n"
                + "assert root==Path.cwd()/'隔离 角色库' and (root/'fixture.txt').read_text()=='synthetic'\n";
            Check((await Run(custom + success)).Contains("已匹配"), "verify_preserves_only_custom_data_directory");
            Check((await Run(custom + "print('" + installed + "')")).Contains("已匹配"), "install_preserves_only_custom_data_directory");
            Environment.SetEnvironmentVariable("PCR_DATA_DIR", null);
            Check((await Run("assert 'PCR_DATA_DIR' not in os.environ\n" + success)).Contains("已匹配"), "unset_preserves_default_database_lookup");
        }
        finally
        {
            for (var i = 0; i < variables.Length; i++) Environment.SetEnvironmentVariable(variables[i], previous[i]);
        }
        Check((await Run(success)).Contains("已匹配"), "actual_update_argv");
        Check(!(await Run(success + "sys.exit(1)")).Contains("已匹配"), "failure_after_stdout");
        Check(!(await Run(success + success)).Contains("已匹配"), "multiple_reports");
        Check((await Run("print('" + Offline + "',file=sys.stderr)\nsys.exit(1)")).Contains("角色数据库"), "stderr_reason");
        Directory.CreateDirectory(Path.Combine(root, "assets", "labyrinth", "model", PcrLabyrinthModelSetup.Release));
        Check(PcrLabyrinthModelSetup.Locate(root) == ModelLocation.Bundled, "damaged_bundle_still_precedes_private_directory");
        var broken = Offline.Replace("local_database_unavailable", "bundled_model_invalid");
        var error = await Run("print('" + broken + "',file=sys.stderr)\nsys.exit(1)");
        Check(error.Contains("重新完整解压") && !error.Contains("下载") && !error.Contains("private-file"), "repair_unpack_only");
        Check(!(await Run(success)).Contains("已匹配"), "private_success_does_not_mask_corrupt_bundle");
        var bundled = success.Replace("\"private\"", "\"bundled\"");
        Check((await Run(bundled)).Contains("已匹配"), "bundled_update_argv");
        var updates = Directory.CreateDirectory(Path.Combine(root, "models", "limingjie", "updates"));
        File.WriteAllText(Path.Combine(updates.FullName, "active.bin"), "opaque-synthetic-record");
        Check(PcrLabyrinthModelSetup.Locate(root) == ModelLocation.UpdateRecord, "update_precedes_bundle");
        Check(!(await Run(bundled)).Contains("已匹配"), "stale_bundle_result");
        var active = success.Replace("\"private\"", "\"updated\"").Replace("2fd05e14", "abcdef01");
        Check((await Run(active)).Contains("R3（abcdef01）"), "selected_record_after_child_exit");
        using var deadline = new CancellationTokenSource(TimeSpan.FromMilliseconds(200));
        try { await Run("time.sleep(60)", deadline.Token); Check(false, "timeout"); }
        catch (OperationCanceledException) { Check(deadline.IsCancellationRequested, "child_cancelled"); }
    }
}
