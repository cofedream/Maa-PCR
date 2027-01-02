using System;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.LogicalTree;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using System.Collections.Generic;
using MFAAvalonia.Extensions.MaaFW;
using MFAAvalonia.Helper.ValueType;
using MFAAvalonia.Pcr;
using MFAAvalonia.ViewModels.Pages;
using MFAAvalonia.ViewModels.UsersControls.Settings;
using Newtonsoft.Json.Linq;

internal static class PlayerLogChecks
{
    private const BindingFlags Hidden = BindingFlags.Static | BindingFlags.Instance | BindingFlags.NonPublic;
    private static readonly Type Store = typeof(PcrAlphaOwner).Assembly.GetType("MFAAvalonia.Pcr.PcrPlayerRunLog", true)!;
    private static int count;
    private static void Check(bool value, string name) { if (!value) throw new InvalidOperationException("player_log:" + name); count++; }
    private static object? Call(object? target, string name, params object?[] args) =>
        (target?.GetType() ?? Store).GetMethod(name, Hidden)!.Invoke(target, args);
    private static object? Property(object target, string name) => target.GetType().GetProperty(name, Hidden)!.GetValue(target);
    private static (byte[] Bytes, int PictureCount, long Revision) Export(object log, string? notes = null, params string[] pictures) =>
        ((byte[], int, long))Call(log, "Export", pictures, notes)!;
    private static string ReadEntry(ZipArchive zip, string name)
    {
        using var reader = new StreamReader(zip.GetEntry(name)!.Open());
        return reader.ReadToEnd();
    }
    private static void Set(object target, string name, object? value) => target.GetType().GetField(name, Hidden)!.SetValue(target,value);
    private static void New(object target, string name) => Set(target,name,Activator.CreateInstance(target.GetType().GetField(name,Hidden)!.FieldType));
    private static void Complete(Task task)
    {
        var until = DateTime.UtcNow.AddSeconds(20);
        while (!task.IsCompleted && DateTime.UtcNow < until) { Dispatcher.UIThread.RunJobs(); System.Threading.Thread.Sleep(2); }
        Check(task.IsCompleted, "bounded_completion"); task.GetAwaiter().GetResult(); Dispatcher.UIThread.RunJobs();
    }
    internal static void Run(string directory, Func<string, TaskQueueViewModel> owner)
    {
        var root = Path.Combine(directory, "player-logs"); Directory.CreateDirectory(root);
        CheckConnectionNativeLog(root);
        CheckActiveQuota(Path.Combine(root, "active-quota"));
        CheckTransitionExports(Path.Combine(root, "transition-exports"));
        CheckAxisFailureExport(Path.Combine(root, "axis-failure"));
        var log = Call(null,"Begin",root,"daily","connection")!;
        var path = (string)Property(log,"DirectoryPath")!;
        Call(log,"Append","测试 password=SECRET token=HIDDEN UID:123456789",false);
        File.WriteAllText(Path.Combine(path,"credentials.json"),"SECRET_DO_NOT_EXPORT");
        var manifestPath = Path.Combine(path, "manifest.json");
        var started = JObject.Parse(File.ReadAllText(manifestPath));
        Call(log,"Finish","worker_no_result","合成故障摘要");
        var restored = Call(null,"Latest",root,"daily")!;
        var (bytes, pictureCount, _) = Export(restored,
            "复现说明一 access_key=MY_PRIVATE_KEY Authorization: Bearer MY_BEARER\n账号：秘密账号\n密码：「隐私」\npassword=\"MY QUOTED KEY\"",
            Path.Combine(path, "image-" + new string('a', 32) + ".png"));
        using (var zip = new ZipArchive(new MemoryStream(bytes)))
        {
            Check(zip.GetEntry("credentials.json") == null, "explicit_file_allowlist");
            using var reader = new StreamReader(zip.GetEntry("events.log")!.Open());
            var text = reader.ReadToEnd();
            Check(!text.Contains("SECRET") && !text.Contains("HIDDEN") && !text.Contains("123456789"), "redacted_text");
            var feedback = ReadEntry(zip, "feedback.txt");
            Check(feedback.Contains("来源：设备连接") && feedback.Contains("合成故障摘要")
                && feedback.Contains("复现说明一") && !feedback.Contains("MY_PRIVATE_KEY") && !feedback.Contains("MY_BEARER")
                && !feedback.Contains("秘密账号") && !feedback.Contains("隐私") && !feedback.Contains("QUOTED KEY"),
                "export_bound_context_and_redacted_notes");
            var finished = JObject.Parse(ReadEntry(zip, "manifest.json"));
            Check(JToken.DeepEquals(started["version"],finished["version"])
                && started["started_at"] != null && JToken.DeepEquals(started["started_at"],finished["started_at"])
                && (string?)finished["outcome"] == "worker_no_result", "manifest_preserves_start_version_time_and_result");
            Check(pictureCount == 0 && !zip.Entries.Any(e => e.Name.EndsWith(".png")), "missing_selected_picture_not_counted");
        }
        Check(bytes.Length <= 16*1024*1024, "actual_zip_limit");
        var before = File.ReadAllText(Path.Combine(path,"events.log"));
        Call(log,"Receive",new JObject { ["run_id"]=new string('b',32),["function"]="daily",["event"]="text",["text"]="wrong run" });
        Check(File.ReadAllText(Path.Combine(path,"events.log")) == before,"wrong_run_ignored");
        var github = (string)Call(log,"GitHubLink")!;
        var mail = (string)Call(log,"MailLink")!;
        Check(github.StartsWith("https://github.com/shiwandehongbai/Maa-PCR/issues/new?"),"correct_repository");
        Check(mail.StartsWith("mailto:a877236828@gmail.com?"),"latest_feedback_email");
        Check(!Uri.UnescapeDataString(github).Contains("合成故障摘要") && !Uri.UnescapeDataString(mail).Contains("合成故障摘要"),
            "compose_contains_no_diagnostic_text");
        CheckLegacyManifest(root);
        for (var i=0;i<4;i++)
        {
            var other = Call(null,"Begin",root,"daily","task")!;
            var folder=(string)Property(other,"DirectoryPath")!;
            File.WriteAllBytes(Path.Combine(folder,"native.log"),new byte[6*1024*1024]);
            Call(other,"Finish","complete",null);
        }
        var latest = Call(null,"Begin",root,"daily","task")!;
        Call(latest,"Append","new run",false);
        var area=Path.GetDirectoryName((string)Property(latest,"DirectoryPath")!)!;
        Check(Directory.GetFiles(area,"*",SearchOption.AllDirectories).Where(p=>Path.GetFileName(p)!="credentials.json")
            .Sum(p=>new FileInfo(p).Length)<=16*1024*1024,"feature_cache_limit");
        Check(File.Exists(Path.Combine(path,"credentials.json")),"unrelated_file_not_removed_by_rotation");
        Check(File.Exists(Path.Combine(path,"events.log")),"recent_error_kept_before_successful_runs");
        var clan = Call(null,"Begin",root,"clan","task")!;
        Check((string)Property(clan,"DirectoryPath")! != (string)Property(latest,"DirectoryPath")!,"separate_feature_directories");
        Check(new StartSettingsUserControlModel().ShowBatchStartup == false,"ineffective_batch_area_hidden");
        foreach (var id in new[]{"pcr-alpha-v1",PcrClanGuide.ProfileId,"pcr-labyrinth-v1"})
        {
            var vm=owner(id);
            var begin=typeof(TaskQueueViewModel).GetMethod("BeginPcrRunFeedback",Hidden)!;
            var old=(long)begin.Invoke(vm,null)!;
            for(var i=0;i<510;i++) vm.AddPcrLiveLog("步骤 "+i);
            Dispatcher.UIThread.RunJobs();
            Check(vm.LabyrinthLogRows.Count==500,"bounded_rows:"+id);
            var store=Property(vm,"PlayerLog")!;
            var logId=(string)Property(store,"RunId")!;
            begin.Invoke(vm,null); Dispatcher.UIThread.RunJobs();
            Call(vm,"ReceivePlayerLog",old,new JObject { ["run_id"]=logId,["function"]=(string)Property(store,"Function")!,["event"]="text",["text"]="late stale output" });
            Dispatcher.UIThread.RunJobs();
            Check(!vm.LabyrinthLogRows.Any(r=>r.Content.Contains("stale")),"old_queued_output_rejected:"+id);
            vm.AddPcrLiveLog("运行结束：合成示例，未操作游戏。"); Dispatcher.UIThread.RunJobs();
            var view = new PcrLiveLogView { DataContext=vm,Background=Brushes.White };
            var window = new Window { Content=view,Width=900,Height=260,ShowActivated=false,ShowInTaskbar=false,Position=new PixelPoint(-12000,-12000) };
            try
            {
                window.Show(); Dispatcher.UIThread.RunJobs();
                var toggle = view.GetLogicalDescendants().OfType<ToggleButton>().First();
                var toBottom = view.GetLogicalDescendants().OfType<Button>().Single(b => Equals(b.Content, "到底部"));
                Check(!toBottom.IsVisible, "collapsed_log_hides_scroll_action:" + id);
                toggle.IsChecked = true; Dispatcher.UIThread.RunJobs();
                Check(toBottom.IsVisible, "expanded_log_shows_scroll_action:" + id);
                using var image = new RenderTargetBitmap(new PixelSize(900,260)); image.Render(view);
                image.Save(Path.Combine(root,id+"-live-log.png"));
                Check(view.GetLogicalDescendants().OfType<SelectableTextBlock>().Any(t=>t.Text!.Contains("合成示例")),"shared_selectable_view:"+id);
                toggle.IsChecked = false;
                Check(!toBottom.IsVisible, "recollapsed_log_hides_scroll_action:" + id);
                CheckFeedback(view,vm,root,id,false);
                CheckFeedback(view,vm,root,id,true);
                vm.LabyrinthLogRows.Clear(); Check(Directory.GetFiles((string)Property(Property(vm,"PlayerLog")!,"DirectoryPath")!).Length>0,"clear_only_panel:"+id);
            }
            finally { window.Close(); Dispatcher.UIThread.RunJobs(); }
        }
        CheckLifecycle(owner);
        CheckRunHandoff(owner);
        Console.WriteLine($"PCR player log checks passed: {count}; cache/ZIP <=16MiB, isolation, redaction, stale output, three rendered profiles, awaitable cleanup; game inputs=0; messages sent=0");
    }
    private static void CheckLegacyManifest(string directory)
    {
        var root = Path.Combine(directory, "legacy");
        var run = new string('b', 32);
        var folder = Path.Combine(root, ".runtime", "player-logs", "labyrinth", run);
        Directory.CreateDirectory(folder);
        File.WriteAllText(Path.Combine(folder, "manifest.json"),
            new JObject { ["schema"]="pcr-player-log-v1", ["function"]="labyrinth", ["run_id"]=run,
                ["version"]="v0.1.25 / R72", ["outcome"]="channel_client_close_failed" }.ToString());
        var restored = Call(null, "Latest", root, "labyrinth")!;
        using var zip = new ZipArchive(new MemoryStream(Export(restored).Bytes));
        var feedback = ReadEntry(zip, "feedback.txt");
        Check(feedback.Contains("v0.1.25 / R72") && feedback.Contains("channel_client_close_failed")
            && feedback.Contains("来源：未记录") && feedback.Contains("开始时间：未记录"), "legacy_feedback_recovers_only_recorded_fields");
        var manifestPath = Path.Combine(folder, "manifest.json");
        var invalid = JObject.Parse(File.ReadAllText(manifestPath));
        invalid["source"] = new JObject();
        invalid["started_at"] = new JArray();
        invalid["summary"] = new JValue(123);
        File.WriteAllText(manifestPath, invalid.ToString());
        using var invalidZip = new ZipArchive(new MemoryStream(Export(Call(null, "Latest", root, "labyrinth")!).Bytes));
        Check(ReadEntry(invalidZip, "feedback.txt") == feedback, "bad_optional_manifest_fields_do_not_block_export");
    }
    private static void CheckActiveQuota(string root)
    {
        const int mib = 1024 * 1024;
        object Begin() => Call(null, "Begin", root, "daily", "task")!;
        string Folder(object log) => (string)Property(log, "DirectoryPath")!;
        void Size(string path, long length)
        {
            using var file = File.Create(path);
            file.SetLength(length);
        }

        var old = Begin();
        Size(Path.Combine(Folder(old), "events.log"), 6 * mib);
        Call(old, "Finish", "complete", null);
        var failed = Begin();
        Size(Path.Combine(Folder(failed), "events.log"), 4 * mib);
        Call(failed, "Finish", "failed", null);
        var first = Begin();
        var second = Begin();
        // The worker publishes an image on disk before its notification reaches the GUI.
        var pending = Path.Combine(Folder(first), "image-" + new string('a', 32) + ".png");
        Size(pending, 7 * mib);
        Call(second, "Append", "another run is still capturing", false);
        Check(!Directory.Exists(Folder(old)) && File.Exists(Path.Combine(Folder(failed), "events.log")),
            "append_evicts_completed_before_recent_error");
        Check(File.Exists(pending) && File.Exists(Path.Combine(Folder(second), "events.log")),
            "append_accounts_for_unannounced_sibling_image_and_protects_active_runs");
        var feature = Path.GetDirectoryName(Folder(first))!;
        Check(Directory.EnumerateFiles(feature, "*", SearchOption.AllDirectories)
            .Sum(p => new FileInfo(p).Length) <= 16 * mib, "shared_append_quota");
        Call(first, "Finish", "complete", null);
        Call(second, "Finish", "complete", null);
    }
    internal static void CheckMissingResult(TaskQueueViewModel vm)
    {
        var bytes = Export(Property(vm, "PlayerLog")!).Bytes;
        using var zip = new ZipArchive(new MemoryStream(bytes));
        using var events = new StreamReader(zip.GetEntry("events.log")!.Open());
        using var manifest = new StreamReader(zip.GetEntry("manifest.json")!.Open());
        var text = events.ReadToEnd();
        Check(text.Contains("正在首次预热文字识别") && text.Contains("强制 CPU") && text.Contains("0x00000025")
            && (string?)JObject.Parse(manifest.ReadToEnd())["outcome"] == "worker_no_result", "no_result_zip_stage_mode_exit");
    }
    internal static void CheckTransitionExports(string directory)
    {
        Directory.CreateDirectory(directory);
        foreach (var filter in new[] { false, true })
        {
            var operation = filter ? "character_filter" : "settlement_next";
            var log = Call(null, "Begin", directory, "labyrinth", "task")!;
            var folder = (string)Property(log, "DirectoryPath")!;
            var runId = (string)Property(log, "RunId")!;
            var operationId = new string(filter ? 'b' : 'a', 32);
            var outcome = filter ? "character_feedback_unknown" : "autoplay_readback_unknown";
            void Receive(string kind, JObject data)
            {
                data["run_id"] = runId;
                data["function"] = "labyrinth";
                data["event"] = kind;
                Call(log, "Receive", data);
            }
            string AddFrame(string role, int task, int reco)
            {
                // A complete 1x1 PNG exercises the same verified file path as worker images.
                var bytes = Convert.FromBase64String("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVQIHWNQVlYGAADWAGpAJuMtAAAAAElFTkSuQmCC");
                var name = $"image-{Guid.NewGuid():N}.png";
                var path = Path.Combine(folder, name);
                File.WriteAllBytes(path, bytes);
                Receive("image", new JObject { ["name"] = name, ["role"] = role, ["task_id"] = task, ["reco_id"] = reco,
                    ["operation_id"] = operationId,
                    ["sha256"] = Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(bytes)) });
                return path;
            }
            var before = AddFrame("before", 61, 501);
            var failure = filter ? AddFrame("failure", 62, 502) : null;
            var history = filter ? new[] { AddFrame("after", 63, 503), AddFrame("prior_miss", 64, 504),
                AddFrame("prior_miss", 65, 505), AddFrame("last", 66, 506) } : Array.Empty<string>();
            Receive("diagnostic", new JObject
            {
                ["reads"] = new JArray(new JObject { ["task_id"] = 64, ["issue"] = "empty_unconfirmed",
                    ["selected"] = new JArray("1047", "1297"), ["private"] = "DO_NOT_EXPORT", ["native_ms"] = 234 }),
                ["roster"] = new JArray("1047", "1297"), ["expected_selected"] = new JArray("123456789"),
                ["last_issue"] = "empty_unconfirmed", ["issue_task"] = 64, ["ocr_count"] = 2, ["ocr_total_ms"] = 83,
                ["operation"] = operation, ["operation_id"] = operationId, ["reason"] = outcome,
                ["stage"] = filter ? "filter_stability" : "page_readback",
                ["input_state"] = "confirmed", ["input_task"] = 61, ["click_point"] = new JArray(111, 222),
                ["source_page"] = filter ? "boss" : "battle_victory",
                ["expected_pages"] = filter ? "boss" : "item_reward/relic_reward",
                ["last_page"] = filter ? null : "unknown", ["last_task"] = filter ? null : 62,
                ["failure_task"] = filter ? 62 : null, ["target_filter"] = filter ? "EFFECTIVE_EFFECT" : null,
                ["team"] = filter ? 2 : null, ["budget_ms"] = filter ? 12000 : 30000,
                ["wait_ms"] = filter ? 340 : 30000,
                ["timeout_task"] = filter ? null : 63, ["timeout_node"] = filter ? null : "LabySceneObserved",
                ["missing_failure"] = filter ? null : "原生任务超时，未取得该任务结束时的识别原帧"
            });
            Call(log, "Finish", outcome, null);
            log = Call(null, "Latest", directory, "labyrinth")!;
            void Verify(string suffix, string[] selected, int pictureCount, string expected)
            {
                var path = Path.Combine(directory, $"{operation}-{suffix}.zip");
                var result = Export(log, null, selected);
                File.WriteAllBytes(path, result.Bytes);
                using var zip = ZipFile.OpenRead(path);
                var manifest = JObject.Parse(ReadEntry(zip, "manifest.json"));
                var images = (JArray)manifest["exported_images"]!;
                var feedback = ReadEntry(zip, "feedback.txt");
                Check(feedback.StartsWith("诊断摘要\n") && feedback.Contains(outcome) && feedback.Contains(expected)
                    && feedback.Contains("输入已确认，后继页面未确认") && feedback.Contains("输入任务：61")
                    && feedback.Contains("点击坐标：[111,222]"), "transition_summary:" + operation + ":" + suffix);
                Check((string?)manifest["diagnostic"]?["operation_id"] == operationId
                    && result.PictureCount == pictureCount && images.Count == pictureCount
                    && images.Select(item => (string?)item["name"]).SequenceEqual(
                        zip.Entries.Where(entry => entry.Name.EndsWith(".png")).Select(entry => entry.Name)),
                    "transition_zip_member_identity:" + operation + ":" + suffix);
                if (pictureCount == 2)
                    Check((string?)images[0]["role"] == "failure" && (int?)images[0]["task_id"] == 62
                        && (int?)images[1]["task_id"] == 61 && (int?)images[1]["reco_id"] == 501,
                        "transition_failure_first:" + operation);
            }
            Verify("full", filter ? [before, failure!] : [before], filter ? 2 : 1,
                filter ? "等待筛选页稳定" : "超时任务：LabySceneObserved（63）");
            if (filter)
            {
                Check(Call(log, "ScreenshotLabel", history[1])!.ToString()!.Contains("先前识别失败原帧"), "preview_role");
                Verify("history", [before, failure!, .. history], 6, "未确认空列表提示");
                using var archive = ZipFile.OpenRead(Path.Combine(directory, $"{operation}-history.zip"));
                var manifest = JObject.Parse(ReadEntry(archive, "manifest.json"));
                var diag = manifest["diagnostic"]!;
                Check((int?)diag["reads"]?[0]?["native_ms"] == 234 && diag["reads"]?[0]?["private"] is null
                    && diag["expected_selected"] is null && (string?)diag["roster"]?[0] == "1047",
                    "bounded_replay_fields");
                Check(manifest["exported_images"]!.All(img => img["sha256"]?.ToString().Length == 64
                    && (string?)img["operation_id"] == operationId), "history_integrity");
            }
            Verify("unchecked", [], 0, "未勾选");
            File.Delete(before);
            Verify("rotated", [before], 0, "文件未获得或已轮换");
        }
    }

    internal static void CheckAxisFailureExport(string directory)
    {
        Directory.CreateDirectory(directory);
        var png = Convert.FromBase64String("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVQIHWNQVlYGAADWAGpAJuMtAAAAAElFTkSuQmCC");
        var digest = Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(png));
        const long taskId = 200013638;
        var log = Call(null, "Begin", directory, "axis", "task")!;
        var folder = (string)Property(log, "DirectoryPath")!;
        long Revision() => (long)Property(log, "Revision")!;
        void Receive(object target, string kind, JObject data, string function = "axis")
        {
            data["run_id"] = (string)Property(target, "RunId")!;
            data["function"] = function;
            data["event"] = kind;
            Call(target, "Receive", data);
        }
        var imageName = "image-" + new string('c', 32) + ".png";
        var imagePath = Path.Combine(folder, imageName);
        File.WriteAllBytes(imagePath, png);
        Receive(log, "image", new JObject { ["name"] = imageName, ["role"] = "failure", ["task_id"] = taskId,
            ["reco_id"] = 601, ["at_ms"] = 1790000000123L, ["sha256"] = digest });
        var attempts = new JArray();
        for (var i = 0; i < 10; i++)
            attempts.Add(new JObject { ["tick_count"] = 9 + i, ["task_id"] = 200013626L + i,
                ["page"] = i % 2 == 0 ? "battle" : "unknown",
                ["remaining_seconds"] = i % 2 == 0 ? null : 70 - i,
                ["auto"] = i % 2 == 0 ? false : null, ["result"] = false,
                ["missing"] = new JArray("clock", "private", "clock"),
                ["private"] = "PRIVATE_ATTEMPT_SENTINEL_" + i, ["raw_frame"] = "SECRET_ATTEMPT_FRAME_" + i });
        var failure = new JObject
        {
            ["kind"] = "player_log", ["failure_kind"] = "hud_unreadable", ["code"] = "axis_runner_tick_clock_unknown",
            ["missing"] = new JArray("clock", "private", "clock", "secret", 7),
            ["consecutive_failures"] = 7, ["failure_limit"] = 6, ["tick_count"] = 24,
            ["task_id"] = taskId, ["step"] = 1, ["step_total"] = 12, ["target_seconds"] = 75,
            ["page"] = "battle", ["paused"] = false, ["result"] = false, ["clock_fresh"] = false,
            ["gauges_trusted"] = true, ["remaining_seconds"] = 82, ["auto"] = false,
            ["frame_pixel_sha256"] = digest, ["at_ms"] = 1790000000456L, ["attempts"] = attempts,
            ["private"] = "PRIVATE_AXIS_SENTINEL", ["secret"] = "SECRET_AXIS_SENTINEL", ["raw_frame"] = "SECRET_RAW_FRAME"
        };
        var beforeFailure = Revision();
        Receive(log, "axis_failure", failure);
        Check(Revision() > beforeFailure, "axis_failure_revision_bumped");
        var manifestPath = Path.Combine(folder, "manifest.json");
        var stored = JObject.Parse(File.ReadAllText(manifestPath));
        var evidence = stored["axis_failure"] as JObject;
        Check(evidence is not null && (string?)evidence["failure_kind"] == "hud_unreadable" && evidence.Property("kind") is null
            && (string?)evidence["code"] == "axis_runner_tick_clock_unknown"
            && (long?)evidence["consecutive_failures"] == 7 && (long?)evidence["failure_limit"] == 6
            && (long?)evidence["tick_count"] == 24 && (long?)evidence["task_id"] == taskId
            && (long?)evidence["step"] == 1 && (long?)evidence["step_total"] == 12
            && (long?)evidence["target_seconds"] == 75 && (string?)evidence["page"] == "battle"
            && (bool?)evidence["paused"] == false && (bool?)evidence["result"] == false
            && (bool?)evidence["clock_fresh"] == false && (bool?)evidence["gauges_trusted"] == true
            && (long?)evidence["remaining_seconds"] == 82 && (bool?)evidence["auto"] == false
            && (string?)evidence["frame_pixel_sha256"] == digest && (long?)evidence["at_ms"] == 1790000000456L,
            "axis_failure_manifest_fields");
        var allowedEvidence = new HashSet<string> { "failure_kind", "code", "missing", "consecutive_failures", "failure_limit",
            "tick_count", "task_id", "step", "step_total", "target_seconds", "page", "paused", "result", "clock_fresh",
            "gauges_trusted", "remaining_seconds", "auto", "frame_pixel_sha256", "at_ms", "attempts" };
        Check(evidence is not null && evidence.Properties().All(item => allowedEvidence.Contains(item.Name)),
            "axis_failure_closed_whitelist");
        Check(((JArray)evidence!["missing"]!).Select(item => (string?)item).SequenceEqual(new[] { "clock" }),
            "axis_failure_missing_allowed_and_deduplicated");
        var rows = (JArray)evidence["attempts"]!;
        var allowedAttempt = new HashSet<string> { "tick_count", "task_id", "page", "remaining_seconds", "auto", "result", "missing" };
        Check(rows.Count == 8 && (long?)rows[0]!["tick_count"] == 11 && (long?)rows[7]!["tick_count"] == 18
            && rows.All(item => item is JObject row && row.Properties().All(field => allowedAttempt.Contains(field.Name))
                && ((JArray)row["missing"]!).Select(value => (string?)value).SequenceEqual(new[] { "clock" })),
            "axis_failure_attempts_bounded_to_last_eight_and_whitelisted");
        var rawManifest = File.ReadAllText(manifestPath);
        Check(!rawManifest.Contains("SENTINEL") && !rawManifest.Contains("SECRET") && !rawManifest.Contains("\"private\"")
            && !rawManifest.Contains("\"raw_frame\"") && !rawManifest.Contains("\"secret\""),
            "axis_failure_private_sentinels_discarded");
        Receive(log, "diagnostic", new JObject { ["stage"] = "battle_tick", ["reason"] = "axis_runner_tick_clock_unknown",
            ["last_task"] = taskId, ["recent"] = new JArray(new JObject { ["node"] = "AXBattleTick", ["result"] = "miss", ["task_id"] = taskId }),
            ["private"] = "PRIVATE_DIAGNOSTIC_SENTINEL" });
        var afterDiagnostic = JObject.Parse(File.ReadAllText(manifestPath));
        Check(afterDiagnostic["axis_failure"] is not null && JToken.DeepEquals(evidence, afterDiagnostic["axis_failure"])
            && (string?)afterDiagnostic["diagnostic"]?["stage"] == "battle_tick" && (long?)afterDiagnostic["diagnostic"]?["last_task"] == taskId,
            "axis_failure_survives_later_generic_diagnostic");
        Call(log, "Finish", "failed", "合成打轴失败");
        Receive(log, "axis_failure", new JObject { ["failure_kind"] = "hud_unreadable", ["code"] = "axis_runner_tick_auto_unknown",
            ["consecutive_failures"] = 1 });
        var afterFinish = JObject.Parse(File.ReadAllText(manifestPath));
        Check((string?)afterFinish["axis_failure"]?["code"] == "axis_runner_tick_clock_unknown"
            && (long?)afterFinish["axis_failure"]?["consecutive_failures"] == 7,
            "finished_axis_log_ignores_late_axis_failure");
        var restored = Call(null, "Latest", directory, "axis")!;
        var exported = Export(restored, "合成复现说明", imagePath);
        Check(exported.PictureCount == 1, "axis_failure_image_counted");
        using (var zip = new ZipArchive(new MemoryStream(exported.Bytes)))
        {
            var manifest = JObject.Parse(ReadEntry(zip, "manifest.json"));
            Check(JToken.DeepEquals(evidence, manifest["axis_failure"]), "axis_failure_round_trip_from_disk");
            var images = (JArray)manifest["exported_images"]!;
            var pngEntry = zip.GetEntry(imageName);
            Check(images.Count == 1 && (string?)images[0]["role"] == "failure" && (string?)images[0]["name"] == imageName
                && (long?)images[0]["task_id"] == taskId && (string?)images[0]["sha256"] == digest && pngEntry is not null,
                "axis_failure_image_attached_with_role");
            using (var input = pngEntry!.Open())
            using (var memory = new MemoryStream())
            {
                input.CopyTo(memory);
                Check(memory.ToArray().SequenceEqual(png), "axis_failure_png_exported_unchanged");
            }
            var feedback = ReadEntry(zip, "feedback.txt");
            Check(feedback.StartsWith("诊断摘要\n") && feedback.Contains("合成打轴失败"), "axis_failure_feedback_keeps_header");
            Check(feedback.Contains("打轴器 HUD 失败诊断\n失败原因：战斗时钟（剩余秒数）无法读取（axis_runner_tick_clock_unknown）"),
                "axis_failure_reason_mapped_from_code");
            Check(feedback.Contains("连续读取失败：7 次（上限 6 次）") && feedback.Contains("tick：24")
                && feedback.Contains("任务：200013638"), "axis_failure_counts_and_task");
            Check(feedback.Contains("当前步骤：1 / 12") && feedback.Contains("目标秒数：75 秒"), "axis_failure_step_context");
            Check(feedback.Contains("失败帧：页面 battle　剩余秒数 82　AUTO 否　已暂停 否　结果页 否　时钟刚刷新 否　计量可信 是"),
                "axis_failure_frame_state");
            Check(feedback.Contains("缺少 clock") && feedback.Contains("失败帧像素 SHA-256 " + digest), "axis_failure_missing_and_digest");
            Check(feedback.Contains("最近失败读取（8 次，按时间顺序）")
                && feedback.Contains("tick 11　任务 200013628　页面 battle　剩余秒数 未读到　AUTO 否　结果页 否　缺少 clock")
                && feedback.Contains("tick 18　任务 200013635　页面 unknown　剩余秒数 61　AUTO 未读到　结果页 否　缺少 clock"),
                "axis_failure_attempts_summary");
            var axisAt = feedback.IndexOf("打轴器 HUD 失败诊断", StringComparison.Ordinal);
            var picturesAt = feedback.IndexOf("\n附图\n", StringComparison.Ordinal);
            var failureImageAt = feedback.IndexOf("失败原帧　" + imageName + "（任务 200013638，识别 601）", StringComparison.Ordinal);
            Check(axisAt > 0 && picturesAt > axisAt && failureImageAt > picturesAt && !feedback.Contains("SENTINEL")
                && !feedback.Contains("SECRET"), "axis_failure_summary_before_attached_failure_frame");
        }

        // Null optionals are omitted; invalid tokens, ranges and types are discarded, not copied.
        var second = Call(null, "Begin", directory, "axis", "task")!;
        var secondFolder = (string)Property(second, "DirectoryPath")!;
        Receive(second, "axis_failure", new JObject
        {
            ["failure_kind"] = "hud_unreadable", ["code"] = "axis_runner_tick_clock_auto_unknown",
            ["missing"] = new JArray("auto", "clock", "auto", "raw", 5),
            ["remaining_seconds"] = null, ["auto"] = null, ["frame_pixel_sha256"] = new string('A', 64),
            ["at_ms"] = -1, ["consecutive_failures"] = -2, ["failure_limit"] = 1.5,
            ["tick_count"] = true, ["task_id"] = "200013638", ["page"] = "battle land",
            ["paused"] = "false", ["result"] = null, ["gauges_trusted"] = 1,
            ["step"] = 9007199254740993L, ["step_total"] = 0, ["target_seconds"] = 86401,
            ["attempts"] = new JArray(
                new JObject { ["tick_count"] = 3, ["task_id"] = 200013626, ["page"] = "unknown",
                    ["remaining_seconds"] = null, ["auto"] = null, ["result"] = false,
                    ["missing"] = new JArray("clock"), ["private"] = "PRIVATE_NULL_SENTINEL" },
                new JObject { ["tick_count"] = -1, ["task_id"] = 200013627, ["page"] = "battle", ["auto"] = true },
                "junk",
                new JObject { ["private"] = "PRIVATE_EMPTY_ATTEMPT" }),
            ["private"] = "PRIVATE_NULL_SENTINEL", ["nested"] = new JObject { ["private"] = "SECRET_NESTED" }
        });
        var secondManifestPath = Path.Combine(secondFolder, "manifest.json");
        var sparse = JObject.Parse(File.ReadAllText(secondManifestPath))["axis_failure"] as JObject;
        Check(sparse is not null && (string?)sparse["failure_kind"] == "hud_unreadable"
            && (string?)sparse["code"] == "axis_runner_tick_clock_auto_unknown"
            && ((JArray)sparse["missing"]!).Select(item => (string?)item).SequenceEqual(new[] { "auto", "clock" })
            && (long?)sparse["step_total"] == 0, "axis_failure_sparse_valid_fields_kept");
        Check(sparse!.Property("remaining_seconds") is null && sparse.Property("auto") is null
            && sparse.Property("frame_pixel_sha256") is null && sparse.Property("at_ms") is null
            && sparse.Property("consecutive_failures") is null && sparse.Property("failure_limit") is null
            && sparse.Property("tick_count") is null && sparse.Property("task_id") is null
            && sparse.Property("page") is null && sparse.Property("paused") is null && sparse.Property("result") is null
            && sparse.Property("gauges_trusted") is null && sparse.Property("step") is null
            && sparse.Property("target_seconds") is null && sparse.Property("private") is null,
            "axis_failure_null_and_invalid_values_omitted");
        var sparseRows = (JArray)sparse["attempts"]!;
        Check(sparseRows.Count == 2 && (long?)sparseRows[0]!["tick_count"] == 3
            && sparseRows[0]!.Value<JObject>().Property("remaining_seconds") is null
            && sparseRows[0]!.Value<JObject>().Property("auto") is null
            && (bool?)sparseRows[0]!["result"] == false && (bool?)sparseRows[1]!["auto"] == true
            && sparseRows[1]!.Value<JObject>().Property("tick_count") is null,
            "axis_failure_attempts_keep_valid_optional_shape");
        Receive(second, "axis_failure", new JObject { ["private"] = "PRIVATE_ONLY_SENTINEL" });
        Check(JToken.DeepEquals(sparse, JObject.Parse(File.ReadAllText(secondManifestPath))["axis_failure"]),
            "empty_or_unrecognized_axis_failure_does_not_replace_evidence");
        Call(second, "Finish", "failed", null);
        // A restart re-sanitizes whatever is on disk; injected fields never reach the export.
        var tampered = JObject.Parse(File.ReadAllText(secondManifestPath));
        tampered["axis_failure"]!["private"] = "PRIVATE_TAMPER_SENTINEL";
        tampered["axis_failure"]!["unknown_field"] = "SECRET_TAMPER";
        File.WriteAllText(secondManifestPath, tampered.ToString());
        var secondRestored = Call(null, "Latest", directory, "axis")!;
        var sparseExport = Export(secondRestored);
        Check(sparseExport.PictureCount == 0, "axis_failure_without_image_exports_no_picture");
        using (var zip = new ZipArchive(new MemoryStream(sparseExport.Bytes)))
        {
            var manifest = JObject.Parse(ReadEntry(zip, "manifest.json"));
            var feedback = ReadEntry(zip, "feedback.txt");
            Check(JToken.DeepEquals(sparse, manifest["axis_failure"]), "axis_failure_manifest_resanitized_on_restart");
            Check(feedback.Contains("失败原因：战斗时钟（剩余秒数）与 AUTO 状态均无法读取（axis_runner_tick_clock_auto_unknown）")
                && feedback.Contains("失败帧：页面 未记录　剩余秒数 未读到　AUTO 未读到　缺少 auto、clock")
                && feedback.Contains("tick 3　任务 200013626　页面 unknown　剩余秒数 未读到　AUTO 未读到　结果页 否　缺少 clock")
                && feedback.Contains("\n附图\n无") && !feedback.Contains("SENTINEL") && !feedback.Contains("SECRET")
                && !feedback.Contains("TAMPER"), "axis_failure_sparse_feedback_and_no_tamper_leak");
        }

        // Evidence is only meaningful for axis runs; other functions ignore the event entirely.
        var daily = Call(null, "Begin", directory, "daily", "task")!;
        Receive(daily, "axis_failure", new JObject { ["failure_kind"] = "hud_unreadable",
            ["code"] = "axis_runner_tick_auto_unknown", ["missing"] = new JArray("auto") }, "daily");
        Check(JObject.Parse(File.ReadAllText(Path.Combine((string)Property(daily, "DirectoryPath")!, "manifest.json")))["axis_failure"] is null,
            "axis_failure_ignored_for_other_functions");
        Call(daily, "Finish", "complete", null);

        // Old axis logs without the new event keep their previous export shape.
        var legacyRoot = Path.Combine(directory, "legacy-axis");
        var legacyRun = new string('d', 32);
        var legacyFolder = Path.Combine(legacyRoot, ".runtime", "player-logs", "axis", legacyRun);
        Directory.CreateDirectory(legacyFolder);
        File.WriteAllText(Path.Combine(legacyFolder, "manifest.json"),
            new JObject { ["schema"] = "pcr-player-log-v1", ["function"] = "axis", ["run_id"] = legacyRun,
                ["version"] = "v0.4.0", ["outcome"] = "failed", ["summary"] = "旧日志没有轴失败诊断" }.ToString());
        var legacy = Call(null, "Latest", legacyRoot, "axis")!;
        using (var zip = new ZipArchive(new MemoryStream(Export(legacy).Bytes)))
        {
            var manifest = JObject.Parse(ReadEntry(zip, "manifest.json"));
            var feedback = ReadEntry(zip, "feedback.txt");
            Check(manifest["axis_failure"] is null && manifest["diagnostic"] is null
                && feedback.StartsWith("诊断摘要\n") && feedback.Contains("旧日志没有轴失败诊断")
                && !feedback.Contains("打轴器 HUD 失败诊断") && !feedback.Contains("失败原因："),
                "legacy_axis_log_without_axis_failure_exports_unchanged");
        }
    }

    internal static void CheckLabyrinthStartupExport(TaskQueueViewModel vm, string directory, string outcome)
    {
        var bytes = Export(Property(vm, "PlayerLog")!).Bytes;
        var path = Path.Combine(directory, $"labyrinth-startup-{outcome}.zip");
        File.WriteAllBytes(path, bytes);
        using var zip = ZipFile.OpenRead(path);
        var events = ReadEntry(zip, "events.log");
        Check((string?)JObject.Parse(ReadEntry(zip, "manifest.json"))["outcome"] == outcome
            && events.Contains("执行资源已释放"), "startup_export_outcome_and_release:" + outcome);
        if (outcome == "complete")
        {
            var cursor = 0;
            foreach (var stage in new[] { "核对黎明界账本", "加载路线与战斗组件", "检查角色加入动画设置",
                         "更新并核对角色加入动画设置", "初始化本地数据库与诊断记录" })
            {
                var start = events.IndexOf("正在" + stage, cursor, StringComparison.Ordinal);
                var timing = start < 0 ? -1 : events.IndexOf(stage + "耗时", start, StringComparison.Ordinal);
                Check(timing > start && start >= cursor, "startup_export_stage_and_duration:" + stage);
                cursor = timing + stage.Length;
            }
            return;
        }
        var elapsed = System.Text.RegularExpressions.Regex.Match(events, @"检查角色加入动画设置耗时 ([\d.,]+) 秒");
        Check(elapsed.Success && double.TryParse(elapsed.Groups[1].Value, out var seconds)
            && seconds >= (outcome == "startup_timeout" ? 40 : 0), "startup_export_interrupted_stage_duration:" + outcome);
        Check(events.Contains("检查角色加入动画设置等待超时") == (outcome == "startup_timeout"),
            "startup_export_distinguishes_timeout_from_stop:" + outcome);
        if (outcome == "startup_timeout")
        {
            var diagnostic = JObject.Parse(ReadEntry(zip, "manifest.json"))["diagnostic"];
            var feedback = ReadEntry(zip, "feedback.txt");
            Check((string?)diagnostic?["stage"] == "animation_probe" && (long?)diagnostic?["budget_ms"] == 45000
                && feedback.StartsWith("诊断摘要\n停止阶段：检查角色加入动画设置\n原错误码：startup_timeout"),
                "startup_export_structured_timeout");
        }
    }
    private static void CheckConnectionNativeLog(string root)
    {
        var nativeRoot = Path.Combine(root, "connection-native");
        Directory.CreateDirectory(Path.Combine(nativeRoot, "debug"));
        var time = DateTime.Now.AddSeconds(-1);
        string Line(DateTime when, int pid, string text) => $"[{when:yyyy-MM-dd HH:mm:ss.fff}][ERR][Px{pid}][fixture] {text}\n";
        var pid = Environment.ProcessId;
        File.WriteAllText(Path.Combine(nativeRoot, "debug", "maafw.log"),
            new string('x', 600 * 1024) + "\n" + Line(time.AddSeconds(-10), pid, "OLD_CONNECTION")
            + Line(time, pid + 1, "OTHER_PROCESS") + Line(time, pid, "CURRENT_FAILURE password=SECRET token=HIDDEN UID:123456789")
            + Line(time.AddMinutes(1), pid, "NEXT_CONNECTION"));
        File.WriteAllText(Path.Combine(nativeRoot, "debug", "maa.bak.2026.11.07-01.02.03.001.log"),
            Line(time, pid, "ROTATED_CONNECTION_LINE"));
        File.SetLastWriteTimeUtc(Path.Combine(nativeRoot, "debug", "maa.bak.2026.11.07-01.02.03.001.log"), DateTime.UtcNow.AddMinutes(-1));
        File.WriteAllText(Path.Combine(nativeRoot, "debug", "private.log"), Line(time, pid, "UNLISTED_LOG"));
        var log = Call(null, "Begin", nativeRoot, "daily", "connection")!;
        Call(log, "CaptureConnectionNativeLog", nativeRoot, time.AddSeconds(-1), time.AddSeconds(1));
        Call(log, "Finish", "failed", null);
        var bytes = Export(log).Bytes;
        using (var zip = new ZipArchive(new MemoryStream(bytes)))
        {
            using var reader = new StreamReader(zip.GetEntry("native.log")!.Open());
            var text = reader.ReadToEnd();
            Check(text.Contains("CURRENT_FAILURE") && text.Contains("ROTATED_CONNECTION_LINE"), "connection_native_tail_and_rotation");
            Check(text.IndexOf("ROTATED_CONNECTION_LINE", StringComparison.Ordinal) < text.IndexOf("CURRENT_FAILURE", StringComparison.Ordinal),
                "connection_native_keeps_newest_tail_last");
            Check(!text.Contains("OLD_CONNECTION") && !text.Contains("NEXT_CONNECTION") && !text.Contains("OTHER_PROCESS")
                && !text.Contains("UNLISTED_LOG"), "connection_native_window_process_and_allowlist");
            Check(!text.Contains("SECRET") && !text.Contains("HIDDEN") && !text.Contains("123456789"), "connection_native_redaction");
            Check(zip.GetEntry("native.log")!.Length <= 512 * 1024 && bytes.Length <= 16 * 1024 * 1024, "connection_native_bounded_export");
        }
        var empty = Call(null, "Begin", nativeRoot, "clan", "connection")!;
        Call(empty, "CaptureConnectionNativeLog", Path.Combine(nativeRoot, "missing"), time, DateTime.Now);
        Check(File.ReadAllText(Path.Combine((string)Property(empty, "DirectoryPath")!, "events.log")).Contains("未取得本次连接的底层日志"),
            "connection_without_native_log_explains_missing_evidence");
        Call(empty, "Finish", "failed", null);
    }
    private static void CheckFeedback(PcrLiveLogView view,TaskQueueViewModel vm,string root,string id,bool fromError)
    {
        var actions=typeof(PcrAlphaOwner).Assembly.GetType("MFAAvalonia.Pcr.PcrFeedbackActions",true)!;
        var opens=new List<string>();var copies=new List<string>();Window? dialog=null;
        var previous=actions.GetFields(Hidden).ToDictionary(f=>f,f=>f.GetValue(null));
        var label=id+(fromError?"-error":"-export");
        var target=Path.Combine(root,label+"-feedback.zip");
        var file=DispatchProxy.Create<IStorageFile,PlayerLogStorageProxy>();
        ((PlayerLogStorageProxy)(object)file).Filename=target;
        try
        {
            actions.GetField("Open",Hidden)!.SetValue(null,(Action<string>)(value=>opens.Add(value)));
            actions.GetField("CopyText",Hidden)!.SetValue(null,(Func<string,Task>)(value=>{copies.Add(value);return Task.CompletedTask;}));
            actions.GetField("PickFile",Hidden)!.SetValue(null,(Func<IStorageProvider,FilePickerSaveOptions,Task<IStorageFile?>>)((_,_)=>Task.FromResult<IStorageFile?>(file)));
            actions.GetField("WindowOpened",Hidden)!.SetValue(null,(Action<Window>)(window=>dialog=window));
            var store=Property(vm,"PlayerLog")!;
            var imagePath=Path.Combine((string)Property(store,"DirectoryPath")!,"image-"+new string('f',32)+".png");
            using(var picture=new RenderTargetBitmap(new PixelSize(1280,720))) picture.Save(imagePath);
            vm.PcrStartError="";
            var feedbackButton = view.GetLogicalDescendants().OfType<Button>().First(b => (string?)b.Content == "反馈问题");
            Check(feedbackButton.IsEffectivelyVisible && feedbackButton.IsEnabled, "feedback_available_without_start_error:"+label);
            vm.PcrStartError=fromError?"合成报错：此测试没有实际游戏、账号或反馈提交。":"";
            vm.IsRunning=fromError;
            var entry=view.GetLogicalDescendants().OfType<Button>().First(b=>(string?)b.Content==(fromError?"反馈问题":"导出本次日志"));
            Check(entry.IsEffectivelyVisible && entry.IsEnabled,"toolbar_entry:"+label);
            entry.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));Dispatcher.UIThread.RunJobs();
            Check(dialog!=null,"feedback_window_opened:"+id);
            Check(dialog!.GetLogicalDescendants().OfType<SelectableTextBlock>().Any(t=>t.IsEffectivelyVisible && t.Text?.Contains("a877236828@gmail.com")==true),"visible_feedback_address:"+label);
            Check(opens.Count==0,"opening_does_not_share:"+label);
            void Click(string name)=>dialog!.GetLogicalDescendants().OfType<Button>().First(b=>(string?)b.Content==name)
                .RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            void Until(Func<bool> ready)
            {
                var end=DateTime.UtcNow.AddSeconds(15);
                while(!ready()&&DateTime.UtcNow<end){Dispatcher.UIThread.RunJobs();System.Threading.Thread.Sleep(2);}
                Check(ready(),"feedback_action_completes:"+id);
            }
            var mailCount = 0;
            void OpenMail()
            {
                mailCount++;
                Click("写反馈邮件");
                Until(() => opens.Count(s => s.StartsWith("mailto:a877236828@gmail.com")) == mailCount);
            }
            Click("预览截图");Check(opens.Contains(imagePath),"preview_is_explicit_and_intercepted:"+id);
            Click("复制反馈邮箱");Check(copies.Contains("a877236828@gmail.com"),"copy_latest_email:"+id);
            var notes=dialog!.GetLogicalDescendants().OfType<TextBox>().Single(t=>t.Name=="PlayerFeedbackNotes");
            notes.Text="合成复现说明（首次）";
            Click("打开 GitHub 反馈页");Until(()=>opens.Any(s=>s.StartsWith("https://github.com/shiwandehongbai/Maa-PCR/issues/new?")));
            using(var zip=ZipFile.OpenRead(target))
            {
                Check(zip.Entries.Any(e=>e.FullName.EndsWith(".png")),"selected_picture_exported:"+id);
                Check(ReadEntry(zip, "feedback.txt").Contains("合成复现说明（首次）"), "notes_in_first_export:"+id);
            }
            Check(dialog.GetLogicalDescendants().OfType<TextBlock>().Any(t=>t.Text?.Contains("包含 1 张截图")==true), "actual_picture_count:"+id);
            Check(new FileInfo(target).Length<=16*1024*1024,"feedback_zip_limit:"+id);
            if (fromError)
            {
                using (var zip = ZipFile.OpenRead(target))
                    Check((string?)JObject.Parse(ReadEntry(zip, "manifest.json"))["outcome"] == "running", "initial_export_during_run:"+id);
                Call(vm, "FinishPlayerLog", "failed");
                vm.IsRunning=false;
                OpenMail();
                using var finishedZip = ZipFile.OpenRead(target);
                var finished = JObject.Parse(ReadEntry(finishedZip, "manifest.json"));
                Check((string?)finished["outcome"] == "failed" && ((string?)finished["summary"])?.Contains("合成报错") == true
                    && ReadEntry(finishedZip, "feedback.txt").Contains("合成复现说明（首次）"), "finished_run_regenerates_same_selection_and_notes:"+id);
            }
            notes.Text="合成复现说明（修订）";
            OpenMail();
            using(var zip=ZipFile.OpenRead(target))
            {
                Check(zip.Entries.Any(e=>e.FullName.EndsWith(".png")),"reexport_same_picture_selection:"+id);
                Check(ReadEntry(zip, "feedback.txt").Contains("合成复现说明（修订）"), "changed_note_reexported:"+id);
            }
            foreach(var box in dialog!.GetLogicalDescendants().OfType<CheckBox>())box.IsChecked=false;
            OpenMail();
            using(var zip=ZipFile.OpenRead(target))Check(!zip.Entries.Any(e=>e.FullName.EndsWith(".png")),"unselected_picture_removed:"+id);
            Check(dialog.GetLogicalDescendants().OfType<TextBlock>().Any(t=>t.Text?.Contains("包含 0 张截图")==true), "actual_empty_picture_count:"+id);
            Check(!opens.Select(Uri.UnescapeDataString).Any(s=>s.Contains("合成复现说明")), "compose_does_not_share_notes:"+id);
            Click("复制反馈说明");Check(copies.Any(s=>s.Contains("运行编号") && s.Contains("合成复现说明（修订）")),"copy_feedback_without_mail_client:"+id);
            Click("打开日志包位置");Check(opens.Contains(Path.GetDirectoryName(target)!),"open_saved_package_directory:"+id);
            Check(dialog.GetLogicalDescendants().OfType<TextBlock>().Any(t=>t.Text?.Contains("尚未发送")==true),"prepare_never_claims_sent:"+id);
            using var frame=new RenderTargetBitmap(new PixelSize(680,580));frame.Render(dialog);
            frame.Save(Path.Combine(root,label+"-feedback-window.png"));
        }
        finally
        {
            vm.IsRunning=false;
            dialog?.Close();Dispatcher.UIThread.RunJobs();
            foreach(var pair in previous)pair.Key.SetValue(null,pair.Value);
        }
    }
    private static void CheckRunHandoff(Func<string,TaskQueueViewModel> owner)
    {
        var finalize=typeof(MaaProcessor).GetMethod("FinalizePcrRunAsync",Hidden)!;
        foreach(var id in new[]{"pcr-alpha-v1",PcrClanGuide.ProfileId})
        foreach(var status in new[]{MFATask.MFATaskStatus.SUCCEEDED,MFATask.MFATaskStatus.FAILED,MFATask.MFATaskStatus.STOPPED})
        foreach(var restartOnUnlock in new[]{true,false})
        {
            var vm=owner(id);var processor=vm.Processor;
            foreach(var field in new[]{"_agentContexts","_screenshotTaskerInitLock","_liveViewScreencapJobLock","_detachedScreenshotTaskersLock","_detachedScreenshotTaskers"}) New(processor,field);
            Call(vm,"BeginPcrRunFeedback");Dispatcher.UIThread.RunJobs();
            var oldLog=Property(vm,"PlayerLog")!;
            vm.IsRunning=true;vm.PcrCleanupPending=true;Set(processor,"_isTaskRunActive",1);
            object? newLog=null;bool? oldLogClosedAtUnlock=null;string? oldErrorAtUnlock=null;
            void Restart()
            {
                Call(vm,"BeginPcrRunFeedback");newLog=Property(vm,"PlayerLog");
                Set(processor,"_isTaskRunActive",1);vm.IsRunning=true;vm.PcrCleanupPending=false;
            }
            System.ComponentModel.PropertyChangedEventHandler unlocked=(_,e)=>
            {
                if(!restartOnUnlock||e.PropertyName!=nameof(vm.PcrCleanupPending)||vm.PcrCleanupPending||newLog!=null)return;
                oldLogClosedAtUnlock=(bool)Property(oldLog,"IsFinished")!;oldErrorAtUnlock=vm.PcrStartError;
                Restart();
            };
            vm.PropertyChanged+=unlocked;
            try
            {
                // Keep the UI queue paused until cleanup has posted its completion callbacks.
                Task.Run(async()=>await (Task)finalize.Invoke(processor,[status])!).WaitAsync(TimeSpan.FromSeconds(15)).GetAwaiter().GetResult();
                if(!restartOnUnlock)Restart();
                Dispatcher.UIThread.RunJobs();
                var label=id+status+restartOnUnlock;
                Check(newLog!=null,"restart_reached:"+label);
                Check(string.IsNullOrEmpty(vm.PcrStartError),"late_failure_does_not_replace_new_run_error:"+label);
                Check(vm.IsRunning&&processor.IsTaskRunActive,"late_idle_does_not_stop_new_run:"+label);
                Check(!(bool)Property(newLog!,"IsFinished")!,"late_finish_does_not_close_new_log:"+label);
                var newText=File.ReadAllText(Path.Combine((string)Property(newLog!,"DirectoryPath")!,"events.log"));
                Check(!newText.Contains("执行资源已释放")&&!newText.Contains("本次任务未完成"),"new_run_has_no_old_completion_text:"+label);
                var oldManifest=JObject.Parse(File.ReadAllText(Path.Combine((string)Property(oldLog,"DirectoryPath")!,"manifest.json")));
                Check((string?)oldManifest["outcome"]==(status==MFATask.MFATaskStatus.SUCCEEDED?"complete":status==MFATask.MFATaskStatus.FAILED?"failed":"stopped"),"old_log_keeps_its_terminal_outcome:"+label);
                if(status==MFATask.MFATaskStatus.FAILED)
                    Check((string?)oldManifest["summary"]=="本次任务未完成，请查看本次实时日志。","terminal_summary_kept_before_new_run:"+label);
                if(restartOnUnlock)
                {
                    Check(oldLogClosedAtUnlock==true,"log_closed_before_unlock:"+label);
                    if(status==MFATask.MFATaskStatus.FAILED)Check(!string.IsNullOrEmpty(oldErrorAtUnlock),"failure_attached_before_unlock:"+label);
                }
            }
            finally
            {
                vm.PropertyChanged-=unlocked;Set(processor,"_isTaskRunActive",0);vm.IsRunning=false;vm.PcrCleanupPending=false;
                Call(vm,"FinishPlayerLog","stopped");Dispatcher.UIThread.RunJobs();
            }
        }
    }
    private static void CheckLifecycle(Func<string,TaskQueueViewModel> owner)
    {
        var type=typeof(PcrAlphaOwner);
        var current=type.GetField("current",Hidden)!;
        var sessionType=type.GetNestedType("Session",BindingFlags.NonPublic)!;
        var configType=type.GetNestedType("ValidatedConfig",BindingFlags.NonPublic)!;
        var gate=type.Assembly.GetType("MFAAvalonia.Pcr.PcrProfileRunGate",true)!;
        object Construct(Type t,params object?[] args)=>Activator.CreateInstance(t,BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Instance,null,args,null)!;
        foreach(var id in new[]{"pcr-alpha-v1",PcrClanGuide.ProfileId})
        foreach(var status in new[]{MFATask.MFATaskStatus.SUCCEEDED,MFATask.MFATaskStatus.FAILED,MFATask.MFATaskStatus.STOPPED})
        {
            var vm=owner(id); var processor=vm.Processor;
            foreach(var field in new[]{"_agentContexts","_screenshotTaskerInitLock","_liveViewScreencapJobLock","_detachedScreenshotTaskersLock","_detachedScreenshotTaskers"}) New(processor,field);
            Set(processor,"_isTaskRunActive",1);
            var session=Construct(sessionType,processor,JObject.Parse("{\"selected_modules\":[\"rewards\"]}"),Construct(configType,"{}"),new PcrStartConsent("","gui-current-state",[],false),PcrAxisRunner.RawGzipBackend);
            current.SetValue(null,session);
            var completion=new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var finalize=typeof(MaaProcessor).GetMethod("FinalizePcrRunAsync",Hidden)!;
            var task=(Task)typeof(MaaProcessor).GetMethod("ExecuteStopCore",Hidden)!.Invoke(processor,new object[]{true,(Func<Task>)(async()=>{
                await completion.Task; await (Task)finalize.Invoke(processor,[status])!;
            })})!;
            Check(!task.IsCompleted && (bool)gate.GetProperty("Busy",Hidden)!.GetValue(null)!,"cleanup_wait_keeps_switch_locked:"+id+status);
            completion.SetResult(); Complete(task);
            Check(current.GetValue(null)==null && !processor.IsTaskRunActive && !vm.PcrCleanupPending,"terminal_run_releases_owner:"+id+status);
        }
        var stoppedVm=owner("pcr-alpha-v1"); var stoppedProcessor=stoppedVm.Processor;
        foreach(var field in new[]{"_agentContexts","_screenshotTaskerInitLock","_liveViewScreencapJobLock","_detachedScreenshotTaskersLock","_detachedScreenshotTaskers","_stopLock","_tempTasks"}) New(stoppedProcessor,field);
        Set(stoppedProcessor,"_isTaskRunActive",1); Set(stoppedProcessor,"_stopCompletionMessageHandled",1);
        var callbackCount=0;
        var stop=typeof(MaaProcessor).GetMethod("StopInternal",Hidden)!;
        Task RequestStop()=>(Task)stop.Invoke(stoppedProcessor,[MFATask.MFATaskStatus.STOPPED,true,true,false,(Action)(()=>callbackCount++)])!;
        Complete(RequestStop());Complete(RequestStop());
        Check(callbackCount==1 && !stoppedVm.PcrCleanupPending && !stoppedProcessor.IsTaskRunActive,"duplicate_stop_runs_cleanup_and_callback_once");
        var idleVm=owner("pcr-alpha-v1");
        New(idleVm.Processor,"_stopLock");
        Check(!(bool)typeof(MaaProcessor).GetMethod("ShouldProcessStop",Hidden)!.Invoke(idleVm.Processor,[false])!,"idle_stop_has_no_resources_to_release");
        Check(!idleVm.PcrCleanupPending && !idleVm.Processor.IsTaskRunActive,"idle_stop_does_not_enter_cleanup_state");
        var faultVm=owner("pcr-alpha-v1");var faultProcessor=faultVm.Processor;
        foreach(var field in new[]{"_agentContexts","_screenshotTaskerInitLock","_liveViewScreencapJobLock","_detachedScreenshotTaskersLock","_detachedScreenshotTaskers","_stopLock","_tempTasks","_commandQueue","_commandThreadCts"}) New(faultProcessor,field);
        Set(faultProcessor,"_isTaskRunActive",1);Set(faultProcessor,"_stopCompletionMessageHandled",1);
        var faultOwner=Construct(sessionType,faultProcessor,JObject.Parse("{\"selected_modules\":[\"rewards\"]}"),Construct(configType,"{}"),new PcrStartConsent("","gui-current-state",[],false),PcrAxisRunner.RawGzipBackend);
        current.SetValue(null,faultOwner);
        var queue=(System.Collections.Concurrent.BlockingCollection<Func<Task>>)typeof(MaaProcessor).GetField("_commandQueue",Hidden)!.GetValue(faultProcessor)!;
        var cancel=(System.Threading.CancellationTokenSource)typeof(MaaProcessor).GetField("_commandThreadCts",Hidden)!.GetValue(faultProcessor)!;
        queue.Add(()=>throw new InvalidOperationException("synthetic initialization failure"));
        var loop=Task.Run(()=>{Set(faultProcessor,"_commandThread",System.Threading.Thread.CurrentThread);typeof(MaaProcessor).GetMethod("CommandLoop",Hidden)!.Invoke(faultProcessor,null);});
        try
        {
            var end=DateTime.UtcNow.AddSeconds(15);
            while(faultProcessor.IsTaskRunActive&&DateTime.UtcNow<end){Dispatcher.UIThread.RunJobs();System.Threading.Thread.Sleep(2);}
            Dispatcher.UIThread.RunJobs();
            Check(!faultProcessor.IsTaskRunActive&&current.GetValue(null)==null&&!faultVm.PcrCleanupPending,"initialization_exception_uses_awaited_cleanup_queue");
        }
        finally {cancel.Cancel();queue.CompleteAdding();Complete(loop);cancel.Dispose();queue.Dispose();}
        var failedVm=owner("pcr-alpha-v1"); var failedProcessor=failedVm.Processor;
        foreach(var field in new[]{"_agentContexts","_screenshotTaskerInitLock","_liveViewScreencapJobLock","_detachedScreenshotTaskersLock","_detachedScreenshotTaskers"}) New(failedProcessor,field);
        Set(failedProcessor,"_isTaskRunActive",1);
        var retained=Construct(sessionType,failedProcessor,JObject.Parse("{\"selected_modules\":[\"rewards\"]}"),Construct(configType,"{}"),new PcrStartConsent("","gui-current-state",[],false),PcrAxisRunner.RawGzipBackend);
        sessionType.GetField("CleanupUnconfirmed")!.SetValue(retained,true); current.SetValue(null,retained);
        try
        {
            Complete((Task)typeof(MaaProcessor).GetMethod("FinalizePcrRunAsync",Hidden)!.Invoke(failedProcessor,[MFATask.MFATaskStatus.FAILED])!);
            throw new Exception("unconfirmed_cleanup_was_accepted");
        }
        catch(InvalidOperationException ex) when(ex.Message.Contains("shutdown")) { count++; }
        Check(ReferenceEquals(current.GetValue(null),retained) && failedProcessor.IsTaskRunActive
            && (bool)gate.GetProperty("Busy",Hidden)!.GetValue(null)!,"unconfirmed_cleanup_keeps_owner_and_switch_lock");
        sessionType.GetField("CleanupUnconfirmed")!.SetValue(retained,false);
        PcrAlphaOwner.Release(failedProcessor);
        typeof(MaaProcessor).GetMethod("EndTaskRun",Hidden)!.Invoke(failedProcessor,[Property(failedVm,"CurrentPcrFeedbackRun"),null]);
        Dispatcher.UIThread.RunJobs();
        Check(!failedProcessor.IsTaskRunActive && !failedVm.PcrCleanupPending,"released_failed_run_ends_without_device_probe");
    }
}

public class PlayerLogStorageProxy : DispatchProxy
{
    public string Filename { get; set; }="";
    protected override object? Invoke(MethodInfo? method,object?[]? args)=>method!.Name switch
    {
        "get_Path"=>new Uri(Filename),
        "get_Name"=>Path.GetFileName(Filename),
        "OpenWriteAsync"=>Task.FromResult<Stream>(new FileStream(Filename,FileMode.Create,FileAccess.Write,FileShare.None)),
        "Dispose"=>null,
        _=>throw new NotSupportedException(method.Name)
    };
}
