using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

// Player diagnostics only. Business ledgers and execution authority never live here.
internal sealed class PcrPlayerRunLog
{
    private const int MaxPictures = 6;
    internal const long Quota = 16 * 1024 * 1024;
    internal const string FeedbackEmail = "a877236828@gmail.com";
    internal const string IssueUrl = "https://github.com/shiwandehongbai/Maa-PCR/issues/new";
    private static readonly object Gate = new();
    private static readonly Regex Id = new("^[0-9a-f]{32}$");
    private static readonly Regex ImageName = new("^image-[0-9a-f]{32}\\.png$");
    private static readonly Regex DiagnosticCode = new(@"^[a-zA-Z0-9_./-]{1,1024}$");
    private static readonly HashSet<string> Active = new(StringComparer.OrdinalIgnoreCase);
    // Only closed runs are cached. The worker can publish pictures before the GUI receives their events.
    private static readonly Dictionary<string, long> ClosedRunBytes = new(StringComparer.OrdinalIgnoreCase);
    internal const int FeedbackNoteLimit = 2000;
    private DateTimeOffset? startedAt;
    private string? version;
    private string? outcome;
    private string? summary;
    private JObject? diagnostic;
    private readonly JObject imageEvidence = new();
    private long revision;
    internal string Function { get; }
    internal string RunId { get; }
    internal string? Source { get; private set; }
    internal long Revision => Interlocked.Read(ref revision);
    internal bool IsFinished { get; private set; }
    internal string DirectoryPath { get; }
    private string FeatureDirectory => Path.GetDirectoryName(DirectoryPath)!;
    internal string Title => Function switch { "labyrinth" => "黎明界", "clan" => "公会战", "axis" => "打轴器", _ => "日常" };
    private PcrPlayerRunLog(string root, string function, string run)
    {
        if (function is not ("daily" or "labyrinth" or "clan" or "axis") || !Id.IsMatch(run)) throw new ArgumentException("Invalid diagnostic identity");
        Function = function; RunId = run;
        DirectoryPath = Path.Combine(Path.GetFullPath(root), ".runtime", "player-logs", function, run);
    }
    internal static PcrPlayerRunLog Begin(string root, string function, string source = "task")
    {
        lock (Gate)
        {
            var log = new PcrPlayerRunLog(root, function, Guid.NewGuid().ToString("N"))
            {
                startedAt = DateTimeOffset.UtcNow,
                Source = source,
                version = PcrSoftwareUpdateService.InstalledVersion(AppContext.BaseDirectory),
                outcome = "running"
            };
            var parent = log.DirectoryPath;
            while (!Directory.Exists(parent)) parent = Path.GetDirectoryName(parent)!;
            if (!PcrLogFiles.IsRegularPath(Path.GetPathRoot(parent)!, parent)) throw new IOException("Linked diagnostic directory rejected");
            Directory.CreateDirectory(log.DirectoryPath);
            log.RequireRegular();
            Active.Add(log.DirectoryPath);
            log.WriteManifest();
            log.Trim();
            return log;
        }
    }
    internal static PcrPlayerRunLog? Latest(string root, string function)
    {
        lock (Gate)
        {
            var folder = Path.Combine(root, ".runtime", "player-logs", function);
            if (!Directory.Exists(folder)) return null;
            var log = Directory.EnumerateDirectories(folder)
                .Where(p => Id.IsMatch(Path.GetFileName(p)) && File.Exists(Path.Combine(p, "manifest.json")))
                .OrderByDescending(Directory.GetLastWriteTimeUtc)
                .Select(p => new PcrPlayerRunLog(root, function, Path.GetFileName(p)))
                .FirstOrDefault(p => PcrLogFiles.IsRegularPath(root, p.DirectoryPath));
            try { log?.ReadManifest(); }
            catch (JsonException) { /* The other diagnostic files are still available. */ }
            return log;
        }
    }
    private void RequireRegular() => _ = PcrLogFiles.IsRegularPath(Path.GetPathRoot(DirectoryPath)!, DirectoryPath)
        ? true : throw new IOException("Linked diagnostics rejected");
    private void RequireFile(string path)
    {
        var file = new FileInfo(path);
        if (file.LinkTarget != null || file.Exists && !PcrLogFiles.IsRegularPath(DirectoryPath, path))
            throw new IOException("Linked diagnostic file rejected");
    }
    internal static string Sanitize(string text)
    {
        const string secretLabel = @"(?i)((?:password|passwd|authorization|access[_-]?key|token|ticket|credential|cookie|账号|密码|令牌)[""']?\s*[=:：]\s*)";
        const string secretValue = @"(?:""(?:[^""\\\r\n]|\\[^\r\n])*""|'(?:[^'\\\r\n]|\\[^\r\n])*'|[""']?(?:Bearer[ \t]+)?[^""'\s,;}]+)";
        text = Regex.Replace(text, secretLabel + secretValue, "$1[已移除]");
        text = Regex.Replace(text, @"(?i)(account_id|viewer_id|玩家\s*ID|UID)[""']?(\s*[=:：]\s*)[""']?\d+", "$1$2[已移除]");
        return Regex.Replace(text, @"(?i)[A-Z]:[\\/]Users[\\/][^\\/\s]+", "%USERPROFILE%");
    }
    internal void Append(string text, bool native = false)
    {
        lock (Gate)
        {
            RequireRegular();
            text = Sanitize(text);
            if (text.Length > 4096) text = text[..4096];
            var path = Path.Combine(DirectoryPath, native ? "native.log" : "events.log");
            RequireFile(path);
            File.AppendAllText(path, $"[{DateTime.Now:HH:mm:ss}] {text}\n", new UTF8Encoding(false));
            Interlocked.Increment(ref revision);
            Tail(path, native ? 512 * 1024 : 2 * 1024 * 1024);
            Trim(append: true);
        }
    }
    internal void CaptureConnectionNativeLog(string root, DateTime startedAt, DateTime endedAt)
    {
        var captured = 0;
        try
        {
            var prefix = new Regex(@"^\[(?<time>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\]\[[A-Z]+\]\[Px" + Environment.ProcessId + @"\]",
                RegexOptions.None, TimeSpan.FromSeconds(1));
            var directory = Path.Combine(root, "debug");
            // Only bounded native tails from this process and this connection window are shared.
            foreach (var path in PcrLogFiles.OrdinaryFiles(root)
                         .Where(p => string.Equals(Path.GetDirectoryName(p), directory, StringComparison.OrdinalIgnoreCase))
                         .OrderByDescending(File.GetLastWriteTimeUtc).Take(4).OrderBy(File.GetLastWriteTimeUtc))
            {
                if (!PcrLogFiles.IsRegularPath(Path.GetPathRoot(path)!, path)) continue;
                using var input = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
                var bytes = new byte[(int)Math.Min(input.Length, 512 * 1024)];
                input.Seek(-bytes.Length, SeekOrigin.End);
                input.ReadExactly(bytes);
                foreach (var line in Encoding.UTF8.GetString(bytes).Split('\n'))
                {
                    var match = prefix.Match(line);
                    if (!match.Success || !DateTime.TryParseExact(match.Groups["time"].Value, "yyyy-MM-dd HH:mm:ss.fff",
                            CultureInfo.InvariantCulture, DateTimeStyles.None, out var time)
                        || time < startedAt || time > endedAt) continue;
                    Append(line.TrimEnd('\r'), native: true);
                    captured++;
                }
            }
        }
        catch { Append("部分底层连接日志无法读取；已保留连接目标和界面报错。"); }
        Append(captured == 0 ? "未取得本次连接的底层日志；请附上报错截图。"
            : "已附上本进程在连接等待期间的底层日志片段（可能因轮换或大小限制截断）。");
    }
    private static void Tail(string path, int limit)
    {
        if (new FileInfo(path).Length <= limit) return;
        string tail;
        using (var input = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
        {
            input.Seek(-limit / 2, SeekOrigin.End);
            using var reader = new StreamReader(input, Encoding.UTF8);
            _ = reader.ReadLine();
            tail = reader.ReadToEnd();
        }
        File.WriteAllText(path, "[较早日志已轮换]\n" + tail, new UTF8Encoding(false));
    }
    internal void Finish(string outcome, string? summary = null)
    {
        lock (Gate)
        {
            if (IsFinished) return;
            RequireRegular();
            this.outcome = outcome;
            this.summary = Limit(Sanitize(summary ?? ""), 1200).Trim();
            WriteManifest();
            Interlocked.Increment(ref revision);
            Active.Remove(DirectoryPath); Trim();
            IsFinished = true;
        }
    }
    private void WriteManifest()
    {
        var path = Path.Combine(DirectoryPath, "manifest.json");
        RequireFile(path);
        var manifest = new JObject { ["schema"] = "pcr-player-log-v1", ["function"] = Function,
            ["run_id"] = RunId, ["source"] = Source, ["started_at"] = startedAt?.ToString("O"),
            ["updated_at"] = DateTimeOffset.UtcNow.ToString("O"), ["outcome"] = outcome, ["summary"] = summary,
            ["screenshot_note"] = "截图来源或缺图原因见 events.log，实际随包导出的图片以 ZIP 内文件为准。",
            ["version"] = version };
        if (diagnostic is not null) manifest["diagnostic"] = diagnostic.DeepClone();
        if (imageEvidence.HasValues) manifest["image_evidence"] = imageEvidence.DeepClone();
        File.WriteAllText(path, manifest.ToString(), new UTF8Encoding(false));
    }
    private void ReadManifest()
    {
        var path = Path.Combine(DirectoryPath, "manifest.json");
        RequireFile(path);
        using var file = File.OpenText(path);
        using var reader = new JsonTextReader(file) { DateParseHandling = DateParseHandling.None };
        var manifest = JObject.Load(reader);
        string? Text(string key) => manifest[key]?.Type == JTokenType.String ? (string?)manifest[key] : null;
        if (Text("schema") != "pcr-player-log-v1" || Text("run_id") != RunId || Text("function") != Function) return;
        Source = Text("source");
        if (DateTimeOffset.TryParse(Text("started_at"), CultureInfo.InvariantCulture, DateTimeStyles.None, out var time))
            startedAt = time;
        version = Text("version");
        outcome = Text("outcome");
        summary = Limit(Sanitize(Text("summary") ?? ""), 1200).Trim();
        diagnostic = ReadDiagnostic(manifest["diagnostic"] as JObject);
        imageEvidence.RemoveAll();
        if (manifest["image_evidence"] is JObject evidence)
            foreach (var image in evidence.Properties().Where(item => ImageName.IsMatch(item.Name)).Take(MaxPictures))
                if (image.Value is JObject imageData) imageEvidence[image.Name] = ReadImageEvidence(imageData);
        IsFinished = outcome is not null and not "running";
    }
    private static bool Owned(string path) => Path.GetFileName(path) is "manifest.json" or "events.log" or "native.log"
        || ImageName.IsMatch(Path.GetFileName(path));
    private IEnumerable<string> Files(string directory) => Directory.EnumerateFiles(directory)
        .Where(p => Owned(p) && PcrLogFiles.IsRegularPath(FeatureDirectory, p));
    private long SizeOfRuns(IEnumerable<string> runs) => runs.SelectMany(Files).Sum(p => new FileInfo(p).Length);

    private void Trim(bool append = false)
    {
        var feature = FeatureDirectory;
        var active = Active.Where(p => string.Equals(Path.GetDirectoryName(p), feature, StringComparison.OrdinalIgnoreCase))
            .Where(p => Directory.Exists(p) && PcrLogFiles.IsRegularPath(feature, p)).ToArray();
        if (append && Active.Contains(DirectoryPath) && ClosedRunBytes.TryGetValue(feature, out var knownClosedBytes)
            && knownClosedBytes + SizeOfRuns(active) <= Quota) return;

        // Reconcile from disk at begin, finish, image receipt, export, or whenever the budget is exhausted.
        ClosedRunBytes.Remove(feature);
        var runs = Directory.EnumerateDirectories(FeatureDirectory).Where(p => Id.IsMatch(Path.GetFileName(p))
            && PcrLogFiles.IsRegularPath(FeatureDirectory, p)).ToArray();
        long closedBytes = SizeOfRuns(runs.Where(p => !Active.Contains(p)));
        long total = closedBytes + SizeOfRuns(active);
        if (total <= Quota)
        {
            if (active.Length > 0) ClosedRunBytes[feature] = closedBytes;
            return;
        }
        bool Failed(string directory)
        {
            try { return (string?)JObject.Parse(File.ReadAllText(Path.Combine(directory,"manifest.json")))["outcome"]
                is "failed" or "worker_no_result" or "cleanup_unconfirmed" or "not_started"; }
            catch { return false; }
        }
        var recentError = runs.Where(Failed).MaxBy(Directory.GetLastWriteTimeUtc);
        foreach (var run in runs.Where(p => p != DirectoryPath && !Active.Contains(p))
                     .OrderBy(p => p == recentError).ThenBy(Directory.GetLastWriteTimeUtc))
        {
            if (total <= Quota) break;
            foreach (var file in Files(run).ToArray()) { total -= new FileInfo(file).Length; File.Delete(file); }
            if (!Directory.EnumerateFileSystemEntries(run).Any()) Directory.Delete(run);
        }
        // Discard contextual frames before the failure frame when the run reaches its quota.
        foreach (var picture in Files(DirectoryPath).Where(p => ImageName.IsMatch(Path.GetFileName(p)))
                     .OrderByDescending(ImagePriority).ThenBy(File.GetLastWriteTimeUtc).ToArray())
        {
            if (total <= Quota) break;
            total -= new FileInfo(picture).Length; File.Delete(picture);
        }
        if (total > Quota) throw new IOException("Player diagnostic quota exceeded");
    }
    internal string[] Screenshots()
    {
        lock (Gate) { RequireRegular(); return Files(DirectoryPath).Where(p => ImageName.IsMatch(Path.GetFileName(p))).OrderBy(File.GetLastWriteTimeUtc).ToArray(); }
    }
    // The axis runner pauses a battle it cannot continue and leaves it to the player.
    // A notice is display-only like every other player-log row; it never becomes a
    // business receipt and never affects execution state.
    internal (string Text, string Level)? ReceiveNotice(JObject message)
    {
        if ((string?)message["run_id"] != RunId || (string?)message["function"] != Function) return null;
        if ((string?)message["event"] != "notice") return null;
        // The owner pipe adds kind; this child's stdout envelope omits it, so accept both.
        if ((string?)message["kind"] is not (null or "player_log")) return null;
        if (message["text"]?.Type != JTokenType.String) return null;
        var text = Sanitize(message["text"]!.ToString()).Trim();
        if (text.Length == 0) return null;
        if (text.Length > 4096) text = text[..4096];
        Append(text);
        return (string?)message["level"] switch
        {
            "error" => (text, "error"),
            "info" => (text, "info"),
            _ => (text, "warn")
        };
    }
    internal string? Receive(JObject message)
    {
        if ((string?)message["run_id"] != RunId || (string?)message["function"] != Function) return null;
        var kind = (string?)message["event"];
        if (kind is "text" or "native")
        {
            if (message["text"]?.Type != JTokenType.String) return null;
            var text = Sanitize(message["text"]!.ToString());
            Append(text, native: kind == "native");
            return kind == "text" ? text : null;
        }
        if (kind == "diagnostic" && ReadDiagnostic(message) is { } received)
        {
            lock (Gate)
            {
                if (IsFinished) return null;
                RequireRegular();
                diagnostic = received;
                WriteManifest();
                Interlocked.Increment(ref revision);
                Trim(append: true);
            }
        }
        if (kind == "image")
        {
            var name = (string?)message["name"] ?? "";
            if (!ImageName.IsMatch(name)) return null;
            lock (Gate)
            {
                RequireRegular();
                var path = Path.Combine(DirectoryPath, name);
                if (!File.Exists(path) || !PcrLogFiles.IsRegularPath(DirectoryPath, path) || new FileInfo(path).Length > 8 * 1024 * 1024) return null;
                var bytes = File.ReadAllBytes(path);
                if (!bytes.AsSpan().StartsWith(new byte[] {137,80,78,71,13,10,26,10})
                    || !string.Equals(Convert.ToHexStringLower(SHA256.HashData(bytes)), (string?)message["sha256"], StringComparison.Ordinal)) return null;
                imageEvidence[name] = ReadImageEvidence(message);
                while (imageEvidence.Count > MaxPictures) imageEvidence.Properties().First().Remove();
                WriteManifest();
                Interlocked.Increment(ref revision);
                Trim();
            }
        }
        return null;
    }

    private static void CopyNumber(JObject from, JObject to, string key)
    {
        if (from[key]?.Type == JTokenType.Integer && long.TryParse(from[key]!.ToString(), out var number) && number >= 0)
            to[key] = number;
    }

    private static void CopyRoles(JObject from, JObject to, string key, int limit)
    {
        if (from[key] is JArray roles && roles.Count <= limit &&
            roles.All(r => r.Type == JTokenType.String && Regex.IsMatch(r.ToString(), @"\A[0-9]{4,6}\z")))
            to[key] = roles.DeepClone();
    }

    private static JObject ReadObservation(JObject source)
    {
        var row = new JObject();
        foreach (var key in new[] { "task_id", "reco_id", "at_ms", "native_ms", "portrait_ms", "card_count", "tab" })
            CopyNumber(source, row, key);
        foreach (var key in new[] { "ok", "stable", "empty_verified", "members_only" })
            if (source[key]?.Type == JTokenType.Boolean) row[key] = source[key]!.DeepClone();
        foreach (var key in new[] { "issue", "kind", "filter", "anchor" })
            if (source[key] is JValue { Type: JTokenType.String, Value: string value }
                && Regex.IsMatch(value, @"\A[a-zA-Z0-9_]{1,80}\z")) row[key] = value;
        CopyRoles(source, row, "selected", 5);
        return row;
    }

    private static JObject? ReadDiagnostic(JObject? message)
    {
        if (message is null) return null;
        var clean = new JObject();
        foreach (var key in new[] { "stage", "reason", "operation", "operation_id", "source_page", "expected_pages",
                                   "last_issue", "retry_decision", "combat_kind", "last_page", "target_filter", "last_filter", "input_state", "timeout_node" })
            if (message[key] is JValue { Type: JTokenType.String, Value: string code } && DiagnosticCode.IsMatch(code))
                clean[key] = code;
        foreach (var key in new[] { "source_task", "input_task", "last_task", "failure_task", "timeout_task",
                                   "team", "wait_ms", "budget_ms", "observations", "failed_reads", "issue_task",
                                   "block_id", "operation_ms", "operation_budget_ms", "input_at_ms", "remaining_ms",
                                   "retries", "screenshot_total_ms", "screenshot_count", "recognition_total_ms",
                                   "recognition_count", "ocr_total_ms", "ocr_count" })
            CopyNumber(message, clean, key);
        foreach (var key in new[] { "stage_label", "wait_note", "missing_failure", "missing_before" })
            if (message[key] is JValue { Type: JTokenType.String, Value: string value })
                clean[key] = Limit(Sanitize(value).Replace('\r', ' ').Replace('\n', ' '), 160);
        if (message["recent"] is JArray recent)
        {
            var tasks = new JArray();
            foreach (var task in recent.OfType<JObject>().TakeLast(5))
            {
                if (task["node"] is not JValue { Type: JTokenType.String, Value: string node }
                    || !Regex.IsMatch(node, @"\A[A-Za-z][A-Za-z0-9_]{0,127}\z")
                    || task["result"]?.ToString() is not ("ok" or "miss" or "timeout")) continue;
                var item = new JObject { ["node"] = node, ["result"] = task["result"]!.ToString() };
                CopyNumber(task, item, "task_id");
                CopyNumber(task, item, "native_ms");
                tasks.Add(item);
            }
            clean["recent"] = tasks;
        }
        if (message["reads"] is JArray reads)
            clean["reads"] = new JArray(reads.OfType<JObject>().TakeLast(8).Select(ReadObservation));
        foreach (var key in new[] { "roster", "expected_roster", "expected_selected", "previous_selected" })
            CopyRoles(message, clean, key, key.EndsWith("selected", StringComparison.Ordinal) ? 5 : 128);
        if (message["members_only"]?.Type == JTokenType.Boolean)
            clean["members_only"] = message["members_only"]!.DeepClone();
        if (message["role_id"] is JValue { Type: JTokenType.String, Value: string role }
            && Regex.IsMatch(role, @"\A[0-9]{4,6}\z")) clean["role_id"] = role;
        if (message["native_idle"]?.Type == JTokenType.Boolean)
            clean["native_idle"] = message["native_idle"]!.DeepClone();
        if (message["click_point"] is JArray { Count: 2 } point &&
            point.All(p => p.Type == JTokenType.Integer && int.TryParse(p.ToString(), out var n) && n is >= 0 and <= 32767))
            clean["click_point"] = point.DeepClone();
        return clean.HasValues ? clean : null;
    }

    private static JObject ReadImageEvidence(JObject message)
    {
        var role = message["role"]?.Type == JTokenType.String ? (string?)message["role"] : null;
        var image = new JObject { ["role"] = role is "failure" or "before" or "reference" or "prior_miss" or "after" or "last" ? role : "unrecorded" };
        if (message["requires_review"] is JValue { Type: JTokenType.Boolean, Value: true })
            image["requires_review"] = true;
        CopyNumber(message, image, "at_ms");
        if (message["sha256"] is JValue { Type: JTokenType.String, Value: string sha }
            && Regex.IsMatch(sha, @"\A[0-9a-f]{64}\z")) image["sha256"] = sha;
        CopyNumber(message, image, "task_id");
        CopyNumber(message, image, "reco_id");
        if (message["operation_id"] is JValue { Type: JTokenType.String, Value: string operationId } && Id.IsMatch(operationId))
            image["operation_id"] = operationId;
        return image;
    }

    private static string ImageLabel(JToken image, bool localize = false)
    {
        var role = (string?)image["role"] switch
        {
            "prior_miss" => localize ? PcrText.T("pcr.player.run.log.image_label") : "先前识别失败原帧",
            "after" => localize ? PcrText.T("pcr.player.run.log.image_label_2") : "操作后首次可用原帧",
            "last" => localize ? PcrText.T("pcr.player.run.log.image_label_3") : "操作后最后可用原帧",
            "failure" => localize ? PcrText.T("pcr.player.run.log.image_label_4") : "失败原帧",
            "before" => localize ? PcrText.T("pcr.player.run.log.image_label_5") : "操作前原帧",
            "reference" => localize ? PcrText.T("pcr.player.run.log.image_label_6") : "参考画面",
            _ => localize ? PcrText.T("pcr.player.run.log.image_label_7") : "来源未记录"
        };
        var time = (long?)image["at_ms"] is long ms && ms is >= 0 and <= 253402300799999
            ? DateTimeOffset.FromUnixTimeMilliseconds(ms).ToLocalTime().ToString("HH:mm:ss.fff zzz") + "　" : "";
        return time + role;
    }

    internal string ScreenshotLabel(string path, bool localize = false)
    {
        lock (Gate)
        {
            var name = Path.GetFileName(path);
            if (IsReviewFilename(name))
            {
                var label = imageEvidence[name] is { } metadata ? ImageLabel(metadata, localize) : localize ? PcrText.T("pcr.player.run.log.image_label_6") : "参考画面";
                return $"{label}　…{name[^12..^4]}";
            }
            return name.Length >= 14 && imageEvidence[name] is { } image ? $"{ImageLabel(image, localize)}　{name[..14]}…" : name;
        }
    }

    // player_log.py publishes the PNG before its event. Preserve the opt-in even if the event is lost.
    private bool IsReviewFilename(string name) => Function == "labyrinth"
        && name.StartsWith("image-0badf00d", StringComparison.Ordinal) && ImageName.IsMatch(name);

    internal bool ScreenshotNeedsReview(string path)
    {
        lock (Gate)
        {
            var name = Path.GetFileName(path);
            return IsReviewFilename(name)
                || imageEvidence[name]?["requires_review"] is JValue { Type: JTokenType.Boolean, Value: true };
        }
    }

    private int ImagePriority(string path) => (string?)imageEvidence[Path.GetFileName(path)]?["role"] switch
    {
        "failure" => 0, "prior_miss" => 1, "before" => 2, "last" => 3, "after" => 4, _ => 5
    };

    internal (byte[] Bytes, int PictureCount, long Revision) Export(IReadOnlyCollection<string> pictures, string? notes)
    {
        lock (Gate)
        {
            RequireRegular(); Trim();
            using var output = new MemoryStream();
            var files = Files(DirectoryPath).ToArray();
            var available = files.Where(p => ImageName.IsMatch(Path.GetFileName(p))).ToArray();
            var selected = available.Where(pictures.Contains).OrderBy(ImagePriority)
                .ThenByDescending(File.GetLastWriteTimeUtc).ToArray();
            var candidates = selected.Take(MaxPictures).ToList();
            var manifestPath = Path.Combine(DirectoryPath, "manifest.json");
            JObject? manifest = null;
            if (files.Contains(manifestPath))
                try { manifest = JObject.Parse(File.ReadAllText(manifestPath)); }
                catch (JsonException) { /* Retain the original malformed manifest for diagnosis. */ }
            // Reserve ZIP headers. Rebuild without older pictures if incompressible input reaches the limit.
            while (true)
            {
                output.SetLength(0);
                var attached = new JArray();
                using (var zip = new ZipArchive(output, ZipArchiveMode.Create, true))
                {
                    foreach (var path in files.Where(p => !ImageName.IsMatch(Path.GetFileName(p)) && (p != manifestPath || manifest is null)))
                    {
                        var entry = zip.CreateEntry(Path.GetFileName(path), CompressionLevel.Optimal);
                        using var stream = entry.Open();
                        using var input = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
                        input.CopyTo(stream);
                    }
                    foreach (var path in candidates)
                    {
                        if (!File.Exists(path) || !PcrLogFiles.IsRegularPath(DirectoryPath, path)) continue;
                        FileStream input;
                        try { input = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete); }
                        catch (FileNotFoundException) { continue; }
                        catch (DirectoryNotFoundException) { continue; }
                        using (input)
                        using (var stream = zip.CreateEntry(Path.GetFileName(path), CompressionLevel.Optimal).Open())
                            input.CopyTo(stream);
                        var name = Path.GetFileName(path);
                        var image = imageEvidence[name]?.DeepClone() as JObject ?? new JObject { ["role"] = "unrecorded" };
                        image["name"] = name;
                        attached.Add(image);
                    }
                    var attachedNames = attached.Select(image => (string)image["name"]!).ToHashSet();
                    var omitted = new JArray();
                    var known = available.Select(Path.GetFileName).Concat(imageEvidence.Properties().Select(p => p.Name))
                        .Concat(pictures.Select(Path.GetFileName)).Where(name => name is not null && ImageName.IsMatch(name)).Distinct();
                    foreach (var name in known)
                    {
                        if (attachedNames.Contains(name!)) continue;
                        var path = Path.Combine(DirectoryPath, name!);
                        var why = !File.Exists(path) || !available.Contains(path) ? "文件未获得或已轮换"
                            : !pictures.Contains(path) ? "未勾选" : "达到附图数量或 ZIP 大小上限";
                        omitted.Add(new JObject { ["name"] = name, ["reason"] = why });
                    }
                    if (manifest is not null)
                    {
                        manifest["exported_images"] = attached;
                        manifest["omitted_images"] = omitted;
                        using var metadata = new StreamWriter(zip.CreateEntry("manifest.json", CompressionLevel.Optimal).Open(), new UTF8Encoding(false));
                        metadata.Write(manifest.ToString());
                    }
                    using var writer = new StreamWriter(zip.CreateEntry("feedback.txt", CompressionLevel.Optimal).Open(), new UTF8Encoding(false));
                    writer.Write(DiagnosticSummary(attached, omitted) + "\n\n" + FeedbackText(notes));
                }
                if (output.Length <= Quota)
                    return (output.ToArray(), attached.Count, revision);
                if (candidates.Count == 0) throw new IOException("诊断包超过 16 MiB，请缩小记录后重试。");
                candidates.RemoveAt(candidates.Count - 1);
            }
        }
    }

    private string DiagnosticSummary(JArray attached, JArray omitted)
    {
        string? Recorded(string key) => diagnostic?[key] is { } token
            ? token.Type == JTokenType.String ? (string?)token : token.ToString(Formatting.None) : null;
        string Value(string key) => Recorded(key) ?? "未记录";
        var stage = Recorded("stage_label") ?? (Value("stage") switch
        {
            "selection_readback" => "核对点击后的队伍成员", "dispatch" => "发出操作", "page_readback" => "等待后继页面",
            "filter_stability" => "等待筛选页稳定", "filter_readback" => "核对筛选后的队伍页", _ => Value("stage")
        });
        var input = Value("input_state") switch
        {
            "not_sent" => "确认未发送", "sending_unknown" => "输入已开始发送，结果未确认",
            "confirmed" => "输入已确认，后继页面未确认", _ => "未记录"
        };
        var operation = Value("operation") switch
        {
            "team_toggle" => "点选队伍成员", "settlement_next" => "战斗结算「下一步」", "character_filter" => "选人筛选", _ => Value("operation")
        };
        var error = outcome == "complete" ? "无" : outcome ?? Recorded("reason") ?? "未记录";
        var lines = new List<string> { "诊断摘要", $"停止阶段：{stage}", $"原错误码：{error}",
            $"操作：{operation}　输入状态：{input}",
            $"操作前页面：{Value("source_page")}　期望页面：{Value("expected_pages")}",
            $"最后确认页面：{Value("last_page")}　最后观察任务：{Value("last_task")}" };
        if (Recorded("operation") is not null)
            lines.Add($"操作编号：{Value("operation_id")}　输入任务：{Value("input_task")}　点击坐标：{Value("click_point")}");
        if (Recorded("reason") is { } reason && reason != outcome)
            lines.Add($"读回原因：{reason}");
        if (Recorded("failure_task") is { } failureTask)
            lines.Add($"失败识别任务：{failureTask}");
        if (Recorded("last_page") is null && attached.Any(image => (string?)image["role"] == "failure"))
            lines.Add("停止时的画面见失败原帧。");
        if (Recorded("target_filter") is not null)
            lines.Add($"队伍：{Value("team")}　目标筛选：{Value("target_filter")}　最后读到的筛选：{Value("last_filter")}");
        if (Recorded("wait_ms") is not null || Recorded("wait_note") is not null)
            lines.Add($"确认等待：{Recorded("wait_note") ?? stage}　耗时：{Value("wait_ms")} ms　预算：{Value("budget_ms")} ms　已完成观察：{Value("observations")}");
        if (Recorded("timeout_task") is not null)
            lines.Add($"超时任务：{Value("timeout_node")}（{Value("timeout_task")}）　停止后空闲：{Value("native_idle")}");
        if (Recorded("block_id") is not null)
            lines.Add($"关卡：{Value("block_id")}　战斗类型：{Value("combat_kind")}");
        if (Recorded("expected_selected") is not null)
            lines.Add($"队伍：{Value("team")}　点选角色：{Value("role_id")}　原成员：{Value("previous_selected")}　目标成员：{Value("expected_selected")}");
        if (Recorded("operation_ms") is not null)
            lines.Add($"操作耗时：{Value("operation_ms")} ms"
                + (Recorded("remaining_ms") is null ? "" : $"　确认剩余：{Value("remaining_ms")} ms")
                + (Recorded("retries") is null ? "" : $"　重试：{Value("retries")} 次")
                + (Recorded("retry_decision") is null ? "" : $"　决定：{RetryLabel(Value("retry_decision"))}"));
        if (Recorded("last_issue") is { } issue)
            lines.Add($"最近一次识别异常（任务 {Value("issue_task")}）：{IssueLabel(issue)}。");
        if (Recorded("timeout_task") is not null)
            lines.Add("最后一次任务超时。之前的观察只能说明对应时刻的画面，不能证明超时原因。");
        if (diagnostic?["reads"] is JArray { Count: > 0 } reads)
        {
            lines.Add($"最近 {reads.Count} 次已返回的读取，原生失败共 {Recorded("failed_reads") ?? "0"} 次");
            foreach (var row in reads.OfType<JObject>())
            {
                string Field(string key) => row[key]?.ToString(Formatting.None).Trim('"') ?? "未记录";
                var result = row["issue"] is { } code ? IssueLabel(code.ToString())
                    : (bool?)row["ok"] == true ? "读取成功" : "未能识别";
                lines.Add($"任务 {Field("task_id")}　{(Field("kind") == "freeze" ? "等待稳定" : "读取")}　{result}　原生 {Field("native_ms")} ms"
                    + (row["anchor"] is null ? "" : $"　缺少标志 {Field("anchor")}")
                    + (row["portrait_ms"] is null ? "" : $"　角色识别 {Field("portrait_ms")} ms　筛选 {Field("filter")}　已选 {Field("selected")}")
                    + ((bool?)row["members_only"] == true ? "　仅核对成员栏" :
                        row["card_count"] is null ? "" : $"　候选数 {Field("card_count")}"));
            }
        }
        if (Recorded("screenshot_count") is not null || Recorded("recognition_count") is not null || Recorded("ocr_count") is not null)
            lines.Add($"整次运行采样（耗时有重叠）：截图 {Value("screenshot_total_ms")} ms / {Value("screenshot_count")} 次，识别 {Value("recognition_total_ms")} ms / {Value("recognition_count")} 次，其中 OCR {Value("ocr_total_ms")} ms / {Value("ocr_count")} 次。");
        if (diagnostic?["recent"] is JArray { Count: > 0 } recent)
        {
            lines.Add("最近的原生任务（按时间顺序）");
            foreach (var task in recent.OfType<JObject>())
            {
                var result = task["result"]?.ToString() switch
                {
                    "ok" => "成功", "miss" => "未成功", "timeout" => "超时", _ => "未记录"
                };
                lines.Add($"任务 {task["task_id"]}　{task["node"]}　{result}　{task["native_ms"]} ms");
            }
        }
        lines.Add("附图");
        if (attached.Count == 0) lines.Add("无");
        foreach (var image in attached)
        {
            var role = ImageLabel(image);
            lines.Add($"{role}　{image["name"]}（任务 {image["task_id"] ?? "未记录"}，识别 {image["reco_id"] ?? "未记录"}）");
        }
        lines.AddRange(omitted.Select(image => $"未附 {image["name"]}（{image["reason"]}）"));
        foreach (var key in new[] { "missing_failure", "missing_before" })
            if (Recorded(key) is { } why) lines.Add(why);
        var hasFailure = attached.Any(image => (string?)image["role"] == "failure");
        var hasBefore = attached.Any(image => (string?)image["role"] == "before");
        if (Recorded("operation") == "character_filter")
        {
            if (!hasBefore) lines.Add("复现时请附筛选前的队伍页。");
            if (!hasFailure) lines.Add("复现时请附筛选后停住的画面。");
        }
        else if (!hasFailure)
        {
            if (Recorded("operation") == "settlement_next") lines.Add("复现时请附点击「下一步」后停住的画面。");
            else if (Value("stage") != "未记录") lines.Add("复现时请附停住时的画面和当前进度提示。");
        }
        return string.Join("\n", lines);
    }
    private static string IssueLabel(string code) => code switch
    {
        "page_anchor_missing" => "未识别出预期页面标志", "filter_unstable" => "筛选区域未稳定",
        "empty_unconfirmed" => "没有识别到角色卡，也未确认空列表提示", "filter_mismatch" => "筛选状态与目标不符",
        "selection_unstable" => "成员状态尚未连续一致", "identity_conflict" => "已选角色身份重复",
        "candidate_collision" => "候选角色身份冲突", "member_untrusted" => "成员头像识别不可信",
        "boss_tab_unknown" => "未确认 Boss 队伍页签", "team_mismatch" => "队伍页签与目标不符",
        "selection_mismatch" => "已选成员与目标不符", "recognition_exception" => "识别器发生异常", _ => code
    };

    private static string RetryLabel(string code) => code switch
    {
        "retry_limit" => "已达到重试上限", "budget_exhausted" => "确认时限已用完",
        "retry_read_only" => "仅重新读图", "idle_unconfirmed_or_blocked" => "未确认执行器空闲或执行器已停用",
        "not_native_timeout" => "未满足原生超时重读条件", _ => code
    };

    private static string Limit(string text, int limit) => text[..Math.Min(text.Length, limit)];
    internal string RunDetails()
    {
        var sourceName = Source switch { "task" => "任务", "connection" => "设备连接", _ => "未记录" };
        var time = startedAt?.ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss zzz") ?? "未记录";
        var end = string.IsNullOrEmpty(outcome) ? "未记录" : outcome == "running" ? "未确认结束" : outcome;
        return $"功能：{Title}\n运行编号：{RunId}\n版本：{version ?? "未记录"}\n来源：{sourceName}\n开始时间：{time}\n结果：{end}"
            + (string.IsNullOrEmpty(summary) ? "" : "\n摘要：" + summary);
    }
    internal string FeedbackText(string? notes)
    {
        var text = Limit(Sanitize(notes ?? ""), FeedbackNoteLimit).Trim();
        return RunDetails() + (text.Length == 0 ? "" : "\n\n复现说明\n" + text);
    }
    private string AttachPrompt => $"运行编号：{RunId}\n请附上已保存的日志 ZIP。提交前请检查日志包和勾选的截图。";
    internal string GitHubLink() => IssueUrl + "?title=" + Uri.EscapeDataString($"[{Title}] 运行问题")
        + "&body=" + Uri.EscapeDataString(AttachPrompt);
    internal string MailLink() => "mailto:" + FeedbackEmail + "?subject=" + Uri.EscapeDataString($"Maa-PCR {Title} 问题反馈")
        + "&body=" + Uri.EscapeDataString(AttachPrompt);
}
