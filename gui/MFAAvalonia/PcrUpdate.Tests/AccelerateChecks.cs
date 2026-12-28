using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Reflection;
using MFAAvalonia.Configuration;
using MFAAvalonia.Pcr;
using MFAAvalonia.ViewModels.UsersControls.Settings;
using Newtonsoft.Json.Linq;

/// <summary>
/// Offline GUI/updater contract checks for GitHub acceleration settings and
/// messages. No Avalonia application, device, network or game input is used.
/// </summary>
internal static class AccelerateChecks
{
    // Shared with tests/test_player_github_accelerate.py so both validators
    // agree on the same representative literals.
    internal static readonly string[] ValidPrefixes =
    {
        "https://gh-proxy.com/",
        "https://mirror.example/gh/",
        "https://gh-proxy.com:443/",
        "https://GH-PROXY.COM/",
        "https://[2606:4700::1]/",
        "https://[2606:4700::1]:443/",
        "https://8.8.8.8/",
        "https://192.0.0.9/",
        "https://[::ffff:8.8.8.8]/"
    };

    internal static readonly string[] InvalidPrefixes =
    {
        "http://gh-proxy.com/",
        "https:///",
        "https://gh-proxy.com",
        "https://gh-proxy.com/gh",
        "https://gh-proxy.com/a/b/",
        "https://gh-proxy.com//",
        "https://gh-proxy.com/./",
        "https://gh-proxy.com/../",
        "https://gh-proxy.com:8443/",
        "https://gh-proxy.com./",
        "https://localhost/",
        "https://sub.localhost/",
        "https://127.0.0.1/",
        "https://[::1]/",
        "https://10.0.0.1/",
        "https://192.168.1.1/",
        "https://172.16.0.1/",
        "https://172.31.255.255/",
        "https://169.254.1.1/",
        "https://[fe80::1]/",
        "https://0.0.0.0/",
        "https://[::]/",
        "https://224.0.0.1/",
        "https://[ff02::1]/",
        "https://240.0.0.1/",
        "https://192.0.2.1/",
        "https://198.51.100.1/",
        "https://203.0.113.1/",
        "https://[::ffff:127.0.0.1]/",
        "https://127.1/",
        "https://2130706433/",
        "https://0x7f000001/",
        "https://user:pass@gh-proxy.com/",
        "https://user@gh-proxy.com/",
        "https://gh-proxy.com/?x=1",
        "https://gh-proxy.com/#x",
        "https://gh-proxy.com\\mal/",
        " https://gh-proxy.com/"
    };

    internal static int Run()
    {
        var count = 0;
        void Require(bool value, string test)
        {
            if (!value) throw new InvalidOperationException("accelerate_checks:" + test);
            count++;
        }

        Require(ConfigurationKeys.UpdateAccelerateMode == "UpdateAccelerateMode"
            && ConfigurationKeys.UpdateAcceleratePrefixes == "UpdateAcceleratePrefixes",
            "accelerate_configuration_keys");

        CheckConfigureAccelerate(Require);
        CheckPrefixValidation(Require);
        CheckPreferredLabel(Require);
        CheckProgressAndStatus(Require);
        CheckProxyWhitelist(Require);
        CheckFailureMessages(Require);
        return count;
    }

    private static void CheckConfigureAccelerate(Action<bool, string> require)
    {
        var configure = typeof(PcrSoftwareUpdateService).GetMethod("ConfigureAccelerate",
            BindingFlags.Static | BindingFlags.NonPublic);
        require(configure is not null, "configure_accelerate_is_internal_static");
        var modeType = typeof(VersionUpdateSettingsUserControlModel.UpdateAccelerateMode);
        object Mode(string name) => Enum.Parse(modeType, name);
        void Invoke(ProcessStartInfo start, string command, object mode, string? prefixes) =>
            configure!.Invoke(null, new object?[] { start, command, mode, prefixes });

        // Local inspection, installation and recovery never send acceleration flags.
        foreach (var command in new[] { "check", "inspect", "launch", "worker", "recover" })
        {
            var start = new ProcessStartInfo();
            Invoke(start, command, Mode("Auto"), "https://mirror.example/");
            require(start.ArgumentList.Count == 0, command + "_receives_no_accelerate_arguments");
        }

        // Every download explicitly sends its mode; the legacy Python default is never.
        foreach (var (name, expected) in new[] {
            ("Auto", "auto"), ("Always", "always"), ("Never", "never") })
        {
            var start = new ProcessStartInfo();
            Invoke(start, "download", Mode(name), "");
            require(start.ArgumentList.SequenceEqual(new[] { "--accelerate", expected }),
                "download_always_sends_explicit_mode:" + expected);
        }

        var normalized = new ProcessStartInfo();
        Invoke(normalized, "download", Mode("Always"),
            "  https://mirror.example/  \r\n\r\n https://mirror.example/gh/\n");
        require(normalized.ArgumentList.SequenceEqual(new[] {
            "--accelerate", "always", "--accelerate-prefix", "https://mirror.example/",
            "--accelerate-prefix", "https://mirror.example/gh/" }),
            "download_prefixes_are_trimmed_and_repeated_per_line");

        var blank = new ProcessStartInfo();
        Invoke(blank, "download", Mode("Auto"), " \r\n\t\n ");
        require(blank.ArgumentList.SequenceEqual(new[] { "--accelerate", "auto" }),
            "blank_prefixes_do_not_add_prefix_arguments");

        var duplicated = new ProcessStartInfo();
        Invoke(duplicated, "download", Mode("Auto"),
            string.Join("\n", Enumerable.Repeat("https://mirror.example/", 40)));
        require(duplicated.ArgumentList.SequenceEqual(new[] {
            "--accelerate", "auto", "--accelerate-prefix", "https://mirror.example/" }),
            "duplicate_lines_do_not_multiply_command_line_arguments");

        try
        {
            Invoke(new ProcessStartInfo(), "download", Mode("Auto"),
                "https://mirror.example/\nhttp://bad.example/");
            throw new InvalidOperationException("accelerate_checks:invalid_prefix_accepted");
        }
        catch (TargetInvocationException error)
            when (error.InnerException is InvalidOperationException failure
                && failure.Message.Contains("第 2 行")
                && (string?)failure.Data["update_error_code"] == "invalid_accelerate_prefix")
        {
            require(true, "invalid_prefix_blocks_download_with_line_number_and_error_code");
        }

        // The command line stays far below the Windows CreateProcess limit.
        var longest = "https://" + new string('a', 240) + ".example/"
            + new string('b', PcrSoftwareUpdateService.MaxAcceleratePrefixLength - 8 - 248 - 2) + "/";
        require(longest.Length == PcrSoftwareUpdateService.MaxAcceleratePrefixLength
            && PcrSoftwareUpdateService.ValidateAcceleratePrefix(longest) is null,
            "longest_allowed_prefix_is_accepted");
        require(PcrSoftwareUpdateService.ValidateAcceleratePrefix(longest + "c") is not null,
            "overlong_prefix_is_rejected");
        var many = string.Join("\n", Enumerable.Range(0,
            PcrSoftwareUpdateService.MaxAcceleratePrefixes + 1)
            .Select(number => $"https://mirror-{number}.example/"));
        require(PcrSoftwareUpdateService.ValidateAcceleratePrefixes(many) is not null,
            "too_many_prefixes_are_rejected");
        var allowed = string.Join("\n", Enumerable.Range(0,
            PcrSoftwareUpdateService.MaxAcceleratePrefixes)
            .Select(number => $"https://mirror-{number}.example/"));
        require(PcrSoftwareUpdateService.ValidateAcceleratePrefixes(allowed) is null,
            "maximum_prefix_count_is_accepted");

        try
        {
            Invoke(new ProcessStartInfo(), "download", (VersionUpdateSettingsUserControlModel.UpdateAccelerateMode)99, "");
            throw new InvalidOperationException("accelerate_checks:invalid_mode_accepted");
        }
        catch (TargetInvocationException error)
            when (error.InnerException is InvalidOperationException { Message: var message }
                && message == "invalid_accelerate_mode")
        {
            require(true, "invalid_mode_is_rejected");
        }
    }

    private static void CheckPrefixValidation(Action<bool, string> require)
    {
        foreach (var prefix in ValidPrefixes)
            require(PcrSoftwareUpdateService.ValidateAcceleratePrefix(prefix) is null,
                "valid_prefix:" + prefix);
        foreach (var prefix in InvalidPrefixes)
        {
            var reason = PcrSoftwareUpdateService.ValidateAcceleratePrefix(prefix);
            require(reason is not null && reason.Length > 0, "invalid_prefix:" + prefix);
        }
        require(PcrSoftwareUpdateService.ValidateAcceleratePrefix(null) is not null
            && PcrSoftwareUpdateService.ValidateAcceleratePrefix("") is not null,
            "empty_prefix_is_rejected");

        require(PcrSoftwareUpdateService.ValidateAcceleratePrefixes(null) is null
            && PcrSoftwareUpdateService.ValidateAcceleratePrefixes("  \r\n ") is null,
            "empty_prefix_list_is_valid");
        require(PcrSoftwareUpdateService.ValidateAcceleratePrefixes(
            "https://mirror.example/\r\n\r\nhttps://mirror.example/gh/") is null,
            "multiline_valid_prefix_list_is_valid");
        var errors = PcrSoftwareUpdateService.ValidateAcceleratePrefixes(
            "https://mirror.example/\n\nhttp://bad.example/\nhttps://localhost/");
        require(errors is not null && errors.Contains("第 3 行") && errors.Contains("第 4 行"),
            "prefix_errors_report_physical_line_numbers");

        var parsed = PcrSoftwareUpdateService.ParseAcceleratePrefixes(
            " https://mirror.example/ \n\nhttps://mirror.example/gh/\nhttps://mirror.example/");
        require(parsed.SequenceEqual(new[] {
            "https://mirror.example/", "https://mirror.example/gh/", "https://mirror.example/" }),
            "parse_trims_and_keeps_order_and_duplicates");
        require(PcrSoftwareUpdateService.ParseAcceleratePrefixes(null).Count == 0,
            "parse_empty_prefix_text");
        try
        {
            PcrSoftwareUpdateService.ParseAcceleratePrefixes(
                "https://mirror.example/\nhttp://bad.example/");
            throw new InvalidOperationException("accelerate_checks:invalid_parse_accepted");
        }
        catch (InvalidOperationException error) when (error.Message.Contains("第 2 行"))
        {
            require(true, "parse_rejects_whole_invalid_list_with_line_number");
        }
    }

    private static void CheckPreferredLabel(Action<bool, string> require)
    {
        var root = Path.Combine(Path.GetTempPath(),
            "maa-pcr-accelerate-" + Guid.NewGuid().ToString("N"));
        var directory = Path.Combine(root, ".runtime", "player-maintenance");
        Directory.CreateDirectory(directory);
        try
        {
            var path = Path.Combine(directory, "accelerate-preferred.json");
            require(PcrSoftwareUpdateService.PreferredAccelerateLabel(root) == "无",
                "preferred_missing_file_is_none");
            File.WriteAllText(path, "{\"schema_version\":1,\"prefix\":\"direct\"}");
            require(PcrSoftwareUpdateService.PreferredAccelerateLabel(root) == "GitHub 直连",
                "preferred_direct_is_github_direct");
            File.WriteAllText(path, "{\"schema_version\":1,\"prefix\":\"https://gh-proxy.com/\"}");
            require(PcrSoftwareUpdateService.PreferredAccelerateLabel(root) == "https://gh-proxy.com/",
                "preferred_prefix_is_displayed_verbatim");
            foreach (var (content, label) in new[] {
                ("{", "corrupt_json"),
                ("[]", "not_an_object"),
                ("{\"schema_version\":2,\"prefix\":\"direct\"}", "wrong_schema"),
                ("{\"schema_version\":\"1\",\"prefix\":\"direct\"}", "string_schema"),
                ("{\"schema_version\":1,\"prefix\":123}", "non_string_prefix"),
                ("{\"schema_version\":1,\"prefix\":null}", "null_prefix"),
                ("{\"schema_version\":1}", "missing_prefix"),
                ("{\"schema_version\":1,\"prefix\":\"direct\",\"prefix\":\"x\"}", "duplicate_prefix") })
            {
                File.WriteAllText(path, content);
                require(PcrSoftwareUpdateService.PreferredAccelerateLabel(root) == "无",
                    "preferred_invalid_file_is_none:" + label);
            }
            File.WriteAllText(path, "{\"schema_version\":1,\"prefix\":\"  \"}");
            require(PcrSoftwareUpdateService.PreferredAccelerateLabel(root) == "无",
                "preferred_blank_prefix_is_none");
            File.Delete(path);
            require(PcrSoftwareUpdateService.PreferredAccelerateLabel(root) == "无",
                "preferred_deleted_file_is_none");
        }
        finally { Directory.Delete(root, recursive: true); }
    }

    private static void CheckProgressAndStatus(Action<bool, string> require)
    {
        JObject Progress(string value) => JObject.Parse(value);
        var withMirror = Progress(
            "{\"phase\":\"download\",\"bytes\":50,\"total\":100,\"mirror\":\"gh-proxy.com\"}");
        require(PcrSoftwareUpdateService.DownloadProgress(withMirror) == 50,
            "progress_still_accepts_mirror_field");
        require(PcrSoftwareUpdateService.DownloadMirror(withMirror) == "gh-proxy.com",
            "mirror_field_is_parsed");
        require(PcrSoftwareUpdateService.DownloadMirror(Progress("{\"phase\":\"download\"}")) is null,
            "missing_mirror_is_null");
        require(PcrSoftwareUpdateService.DownloadMirror(Progress("{\"mirror\":123}")) is null,
            "non_string_mirror_is_null");
        require(PcrSoftwareUpdateService.DownloadMirror(Progress("{\"mirror\":\"\"}")) is null,
            "empty_mirror_is_null");
        require(PcrSoftwareUpdateService.DownloadMirror(
            Progress("{\"mirror\":\"" + new string('a', 254) + "\"}")) is null,
            "oversized_mirror_is_null");
        require(PcrSoftwareUpdateService.DownloadMirror(
            Progress("{\"mirror\":\"not a host!\"}")) is null,
            "invalid_host_mirror_is_null");
        require(PcrSoftwareUpdateService.DownloadMirror(
            Progress("{\"mirror\":\"github.com\"}")) == "github.com",
            "direct_mirror_is_parsed");

        // The pre-existing progress contract must not be loosened by the mirror field.
        require(PcrSoftwareUpdateService.DownloadProgress(Progress(
            "{\"phase\":\"download\",\"bytes\":\"50\",\"total\":100,\"mirror\":\"gh-proxy.com\"}")) is null,
            "progress_still_rejects_string_bytes");
        require(PcrSoftwareUpdateService.DownloadProgress(Progress(
            "{\"stage\":\"download\",\"bytes\":50,\"total\":100,\"mirror\":\"gh-proxy.com\"}")) is null,
            "progress_still_rejects_wrong_phase");
        require(PcrSoftwareUpdateService.DownloadProgress(Progress(
            "{\"phase\":\"download\",\"bytes\":101,\"total\":100,\"mirror\":\"gh-proxy.com\"}")) is null,
            "progress_still_rejects_out_of_range_bytes");
        require(PcrSoftwareUpdateService.DownloadProgress(Progress(
            "{\"phase\":\"download\",\"bytes\":0,\"total\":0,\"mirror\":\"gh-proxy.com\"}")) is null,
            "progress_still_rejects_zero_total");

        const long MiB = 1024 * 1024;
        var bytes = (long)(12.3 * MiB);
        const string detail = "35%（12.3 / 40.0 MiB）";
        require(PcrSoftwareUpdateService.DownloadStatusText(null, 35, bytes, 40 * MiB)
            == "正在从 GitHub 下载：" + detail, "status_without_mirror_is_direct");
        require(PcrSoftwareUpdateService.DownloadStatusText("github.com", 35, bytes, 40 * MiB)
            == "正在从 GitHub 下载：" + detail, "status_with_github_mirror_is_direct");
        require(PcrSoftwareUpdateService.DownloadStatusText("gh-proxy.com", 35, bytes, 40 * MiB)
            == "正在通过 gh-proxy.com 下载：" + detail, "status_with_mirror_names_host");
    }

    private static void CheckProxyWhitelist(Action<bool, string> require)
    {
        var resolve = typeof(PcrSoftwareUpdateService).GetMethod("ResolveUpdateProxy",
            BindingFlags.Static | BindingFlags.NonPublic);
        require(resolve is not null, "resolve_update_proxy_is_internal_static");
        IWebProxy settings = new WebProxy("http://127.0.0.1:38124");
        foreach (var host in new[] { "gh-proxy.com", "xsadwsd.kdns.fr", "github.ednovas.xyz",
            "fastgit.cc", "ghproxy.imciel.com" })
        {
            try
            {
                resolve!.Invoke(null, new object?[] {
                    "https://" + host + "/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/a.zip",
                    settings });
                throw new InvalidOperationException(
                    "accelerate_checks:accelerator_host_entered_proxy_whitelist:" + host);
            }
            catch (TargetInvocationException error)
                when (error.InnerException is InvalidDataException { Message: "unsafe_update_redirect" })
            {
                require(true, "accelerator_host_still_rejected_by_proxy_whitelist:" + host);
            }
        }
        require((string?)resolve!.Invoke(null, new object?[] {
            "https://github.com/shiwandehongbai/Maa-PCR/releases/download/v0.1.1/a.zip", settings })
            == "http://127.0.0.1:38124", "github_asset_still_resolves_through_system_proxy");
    }

    private static void CheckFailureMessages(Action<bool, string> require)
    {
        const string siteError = "所有 GitHub 加速站均失败（已尝试：gh-proxy.com（HTTP 502））；"
            + "GitHub 直连也未能下载更新包，请检查网络、切换加速模式或导入离线更新包";
        require(PcrSoftwareUpdateService.FailureMessage(siteError, "accelerate_sites_failed") == siteError,
            "accelerate_sites_failed_error_is_returned_verbatim");
        const string directError = "无法从 GitHub 直连下载更新包（已尝试：github.com（HTTP 503）），"
            + "请检查网络或导入离线更新包";
        require(PcrSoftwareUpdateService.FailureMessage(directError, "direct_download_failed")
            == directError, "direct_download_failed_error_is_returned_verbatim");
        require(PcrSoftwareUpdateService.FailureMessage("update_not_newer", "some_other_code")
            .Contains("专用替换工具"), "other_error_code_keeps_existing_mapping");
        require(PcrSoftwareUpdateService.FailureMessage("unexpected_error")
            .Contains("unexpected_error"), "single_argument_call_still_works");
        require(PcrSoftwareUpdateService.FailureMessage("accelerate_sites_failed")
            == "更新未启动或未完成，请查看更新记录。[accelerate_sites_failed]",
            "single_argument_site_code_keeps_default_shape");
        const string prefixError = "自定义加速前缀不合法，未开始下载。\n第 2 行：前缀必须以 https:// 开头";
        require(PcrSoftwareUpdateService.FailureMessage(prefixError, "invalid_accelerate_prefix")
            == prefixError, "invalid_accelerate_prefix_error_is_returned_verbatim");
        require(PcrSoftwareUpdateService.FailureMessage("自定义加速前缀最多 16 个", "too_many_accelerate_prefixes")
            == "自定义加速前缀最多 16 个", "too_many_prefixes_error_is_returned_verbatim");
    }
}
