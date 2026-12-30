using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Threading;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using SukiUI.Controls;

namespace MFAAvalonia.Pcr;

internal sealed record PcrClanCodeBinding(string Source, string Calibration, string Core)
{
    internal static string FilesHash(string root, IEnumerable<string> names)
    {
        var text = new StringBuilder();
        foreach (var name in names.Distinct(StringComparer.Ordinal).Order(StringComparer.Ordinal))
            text.Append(name).Append('\0').Append(PcrClanGuide.Hash(File.ReadAllBytes(Local(root, name)))).Append('\n');
        return PcrClanGuide.Hash(Encoding.UTF8.GetBytes(text.ToString()));
    }
    internal static string Local(string root, string relative)
    {
        if (string.IsNullOrEmpty(relative) || Path.IsPathFullyQualified(relative) || relative.Contains('\\') || relative.Contains(':')
            || relative.Split('/').Any(part => part is "" or "." or "..")) throw new InvalidDataException("clan_consent_source_path_invalid");
        var home = Path.GetFullPath(root); var path = Path.GetFullPath(relative, home);
        if (!path.StartsWith(Path.TrimEndingDirectorySeparator(home) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("clan_consent_source_path_invalid");
        for (var cursor = new FileInfo(path) as FileSystemInfo; cursor != null; cursor = cursor is DirectoryInfo d ? d.Parent : ((FileInfo)cursor).Directory)
        {
            if ((cursor.Attributes & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException("clan_consent_source_link_forbidden");
            if (string.Equals(cursor.FullName, home, StringComparison.OrdinalIgnoreCase)) break;
        }
        return path;
    }
    internal static string SourceHash(string root)
    {
        var names = new List<string>(); var pending = new Stack<string>(); pending.Push(Local(root, "src/pcr_maa"));
        while (pending.Count != 0)
            foreach (var path in Directory.EnumerateFileSystemEntries(pending.Pop()))
            {
                if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException("clan_consent_source_link_forbidden");
                if (Directory.Exists(path)) pending.Push(path);
                else if (Path.GetExtension(path) == ".py") names.Add(Path.GetRelativePath(root, path).Replace('\\', '/'));
            }
        if (names.Count == 0) throw new InvalidDataException("clan_consent_source_missing");
        return FilesHash(root, names);
    }
    internal bool SupportsCarry { get; init; }
    internal static string CalibrationHash(string root, JObject plans) => ReadCalibration(root, plans, out _);
    private static string ReadCalibration(string root, JObject plans, out bool supportsCarry)
    {
        supportsCarry = true;
        var names = new HashSet<string>(StringComparer.Ordinal) { PcrClanCalibration.IndexPath };
        var index = PcrClanGuide.ReadJson(Local(root, PcrClanCalibration.IndexPath));
        if (PcrClanGuide.Stamp(Local(root, PcrClanCalibration.IndexPath)) != PcrClanCalibration.IndexSha256)
            throw new InvalidDataException("clan_consent_calibration_index_changed");
        foreach (var version in plans.Properties().Select(p => (string?)p.Value["content_version"]).Distinct(StringComparer.Ordinal))
        {
            var checkedProfile = PcrClanCalibration.Read(root, version);
            if (checkedProfile.Error != null) throw new InvalidDataException(checkedProfile.Error);
            supportsCarry &= checkedProfile.Supports("carryover");
            var entry = ((JArray)index["entries"]!).OfType<JObject>().Single(e => (string?)e["content_version"] == checkedProfile.LayoutVersion);
            void Add(string name, string expected)
            {
                if (PcrClanGuide.Stamp(Local(root, name)) != expected) throw new InvalidDataException("clan_consent_calibration_changed");
                names.Add(name);
            }
            var profileName = (string)entry["profile_path"]!; Add(profileName, (string)entry["profile_sha256"]!);
            var profile = PcrClanGuide.ReadJson(Local(root, profileName));
            foreach (var samples in profile.DescendantsAndSelf().OfType<JObject>().Where(value => value["samples"] is JArray))
                foreach (var sample in (JArray)samples["samples"]!) Add((string)sample["path"]!, (string)sample["sha256"]!);
            foreach (var node in profile.DescendantsAndSelf().OfType<JObject>().Where(value => (string?)value["recognition"] == "TemplateMatch"))
            {
                var templates = node["template"] as JArray ?? new JArray(node["template"]!.DeepClone());
                var hashes = node["sha256"] as JArray ?? new JArray(node["sha256"]!.DeepClone());
                for (var i = 0; i < templates.Count; i++) Add("assets/resource/image/" + (string)templates[i], (string)hashes[i]);
            }
            if (((JArray)entry["capabilities"]!).Values<string>().Contains("timed") && profile["timing_measurements"] is JObject timing)
                Add((string)timing["path"]!, (string)timing["sha256"]!);
        }
        return FilesHash(root, names);
    }
    internal static string CoreHash() => PcrClanGuide.Hash(File.ReadAllBytes(typeof(PcrAlphaOwner).Assembly.Location));
    internal static PcrClanCodeBinding Capture(string root, JObject config) => new(SourceHash(root),
        ReadCalibration(root, (JObject)config["clan_battle_daily"]!["slot_plans"]!, out var supportsCarry), CoreHash())
        { SupportsCarry = supportsCarry };
}

internal static class PcrClanConsumptionConsent
{
    internal const string Prefix = "pcr-clan-consent:";
    internal sealed record Preview(string Kind, int Count, string Text, DateTimeOffset Deadline)
    {
        internal int? SelectedSlot { get; set; }
        internal bool IncludeCarry { get; set; }
        internal List<string> CarryKeys { get; init; } = new();
    }
    private static bool Keys(JObject row, params string[] keys) => row.Properties().Select(p => p.Name).ToHashSet(StringComparer.Ordinal).SetEquals(keys);
    private static bool Integer(JToken? token, long low, long high) => token?.Type == JTokenType.Integer
        && long.TryParse(token.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out var value) && value >= low && value <= high;
    private static bool Digest(JToken? token) => token?.Type == JTokenType.String && Regex.IsMatch((string)token, "\\A[0-9a-f]{64}\\z");
    private static bool Nonce(JToken? token) => token?.Type == JTokenType.String && Regex.IsMatch((string)token, "\\A[0-9a-f]{32}\\z");
    private static string Text(JToken? token, int max = 200)
    {
        if (token?.Type != JTokenType.String || string.IsNullOrWhiteSpace((string?)token) || ((string)token).Length > max || ((string)token).Any(char.IsControl))
            throw new InvalidDataException("clan_consent_text_invalid");
        return (string)token;
    }
    internal static JObject Parse(string text)
    {
        if (text.Length > 65536) throw new InvalidDataException("clan_consent_request_too_large");
        using var reader = new JsonTextReader(new StringReader(text)) { DateParseHandling = DateParseHandling.None };
        var value = JObject.Load(reader, new JsonLoadSettings { DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error });
        if (reader.Read()) throw new InvalidDataException("clan_consent_trailing_json");
        return value;
    }
    internal static Preview Describe(JObject request, JObject config, PcrClanCodeBinding code, DateTimeOffset now)
    {
        if (!Keys(request, "kind", "request_id", "root_task_id", "controller_uuid", "invocation_id", "daily_plan_hash", "timeout_seconds", "preview")
            || (string?)request["kind"] != "clan_consumption" || !Nonce(request["request_id"])
            || !Integer(request["root_task_id"], 1, long.MaxValue) || !Nonce(request["invocation_id"])
            || !Digest(request["daily_plan_hash"]) || (int?)request["timeout_seconds"] != 120 || request["preview"] is not JObject preview
            || !Keys(preview, "server", "account_id", "period", "game_day", "batch_id", "source_sha256", "calibration_sha256", "owner_core_sha256", "kind", "max_count", "observed_at", "remaining_count", "cp", "actions"))
            throw new InvalidDataException("clan_consent_preview_invalid");
        _ = Text(request["controller_uuid"]);
        if (config["clan_battle_daily"] is not JObject daily || (string?)daily["confirmed_for"] != (string?)request["daily_plan_hash"]
            || daily["slot_plans"] is not JObject plans || !Keys(plans, "1", "2", "3")
            || (string?)preview["source_sha256"] != code.Source || (string?)preview["calibration_sha256"] != code.Calibration
            || (string?)preview["owner_core_sha256"] != code.Core || !Digest(preview["batch_id"]))
            throw new InvalidDataException("clan_consent_binding_mismatch");
        var first = (JObject)plans["1"]!;
        if (new[] { "server", "account_id", "period" }.Any(key => !JToken.DeepEquals(preview[key], first[key]))
            || (string?)preview["server"] != "cn-bilibili" || !Regex.IsMatch(Text(preview["account_id"]), "\\A[1-9][0-9]{0,19}\\z")
            || !Regex.IsMatch(Text(preview["period"]), "\\A[0-9]{4}-(?:0[1-9]|1[0-2])\\z")
            || (string?)preview["game_day"] != now.ToOffset(TimeSpan.FromHours(8)).AddHours(-5).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture))
            throw new InvalidDataException("clan_consent_account_or_day_mismatch");
        var binding = new JObject { ["server"] = preview["server"]!.DeepClone(), ["account_id"] = preview["account_id"]!.DeepClone(),
            ["period"] = preview["period"]!.DeepClone(), ["game_day"] = preview["game_day"]!.DeepClone(),
            ["daily_plan_hash"] = request["daily_plan_hash"]!.DeepClone(),
            ["slot_confirmations"] = new JObject(plans.Properties().Select(p => new JProperty(p.Name, p.Value["confirmed_for"]!.DeepClone()))) };
        if ((string?)preview["batch_id"] != PcrClanGuide.Fingerprint(binding)) throw new InvalidDataException("clan_consent_batch_mismatch");
        var observedText = Text(preview["observed_at"]);
        if (!Regex.IsMatch(observedText, "(?:Z|[+-][0-9]{2}:[0-9]{2})$")
            || !DateTimeOffset.TryParse(observedText, CultureInfo.InvariantCulture, DateTimeStyles.None, out var observed)
            || now < observed || now - observed > TimeSpan.FromSeconds(60)) throw new InvalidDataException("clan_consent_observation_expired");
        var kind = (string?)preview["kind"];
        var external = kind == "external_regular_baseline";
        var review = kind == "interrupted_regular_review";
        if (kind is not ("regular" or "carryover" or "external_regular_baseline" or "interrupted_regular_review") || preview["actions"] is not JArray { Count: >= 1 and <= 3 } actions
            || !Integer(preview["max_count"], review ? 0 : 1, 3) || !Integer(preview["remaining_count"], 0, 3) || !Integer(preview["cp"], 0, 900)
            || (review ? (int)preview["max_count"]! != 0 || actions.Count != 1 || (int)preview["cp"]! != 900
                    || (int)preview["remaining_count"]! != 3
                : external ? (int)preview["max_count"]! != 1 || actions.Count != 3 || (int)preview["cp"]! != 900
                    || (int)preview["remaining_count"]! != 2
                : (int)preview["max_count"]! != actions.Count)
            || kind == "regular" && actions.Count > (int)preview["remaining_count"]! || kind == "carryover" && actions.Count != 1)
            throw new InvalidDataException("clan_consent_count_invalid");
        var text = new StringBuilder(PcrText.T("账号 {0} · {1} · 游戏日 {2}\n当前普通剩余 {3} 次，CP {4}。\n",
            preview["account_id"], preview["period"], preview["game_day"], preview["remaining_count"], preview["cp"]));
        text.Append(review ? PcrText.T("上次首刀已开战，等待结算超时。Maa 刚刚读到普通剩余 3 次、补偿 0 次。\n请确认已重启游戏，并在个人记录的实战页核实今天没有出刀记录。若仍在战斗或无法确定，请取消。\n")
            : external ? PcrText.T("请选择今天已在程序外使用的一支队伍。仅登记已用队伍，不授权消费。\n")
            : kind == "regular" ? PcrText.T("确认后自动执行以下 {0} 次普通挑战。普通刀目标变化时重新核对。默认补偿另行确认。\n", actions.Count) : PcrText.T("本次只授权以下 1 次补偿；不新增普通挑战许可。\n"));
        var slots = new HashSet<int>();
        var carryKeys = new List<string>();
        foreach (var token in actions)
        {
            if (token is not JObject action || !Keys(action, "kind", "slot", "stock_index", "boss", "round", "phase", "instance_id", "start_seconds", "source_intent_id", "source_instance_id", "using_unit", "support_unit", "support_owner_viewer_id")
                || (string?)action["kind"] != (external || review ? "regular" : kind) || !Integer(action["slot"], 1, 3) || !slots.Add((int)action["slot"]!)
                || !Integer(action["boss"], 1, 5) || !Integer(action["round"], 1, 1000000) || !Integer(action["start_seconds"], 1, 90)
                || action["using_unit"] is not JArray { Count: 5 } units || units.Any(uid => !Integer(uid, 1, 100000000)) || units.Values<int>().Distinct().Count() != 5
                || action["support_unit"]!.Type != JTokenType.Null || action["support_owner_viewer_id"]!.Type != JTokenType.Null)
                throw new InvalidDataException("clan_consent_action_invalid");
            var job = (JObject)plans[action["slot"]!.ToString()]!;
            var phase = Text(action["phase"]); var instance = Text(action["instance_id"]);
            bool ownUnits;
            try { ownUnits = PcrClanCalibration.UsesOwnUnits(job); }
            catch (Exception ex) when (ex is IOException or InvalidOperationException or ArgumentException)
            { throw new InvalidDataException("clan_consent_support_snapshot_invalid", ex); }
            if (!ownUnits || !JToken.DeepEquals(action["boss"], job["boss"])
                || !units.Values<int>().Order().SequenceEqual(job["unit_ids"]!.Values<int>().Order())
                || phase != (string?)job["phase"] && !((string?)job["phase"] == "BC" && phase is "B" or "C" or "BC")
                || (long)action["round"]! < (long)job["round_min"]! || job["round_max"]?.Type == JTokenType.Integer && (long)action["round"]! > (long)job["round_max"]!)
                throw new InvalidDataException("clan_consent_job_mismatch");
            if (kind != "carryover" ? action["stock_index"]!.Type != JTokenType.Null
                    || (review ? !Digest(action["source_intent_id"]) : action["source_intent_id"]!.Type != JTokenType.Null)
                    || action["source_instance_id"]!.Type != JTokenType.Null || (int)action["start_seconds"]! != 90
                : !Integer(action["stock_index"], 0, 1000000) || !Digest(action["source_intent_id"]) || action["source_instance_id"]!.Type != JTokenType.String
                    || Text(action["source_instance_id"]) == instance)
                throw new InvalidDataException("clan_consent_consumption_mode_mismatch");
            if (review || kind == "regular")
            {
                var original = new JObject(new[] { "kind", "slot", "stock_index", "boss", "round", "phase", "instance_id", "start_seconds" }
                    .Select(k => new JProperty(k, action[k]!.DeepClone())));
                binding["batch_id"] = preview["batch_id"]!.DeepClone();
                var tokenId = PcrClanGuide.Fingerprint(new JObject { ["binding"] = binding, ["action"] = original });
                if (review && tokenId != (string?)action["source_intent_id"]) throw new InvalidDataException("clan_interruption_start_mismatch");
                if (!review && code.SupportsCarry)
                {
                    // Predict only the next instance of this exact stage and slot.
                    var nextRound = (int)action["round"]! + 1;
                    var next = PcrClanGuide.Fingerprint(new JObject { ["period"] = preview["period"], ["phase"] = phase,
                        ["boss"] = action["boss"], ["round"] = nextRound });
                    carryKeys.Add(CarryKey(tokenId, instance, nextRound, next));
                }
            }
            else if (kind == "carryover")
                carryKeys.Add(CarryKey((string)action["source_intent_id"]!, (string)action["source_instance_id"]!,
                    (int)action["round"]!, instance));

            string CarryKey(string source, string from, int round, string to) =>
                PcrClanGuide.Fingerprint(new JObject {
                    ["invocation"] = request["invocation_id"], ["controller"] = request["controller_uuid"],
                    ["root"] = request["root_task_id"], ["batch"] = preview["batch_id"],
                    ["source"] = source, ["from"] = from, ["slot"] = action["slot"], ["phase"] = phase,
                    ["boss"] = action["boss"], ["round"] = round, ["to"] = to,
                    ["team"] = new JArray(units.Values<int>().Order()) });
            text.Append(PcrText.T("\n第 {0} 刀 · {1} 阶段 · BOSS {2} · 第 {3} 轮\n具体实例：{4}\n队伍：{5}\n",
                action["slot"], phase, action["boss"], action["round"], instance, string.Join(" / ", units.Values<int>())));
            if (kind == "carryover") text.Append(PcrText.T("补偿库存 {0} · {1} 秒\n来源主刀：{2}\n来源实例：{3}\n",
                action["stock_index"], action["start_seconds"], action["source_intent_id"], action["source_instance_id"]));
        }
        text.Append(review ? PcrText.T("\n本次只核对中断，不授权出刀。确认后会再次核对次数和库存，保留原开战记录，战果未知，不计伤害。\n本次任务到此结束。若要继续，请重新开始任务并核对新的挑战确认单。\n")
            : external ? PcrText.T("\n仅登记今天程序外已用队伍，不记为程序结算，不授权任何新挑战或补偿。后续普通挑战仍需单独确认。\n")
            : PcrText.T("\n普通挑战只打清单中的目标。目标变化需重新核对，未确认结果不会重发。\n"));
        text.Append(PcrText.T("等待确认最长 120 秒。账号、连接、程序或校准变化即失效；停止任务会结束本次运行。"));
        return new(kind, review ? 0 : external ? 1 : actions.Count, text.ToString(), observed.AddSeconds(120))
            { CarryKeys = carryKeys };
    }
    internal static async Task<JObject> AuthorizeAsync(JObject request, JObject config, PcrClanCodeBinding code,
        Func<bool> sourceCurrent, Func<Preview, CancellationToken, Task<bool>> confirm, CancellationToken cancellation,
        HashSet<string> carryPermissions)
    {
        var frozen = (JObject)request.DeepClone(); var reply = (JObject)frozen.DeepClone(); reply["ok"] = false;
        try
        {
            cancellation.ThrowIfCancellationRequested();
            if (!sourceCurrent()) return reply;
            var preview = Describe(frozen, config, code, DateTimeOffset.UtcNow);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
            timeout.CancelAfter(preview.Deadline - DateTimeOffset.UtcNow);
            // No new ordinary budget. A grant is single-use even if the session stops during the final check.
            var included = false;
            lock (carryPermissions)
            {
                if (preview.Kind == "regular") carryPermissions.Clear();
                if (preview.Kind == "carryover") included = carryPermissions.Remove(preview.CarryKeys.Single());
            }
            if ((!included && !await confirm(preview, timeout.Token).WaitAsync(timeout.Token).ConfigureAwait(false))
                || timeout.IsCancellationRequested || DateTimeOffset.UtcNow >= preview.Deadline || !sourceCurrent()) return reply;
            if (preview.Kind == "regular" && preview.IncludeCarry)
                lock (carryPermissions) carryPermissions.UnionWith(preview.CarryKeys);
            if (preview.Kind == "external_regular_baseline")
            {
                if (preview.SelectedSlot is not (>= 1 and <= 3)) return reply;
                reply["selected_slot"] = preview.SelectedSlot.Value;
            }
            reply["ok"] = true;
        }
        catch (Exception ex) when (ex is OperationCanceledException or JsonException or IOException or ArgumentException or InvalidOperationException or OverflowException) { }
        return reply;
    }
    internal static StackPanel Buttons(Preview preview, Action<bool> finish, Action stop)
    {
        var external = preview.Kind == "external_regular_baseline";
        var review = preview.Kind == "interrupted_regular_review";
        var yes = new Button { Content = review ? PcrText.T("已重启并确认今日无实战记录") : preview.Kind == "regular" ? PcrText.T("确认并自动打 {0} 刀", preview.Count) : PcrText.T("仅授权这 1 次补偿"), IsDefault = false };
        var no = new Button { Content = review ? PcrText.T("取消核对") : external ? PcrText.T("取消登记") : PcrText.T("取消本次消费"), IsCancel = true };
        var stopButton = new Button { Content = PcrText.T("停止任务") };
        yes.Click += (_, _) => finish(true); no.Click += (_, _) => finish(false);
        stopButton.Click += (_, _) => { finish(false); stop(); };
        var panel = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 12, HorizontalAlignment = HorizontalAlignment.Right };
        panel.Children.Add(stopButton); panel.Children.Add(no);
        if (external)
            for (var slot = 1; slot <= 3; slot++)
            {
                var selected = slot;
                var choice = new Button { Content = PcrText.T("登记第 {0} 队已用", slot), IsDefault = false };
                choice.Click += (_, _) => { preview.SelectedSlot = selected; finish(true); };
                panel.Children.Add(choice);
            }
        else panel.Children.Add(yes);
        return panel;
    }
    internal static CheckBox? CarryOption(Preview preview)
    {
        if (preview.Kind != "regular" || preview.CarryKeys.Count == 0) return null;
        var carry = new CheckBox { IsChecked = false, Margin = new Thickness(0, 8, 0, 16),
            Content = new TextBlock { TextWrapping = TextWrapping.Wrap,
                Text = PcrText.T("本次自动使用原队补偿。只用本次普通刀实际获得的延长时间，限同阶段、同一首领的下一轮，每队最多一次。") } };
        carry.IsCheckedChanged += (_, _) => preview.IncludeCarry = carry.IsChecked == true;
        return carry;
    }
    internal static async Task<bool> ShowAsync(Preview preview, CancellationToken cancellation, Action stop)
    {
        return await Dispatcher.UIThread.InvokeAsync(async () =>
        {
            cancellation.ThrowIfCancellationRequested();
            if (Application.Current?.ApplicationLifetime is not IClassicDesktopStyleApplicationLifetime desktop || desktop.MainWindow == null)
                throw new InvalidDataException("clan_consent_GUI_window_missing");
            var window = new SukiWindow { Title = preview.Kind == "interrupted_regular_review" ? PcrText.T("核对首刀中断")
                    : preview.Kind == "external_regular_baseline" ? PcrText.T("确认程序外已用队伍")
                    : preview.Kind == "regular" ? PcrText.T("本次普通挑战确认") : PcrText.T("本次补偿消费确认"),
                Width = 820, Height = 640, MinWidth = 640, MinHeight = 420, WindowStartupLocation = WindowStartupLocation.CenterOwner };
            var body = new TextBlock { Text = preview.Text, TextWrapping = TextWrapping.Wrap };
            var buttons = Buttons(preview, value => window.Close(value && !cancellation.IsCancellationRequested), stop);
            var panel = new DockPanel { Margin = new Thickness(20), LastChildFill = true };
            DockPanel.SetDock(buttons, Dock.Bottom); panel.Children.Add(buttons);
            if (CarryOption(preview) is { } carry)
            {
                DockPanel.SetDock(carry, Dock.Bottom); panel.Children.Add(carry);
            }
            panel.Children.Add(new ScrollViewer { Content = body, Margin = new Thickness(0, 0, 0, 16) }); window.Content = panel;
            using var registration = cancellation.Register(() => Dispatcher.UIThread.Post(() => { if (window.IsVisible) window.Close(false); }));
            return await window.ShowDialog<bool>(desktop.MainWindow);
        });
    }
}

public static partial class PcrAlphaOwner
{
    private static async Task<JObject> ConfirmClanConsumptionAsync(Session session, JObject request)
    {
        var denied = (JObject)request.DeepClone(); denied["ok"] = false;
        lock (Gate)
        {
            if (session != current || session.ClanCode == null || !session.Consumed || session.Revoked
                || !session.ClanRequests.Add((string?)request["request_id"] ?? "")) { session.Revoked = true; return denied; }
        }
        var config = (JObject)JObject.Parse(session.Config.Json)["config"]!;
        bool SourceCurrent()
        {
            try
            {
                session.Cancel.Token.ThrowIfCancellationRequested(); RequireConfigFile(session);
                if (session.Target != null) RequireSelectedTarget(session.Processor.ViewModel!, session.Target, session.Config);
                if (PcrClanCodeBinding.Capture(repository, config) != session.ClanCode) throw new InvalidDataException("clan_consent_code_changed");
                lock (Gate)
                    if (session == current && session.Consumed && !session.Revoked && session.Watch.Elapsed.TotalSeconds < session.MaxSeconds
                        && (session.Mapping == null || (session.Watch.Elapsed - session.MappingChecked).TotalSeconds <= 15)
                        && (long?)request["root_task_id"] == session.Root && (string?)request["controller_uuid"] == session.Uuid
                        && (string?)request["invocation_id"] == session.Invocation && BindingUnchanged(session)) return true;
            }
            catch (Exception ex) when (ex is IOException or InvalidDataException or UnauthorizedAccessException or InvalidOperationException or OperationCanceledException) { }
            lock (Gate) session.Revoked = true;
            session.Cancel.Cancel(); return false;
        }
        return await PcrClanConsumptionConsent.AuthorizeAsync(request, config, session.ClanCode, SourceCurrent,
            (preview, token) => PcrClanConsumptionConsent.ShowAsync(preview, token, () =>
            {
                Revoke(session.Processor);
                session.Processor.ViewModel?.StopTask();
            }), session.Cancel.Token, session.ClanCarryPermissions).ConfigureAwait(false);
    }
}
